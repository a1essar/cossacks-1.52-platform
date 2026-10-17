#!/usr/bin/env python3
"""Launch path: main menu, name, random-map lobby, match, then the F12 menu.

Stdlib only. tools/session_shot.sh starts the .app and calls this. Clicks are
logical 1024x768 points (the menu never leaves that size) mapped through the
canvas letterbox the same way WebInput.cpp does. The F12 menu is MenuType 1
in PlayGame (ProcessGMainMenu).
"""
import argparse
import base64
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fps_cdp  # noqa: E402

# Centers of the passive sprites (GP hit boxes), menu origin 0,0.
SINGLE = (76 + 432 // 2, 140 + 81 // 2)          # Main_Menu frame 1
RANDOM = (76 + 431 // 2, 366 + 81 // 2)          # Single_Player frame 5, y = 140+35+82*2+27
START = (862 + 103 // 2, 568 + 85 // 2)          # anm_start_1_on
NAME = "Tester"
INGAME_DEADLINE = float(os.environ.get("COS_SHOT_WAIT", "240"))
KEY_GAP = 0.12


class Session:
    def __init__(self, ws_url):
        self.ws = fps_cdp.ws_connect(ws_url, 30)
        self.n = 0

    def close(self):
        try:
            self.ws.sock.close()
        except OSError:
            pass

    def call(self, method, params=None, timeout=30):
        self.n += 1
        mid = self.n
        self.ws.send_text(json.dumps({"id": mid, "method": method, "params": params or {}}))
        deadline = time.time() + timeout
        while time.time() < deadline:
            self.ws.sock.settimeout(max(0.2, deadline - time.time()))
            try:
                raw = self.ws.recv_text()
            except (TimeoutError, OSError):
                continue
            msg = json.loads(raw)
            if msg.get("id") != mid:
                continue
            if "error" in msg:
                raise RuntimeError(msg["error"])
            return msg.get("result", {})
        raise TimeoutError(method)

    def js(self, expression, timeout=10):
        result = self.call("Runtime.evaluate", {
            "expression": expression,
            "returnByValue": True,
        }, timeout)
        if result.get("exceptionDetails"):
            raise RuntimeError("evaluate failed")
        return (result.get("result") or {}).get("value")


def wait_menu(port, pid, log_path):
    started = time.time()
    deadline = started + fps_cdp.FIRST_SAMPLE_DEADLINE
    last_nav = 0.0
    saw = False
    while time.time() < deadline:
        if not fps_cdp.pid_alive(pid):
            raise RuntimeError("process exited before the menu (quit Cossacks if it is already open)")
        if fps_cdp.crash_in(fps_cdp.log_text(log_path)):
            raise RuntimeError("crash signature in log")
        try:
            targets = fps_cdp.list_targets(port, 1.0)
            saw = True
        except (OSError, TimeoutError, json.JSONDecodeError):
            time.sleep(0.5)
            continue
        target = fps_cdp.game_target(targets)
        if target is None:
            time.sleep(0.5)
            continue
        url = target.get("url") or ""
        ws_url = target["webSocketDebuggerUrl"]
        if "dmcr.html" not in url:
            if time.time() - last_nav > 2:
                try:
                    fps_cdp.ws_call(ws_url, "Page.navigate", {"url": fps_cdp.dmcr_url(url)}, 3)
                except (OSError, RuntimeError, TimeoutError, json.JSONDecodeError, ConnectionError):
                    pass
                last_nav = time.time()
            time.sleep(0.5)
            continue
        try:
            reading = fps_cdp.read_counter(ws_url, 3)
        except (OSError, RuntimeError, TimeoutError, json.JSONDecodeError, ConnectionError):
            time.sleep(0.5)
            continue
        if reading.get("hidden"):
            raise RuntimeError("window is hidden; the frame yield backs off and clicks would miss")
        fps = reading.get("fps")
        if isinstance(fps, (int, float)) and fps > 0:
            print(f"menu fps {int(fps)} after {time.time() - started:.1f}s", flush=True)
            return ws_url
        time.sleep(0.5)
    if not saw:
        raise RuntimeError(f"remote debugger did not open on 127.0.0.1:{port}")
    raise RuntimeError("no menu fps sample")


def viewport_point(session, logical):
    lx, ly = logical
    value = session.js(
        "(() => {"
        f"  const lx = {lx}, ly = {ly};"
        "  const c = document.getElementById('canvas');"
        "  if (!c) return null;"
        "  const r = c.getBoundingClientRect();"
        "  const bw = c.width || 1, bh = c.height || 1;"
        "  const cw = c.clientWidth || 1, ch = c.clientHeight || 1;"
        "  const s = Math.min(bw / 1024, bh / 768) || 1;"
        "  const ox = (bw - 1024 * s) * 0.5;"
        "  const oy = (bh - 768 * s) * 0.5;"
        "  return {"
        "    x: r.left + (lx * s + ox) * (cw / bw),"
        "    y: r.top + (ly * s + oy) * (ch / bh)"
        "  };"
        "})()"
    )
    if not isinstance(value, dict) or "x" not in value:
        raise RuntimeError(f"canvas is not on the page (logical {logical})")
    return float(value["x"]), float(value["y"])


def click(session, logical):
    x, y = viewport_point(session, logical)
    session.call("Input.dispatchMouseEvent", {
        "type": "mouseMoved", "x": x, "y": y,
    })
    time.sleep(0.05)
    session.call("Input.dispatchMouseEvent", {
        "type": "mousePressed", "x": x, "y": y,
        "button": "left", "buttons": 1, "clickCount": 1,
    })
    time.sleep(0.05)
    session.call("Input.dispatchMouseEvent", {
        "type": "mouseReleased", "x": x, "y": y,
        "button": "left", "buttons": 0, "clickCount": 1,
    })
    print(f"click logical {logical} -> viewport ({x:.0f},{y:.0f})", flush=True)


def key_chord(session, key, vk, text=None):
    params = {
        "type": "keyDown",
        "key": key,
        "code": key,
        "windowsVirtualKeyCode": vk,
        "nativeVirtualKeyCode": vk,
    }
    if text:
        params["text"] = text
        params["unmodifiedText"] = text
    session.call("Input.dispatchKeyEvent", params)
    up = dict(params)
    up["type"] = "keyUp"
    up.pop("text", None)
    up.pop("unmodifiedText", None)
    session.call("Input.dispatchKeyEvent", up)


def type_name(session, name):
    # Cursor sits at the end of any saved nick. End, then wipe, then the test nick.
    # One key per game frame: ProcessMessages drains the whole queue before the
    # input box reads LastKey, so a burst would keep only the last character.
    key_chord(session, "End", 0x23)
    time.sleep(KEY_GAP)
    for _ in range(16):
        key_chord(session, "Backspace", 0x08)
        time.sleep(KEY_GAP)
    for ch in name:
        key_chord(session, ch, ord(ch.upper()), text=ch)
        time.sleep(KEY_GAP)
    time.sleep(0.3)
    key_chord(session, "Enter", 0x0D)
    print(f"name {name!r} + Enter", flush=True)


def shoot(session, path):
    result = session.call("Page.captureScreenshot", {"format": "png"}, timeout=20)
    data = result.get("data")
    if not isinstance(data, str) or len(data) < 1000:
        raise RuntimeError("screenshot payload is empty")
    raw = base64.b64decode(data)
    if raw[:8] != b"\x89PNG\r\n\x1a\n":
        raise RuntimeError("screenshot is not a png")
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "wb") as f:
        f.write(raw)
    print(f"wrote {path} ({len(raw)} bytes)", flush=True)
    return raw


def ingame(session):
    value = session.js("!!window.__cosInGame")
    return value is True


def run(port, pid, log_path, out_path):
    ws_url = wait_menu(port, pid, log_path)
    session = Session(ws_url)
    try:
        session.call("Page.bringToFront", {})
        session.js("window.focus(); var c=document.getElementById('canvas'); if(c) c.focus();")
        # Palette fade after the first frames. A click during the fade still lands,
        # but the name screen is not up yet.
        time.sleep(1.5)
        click(session, SINGLE)
        time.sleep(2.0)
        type_name(session, NAME)
        time.sleep(2.0)
        click(session, RANDOM)
        time.sleep(3.0)
        click(session, START)
        print("waiting for the match", flush=True)
        deadline = time.time() + INGAME_DEADLINE
        while time.time() < deadline:
            if not fps_cdp.pid_alive(pid):
                raise RuntimeError("process exited before the match")
            if fps_cdp.crash_in(fps_cdp.log_text(log_path)):
                raise RuntimeError("crash signature in log")
            try:
                if ingame(session):
                    break
            except (OSError, RuntimeError, TimeoutError, json.JSONDecodeError, ConnectionError):
                pass
            time.sleep(0.5)
        else:
            raise RuntimeError(f"match did not start within {int(INGAME_DEADLINE)}s")
        # Let the map draw before the menu covers it, then open ProcessGMainMenu.
        time.sleep(2.0)
        key_chord(session, "F12", 0x7B)
        print("F12", flush=True)
        time.sleep(1.0)
        if not ingame(session):
            raise RuntimeError("left the match before the screenshot")
        shoot(session, out_path)
        print(f"OK: F12 menu screenshot {out_path}", flush=True)
        return 0
    finally:
        session.close()


def main(argv):
    p = argparse.ArgumentParser(description="Open a match and screenshot the F12 menu")
    p.add_argument("--port", type=int, required=True)
    p.add_argument("--pid", type=int, required=True)
    p.add_argument("--log", required=True)
    p.add_argument("--out", required=True)
    args = p.parse_args(argv)
    try:
        return run(args.port, args.pid, args.log, args.out)
    except Exception as exc:  # noqa: BLE001 — one line for the shell, then the log
        print(f"FAIL: {exc}", flush=True)
        return 1


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except KeyboardInterrupt:
        sys.exit(1)
