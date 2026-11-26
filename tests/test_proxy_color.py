"""Session browser frame color: theme written before launch and the copy-/color state on the session tab."""
import asyncio
import json
import os

import aiohttp

from browser_handler import colors
from test_proxy import Proxy


def session(tmp_path, color=None):
    me = os.getpid()
    sessions = tmp_path / "claude-sessions"
    sessions.mkdir(exist_ok=True)
    (sessions / f"{me}.json").write_text(json.dumps({"pid": me, "name": "S", "sessionId": "sid",
                                                     "cwd": "/tmp/proj"}))
    if color:
        set_color(tmp_path, color)
    return me, {"BROWSER_HANDLER_CLAUDE_SESSIONS": str(sessions), "BROWSER_HANDLER_OWNER_POLL": "0.2"}


def set_color(tmp_path, color):
    proj = tmp_path / "projects" / "-tmp-proj"
    proj.mkdir(parents=True, exist_ok=True)
    (proj / "sid.jsonl").write_text(f'{{"type":"agent-color","agentColor":"{color}"}}\n')


def theme(profile):
    prefs = json.loads((profile / "Default" / "Preferences").read_text())
    return prefs["browser"]["theme"]["user_color2"]


async def owner(p):
    async with aiohttp.ClientSession() as s:
        async with s.get(p.base + "/_browser-handler/owner") as r:
            page = await r.text()
        async with s.get(p.base + "/_browser-handler/owner.json") as r:
            j = await r.json()
    return page, j


async def test_sesion_sin_color_recibe_color_libre_y_boton_copiar(state_dir, tmp_path):
    # Another live session instance already shows red: this one gets the next free color
    other = tmp_path / "other"
    other.mkdir()
    (other / colors.RECORD).write_text("red\n")
    (state_dir / "instances").mkdir()
    (state_dir / "instances" / "chrome.s1.json").write_text(json.dumps({"name": "chrome.s1",
                                                                        "profile_dir": str(other)}))
    me, env = session(tmp_path)
    profile = tmp_path / "profile"
    p = Proxy(state_dir, tmp_path, instance=f"chrome.s{me}", env=env, profile=profile)
    try:
        p.wait_ready()
        assert theme(profile) == colors.chrome_int(colors.PALETTE["orange"])
        assert colors.read_frame_color(str(profile)) == "orange"
        page, j = await owner(p)
        assert (j["color"], j["frame_color"], j["frame_hex"], j["synced"]) == (None, "orange", "#f76b15", False)
        assert j["hex"] == "#f76b15"   # bar and favicon in the frame color while the session has none
        assert "Copy /color orange" in page and 'data-c="orange"' in page
        assert "background:#f76b15" in page
    finally:
        p.stop()


async def test_sesion_con_color_real_sincronizada_y_aviso_al_cambiar(state_dir, tmp_path):
    me, env = session(tmp_path, color="blue")
    profile = tmp_path / "profile"
    p = Proxy(state_dir, tmp_path, instance=f"chrome.s{me}", env=env, profile=profile)
    try:
        p.wait_ready()
        assert theme(profile) == colors.chrome_int(colors.PALETTE["blue"])
        page, j = await owner(p)
        assert (j["color"], j["frame_color"], j["synced"]) == ("blue", "blue", True)
        assert "Synced with the session" in page
        set_color(tmp_path, "red")
        await asyncio.sleep(0.6)
        page, j = await owner(p)
        assert (j["color"], j["frame_color"], j["synced"], j["hex"]) == ("red", "blue", False, "#e5484d")
        assert 'The window takes <b id="real">red</b> on the next browser launch' in page
        assert "Copy /color blue" in page
    finally:
        p.stop()


async def test_instancia_por_defecto_sin_tema(state_dir, tmp_path):
    profile = tmp_path / "profile"
    p = Proxy(state_dir, tmp_path, profile=profile)
    try:
        p.wait_ready()
        assert not (profile / "Default" / "Preferences").exists()
        assert not (profile / colors.RECORD).exists()
    finally:
        p.stop()
