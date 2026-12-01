import json
import re
import shutil
import subprocess
import sys

import pytest

from conftest import REPO

ROOT_VAR = "${CLAUDE_PLUGIN_ROOT}"


def load(rel):
    return json.loads((REPO / rel).read_text(encoding="utf-8"))


def pyproject_version():
    text = (REPO / "pyproject.toml").read_text(encoding="utf-8")
    return re.search(r'^version\s*=\s*"([^"]+)"', text, re.M).group(1)


def cli_commands():
    from browser_handler.cli.__main__ import COMMANDS
    return set(COMMANDS)


def hook_commands():
    hooks = load("hooks/hooks.json")["hooks"]
    for event, groups in hooks.items():
        for group in groups:
            for h in group["hooks"]:
                yield event, h


def test_plugin_json_fields():
    p = load(".claude-plugin/plugin.json")
    assert p["name"] == "browser-handler"
    assert p["version"] == pyproject_version()
    for key in ("description", "author", "repository"):
        assert p[key]
    assert p["author"]["name"]


def test_marketplace_json():
    m = load(".claude-plugin/marketplace.json")
    assert m["name"] and m["owner"]["name"]
    assert [(x["name"], x["source"]) for x in m["plugins"]] == [("browser-handler", "./")]


def test_hooks_use_plugin_root_and_known_commands():
    seen = {}
    for event, h in hook_commands():
        assert h["type"] == "command"
        # quoted: the plugin path may contain spaces
        prefix = f'"{ROOT_VAR}/bin/browser-handler" '
        assert h["command"].startswith(prefix), h["command"]
        sub = h["command"][len(prefix):].split()[0]
        assert sub in cli_commands(), sub
        assert h["timeout"] == 10
        seen.setdefault(event, []).append(sub)
    assert seen == {"SessionStart": ["bootstrap", "session-start"], "SessionEnd": ["session-end"],
                    "UserPromptSubmit": ["user-prompt"], "Stop": ["turn-end"]}
    from browser_handler.cli.setup import HOOKS
    assert {(e, s[0]) for e, s in seen.items() if e != "SessionStart"} | {("SessionStart", "session-start")} \
        == set(HOOKS)  # a manual install (setup) registers the same hooks


def test_mcp_declared_in_plugin_json():
    # inline in the manifest, not a root .mcp.json: opened as a project (no plugin) the repo has no project
    # MCP whose ${CLAUDE_PLUGIN_ROOT} would be empty
    assert not (REPO / ".mcp.json").exists()
    srv = load(".claude-plugin/plugin.json")["mcpServers"]["browser-handler"]
    assert srv["command"] == f"{ROOT_VAR}/bin/browser-handler"
    assert srv["args"] == ["mcp-serve"]
    assert srv["args"][0] in cli_commands()


def test_manual_mcp_template_untouched():
    srv = load("mcp/browser-handler.mcp.json")["mcpServers"]["browser-handler"]
    assert srv["command"] == "browser-handler"


@pytest.mark.skipif(shutil.which("claude") is None, reason="claude CLI not on PATH")
def test_claude_plugin_validate():
    r = subprocess.run(["claude", "plugin", "validate", "."], cwd=REPO, capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr


def test_color_command():
    # /browser-handler:color restarts its own session (when idle) with the browser color, allowed without prompt
    text = (REPO / "commands" / "color.md").read_text(encoding="utf-8")
    m = re.match(r"---\n(.*?)\n---\n(.*)", text, re.S)
    assert m, "frontmatter"
    front = dict(line.split(":", 1) for line in m.group(1).splitlines() if ":" in line)
    assert front["description"].strip()
    tools = front["allowed-tools"]
    assert "Bash(browser-handler restart-session" in tools
    assert f'Bash("{ROOT_VAR}/bin/browser-handler" restart-session' in tools
    assert "restart-session --when-idle" in m.group(2)
    assert "restart-session" in cli_commands()
    from browser_handler.cli.setup import RULES
    assert "restart-session" in RULES["allow"]


def test_use_command():
    # /browser-handler:use chooses the development browser with a plugin-only install (no browser-handler on PATH)
    text = (REPO / "commands" / "use.md").read_text(encoding="utf-8")
    m = re.match(r"---\n(.*?)\n---\n(.*)", text, re.S)
    assert m, "frontmatter"
    front = dict(line.split(":", 1) for line in m.group(1).splitlines() if ":" in line)
    assert front["description"].strip() and front["argument-hint"].strip()
    tools = front["allowed-tools"]
    assert "Bash(browser-handler use" in tools
    assert f'Bash("{ROOT_VAR}/bin/browser-handler" use' in tools
    body = m.group(2)
    assert f'"{ROOT_VAR}/bin/browser-handler" use $ARGUMENTS' in body
    assert "browser-handler use $ARGUMENTS" in body
    assert "use" in cli_commands()
    from browser_handler.cli.instances import choose_msg, picked_msg  # the messages point to the command
    assert "/browser-handler:use" in picked_msg(None, "brave")
