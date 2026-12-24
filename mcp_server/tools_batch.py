"""
Logik Firestorm Tools — Batch Groups, Nodes, Setups, Iterations
"""

from mcp_server.server import mcp, _call


# ---------------------------------------------------------------------------
# Batch Groups (desktop level)
# ---------------------------------------------------------------------------

@mcp.tool()
def get_batch_groups() -> list:
    """List all batch groups on the current desktop."""
    return _call("get_batch_groups")


@mcp.tool()
def create_batch_group(name: str, start_frame: int = 1, duration: int = 100) -> dict:
    """Create a new batch group on the current desktop.

    Args:
        name: Name for the new batch group.
        start_frame: First frame number (default 1).
        duration: Length in frames (default 100).
    """
    params = {"name": name, "start_frame": start_frame, "duration": duration}
    return _call("create_batch_group", params)


@mcp.tool()
def render_batch_group(name: str) -> dict:
    """Trigger a render on the named batch group."""
    return _call("render_batch_group", {"name": name})


@mcp.tool()
def get_batch_render_nodes(batch_group: str = "") -> dict:
    """List the Render and Write File nodes of a batch group, to choose which to render.

    Args:
        batch_group: Batch group name. Empty for the open batch.
    Returns each node's id (pass these to render_batch_nodes), type, name, render
    folder (its schematic colour label), whether it is bypassed, frame range, shot name, schematic position, and the resolved output
    path (Write File) or destination reel (Render). Names are often empty or repeated,
    so tell nodes apart by path, destination and position. Also returns `labels`, the
    folder names to offer: colour labels already used in this batch, then Flame's
    preset Batch colour labels from colour_coding.cfg.
    """
    return _call("get_batch_render_nodes", {"name": batch_group})


@mcp.tool()
def set_batch_node_folder(nodes: list[str], folder: str, batch_group: str = "") -> dict:
    """Put Render and Write File nodes into a named render folder, or take them out.

    A render folder ("precomp", "final render") is stored as the nodes' schematic
    colour label in Flame and colours them, so it shows in the schematic and is
    saved with the batch. get_batch_render_nodes reports each node's folder; to
    render a folder, pass its nodes' ids to render_batch_nodes.

    Args:
        nodes: Node ids from get_batch_render_nodes.
        folder: Folder name, preferably one of the `labels` from get_batch_render_nodes.
            It takes the colour that label already has in the batch, else Flame's
            preset colour of that name. Empty to take the nodes out of their folder
            (clears the label and colour).
        batch_group: Batch group name. Empty for the open batch.
    """
    return _call("set_batch_node_folder", {"name": batch_group, "nodes": nodes, "folder": folder})


@mcp.tool()
def render_batch_nodes(nodes: list[str], batch_group: str = "",
                       render_option: str = "Foreground") -> dict:
    """Render only some of a batch group's Render and Write File nodes.

    Confirm with the user which nodes to render before calling this: a render writes
    files and new clips.

    Args:
        nodes: Node ids from get_batch_render_nodes. Bypassed nodes in the list render too.
        batch_group: Batch group name. Empty for the open batch.
        render_option: 'Foreground' (default; Flame is busy until it finishes),
            'Background Reactor' or 'Burn'.
    The other Render and Write File nodes are bypassed for this render, and every
    node's Bypass is put back afterwards. Returns once the render is started; the
    result appears in the bridge's action log. Fails if the batch changed since the
    ids were listed, or while an earlier render_batch_nodes or render_frames render
    has not ended.
    """
    return _call("render_batch_nodes", {"name": batch_group, "nodes": nodes,
                                         "render_option": render_option})


@mcp.tool()
def render_frames(node: str, frames: str | int, folder: str, version: int,
                  batch_group: str = "", render_option: str = "Foreground") -> dict:
    """Render some frames of one Write File node into a new folder, as a job.

    Confirm with the user before calling this: a render writes files.

    Args:
        node: A Write File node's id from get_batch_render_nodes.
        frames: One frame (1001) or a range of frames ("1001-1010"), both ends included.
            For a one-frame check render, pass one frame.
        folder: Absolute path of a NEW folder for the files. It must not exist yet; its
            parent folder must. The bridge creates it.
        version: The Write File's version number for this render.
        batch_group: Batch group name. Empty for the open batch.
        render_option: 'Foreground' (default; Flame is busy until it finishes, so
            get_render_job can't answer until then), 'Background Reactor' or 'Burn'.
    Sets the node's output path, version and frame range, reads them back and refuses
    to render if Flame didn't take them; bypasses the other Render and Write File
    nodes. Returns a job_id at once, before the render starts. When the render ends,
    the node's path, version, range and every node's Bypass are put back as they were.
    A refused start changes nothing and leaves no folder behind. Refused while an
    earlier render_frames or render_batch_nodes render has not ended.
    """
    return _call("render_frames", {"name": batch_group, "node": node, "frames": frames,
                                    "folder": folder, "version": version,
                                    "render_option": render_option})


@mcp.tool()
def get_render_job(job_id: str = "") -> dict:
    """Report on a render_frames job. Works while Read-only is on.

    Args:
        job_id: The id render_frames returned. Empty lists the recent jobs.
    Returns state (queued, running, done or failed), files_written against expected
    (counted in the job's folder, one file per frame), error, and once done each
    file's path within the folder, size and md5. A Foreground job is done when its
    render ends; a Background Reactor or Burn job once there is a file per frame, so
    one writing a movie file stays running: judge it by seconds_since_last_file.
    warning says when the file count doesn't match the frames. Hashing a large
    sequence takes more than one call: md5_pending says how many are still to come;
    ask again. Files over 1 GiB are not hashed (md5_skipped).
    version_after_render is the node's version when the render ended, before it was
    put back. The bridge keeps the last 50 jobs since Flame started.
    """
    return _call("get_render_job", {"job_id": job_id})


@mcp.tool()
def open_batch_group(name: str) -> dict:
    """Open/navigate into a batch group to work with its nodes."""
    return _call("open_batch_group", {"name": name})


@mcp.tool()
def switch_batch_group(name: str, discard_changes: bool = False, save_first: bool = False) -> dict:
    """Make a batch group the current one, so batch tools act on it.

    open_batch_group doesn't do this for a group that is already open in the background.
    Args:
        name: Batch group name.
        discard_changes: Pass True only once the user agrees that unsaved changes may be
            lost. Without it the switch is refused, changing nothing, whenever unsaved
            changes could be lost: the target is open in the background (bringing it
            forward closes and reopens it, which reloads it from its last save), or the
            group now current would be left open in the background (getting back to it
            later reloads it). The bridge can't tell whether a group has unsaved changes,
            so it always asks.
        save_first: Save the group you are leaving as a new batch iteration (what
            batch_iterate does) before switching, which answers the second risk above (the
            group you leave) but never the first: a target that is open in the background
            still needs discard_changes=True as well, because it is reloaded from its last
            save and its unsaved changes are lost. So switching between two open groups
            takes both flags, and a target that is not open takes save_first alone. The
            check comes first, so a refusal changes nothing; the iteration count is read
            back, and if the save fails or adds nothing, nothing is changed. A project save
            does not do this: Flame keeps an edit made from Python to an open group only
            when it is iterated (or the group's session is saved by Flame itself). It saves
            a person's in-progress work in that group too and adds an iteration each time:
            where someone may have been working there, ask the user first.
    Returns current (read back from Flame), previous, and the steps taken. Fails if
    the current group afterwards is not the one asked for.
    """
    return _call("switch_batch_group", {"name": name, "discard_changes": discard_changes,
                                        "save_first": save_first})


# ---------------------------------------------------------------------------
# Nodes (requires an open batch group)
# ---------------------------------------------------------------------------

@mcp.tool()
def get_batch_nodes() -> list:
    """List all nodes in the currently open batch group.
    A batch group must be open (use open_batch_group first)."""
    return _call("get_batch_nodes")


@mcp.tool()
def get_batch_node_types() -> list:
    """List all available batch node types (100+ effects like Action,
    Colour Correct, Timewarp, etc.)."""
    return _call("get_batch_node_types")


@mcp.tool()
def create_batch_node(node_type: str, name: str = "") -> dict:
    """Create a new node of the given type in the open batch group.
    node_type must be one of the types from get_batch_node_types().

    Args:
        node_type: The type of node to create (e.g. 'Colour Correct', 'Action').
        name: Optional name for the node.
    """
    params = {"type": node_type}
    if name:
        params["name"] = name
    return _call("create_batch_node", params)


@mcp.tool()
def connect_batch_nodes(source_name: str, source_output: str,
                        target_name: str, target_input: str) -> dict:
    """Connect two batch nodes.

    Args:
        source_name: Name of the source node.
        source_output: Output socket name on the source.
        target_name: Name of the target node.
        target_input: Input socket name on the target.
    """
    return _call("connect_batch_nodes", {
        "source_name": source_name, "source_output": source_output,
        "target_name": target_name, "target_input": target_input,
    })


@mcp.tool()
def disconnect_batch_node(name: str, input_name: str) -> dict:
    """Disconnect an input on a batch node.

    Args:
        name: Name of the node.
        input_name: Input socket name to disconnect.
    """
    return _call("disconnect_batch_node", {"name": name, "input_name": input_name})


@mcp.tool()
def get_batch_node_info(name: str) -> dict:
    """Get detailed information and attributes of a specific batch node."""
    return _call("get_batch_node_info", {"name": name})


@mcp.tool()
def describe_node_type(type: str) -> dict:
    """List the attributes a batch node type has, with their default values, and its
    input and output sockets.

    Node attributes exist only on a node, not in the API reference, so this creates a
    node of that type in the open batch group and deletes it again before returning: the
    batch is changed for a moment, and it is refused while the bridge is read-only.

    Args:
        type: A node type, as get_batch_node_types lists it (e.g. 'Colour Correct').
    """
    return _call("describe_node_type", {"type": type})


@mcp.tool()
def park_node(node: str, steps: list[str] | None = None) -> dict:
    """Take a node out of the open batch's graph without deleting it.

    Use this instead of deleting batch nodes: deleting them from Python was followed by
    Flame crashes in production (not reproduced, cause unknown).
    Args:
        node: The node's name (from get_batch_nodes; it must be unique in the batch) or,
            for a Render or Write File node, its id from get_batch_render_nodes.
        steps: Which steps to run, among 'disconnect', 'rename' and 'move'. Default all,
            in that order. Run one step per call to keep each change on its own.
    disconnect takes the node's inputs off, then the inputs of other nodes it feeds;
    rename makes it purge_<name> (with _2, _3... if that is taken; a name already
    starting purge_ is kept); move puts it in a row beyond the other nodes. Each step is
    read back and reported as ok, failed, unknown (done, but Flame can't say whether it
    worked) or skipped, and a failed step doesn't stop the next. ok is true only if all
    are ok. Returns the node's name afterwards, and its new id if it has one.
    """
    params = {"node": node}
    if steps:
        params["steps"] = steps
    return _call("park_node", params)


@mcp.tool()
def get_graph(batch_group: str = "", attributes: list[str] | None = None, filter: str = "",
              max_chars: int = 30000) -> dict:
    """Read a whole batch in one call: every node with its name, type, schematic
    position, bypass, colour and colour label, sockets and what each input is connected to.
    Reads only; changes nothing.

    Args:
        batch_group: Batch group name. Empty for the open batch.
        attributes: Node attribute names to read on every node that has them (e.g.
            ["media_path", "range_start"]). Default none.
        filter: A regular expression; attributes whose names match it are read too.
            Default none. Ask only for what you need: values are cut at 120 characters.
        max_chars: Size limit of the reply, 1000 to 200000. Nodes past it are left out and
            `truncated` is true.
    Each node has `id` if it is a Render or Write File node (the id render_frames,
    render_batch_nodes and park_node take), `duplicate_name` when its name isn't unique,
    and `inputs`: {input socket: [{"node", "socket"}]}, or null if this Flame doesn't
    say. Flame names only the connected node, so `socket` is that node's output socket
    when it can be worked out from its own outputs, else null. `links_known` is false
    when any node's inputs are null.
    """
    params = {"name": batch_group, "max_chars": max_chars}
    if attributes:
        params["attributes"] = attributes
    if filter:
        params["filter"] = filter
    return _call("get_graph", params)


@mcp.tool()
def get_node_params(node: str, filter: str = "", max_chars: int = 20000) -> dict:
    """Read a batch node's parameters, OFX plugin parameters included (which Python
    attributes don't reach), from the node's saved setup. Changes nothing in the project:
    the setup is saved into a private temporary folder, read and removed.

    Args:
        node: The node's name (unique in the open batch) or, for a Render or Write File
            node, its id from get_batch_render_nodes.
        filter: A regular expression on parameter names (the plugin's parameter ids). Use
            it: a whole setup can hold hundreds of parameters. Default all.
        max_chars: Size limit of the reply (500 to 200000); `truncated` says if it cut.
    Each parameter has its `type` and `value` as text. A Float at the plugin's default is
    stored without a value: value null and `default` true. `unknown` marks a layout this
    bridge doesn't read (animated, several channels show as `channels`). Only nodes whose
    setup has a .params.xml (OFX nodes) can be read. Tried on Flame 2027.2.
    """
    params = {"node": node, "max_chars": max_chars}
    if filter:
        params["filter"] = filter
    return _call("get_node_params", params)


@mcp.tool()
def set_node_params(node: str, params: dict) -> dict:
    """Set a batch node's parameters, OFX plugin parameters included, by saving its setup,
    changing only the named parameters in the file, and loading it back onto the same node.

    Args:
        node: The node's name (unique in the open batch) or, for a Render or Write File
            node, its id from get_batch_render_nodes.
        params: {parameter name: value}, names as get_node_params reports them. Toggle:
            true/false; Popup: the choice's index; TextField: text; Float: a number
            (single-channel, not animated). At most 50.
    Any name that isn't found exactly once in the saved setup, or whose type or layout
    isn't one of those, refuses the whole call, and nothing is loaded. Afterwards the setup
    is saved again and each key reported: requested, before, after and status "ok",
    "failed", "default" (Flame stored the plugin's default: right only if you asked for
    it) or "unknown" (not read back). `other_params_changed` lists parameters not asked
    for whose value changed (a load can reset other values), `node_changed` whether the
    name, position or connections changed. `ok` is true only if all of that is clean.
    A failed load is reported in `load_error`: the node may then be left half-loaded;
    check it with a render, or load onto a fresh node. Tried on Flame 2027.2 (Toggle, Popup,
    TextField, Float; Int is refused).
    """
    return _call("set_node_params", {"node": node, "params": params})


@mcp.tool()
def batch_select_nodes(names: list) -> dict:
    """Select specific nodes by name in the batch view.

    Args:
        names: List of node names to select.
    """
    return _call("batch_select_nodes", {"names": names})


@mcp.tool()
def batch_organize() -> dict:
    """Auto-organize/layout nodes in the current batch group."""
    return _call("batch_organize")


@mcp.tool()
def batch_frame_all() -> dict:
    """Frame all nodes in the batch viewport."""
    return _call("batch_frame_all")


# ---------------------------------------------------------------------------
# Batch Reels
# ---------------------------------------------------------------------------

@mcp.tool()
def get_batch_reels() -> list:
    """List reels available in the currently open batch group."""
    return _call("get_batch_reels")


@mcp.tool()
def get_batch_shelf_reels() -> list:
    """List shelf reels in the currently open batch group."""
    return _call("get_batch_shelf_reels")


# ---------------------------------------------------------------------------
# Batch Setups
# ---------------------------------------------------------------------------

@mcp.tool()
def load_batch_setup(path: str) -> dict:
    """Load a batch setup from a file path.

    Args:
        path: Absolute path to the .batch setup file.
    """
    return _call("load_batch_setup", {"path": path})


@mcp.tool()
def save_batch_setup(path: str) -> dict:
    """Save the current batch setup to a file path.

    Args:
        path: Absolute path to save the .batch setup file.
    """
    return _call("save_batch_setup", {"path": path})


@mcp.tool()
def batch_import_clip(path: str, reel: str = "") -> dict:
    """Import a clip directly into the currently open batch group.

    Args:
        path: Absolute path to a media file, or a sequence written as
            /dir/name.[0001-0024].ext.
        reel: Schematic reel to import into (default: the first one).
    """
    params = {"path": path}
    if reel: params["reel"] = reel
    return _call("batch_import_clip", params)


# ---------------------------------------------------------------------------
# Batch Iterations
# ---------------------------------------------------------------------------

@mcp.tool()
def get_batch_iterations() -> list:
    """List all batch iterations in the current batch group."""
    return _call("get_batch_iterations")


@mcp.tool()
def save_batch_iteration() -> dict:
    """Save the current batch iteration."""
    return _call("save_batch_iteration")


@mcp.tool()
def batch_iterate(group: str = "") -> dict:
    """Create a new batch iteration (snapshot of current state) of the current batch group.

    Args:
        group: The batch group you mean to iterate. If given and it isn't the current
            one, nothing is iterated and an error says which group is current.
    """
    return _call("batch_iterate", {"group": group} if group else None)


@mcp.tool()
def set_batch_viewport_layout(layout: str) -> dict:
    """Set the batch viewport layout (e.g., '1x1', '2x1', '2x2').

    Args:
        layout: Layout string.
    """
    return _call("set_batch_viewport_layout", {"layout": layout})


@mcp.tool()
def rename_batch_group(name: str, new_name: str) -> dict:
    """Rename a batch group on the desktop.

    Args:
        name: Current batch group name.
        new_name: New name for the batch group.
    """
    return _call("rename_batch_group", {"name": name, "new_name": new_name})
