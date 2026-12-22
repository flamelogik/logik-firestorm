"""
Logik Firestorm Tools — Messages, Console, Navigation, User
"""

from mcp_server.server import mcp, _call


# ---------------------------------------------------------------------------
# Messages / Console
# ---------------------------------------------------------------------------

@mcp.tool()
def show_console_message(message: str, type: str = "info", duration: int = 3) -> dict:
    """Show a message in Flame's console.

    Args:
        message: The message text.
        type: Message type — 'info', 'warning', or 'error'.
        duration: How long to display (seconds).
    """
    return _call("show_console_message", {
        "message": message, "type": type, "duration": duration,
    })


@mcp.tool()
def show_dialog_message(message: str, title: str = "MCP") -> dict:
    """Show a dialog message popup in Flame.

    Args:
        message: The message text.
        title: Dialog title.
    """
    return _call("show_dialog_message", {"message": message, "title": title})


@mcp.tool()
def clear_console() -> dict:
    """Clear Flame's console messages."""
    return _call("clear_console")


# ---------------------------------------------------------------------------
# Navigation
# ---------------------------------------------------------------------------

@mcp.tool()
def go_to(target: str) -> dict:
    """Navigate Flame's UI to a specific object or location.

    Args:
        target: The target to navigate to.
    """
    return _call("go_to", {"target": target})


@mcp.tool()
def execute_command(command: str) -> dict:
    """Run a shell command on the Flame workstation, through Flame's own daemon.

    Returns exit_code, stdout and stderr.

    Args:
        command: The command line to run.
    """
    return _call("execute_command", {"command": command})


@mcp.tool()
def execute_shortcut(shortcut: str) -> dict:
    """Trigger a Flame keyboard shortcut by name.

    Args:
        shortcut: The shortcut description (e.g., 'Save Project').
    An unknown name raises an error. Some shortcuts open a dialog (e.g. 'Save Current
    Batch/BFX Iteration' asks whether to add or reset the iteration number): Flame, and so
    this bridge, then waits for a person to answer it. Don't fire one unless the user is at
    the machine. 'Save Project' writes the project's libraries and workspace but not edits
    made from Python to an open batch group (Flame sees those as no change): use
    batch_iterate to save a group.
    """
    return _call("execute_shortcut", {"shortcut": shortcut})


@mcp.tool()
def get_current_tab() -> dict:
    """Get the name of the currently active Flame tab."""
    return _call("get_current_tab")


@mcp.tool()
def set_current_tab(tab: str) -> dict:
    """Switch Flame to a specific tab.

    Args:
        tab: The tab name to switch to.
    """
    return _call("set_current_tab", {"tab": tab})


# ---------------------------------------------------------------------------
# User
# ---------------------------------------------------------------------------

@mcp.tool()
def get_current_user() -> dict:
    """Get the name of the currently logged-in Flame user."""
    return _call("get_current_user")
