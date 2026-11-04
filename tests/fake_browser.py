#!/usr/bin/env python3
# Imita Chrome con --remote-debugging-pipe: lee del fd 3, escribe al fd 4.
# Mensajes JSON terminados en \0. Ignora cualquier argv.
import json
import os
import sys

IN_FD, OUT_FD = 3, 4
attach_count = 0
target_count = 0
auto_attach = False
targets = [{"targetId": "T1", "type": "page", "title": "Fake", "url": "about:blank"}]


def send(msg):
    data = json.dumps(msg).encode() + b"\0"
    while data:
        n = os.write(OUT_FD, data)
        data = data[n:]


def handle(cmd):
    global attach_count, target_count, auto_attach, targets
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
        # Como Chrome con auto-attach: attachedToTarget llega antes que la respuesta
        target_count += 1
        tid = "NT-%d" % target_count
        result = {"targetId": tid}
        targets.append({"targetId": tid, "type": "page", "title": "", "url": params.get("url", "")})
        if auto_attach:
            attach_count += 1
            send({"method": "Target.attachedToTarget",
                  "params": {"sessionId": "S-%d" % attach_count, "waitingForDebugger": False,
                             "targetInfo": {"targetId": tid, "type": "page", "url": params.get("url", "")}}})
    elif method == "Target.closeTarget":
        targets = [t for t in targets if t["targetId"] != params.get("targetId")]
        send({"method": "Target.targetDestroyed", "params": {"targetId": params.get("targetId")}})
        result = {"success": True}
    elif method == "Target.getTargets":
        result = {"targetInfos": targets}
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
