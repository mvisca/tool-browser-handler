import os
import subprocess

from conftest import REPO

APPROVE = REPO / "bin" / "browser-handler-approve"


def run(*args, **env):
    e = dict(os.environ)
    e.pop("BROWSER_HANDLER_APPROVE_TIMEOUT", None)
    e.pop("BROWSER_HANDLER_APPROVE_DRYRUN_ANSWER", None)
    e["BROWSER_HANDLER_APPROVE_DRYRUN"] = "1"
    e.update(env)
    return subprocess.run([str(APPROVE), *args], capture_output=True, text=True, env=e, timeout=10)


def test_dryrun_default_answer_n():
    r = run("chrome", "Page.navigate", '{"url":"https://x"}')
    assert r.returncode == 0
    assert r.stdout == "N\n"
    assert "display dialog" in r.stderr


def test_dryrun_answer_from_env():
    for a in ("Y", "A", "N"):
        r = run("chrome", "Page.navigate", "{}", BROWSER_HANDLER_APPROVE_DRYRUN_ANSWER=a)
        assert r.stdout == a + "\n"


def test_dryrun_invalid_answer_is_n():
    r = run("chrome", "Page.navigate", "{}", BROWSER_HANDLER_APPROVE_DRYRUN_ANSWER="X")
    assert r.stdout == "N\n"


def test_escapes_quotes_and_backslashes():
    r = run("chrome", 'Runtime.evaluate"x', r'{"expression":"a\\b"}')
    assert r.returncode == 0
    assert r'Runtime.evaluate\"x' in r.stderr
    # El JSON se muestra como "clave: valor"; la barra invertida del valor queda escapada.
    assert r'expression: a\\b' in r.stderr


def test_readable_text_and_risk():
    s = run("chrome", "Page.navigate", '{"url":"https://example.com"}').stderr
    assert "Abrir https://example.com" in s
    assert "Riesgo medio · chrome" in s
    assert "Page.navigate" in s
    assert "Riesgo ALTO" in run("chrome", "Runtime.evaluate", '{"expression":"1"}').stderr
    for m in ("Browser.grantPermissions", "DOM.setFileInputFiles", "Network.getCookies", "Fetch.enable"):
        assert "Riesgo ALTO" in run("chrome", m, "{}").stderr, m


def test_permissions_and_sensitive_details():
    s = run(
        "chrome",
        "Browser.grantPermissions",
        '{"permissions":["videoCapture","audioCapture"],"origin":"https://meet.example.com"}',
    ).stderr
    assert "Otorgar permiso de: cámara (videoCapture), micrófono (audioCapture) en https://meet.example.com" in s
    assert "Riesgo ALTO · chrome" in s

    s2 = run(
        "chrome",
        "Browser.setPermission",
        '{"permission":{"name":"geolocation"},"setting":"granted","origin":"https://maps.example.com"}',
    ).stderr
    assert "Otorgar permiso de: ubicación (GPS) (geolocation) en https://maps.example.com" in s2

    s3 = run(
        "chrome",
        "Browser.setPermission",
        '{"permission":{"name":"notifications"},"setting":"denied"}',
    ).stderr
    assert "Denegar permiso de: notificaciones (notifications)" in s3

    s4 = run("chrome", "DOM.setFileInputFiles", '{"files":["/tmp/dni.pdf"]}').stderr
    assert "Subir archivos locales: /tmp/dni.pdf" in s4


def test_empty_params_and_truncated_json():
    s = run("chrome", "Audits.enable", "{}").stderr
    assert "{}" not in s.split(" with title")[0]
    s = run("chrome", "Page.navigate", '{"url":"https://exa').stderr
    assert '{\\"url\\":\\"https://exa' in s


def test_buttons_default_n_and_title():
    r = run("chrome.admin", "Input.dispatchMouseEvent", "{}")
    s = r.stderr
    assert '{"N — denegar", "Y — esta vez", "A — siempre"}' in s
    assert "default button 1" in s
    assert 'with title "browser-handler"' in s
    assert "with icon caution" in s
    assert "· chrome.admin" in s


def test_no_args_prints_n():
    r = run()
    assert r.returncode == 0
    assert r.stdout == "N\n"


def test_no_args_without_dryrun_prints_n():
    r = run(BROWSER_HANDLER_APPROVE_DRYRUN="0")
    assert r.returncode == 0
    assert r.stdout == "N\n"


def test_giving_up_default():
    r = run("chrome", "Page.navigate", "{}")
    assert "giving up after 115" in r.stderr


def test_giving_up_respects_timeout():
    r = run("chrome", "Page.navigate", "{}", BROWSER_HANDLER_APPROVE_TIMEOUT="30")
    assert "giving up after 25" in r.stderr


def test_giving_up_minimum_5():
    r = run("chrome", "Page.navigate", "{}", BROWSER_HANDLER_APPROVE_TIMEOUT="3")
    assert "giving up after 5" in r.stderr


def test_giving_up_invalid_timeout_uses_default():
    r = run("chrome", "Page.navigate", "{}", BROWSER_HANDLER_APPROVE_TIMEOUT="abc")
    assert "giving up after 115" in r.stderr
