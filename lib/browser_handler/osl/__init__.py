"""OS layer: what differs between macOS, Linux and Windows. Every function takes injectable inputs
(env, home, platform, fake process source, fake filesystem/registry/command runner) so all three
platforms are testable on any host."""
import sys


def platform_key(platform=None):
    """'darwin', 'linux' or 'windows' (any other POSIX counts as linux)."""
    p = platform or sys.platform
    if p == "darwin":
        return "darwin"
    if p.startswith("win") or p == "cygwin":
        return "windows"
    return "linux"
