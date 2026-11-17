"""Best-effort system notification. Never raises: a missing tool or a failure is silent."""
import subprocess

from browser_handler.osl import platform_key


def _applescript(s):
    return s.replace("\\", "\\\\").replace('"', '\\"')


def _ps(s):
    return s.replace("'", "''")


def command(title, message, platform=None):
    key = platform_key(platform)
    if key == "darwin":
        return ["osascript", "-e",
                f'display notification "{_applescript(message)}" with title "{_applescript(title)}"']
    if key == "windows":
        script = (
            "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]"
            " | Out-Null; $t = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent("
            "[Windows.UI.Notifications.ToastTemplateType]::ToastText02); $n = $t.GetElementsByTagName('text'); "
            f"$n.Item(0).AppendChild($t.CreateTextNode('{_ps(title)}')) | Out-Null; "
            f"$n.Item(1).AppendChild($t.CreateTextNode('{_ps(message)}')) | Out-Null; "
            "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('browser-handler')"
            ".Show([Windows.UI.Notifications.ToastNotification]::new($t))")
        return ["powershell", "-NoProfile", "-NonInteractive", "-Command", script]
    return ["notify-send", "--urgency=critical", title, message]


def notify(title, message, platform=None, run=None):
    try:
        (run or subprocess.run)(command(title, message, platform), capture_output=True, timeout=10)
    except Exception:
        pass
