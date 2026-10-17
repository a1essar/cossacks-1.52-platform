#!/usr/bin/env python3
"""Read the menu FlipPages counter (#cosfps) from a running Electron app.

Stdlib only. tools/fps_check.sh launches the .app and calls this. Exit 0 when the
steady samples stay at MIN_FPS or above; exit 1 otherwise.
"""
import argparse
import base64
import hashlib
import json
import os
import re
import socket
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit, urlunsplit

MIN_FPS = 60
WARMUP = 2
SAMPLES = 8
INTERVAL = 0.5
FIRST_SAMPLE_DEADLINE = float(os.environ.get("COS_FPS_WAIT", "90"))
WS_GUID = b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
CRASH_RE = re.compile(
    r"abort|fatal|SIGSEGV|uncaught|GPU process isn.t usable", re.IGNORECASE
)
READ_JS = r"""
(() => {
  const el = document.getElementById('cosfps');
  const text = el ? String(el.textContent) : null;
  const m = text && text.match(/(\d+)/);
  return JSON.stringify({
    fps: m ? Number(m[1]) : null,
    text: text,
    hidden: document.hidden,
    href: location.href,
  });
})()
"""


def judge(samples, min_fps=MIN_FPS, warmup=WARMUP, need=SAMPLES):
    """Return (ok, measured). measured is the steady window after warmup."""
    measured = samples[warmup:warmup + need]
    if len(measured) < need:
        return False, measured
    return min(measured) >= min_fps, measured


def crash_in(text):
    return CRASH_RE.search(text) is not None


def pid_alive(pid):
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    # A zombie still passes kill(pid, 0). Gatekeeper can kill an unsigned launch
    # instantly and leave the unreaped pid looking alive for the whole wait.
    try:
        state = subprocess.check_output(
            ["ps", "-o", "stat=", "-p", str(pid)], text=True, stderr=subprocess.DEVNULL
        ).strip()
    except (OSError, subprocess.CalledProcessError):
        return False
    return bool(state) and not state.startswith("Z")


def log_text(path):
    try:
        with open(path, "r", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


class Ws:
    def __init__(self, sock):
        self.sock = sock
        self.buf = b""

    def send_text(self, text):
        payload = text.encode("utf-8")
        mask = os.urandom(4)
        header = bytearray([0x81])
        n = len(payload)
        if n < 126:
            header.append(0x80 | n)
        elif n < 65536:
            header.append(0x80 | 126)
            header += struct.pack("!H", n)
        else:
            header.append(0x80 | 127)
            header += struct.pack("!Q", n)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(bytes(header) + mask + masked)

    def _recv_exact(self, n):
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError("socket closed")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def recv_text(self):
        parts = []
        opcode = None
        while True:
            b0, b1 = self._recv_exact(2)
            fin = b0 & 0x80
            op = b0 & 0x0F
            masked = b1 & 0x80
            length = b1 & 0x7F
            if length == 126:
                length = struct.unpack("!H", self._recv_exact(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", self._recv_exact(8))[0]
            mask = self._recv_exact(4) if masked else None
            payload = self._recv_exact(length)
            if mask:
                payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
            if op == 8:
                raise ConnectionError("websocket closed")
            if op == 9:
                self._pong(payload)
                continue
            if op == 10:
                continue
            if op in (0, 1):
                if opcode is None:
                    opcode = op
                parts.append(payload)
                if fin:
                    if opcode != 1:
                        parts = []
                        opcode = None
                        continue
                    return b"".join(parts).decode("utf-8", "replace")
            # ignore other opcodes

    def _pong(self, payload):
        header = bytearray([0x8A])
        mask = os.urandom(4)
        n = len(payload)
        header.append(0x80 | n)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self.sock.sendall(bytes(header) + mask + masked)


def ws_connect(ws_url, timeout):
    parts = urlsplit(ws_url)
    host = parts.hostname or "127.0.0.1"
    port = parts.port or 80
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query
    sock = socket.create_connection((host, port), timeout=timeout)
    sock.settimeout(timeout)
    key = base64.b64encode(os.urandom(16))
    req = (
        f"GET {path} HTTP/1.1\r\n"
        f"Host: {host}:{port}\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        f"Sec-WebSocket-Key: {key.decode()}\r\n"
        "Sec-WebSocket-Version: 13\r\n"
        "\r\n"
    )
    sock.sendall(req.encode())
    buf = b""
    while b"\r\n\r\n" not in buf:
        chunk = sock.recv(4096)
        if not chunk:
            sock.close()
            raise ConnectionError("debugger closed during handshake")
        buf += chunk
    head = buf.split(b"\r\n\r\n", 1)[0].decode("latin1", "replace")
    if "101" not in head.split("\r\n", 1)[0]:
        sock.close()
        raise ConnectionError("debugger did not upgrade: " + head.split("\r\n", 1)[0])
    accept = None
    for line in head.split("\r\n")[1:]:
        if line.lower().startswith("sec-websocket-accept:"):
            accept = line.split(":", 1)[1].strip()
    expect = base64.b64encode(hashlib.sha1(key + WS_GUID).digest()).decode()
    if accept != expect:
        sock.close()
        raise ConnectionError("bad websocket accept")
    return Ws(sock)


def ws_call(ws_url, method, params, timeout):
    ws = ws_connect(ws_url, timeout)
    try:
        msg_id = 1
        ws.send_text(json.dumps({"id": msg_id, "method": method, "params": params or {}}))
        deadline = time.time() + timeout
        while time.time() < deadline:
            ws.sock.settimeout(max(0.1, deadline - time.time()))
            msg = json.loads(ws.recv_text())
            if msg.get("id") == msg_id:
                if "error" in msg:
                    raise RuntimeError(msg["error"])
                return msg.get("result", {})
        raise TimeoutError(method)
    finally:
        try:
            ws.sock.close()
        except OSError:
            pass


def list_targets(port, timeout):
    url = f"http://127.0.0.1:{port}/json/list"
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        return json.loads(resp.read().decode())


def game_target(targets):
    pages = []
    for t in targets:
        if t.get("type") != "page":
            continue
        url = t.get("url") or ""
        if url.startswith("devtools:"):
            continue
        if "webSocketDebuggerUrl" not in t:
            continue
        pages.append(t)
    for t in pages:
        if "dmcr.html" in (t.get("url") or ""):
            return t
    for t in pages:
        if "index.html" in (t.get("url") or "") or "127.0.0.1" in (t.get("url") or ""):
            return t
    return pages[0] if pages else None


def dmcr_url(page_url):
    parts = urlsplit(page_url)
    # This install ships data/en only (GOG Back to War). data/ru is not in the bundle,
    # and lang=ru then fails every file open before the menu ever flips a frame.
    return urlunsplit((parts.scheme or "http", parts.netloc, "/dmcr.html", "lang=en", ""))


def read_counter(ws_url, timeout):
    result = ws_call(
        ws_url,
        "Runtime.evaluate",
        {"expression": READ_JS, "returnByValue": True},
        timeout,
    )
    remote = result.get("result") or {}
    if result.get("exceptionDetails"):
        raise RuntimeError("evaluate failed")
    value = remote.get("value")
    if not isinstance(value, str):
        raise RuntimeError("unexpected evaluate result")
    return json.loads(value)


def fail(message):
    print(message, flush=True)
    return 1


def sample(port, pid, log_path):
    debug = os.environ.get("COS_FPS_DEBUG") == "1"
    started = time.time()
    deadline = started + FIRST_SAMPLE_DEADLINE
    got = []
    last_text = None
    saw_debugger = False
    last_nav = 0.0
    last_focus = 0.0
    sample_deadline = None

    while len(got) < WARMUP + SAMPLES:
        now = time.time()
        if not pid_alive(pid):
            if debug:
                print(f"debug: pid {pid} not alive at +{now - started:.1f}s got={got}", flush=True)
            return fail("FAIL: process exited during startup (quit Cossacks if it is already open)")
        if crash_in(log_text(log_path)):
            return fail("FAIL: crash signature in log")
        if not got and now > deadline:
            if not saw_debugger:
                return fail(f"FAIL: remote debugger did not open on 127.0.0.1:{port}")
            shown = last_text if last_text is not None else "--"
            return fail(f"FAIL: no menu fps sample within {int(FIRST_SAMPLE_DEADLINE)}s (last text: {shown})")
        if got and sample_deadline is not None and now > sample_deadline:
            return fail(f"FAIL: lost the fps reading after {got}")

        try:
            targets = list_targets(port, 1.0)
            saw_debugger = True
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError):
            time.sleep(INTERVAL)
            continue

        target = game_target(targets)
        if target is None:
            time.sleep(INTERVAL)
            continue
        url = target.get("url") or ""
        ws_url = target["webSocketDebuggerUrl"]
        if "dmcr.html" not in url:
            if now - last_nav > 2:
                try:
                    dest = dmcr_url(url)
                    if debug:
                        print(f"debug: navigate {url} -> {dest}", flush=True)
                    ws_call(ws_url, "Page.navigate", {"url": dest}, 3)
                    last_nav = time.time()
                except (OSError, RuntimeError, TimeoutError, json.JSONDecodeError, ConnectionError) as exc:
                    if debug:
                        print(f"debug: navigate failed: {exc}", flush=True)
            time.sleep(INTERVAL)
            continue

        if not got and now - last_focus > 2:
            last_focus = now
            try:
                ws_call(ws_url, "Page.bringToFront", {}, 3)
            except (OSError, RuntimeError, TimeoutError, json.JSONDecodeError, ConnectionError):
                pass
            try:
                ws_call(ws_url, "Runtime.evaluate", {
                    "expression": "window.focus(); var c=document.getElementById('canvas'); if(c) c.focus();",
                    "returnByValue": True,
                }, 3)
            except (OSError, RuntimeError, TimeoutError, json.JSONDecodeError, ConnectionError):
                pass

        try:
            reading = read_counter(ws_url, 3)
        except (OSError, RuntimeError, TimeoutError, json.JSONDecodeError, ConnectionError):
            time.sleep(INTERVAL)
            continue

        if debug:
            sig = json.dumps(
                {k: reading[k] for k in ("fps", "text", "hidden") if k in reading},
                ensure_ascii=False,
            )
            if sig != getattr(sample, "_sig", None):
                sample._sig = sig
                print(f"debug: +{now - started:.1f}s {sig}", flush=True)
        if reading.get("hidden"):
            return fail("FAIL: window is hidden (document.hidden); the menu yield backs off and the reading would be false")
        last_text = reading.get("text")
        fps = reading.get("fps")
        if not isinstance(fps, (int, float)):
            if got:
                return fail(f"FAIL: fps counter went blank after {got} (last text: {last_text})")
            time.sleep(INTERVAL)
            continue
        got.append(int(fps))
        if sample_deadline is None:
            sample_deadline = time.time() + (WARMUP + SAMPLES) * INTERVAL + 15
        time.sleep(INTERVAL)

    if crash_in(log_text(log_path)):
        return fail("FAIL: crash signature in log")
    if not pid_alive(pid):
        return fail("FAIL: process exited during startup (quit Cossacks if it is already open)")

    ok, measured = judge(got)
    warmup = got[:WARMUP]
    line = f"min {min(measured)} warmup {warmup} samples {measured}"
    if not ok:
        return fail(f"FAIL: menu fps {line}")
    print(f"OK: menu fps {line}", flush=True)
    return 0


def self_test():
    assert judge([5] * 10) == (False, [5] * 8)
    assert judge([60] * 10) == (True, [60] * 8)
    assert judge([4, 5] + [60] * 8)[0] is True
    assert judge([60] * 9 + [59])[0] is False
    assert crash_in("GPU process isn't usable")
    assert not crash_in("menu ready")

    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]

    def serve():
        conn, _ = srv.accept()
        data = b""
        while b"\r\n\r\n" not in data:
            data += conn.recv(4096)
        head = data.split(b"\r\n\r\n", 1)[0].decode()
        key = None
        for line in head.split("\r\n"):
            if line.lower().startswith("sec-websocket-key:"):
                key = line.split(":", 1)[1].strip().encode()
        accept = base64.b64encode(hashlib.sha1(key + WS_GUID).digest())
        conn.sendall(
            b"HTTP/1.1 101 Switching Protocols\r\n"
            b"Upgrade: websocket\r\n"
            b"Connection: Upgrade\r\n"
            b"Sec-WebSocket-Accept: " + accept + b"\r\n\r\n"
        )
        client = Ws(conn)
        raw = client.recv_text()
        req = json.loads(raw)
        body = json.dumps({
            "id": req["id"],
            "result": {"result": {"type": "string", "value": json.dumps({
                "fps": 61, "text": "61 fps", "hidden": False, "href": "http://127.0.0.1/dmcr.html?lang=ru"
            })}},
        })
        # unmasked server text frame
        payload = body.encode()
        frame = bytearray([0x81])
        n = len(payload)
        if n < 126:
            frame.append(n)
        else:
            frame.append(126)
            frame += struct.pack("!H", n)
        conn.sendall(bytes(frame) + payload)
        conn.close()

    import threading
    th = threading.Thread(target=serve, daemon=True)
    th.start()
    result = ws_call(f"ws://127.0.0.1:{port}/devtools/page/x", "Runtime.evaluate", {}, 3)
    value = json.loads(result["result"]["value"])
    assert value["fps"] == 61, value
    srv.close()
    print("self-test ok")
    return 0


def main(argv):
    if argv and argv[0] == "--self-test":
        return self_test()
    p = argparse.ArgumentParser(description="Read #cosfps over the Electron remote debugger")
    p.add_argument("--port", type=int, required=True)
    p.add_argument("--pid", type=int, required=True)
    p.add_argument("--log", required=True)
    args = p.parse_args(argv)
    return sample(args.port, args.pid, args.log)


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except KeyboardInterrupt:
        sys.exit(1)
