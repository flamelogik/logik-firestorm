################################################################################
#
# firestorm_hook.py
#
# Flame hook for the Logik Firestorm bridge. Lives in a Python hooks folder next to
# firestorm_bridge.py and the web/ folder, so nothing inside the Flame build is touched.
#
# By default the bridge starts, and the "Logik Firestorm" main menu appears,
# for everyone. A hooks folder shared between workstations can limit that with
# firestorm_config.json beside this file (see firestorm_config.example.json):
#
#   {"hosts": ["flame01", "flame02"], "users": ["artist1"], "read_only_default": true}
#
# An empty or missing list means any host, or any user. The installers never
# overwrite this file.
#
################################################################################

import getpass
import json
import os
import socket
import sys

# firestorm_bridge.py sits beside this file
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

CONFIG_PATH = os.path.join(_HERE, "firestorm_config.json")


def _config() -> dict:
    try:
        with open(CONFIG_PATH) as f:
            cfg = json.load(f)
        return cfg if isinstance(cfg, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        print(f"[Firestorm] Ignoring {CONFIG_PATH}: {exc}")
        return {}


def _enabled() -> bool:
    """True if the bridge may run for this host and OS user."""
    cfg = _config()
    hosts = {str(h).split(".")[0].lower() for h in cfg.get("hosts") or []}
    users = {str(u) for u in cfg.get("users") or []}
    try:
        host = socket.gethostname().split(".")[0].lower()
        user = getpass.getuser()
    except Exception:
        return not hosts and not users
    return (not hosts or host in hosts) and (not users or user in users)


# Hook called when the application is fully initialized after a project is loaded.
def app_initialized(project_name, *_args, **_kwargs):
    if not _enabled():
        return
    try:
        import firestorm_bridge
        if not firestorm_bridge._server_started:
            firestorm_bridge.start()
    except Exception as exc:
        print(f"[Firestorm] Failed to start bridge: {exc}")


def get_main_menu_custom_ui_actions(*_args, **_kwargs):
    if not _enabled():
        return []

    def start_bridge(selection):
        try:
            import firestorm_bridge
            if firestorm_bridge._server_started:
                import flame
                flame.messages.show_in_console(
                    f"[Logik Firestorm] Already running on port {firestorm_bridge.BRIDGE_PORT}",
                    "info",
                    3,
                )
            else:
                firestorm_bridge.start()
                import flame
                flame.messages.show_in_console(
                    f"[Logik Firestorm] Started on port {firestorm_bridge.BRIDGE_PORT}",
                    "info",
                    3,
                )
        except Exception as e:
            import flame
            flame.messages.show_in_console(f"[Logik Firestorm] Error: {e}", "error", 5)

    def stop_bridge(selection):
        try:
            import firestorm_bridge
            firestorm_bridge.stop()
            import flame
            flame.messages.show_in_console("[Logik Firestorm] Stopped.", "info", 3)
        except Exception as e:
            import flame
            flame.messages.show_in_console(f"[Logik Firestorm] Error: {e}", "error", 5)

    def bridge_status(selection):
        try:
            import firestorm_bridge, flame
            if firestorm_bridge._server_started:
                flame.messages.show_in_console(
                    f"[Logik Firestorm] Running on http://127.0.0.1:{firestorm_bridge.BRIDGE_PORT}",
                    "info",
                    5,
                )
            else:
                flame.messages.show_in_console(
                    "[Logik Firestorm] Not running. Use 'Start Bridge' to launch.",
                    "warning",
                    5,
                )
        except Exception as e:
            import flame
            flame.messages.show_in_console(f"[Logik Firestorm] Error: {e}", "error", 5)

    def open_dashboard(selection):
        try:
            import firestorm_bridge, flame, subprocess, webbrowser
            if firestorm_bridge._server_started:
                url = firestorm_bridge.dashboard_url()
                if sys.platform == "darwin":
                    # webbrowser's AppleScript "open location" can lose the URL
                    # when it has to launch the browser first
                    subprocess.Popen(["/usr/bin/open", url])
                else:
                    webbrowser.open(url)
            else:
                flame.messages.show_in_console(
                    "[Logik Firestorm] Not running. Use 'Start Bridge' to launch.",
                    "warning",
                    5,
                )
        except Exception as e:
            import flame
            flame.messages.show_in_console(f"[Logik Firestorm] Error: {e}", "error", 5)

    return [
        {
            "name": "Logik Firestorm",
            "actions": [
                {"name": "Start Bridge",  "execute": start_bridge},
                {"name": "Stop Bridge",   "execute": stop_bridge},
                {"name": "Bridge Status", "execute": bridge_status},
                {"name": "Open Dashboard", "execute": open_dashboard},
            ],
        }
    ]
