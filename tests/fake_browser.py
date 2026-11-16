#!/usr/bin/env python3
# Mimics Chrome with --remote-debugging-pipe: reads from fd 3, writes to fd 4 (POSIX), or from the
# handles in --remote-debugging-io-pipes=<read>,<write> (Windows). JSON messages terminated by \0.
# FAKE_BROWSER_ARGV: file where it writes its argv (JSON) on start.
import json
import os
import sys

IO_PIPES = "--remote-debugging-io-pipes="


def pipe_fds(argv, msvcrt=None):
    for a in argv:
        if a.startswith(IO_PIPES):
            if msvcrt is None:
                import msvcrt
            r, w = (int(h) for h in a[len(IO_PIPES):].split(","))
            binary = getattr(os, "O_BINARY", 0)
            return msvcrt.open_osfhandle(r, os.O_RDONLY | binary), msvcrt.open_osfhandle(w, os.O_WRONLY | binary)
    return 3, 4


IN_FD, OUT_FD = 3, 4
attach_count = 0
target_count = 0
auto_attach = False
discovering = False
targets = [{"targetId": "T1", "type": "page", "title": "Fake", "url": "about:blank"}]


def send(msg):
    data = json.dumps(msg).encode() + b"\0"
    while data:
        n = os.write(OUT_FD, data)
        data = data[n:]


def visible(filt):
    # Chrome's default filter: no "tab" or "browser"; [{}] = all
    return targets if filt == [{}] else [t for t in targets if t["type"] not in ("tab", "browser")]


def handle(cmd):
    global attach_count, target_count, auto_attach, targets, discovering
    method = cmd.get("method")
    params = cmd.get("params") or {}
    result = {"echo": method, "params": params}

    if method == "Browser.getVersion":
        result = {"protocolVersion": "1.3", "product": "FakeChrome/1.0",
                  "revision": "x", "userAgent": "Fake", "jsVersion": "1.0"}
    elif method == "Target.attachToTarget":
        attach_count += 1
        sid = "S-%d" % attach_count
        result = {"sessionId": sid}
        send({"method": "Target.attachedToTarget",
              "params": {"sessionId": sid,
                         "targetInfo": {"targetId": params.get("targetId"), "type": "page"}}})
    elif method == "Target.setAutoAttach":
        auto_attach = bool(params.get("autoAttach"))
    elif method == "Target.createTarget":
        # Like Chrome with auto-attach: attachedToTarget arrives before the response
        target_count += 1
        tid = "NT-%d" % target_count
        result = {"targetId": tid}
        targets.append({"targetId": tid, "type": "page", "title": "", "url": params.get("url", "")})
        # Like Chrome: each tab also has a "tab" target that contains it
        targets.append({"targetId": "TAB-%d" % target_count, "type": "tab", "title": "", "url": params.get("url", "")})
        if auto_attach:
            attach_count += 1
            send({"method": "Target.attachedToTarget",
                  "params": {"sessionId": "S-%d" % attach_count, "waitingForDebugger": False,
                             "targetInfo": {"targetId": tid, "type": "page", "url": params.get("url", "")}}})
    elif method == "Target.closeTarget":
        tid = params.get("targetId")
        targets = [t for t in targets if t["targetId"] != tid and t["targetId"] != "TAB-" + tid[3:]]
        send({"method": "Target.targetDestroyed", "params": {"targetId": params.get("targetId")}})
        result = {"success": True}
    elif method == "Target.getTargets":
        result = {"targetInfos": visible(params.get("filter"))}
    elif method == "Target.setDiscoverTargets":
        # Like Chrome: on the same connection only the first activation announces existing targets
        if params.get("discover") and not discovering:
            for t in visible(params.get("filter")):
                send({"method": "Target.targetCreated", "params": {"targetInfo": t}})
        discovering = bool(params.get("discover"))
    elif method == "Target.activateTarget":
        if not any(t["targetId"] == params.get("targetId") for t in targets):
            send({"id": cmd.get("id"), "error": {"code": -32602, "message": "No target with given id found"}})
            return
        result = {}
    elif method == "Target.getTargetInfo":
        t = next((t for t in targets if t["targetId"] == params.get("targetId")), None)
        if t is None:
            send({"id": cmd.get("id"), "error": {"code": -32602, "message": "No target with given id found"}})
            return
        result = {"targetInfo": t}
    elif method == "Test.setUrl":
        for t in targets:
            if t["targetId"] == params.get("targetId"):
                t["url"] = params.get("url", "")
    elif method == "Test.emit":
        ev = {"method": params.get("method"), "params": params.get("params") or {}}
        if params.get("sessionId"):
            ev["sessionId"] = params["sessionId"]
        send(ev)
    elif method == "Test.exit":
        sys.exit(0)

    resp = {"id": cmd.get("id"), "result": result}
    if "sessionId" in cmd:
        resp["sessionId"] = cmd["sessionId"]
    send(resp)


def main():
    global IN_FD, OUT_FD
    if os.environ.get("FAKE_BROWSER_ARGV"):
        with open(os.environ["FAKE_BROWSER_ARGV"], "w") as f:
            json.dump(sys.argv[1:], f)
    IN_FD, OUT_FD = pipe_fds(sys.argv[1:])
    buf = b""
    while True:
        chunk = os.read(IN_FD, 65536)
        if not chunk:
            return
        buf += chunk
        while b"\0" in buf:
            raw, buf = buf.split(b"\0", 1)
            if raw.strip():
                handle(json.loads(raw))


if __name__ == "__main__":
    try:
        main()
    except BrokenPipeError:
        pass
