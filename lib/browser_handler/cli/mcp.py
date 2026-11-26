"""MCP: `mcp [on|off] [dir] [--instance NAME]` (registers mcp-serve in Claude Code, local scope) and
`mcp-serve [--instance NAME]` (stdio server: starts the instance in the background and hands the process
over to chrome-devtools-mcp)."""
import contextlib
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime

from ..osl import procs
from .common import INST_RE, REPO, die, inst_browser, inst_profile, load_config, matches, say
from .ports_cmd import port_entry, ports_file, session_port

PKG_PARENT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # lib/
MCP_USAGE = "usage: browser-handler mcp [on|off] [dir] [--instance NAME]"
SERVE_USAGE = "usage: browser-handler mcp-serve [--instance NAME]"


def _now():
    return f"{datetime.now():%Y-%m-%d %H:%M:%S}"


def _append(path, line):
    with contextlib.suppress(OSError):
        with open(path, "a", encoding="utf-8") as f:
            f.write(f"{_now()} {line}\n")


def which_npx():
    """npx del PATH; en Windows es npx.cmd (CreateProcess no prueba extensiones)."""
    if os.name == "nt":
        return shutil.which("npx.cmd") or shutil.which("npx")
    return shutil.which("npx")


def self_cmd():
    """Ruta absoluta del ejecutable con el que se invocó la CLI (lanzador de bin/ o entry point instalado)."""
    a0 = sys.argv[0] if sys.argv else ""
    if os.path.basename(a0).startswith("browser-handler"):
        for cand in (a0, a0 + ".exe"):
            if os.path.isfile(cand):
                return os.path.abspath(cand)
    return shutil.which("browser-handler") or os.path.join(REPO, "bin", "browser-handler")


def _instance_arg(args, usage, positional):
    """Parses --instance NAME / --instance=NAME; the rest goes to `positional` (or usage error)."""
    inst, rest, i = "", [], 0
    while i < len(args):
        a = args[i]
        if a == "--instance":
            if i + 1 >= len(args):
                die("missing instance name")
            inst = args[i + 1]
            i += 2
            continue
        if a.startswith("--instance="):
            inst = a[len("--instance="):]
        elif positional:
            rest.append(a)
        else:
            die(usage)
        i += 1
    return inst, rest


def server_json(inst, command):
    with open(os.path.join(REPO, "mcp", "browser-handler.mcp.json"), encoding="utf-8") as f:
        s = json.load(f)["mcpServers"]["browser-handler"]
    if s["command"] == "browser-handler":
        s["command"] = command
    if inst:
        s["args"] = s["args"] + ["--instance", inst]
    return json.dumps(s)


def mcp(args):
    inst, rest = _instance_arg(args, MCP_USAGE, positional=True)
    if len(rest) > 2:
        die(MCP_USAGE)
    action = rest[0] if rest else ""
    if action == "-":
        action = ""
    d = rest[1] if len(rest) > 1 and rest[1] else os.getcwd()
    if action not in ("on", "off", ""):
        die(MCP_USAGE)
    server = "browser-handler"
    if inst:
        if not matches(INST_RE, inst):
            die(f"invalid instance: {inst}")
        server = "browser-handler-" + inst.replace(".", "-")
    claude = shutil.which("claude")
    if not claude:
        die("the claude CLI is missing")
    if not os.path.isdir(d):
        die(f"does not exist: {d}")
    cfg = load_config()
    quiet = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "cwd": d}
    if action == "on":
        # El puerto sale del registro: la instancia no tiene por qué estar corriendo
        if inst:
            target = inst
        else:
            from .instances import choose_msg, default_browser
            target = default_browser(cfg) or die(choose_msg(cfg))
        ports_file(cfg)
        port = port_entry(cfg, target)
        if port is None:
            die(f"{target} has no port in the registry (browser-handler start or ports add first)")
        if not which_npx():
            say("warning: npx (Node) missing; the server will not start")
        js = server_json(inst, self_cmd())
        subprocess.call([claude, "mcp", "remove", "-s", "local", server], **quiet)
        rc = subprocess.call([claude, "mcp", "add-json", "-s", "local", server, js],
                             stdout=subprocess.DEVNULL, cwd=d)
        if rc != 0:
            return rc
        say(f"MCP {server} (port {port}) enabled in {d} (reopen Claude Code there; tools mcp__{server}__*)")
    elif action == "off":
        if subprocess.call([claude, "mcp", "remove", "-s", "local", server], **quiet) == 0:
            say(f"MCP {server} removed from {d}")
        else:
            say(f"MCP {server} was not in {d}")
    else:
        sys.stdout.flush()
        if subprocess.call([claude, "mcp", "get", server], stderr=subprocess.DEVNULL, cwd=d) != 0:
            say(f"MCP {server} not configured in {d}")
    return 0


def _start_background(name, log):
    """`start <browser> --profile <p>` desacoplado, salida al log de mcp-serve; no se espera."""
    cmd = [sys.executable, "-m", "browser_handler.cli", "start", inst_browser(name),
           "--profile", inst_profile(name)]
    env = dict(os.environ)
    env["PYTHONPATH"] = PKG_PARENT + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    kw = {}
    if os.name == "nt":
        kw["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kw["start_new_session"] = True
    with open(log, "ab") as out:
        subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=out, stderr=out, env=env, close_fds=True, **kw)


def hand_over(npx, argv, stdout_fd):
    """Restaura stdout (canal MCP) y entrega el proceso a npx. POSIX: exec. Windows (sin exec real):
    npx como hijo con stdio heredado y su código de salida como el nuestro."""
    sys.stdout.flush()
    os.dup2(stdout_fd, 1)
    os.close(stdout_fd)
    if os.name != "nt":
        os.execv(npx, [npx, *argv])
    proc = subprocess.Popen([npx, *argv])
    while True:
        try:
            return proc.wait()
        except KeyboardInterrupt:  # Ctrl+C también llega al hijo: esperar a que salga
            continue


def mcp_serve(args):
    # stdout es el canal MCP: hasta el traspaso todo lo escrito (también por hijos) va a stderr
    sys.stdout.flush()
    stdout_fd = os.dup(1)
    os.dup2(2, 1)
    inst, _ = _instance_arg(args, SERVE_USAGE, positional=False)
    if inst and not matches(INST_RE, inst):
        die(f"invalid instance: {inst}")
    cfg = load_config()
    os.makedirs(cfg.state_dir, exist_ok=True)
    from .instances import auto_choose, choose_msg, default_browser, instance_line, picked_msg
    from .sessions import gc_sessions
    with contextlib.suppress(Exception):
        gc_sessions(cfg)
    name, apid = inst, None
    if not inst:
        name = default_browser(cfg)
        if not name:
            # first run (plugin-only install): take the recommended one; the next hook line tells the agent
            name = auto_choose(cfg)
            msg = picked_msg(cfg, name) if name else choose_msg(cfg)
            _append(os.path.join(cfg.state_dir, "mcp-serve.log"), msg)
            if not name:
                die(msg)
            say(msg)
        found = procs.agent_pid(os.getppid(), root=True, sessions_dir=cfg.claude_sessions)
        if found:
            apid = found[0]
            name = f"{name}.s{apid}"
        else:
            _append(os.path.join(cfg.state_dir, f"{name}.mcp-serve.log"),
                    f"agent not identified: default instance {name}")
    log = os.path.join(cfg.state_dir, f"{name}.mcp-serve.log")
    npx = which_npx()
    if not npx:
        die("npx (Node) missing: cannot launch chrome-devtools-mcp")
    if apid:
        port = session_port(cfg, name, apid, log)
    else:
        ports_file(cfg)
        port = port_entry(cfg, name)
        if port is None:
            die(f"{name} has no port in the registry ({cfg.ports_file}): browser-handler ports add {name} <port>")
    # Sin esperar: chrome-devtools-mcp conecta con el primer uso de una herramienta
    if not instance_line(cfg, name):
        _start_background(name, log)
    return hand_over(npx, ["-y", f"chrome-devtools-mcp@{cfg.cdm_version}", "--browserUrl",
                           f"http://127.0.0.1:{port}"], stdout_fd)
