import subprocess

import pytest

from browser_handler.osl import appearance as ap


class Done:
    def __init__(self, stdout="", returncode=0):
        self.stdout, self.returncode = stdout, returncode


def runner(table, calls=None):
    """table: first matching argv-substring -> Done or exception instance."""
    def run(argv, **kw):
        if calls is not None:
            calls.append((argv, kw))
        joined = " ".join(argv)
        for key, out in table.items():
            if key in joined:
                if isinstance(out, BaseException):
                    raise out
                return out
        raise FileNotFoundError(argv[0])
    return run


def boom(*a, **k):
    raise AssertionError("must not run")


# env override

@pytest.mark.parametrize("v", ["dark", "light"])
def test_env_override(v):
    assert ap.appearance(platform="linux", env={"BROWSER_HANDLER_APPEARANCE": v}, run=boom) == v


def test_env_override_invalid_value_is_ignored():
    run = runner({"AppleInterfaceStyle": Done("Dark\n")})
    assert ap.appearance(platform="darwin", env={"BROWSER_HANDLER_APPEARANCE": "x"}, run=run) == "dark"


# macOS

def test_macos_dark():
    calls = []
    assert ap.appearance(platform="darwin", env={}, run=runner({"AppleInterfaceStyle": Done("Dark\n")}, calls)) == "dark"
    argv, kw = calls[0]
    assert argv == ["defaults", "read", "-g", "AppleInterfaceStyle"]
    assert kw["timeout"] == 1


def test_macos_light_when_key_missing():
    run = runner({"AppleInterfaceStyle": Done("", returncode=1)})
    assert ap.appearance(platform="darwin", env={}, run=run) == "light"


@pytest.mark.parametrize("err", [subprocess.TimeoutExpired("defaults", 1), OSError("x"), FileNotFoundError("defaults")])
def test_macos_errors_are_light(err):
    assert ap.appearance(platform="darwin", env={}, run=runner({"defaults": err})) == "light"


# Windows

class FakeReg:
    HKEY_CURRENT_USER = "HKCU"

    def __init__(self, value=None, error=None):
        self.value, self.error, self.opened = value, error, []

    def OpenKey(self, root, key):
        self.opened.append((root, key))
        if self.error:
            raise self.error
        reg = self

        class K:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False
        return K()

    def QueryValueEx(self, k, name):
        assert name == "AppsUseLightTheme"
        if self.value is None:
            raise FileNotFoundError(name)
        return (self.value, 4)


def test_windows_dark():
    reg = FakeReg(0)
    assert ap.appearance(platform="win32", env={}, run=boom, winreg=reg) == "dark"
    assert reg.opened == [("HKCU", r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize")]


def test_windows_light():
    assert ap.appearance(platform="win32", env={}, run=boom, winreg=FakeReg(1)) == "light"


@pytest.mark.parametrize("reg", [FakeReg(None), FakeReg(error=OSError("no key")), FakeReg("garbage")])
def test_windows_errors_are_light(reg):
    assert ap.appearance(platform="win32", env={}, run=boom, winreg=reg) == "light"


# Linux

PORTAL = "org.freedesktop.appearance"
SCHEME = "org.gnome.desktop.interface color-scheme"
THEME = "org.gnome.desktop.interface gtk-theme"


def test_linux_portal_dark():
    calls = []
    run = runner({PORTAL: Done("(<<uint32 1>>,)\n")}, calls)
    assert ap.appearance(platform="linux", env={}, run=run) == "dark"
    argv, kw = calls[0]
    assert argv[:2] == ["gdbus", "call"]
    assert "org.freedesktop.portal.Settings.Read" in argv and "color-scheme" in argv
    assert kw["timeout"] == 1
    assert len(calls) == 1


def test_linux_portal_light_is_final():
    calls = []
    run = runner({PORTAL: Done("(<uint32 2>,)\n"), SCHEME: Done("'prefer-dark'\n")}, calls)
    assert ap.appearance(platform="linux", env={}, run=run) == "light"
    assert len(calls) == 1


def test_linux_portal_no_preference_falls_to_gsettings():
    run = runner({PORTAL: Done("(<<uint32 0>>,)\n"), SCHEME: Done("'prefer-dark'\n")})
    assert ap.appearance(platform="linux", env={}, run=run) == "dark"


def test_linux_portal_missing_falls_to_gsettings():
    run = runner({PORTAL: Done("", returncode=1), SCHEME: Done("'prefer-dark'\n")})
    assert ap.appearance(platform="linux", env={}, run=run) == "dark"


def test_linux_gsettings_light_is_final():
    run = runner({PORTAL: Done("", returncode=1), SCHEME: Done("'prefer-light'\n"), THEME: Done("'Adwaita-dark'\n")})
    assert ap.appearance(platform="linux", env={}, run=run) == "light"


def test_linux_gtk_theme_dark():
    run = runner({PORTAL: FileNotFoundError("gdbus"), SCHEME: Done("'default'\n"), THEME: Done("'Adwaita-Dark'\n")})
    assert ap.appearance(platform="linux", env={}, run=run) == "dark"


def test_linux_gtk_theme_light():
    run = runner({PORTAL: Done("", 1), SCHEME: Done("'default'\n"), THEME: Done("'Adwaita'\n")})
    assert ap.appearance(platform="linux", env={}, run=run) == "light"


def test_linux_nothing_available_is_light():
    assert ap.appearance(platform="linux", env={}, run=runner({})) == "light"


def test_linux_timeout_stops_the_chain():
    calls = []
    run = runner({PORTAL: subprocess.TimeoutExpired("gdbus", 1), SCHEME: Done("'prefer-dark'\n")}, calls)
    assert ap.appearance(platform="linux", env={}, run=run) == "light"
    assert len(calls) == 1


def test_linux_every_call_has_timeout_1():
    calls = []
    ap.appearance(platform="linux", env={}, run=runner({}, calls))
    assert len(calls) == 3 and all(kw["timeout"] == 1 for _, kw in calls)


def test_never_raises_on_unexpected_runner_error():
    def run(argv, **kw):
        raise RuntimeError("weird")
    for plat in ("darwin", "linux"):
        assert ap.appearance(platform=plat, env={}, run=run) == "light"
