#!/usr/bin/env python3
"""Capture a 10s Chrome CPU profile of the menu once #cosfps is updating.

Stdlib only. tools/menu_profile.sh launches the .app and calls this.
Writes a DevTools .cpuprofile and a self-time ranking next to it.
"""
import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fps_cdp  # noqa: E402


SECONDS = 10
SAMPLE_US = 100
MIN_FRAC = 0.05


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

    def drain(self, seconds):
        end = time.time() + seconds
        while time.time() < end:
            self.ws.sock.settimeout(min(0.5, end - time.time()))
            try:
                self.ws.recv_text()
            except (TimeoutError, OSError):
                pass


def wait_menu(port, pid, log_path):
    started = time.time()
    deadline = started + fps_cdp.FIRST_SAMPLE_DEADLINE
    last_nav = 0.0
    saw = False
    while time.time() < deadline:
        if not fps_cdp.pid_alive(pid):
            raise RuntimeError("process exited before the menu")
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
            raise RuntimeError("window is hidden; menu yield would not be the real frame")
        fps = reading.get("fps")
        if isinstance(fps, (int, float)) and fps > 0:
            print(f"menu fps {int(fps)} after {time.time() - started:.1f}s", flush=True)
            return ws_url
        time.sleep(0.5)
    if not saw:
        raise RuntimeError(f"remote debugger did not open on 127.0.0.1:{port}")
    raise RuntimeError("no menu fps sample")


def rank(profile, min_frac=MIN_FRAC):
    nodes = {n["id"]: n for n in profile.get("nodes") or []}
    parent = {}
    for n in profile.get("nodes") or []:
        for child in n.get("children") or []:
            parent[child] = n["id"]
    samples = profile.get("samples") or []
    deltas = profile.get("timeDeltas") or []
    self_us = {}
    for i, nid in enumerate(samples):
        dt = deltas[i] if i < len(deltas) else 0
        self_us[nid] = self_us.get(nid, 0) + dt
    total = sum(self_us.values()) or 1
    by_name = {}
    for nid, us in self_us.items():
        frame = (nodes.get(nid) or {}).get("callFrame") or {}
        name = frame.get("functionName") or "(anonymous)"
        rec = by_name.setdefault(name, {"us": 0, "best": nid, "best_us": 0})
        rec["us"] += us
        if us > rec["best_us"]:
            rec["best"] = nid
            rec["best_us"] = us
    rows = []
    for name, rec in by_name.items():
        frac = rec["us"] / total
        stack = []
        cur = rec["best"]
        seen = set()
        while cur and cur not in seen:
            seen.add(cur)
            frame = (nodes.get(cur) or {}).get("callFrame") or {}
            label = frame.get("functionName") or "(anonymous)"
            url = frame.get("url") or ""
            stack.append(label if not url else f"{label} ({url})")
            cur = parent.get(cur)
        stack.reverse()
        rows.append({
            "name": name,
            "self_ms": round(rec["us"] / 1000.0, 1),
            "frac": round(frac, 4),
            "stack": stack[-12:],
        })
    rows.sort(key=lambda r: -r["self_ms"])
    hot = [r for r in rows if r["frac"] >= min_frac]
    return {
        "total_ms": round(total / 1000.0, 1),
        "samples": len(samples),
        "min_frac": min_frac,
        "hot": hot,
        "top": rows[:20],
    }


def main(argv):
    p = argparse.ArgumentParser(description="10s menu CPU profile over the Electron debugger")
    p.add_argument("--port", type=int, required=True)
    p.add_argument("--pid", type=int, required=True)
    p.add_argument("--log", required=True)
    p.add_argument("--out", required=True)
    p.add_argument("--seconds", type=float, default=SECONDS)
    args = p.parse_args(argv)

    ws_url = wait_menu(args.port, args.pid, args.log)
    session = Session(ws_url)
    try:
        session.call("Profiler.enable")
        session.call("Profiler.setSamplingInterval", {"interval": SAMPLE_US})
        session.call("Profiler.start")
        print(f"recording {args.seconds:.0f}s", flush=True)
        session.drain(args.seconds)
        result = session.call("Profiler.stop", timeout=120)
    finally:
        session.close()

    profile = result.get("profile")
    if not profile:
        raise RuntimeError("Profiler.stop returned no profile")
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w") as f:
        json.dump(profile, f)
    summary = rank(profile)
    rank_path = os.path.splitext(args.out)[0] + ".rank.json"
    with open(rank_path, "w") as f:
        json.dump(summary, f, indent=2)
    print(
        f"profile {args.out} samples {summary['samples']} total {summary['total_ms']}ms hot {len(summary['hot'])}",
        flush=True,
    )
    for row in summary["hot"]:
        print(f"  {row['frac']*100:5.1f}%  {row['self_ms']:8.1f} ms  {row['name']}", flush=True)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except KeyboardInterrupt:
        sys.exit(1)
    except Exception as exc:
        print(f"FAIL: {exc}", flush=True)
        sys.exit(1)
