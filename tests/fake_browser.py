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
discovering = False
targets = [{"targetId": "T1", "type": "page", "title": "Fake", "url": "about:blank"}]


def send(msg):
    data = json.dumps(msg).encode() + b"\0"
    while data:
        n = os.write(OUT_FD, data)
        data = data[n:]


def visible(filt):
    # Filtro por defecto de Chrome: sin "tab" ni "browser"; [{}] = todos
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
        # Como Chrome con auto-attach: attachedToTarget llega antes que la respuesta
        target_count += 1
        tid = "NT-%d" % target_count
        result = {"targetId": tid}
        targets.append({"targetId": tid, "type": "page", "title": "", "url": params.get("url", "")})
        # Como Chrome: cada pestaña tiene además un target "tab" que la contiene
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
        # Como Chrome: en la misma conexión solo la primera activación anuncia los targets existentes
        if params.get("discover") and not discovering:
            for t in visible(params.get("filter")):
                send({"method": "Target.targetCreated", "params": {"targetInfo": t}})
        discovering = bool(params.get("discover"))
    elif method == "Target.activateTarget":
        if not any(t["targetId"] == params.get("targetId") for t in targets):
            send({"id": cmd.get("id"), "error": {"code": -32602, "message": "No target with given id found"}})
            return
        result = {}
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
