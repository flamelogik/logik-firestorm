# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this project is

Logik Firestorm: a way for an AI assistant to drive a running Autodesk Flame. An HTTP bridge runs inside Flame; an MCP server outside Flame wraps the bridge's actions as tools for any MCP client (Claude Code, Codex CLI, Gemini CLI, Cursor, …). Free and community supported, MIT licensed, shared through Logik. See `README.md` for install and use.

## Architecture

```
assistant ──MCP──> mcp_server/ ──HTTP + bearer token──> firestorm_bridge.py (inside Flame) ──> flame API
                                                        ▲
browser dashboard (web/, served by the bridge) ─────────┘
```

- **`firestorm_hook.py`**: the only file Flame treats as a hook. `app_initialized` starts the bridge; `get_main_menu_custom_ui_actions` adds the **Logik Firestorm** menu. By default both act for everyone; `firestorm_config.json` beside the hook (the site's, never written by the installers; see `firestorm_config.example.json`) can limit them to listed `hosts` and `users`, and sets `read_only_default`. It puts its own folder on `sys.path` so `firestorm_bridge` imports.
- **`firestorm_bridge.py`**: `HTTPServer` on `127.0.0.1`, first free port in 9876 to 9890, and, when `remote` in `firestorm_config.json` enables it, a second listener for other machines (see Remote access). Endpoints: `GET /status` (open; `lease` and `busy_reason` only with the token, else just `leased`: an agent's purpose may name a shot or client), `GET /actions` and `GET /log` (token), `POST /execute` with `{"action", "params"}` (token), `POST /read_only` with `{"enabled"}` (token), `GET /thumb?node=&frame=&w=` (token; a PNG of one frame), `GET /` (dashboard), `GET /docs` (tools reference), `GET /static/<file>` (their CSS and JS).
- **Library paths.** `browse_library` and `_resolve_container` walk a slash-separated path of folders, reel groups and reels down from a library (`Online Assemble/Sources`). `_find_clip` accepts the same path, so every clip action reaches clips inside reel groups and inside reels in folders. The dashboard's Library Browser is built on `browse_library` alone: a tree that loads each container's contents when it is first unfolded, keeps them until Refresh, and remembers which containers are open in `localStorage`.
- **`web/`**: the dashboard (`dashboard.html`, `.css`, `.js`) and the tools reference (`docs.html`, `.css`, `.js`). Plain files with no build step. The bridge reads them from disk on every request, so after `install_bridge.sh` a browser reload shows the change; Flame doesn't need restarting for page edits. `/static/` serves only bare file names from this folder.
- **`mcp_server/server.py`**: the `MCPServer` instance, bridge discovery (`_find_bridge`) and `_call(action, params)`. Each `tools_*.py` imports `mcp` and `_call` from it and registers its tools. `CORE_TOOLS` is the 32-tool set offered with `--tools core` (`FIRESTORM_TOOLS=core`), for small or local models: in that mode `mcp.tool` is wrapped to skip the rest.
- **`mcp_server/cli.py`**: the `logik-firestorm` command. No arguments runs the server on stdio. `connect` registers it with assistants (Claude Code via `claude mcp add`; Claude Desktop, Cursor and Gemini CLI by editing their JSON config, backed up first; Codex CLI's TOML; VS Code via `code --add-mcp`), working out the command line to register from how it was run (an installed copy's own executable, from `uv tool install` or a venv; else `uvx --from` the GitHub source in `cli.SOURCE`, which `FIRESTORM_SOURCE` overrides). `install-bridge` copies the bridge into the hooks folder Flame uses. The wheel carries the bridge files under `mcp_server/bridge/` (`pyproject.toml` force-include); a checkout uses the repo root.
- **`app/`**: Logik Firestorm, a SwiftUI menu bar app (Swift package, macOS 14+; one dependency, SwiftTerm, pinned in `Package.resolved`). `Bridge.swift` is the HTTP client and the polling model, `BridgeFiles.swift` the installer for the bridge files bundled in the app, `Views.swift` the menu (including the Assistant section and `Connector`, which runs `logik-firestorm connect`), `WebWindows.swift` the dashboard and tools-reference windows (`WKWebView`), `AssistantPane.swift` the terminal beside the dashboard running the chosen assistant, `App.swift` the entry point plus `--check` and `--screenshots`. It talks only to the bridge, with the same token file as the MCP server.
- **The hooks folder** is found as Flame finds it: the `python` folder of `shared_folders.default` in `/opt/Autodesk/cfg/sysconfig.cfg` (following its `versions` link to a shared sysconfig), else `/opt/Autodesk/shared/python`. `install_bridge.sh`, `cli.detect_hooks_dir` and `BridgeFiles.detectedHooksFolder` each do this.
- **Linux** is supported for the bridge, the browser dashboard and the MCP server (tested on Rocky 9.7 for the bridge, and on Ubuntu for the MCP server); the menu bar app is macOS only. Keep the bridge free of macOS-only calls (`reveal_in_finder` uses `xdg-open` there).

### Threading

The Flame API must be called on Flame's main thread. The HTTP server runs in a background thread and only does network I/O: each request appends an item (a dict with `state`, `deadline`, `event`) to `_work_queue` under `_work_lock`, and `_idle_drain`, scheduled with `flame.schedule_idle_event`, runs the action on the main thread and reschedules itself. A request waits up to 120 s (`_DISPATCH_TIMEOUT`) and then fails with "Timeout waiting for Flame main thread". **An action whose caller gave up must never run later:** the waiter marks its item `abandoned` under the lock, and the drain claims items under the same lock and skips any that are abandoned or past their `deadline` (the waiter may not get to run while Flame holds Python), logging them as "expired, not run". Keep `_DISPATCH_TIMEOUT` below the MCP server's `TIMEOUT` (130 s) so the bridge always answers first. `/status` reports `running` (action and seconds) and `queued`, when Python can run at all.

The HTTP thread itself only gets to run when Flame's main thread lets Python in. While Flame is blocked (a modal dialog, a render, or its `HotKeyWaitOff` loop waiting for a key to be released) nothing answers, not even `/status`, although the port still accepts connections. A client must treat "connects but never replies" as "Flame is busy", not "bridge down". `sample <flame pid> 1` shows what the main thread is doing.

**The listen queue must stay large** (`request_queue_size = 128` on `_ReuseAddrHTTPServer`, so both listeners). While Flame holds Python nothing calls `accept()`, so every connection waits in the kernel's queue; with Python's default of 5 a few probes (two connections each) filled it, connecting then timed out, and a busy Flame was reported as `down` (seen on 2027.2 with a modal dialog).

The MCP server does this check itself: `_find_bridge()` connects, then asks `/status` with `PROBE_TIMEOUT` (3 s). Connected but no answer (for a remote bridge, often a stalled TLS handshake) is `busy`, refused is `down`. Every tool call goes through it (a ready bridge is trusted for `READY_CACHE`, 2 s), so a busy Flame fails at once with "Flame is busy … Nothing was sent". `flame_status` returns `state`: `ready`, `busy` (with `silent_seconds`, from `_silent_since`), `down` or `unauthorized` (checked with an authenticated `GET /log`). A local scan reports a silent port as busy, never as "cannot find the bridge".

### Auth

`/execute`, `/log` and `/actions` need `Authorization: Bearer <token>`. The token lives in `~/.config/logik_firestorm/token` (mode 600), created by the bridge on first start and read by the MCP server on every call. Creating it marks a user's first start, which is when Read-only is switched on unless the site config's `read_only_default` is false. There are no CORS headers, and requests with a foreign `Host` header get 403. Keep it that way: `run_python` executes arbitrary code inside Flame.

The remote listener has its own token, `~/.config/logik_firestorm/remote_token`: each listener accepts only its own (`_Handler.remote` selects it), so a copied remote token never opens the local listener. Remote Host values are the machine's host name, short name, FQDN and addresses, plus `remote.hostnames`, each with `:<remote port>`.

### Remote access

Off by default. `remote` in `firestorm_config.json` (`enabled`, `listen`, `port` 9900, `allow_from`, `hostnames`, `allow_read_only_off`) opens `_RemoteHTTPServer` beside the unchanged local listener. `allow_from` takes addresses, networks (CIDR) and machine names; `_allow_networks` looks names up once at start (so a DHCP change needs a Flame restart), leaves out a name that can't be looked up (allowing less), and treats a malformed address as an error. `hostnames` is a different thing: the extra names the Host check accepts. With an empty `allow_from`, or any start failure (openssl, port taken, bad CIDR), it prints why and the local listener carries on.

- **The remote listener starts in its own thread** (`start()` hands `_start_remote` to a thread; `_remote_lock` serialises it with `_stop_remote`). `start()` runs on Flame's main thread, and `socket.getfqdn()` took 5 s on a Rocky workstation (a reverse lookup timing out), which froze Flame's start. `stop()` clears `_server_started` before stopping the remote side, and `_open_remote` checks it, so a start still on its way never opens a listener after stop.
- **Flame runs with umask 0**, so a file created without an explicit mode is world-writable. Set modes explicitly: `read_only` 600, `cert.pem` 644, `key.pem` and tokens 600, folders 700.
- **Refused addresses are printed once each** in Flame's shell (`_RemoteHTTPServer.refused`). The first one met was a stale entry for the client in the workstation's `/etc/hosts`, which resolves before DNS.

- `verify_request` drops addresses outside `allow_from` in the accept loop, before any read. The TLS handshake runs in `_RemoteHandler.setup()`, in the connection's own thread with `_REMOTE_TIMEOUT` (10 s), which then also limits each read. Never move the handshake into the accept loop: one stalled client would block everyone.
- The certificate is self-signed, made once by `_make_tls_cert` with the `openssl` CLI (the only external tool; keep it in that one function) into `~/.config/logik_firestorm/tls/` (dir 700, key 600): RSA 2048, 825 days (Apple's limit), SAN = names and addresses, EKU serverAuth. Delete the folder and restart Flame to make a new one; delete `remote_token` the same way to rotate the token.
- Read-only can always be switched on remotely; switched off only with `allow_read_only_off`. Remote action-log entries carry `client`.
- On start the bridge prints the URL, SHA-256 fingerprint, file paths and the client commands. Never print the token.
- The MCP server: `FIRESTORM_BRIDGE=https://host:9900` skips the local scan; `FIRESTORM_REMOTE_DIR` supplies `remote_token` and `cert.pem`, which is pinned (`SSLContext(PROTOCOL_TLS_CLIENT)` with only that cafile, `check_hostname` off). Neither set: unchanged behaviour. One registration per workstation (`firestorm-<host>`), deliberately not one server switching between hosts: the target stays visible in every tool name.
- Developed on Rocky Linux 9 targets (OpenSSL 3). macOS's `/usr/bin/openssl` is LibreSSL 3.3.6, which also supports `-addext` and gives the same SAN and serverAuth EKU (checked on macOS 26): no fallback needed.
- `_own_names` leaves out loopback addresses and `.arpa` names: on macOS the host name resolves to 127.0.0.1 and ::1, and `getfqdn()` can answer `1.0.0…ip6.arpa`; on Ubuntu the host name maps to 127.0.1.1. None of them belongs in the Host check or the certificate.

### Settings folder

The per-user folder is `CONFIG_DIR`: `$XDG_CONFIG_HOME/logik_firestorm` when that is set and absolute, else `~/.config/logik_firestorm` (in 0.9.0 and earlier it was `~/.logik_firestorm`). `firestorm_bridge.prepare_config_dir()` makes it (700, missing parents 700, an existing `~/.config` left as it is), first moving an old `~/.logik_firestorm` there: a rename, or across devices a copy to `<new>.moving-<pid>` published by rename.

- **The symlink at the old place is made only by the process whose own move succeeded.** A user may delete it on purpose, so nothing ever recreates it, and nothing new may depend on it.
- Both folders present: the new one is used, nothing is merged, a one-line note is printed.
- It runs at bridge start before the token, in the CLI's `install-bridge` and `connect` (the CLI loads the bridge file with importlib, so there is one implementation), and in `install_bridge.sh` and `setup_mcp_client.sh` (both `python3 -c` importing the bridge). The app doesn't migrate; the bridge does at Flame's next start.
- The path rule itself is duplicated in `server._config_dir()` (with a fallback to the old folder) and Swift `BridgeClient.folder`; keep the three in step. The server works out the token and read_only paths on each call; `_remote_dir()` maps a `FIRESTORM_REMOTE_DIR` under the old path to the new folder once the link is gone.
- `setup_mcp_client.sh` remakes a moved venv (`venv --clear`), because its scripts' shebangs name the old path.
- `~/.flame_mcp` (from before the rename) is deleted by `connect`, not migrated.

### Read-only

While `~/.config/logik_firestorm/read_only` exists, `do_POST` refuses every action not in `_READ_ACTIONS` with a 403 before it reaches the work queue, and logs it as "blocked: read-only". The file is the setting: the bridge checks it on each request, `/status` reports it as `read_only`, `POST /read_only` writes or removes it, and the menu bar app writes or removes it directly so the switch works while Flame is busy or closed. `_READ_ACTIONS` is an allowlist, so a new action is blocked in read-only until it is added there. Add only actions that change nothing in the project or on disk. There is deliberately no MCP tool to change the setting.

### Rendering chosen batch nodes

Flame's `render()` has no node argument: it renders every Render and Write File node that isn't bypassed. `render_batch_nodes` sets `bypass` (with `PyAttribute.set_value`) on the nodes not chosen, reads the values back, schedules the render with `flame.schedule_idle_event` so the request returns at once (a Foreground render holds the main thread past the 120 s request limit), and in the scheduled function's `finally` restores every node's original Bypass and appends the result to the action log. Render and Write File nodes are identified by `index:type:pos_x:pos_y`, because Write File nodes are often unnamed and copies of a Render node share its name.

A node's render folder is its `schematic_colour_label`, set with `set_batch_node_folder`, which also sets `schematic_colour`: the colour that label already has on another node in the batch, else the colour of Flame's preset label of that name, else one from `_FOLDER_COLOURS`. The presets are the `Batch` list in `colour_coding.cfg`; `_colour_coding_path` finds it the way Flame does, from `/opt/Autodesk/cfg/sysconfig.cfg` through the `versions` link to the shared sysconfig and its `configuration_files.colour_coding`. Taking a node out clears the label and sets the colour to (0, 0, 0), Flame's "no colour". **Some builds accept only the table's labels:** released 2027.2 on Rocky refuses any other label with "The colour label does not exist in the colour coding table", while other builds took free names. `set_batch_node_folder` tries the label, and on a refusal puts the first node's colour and then its old label back (the colour clears the label) and raises with the preset names; it doesn't check a list in advance. **Set the colour before the label:** setting `schematic_colour` clears `schematic_colour_label` (verified on 2027.2), so the other order leaves the node coloured but unlabelled.

### Render jobs, group switching and parking nodes

Live-tested on Flame 2027.2 (scratch project, 2026-12-22): `render_frames`, `get_render_job`, `park_node` (rename and disconnect), `switch_batch_group` with and without `save_first` (iterate-based, on a group with and without iterations; edits survived a close/open). Not yet run: the trailing-slash path step.

- **`render_frames`** (Write File nodes only): `frames` is an int or `"1001"` / `"1001-1010"`; `version` is required; `folder` is absolute, new, with an existing parent. It sets `media_path`, `version_number` and the range (the range end first when the new start lies past the old end), **reads them back and refuses to render if any differ**, then renders like `render_batch_nodes` and returns a job id. A refused or failed start puts the node back and removes the new folder. `version_number` is the real attribute name (verified on 2027.2).
- **`get_render_job`** (read action) reports state, `files_written` against `expected` (Flame has no progress callback: it counts files in the folder) and, when done, each file's size and md5 (1 MiB chunks, nothing over 1 GiB). Jobs are in memory, the last 50.
- **`_HTTP_ACTIONS`** are answered in the request thread, after the token and read-only checks, and **must never touch the flame module**. They still can't answer while Flame holds Python.
- **One render at a time:** `render_frames` and `render_batch_nodes` refuse, changing nothing, while an earlier render of either kind hasn't ended (`_render_in_progress()`). Two starts in a row would take the first one's Bypass changes as the state to restore.
- **`switch_batch_group`** opens the target; a target open in the background gets `close()` then `open()`, which reloads it from its last save. Nothing tells the bridge whether a group has unsaved changes, so `_may_have_unsaved_changes()` always says yes and a switch needs `discard_changes` or `save_first` (the one place to change if a live check finds a way). `save_first=True` iterates the current group (`flame.batch.iterate()`), reads `len(batch_iterations)` back (a count that didn't grow by one, or can't be read, refuses) and then switches. It answers only the risk for the group being left: **a target open in the background is closed and reloaded from its last save, so it still needs `discard_changes`** (switching between two open groups takes both flags; a target that is not open takes `save_first` alone). The risk check runs before the iterate, so a refusal saves nothing. **Why iterate and not a project save** (checked live on 2027.2): an edit made from Python to an existing node (position, Bypass, name) is not something Flame marks as changed, so neither `_project().commit()` nor the Save Project shortcut writes it, and a close/open reloads the group without it; an iterate, or an event that journals the session (creating a node, a render), does keep it. A mouse edit followed by Ctrl+S is kept, along with everything else in memory. It keeps a person's unsaved in-progress work in the group too and adds an iteration each time, so use it only when no human may have been working there. Only the group being left is saved. Some shortcuts open a modal dialog that blocks Flame and the bridge (`Save Current Batch/BFX Iteration`). It reads `flame.batch.name` back and raises on a mismatch. `batch_iterate` takes an optional `group` and raises if it isn't the current one.
- **`park_node`** never calls `flame.delete`: it disconnects, renames to `purge_<name>` and moves the node to a row past the lowest `pos_y` in use, each step read back and reported separately (`steps` selects a subset). Why: two Flame 2027.2 crashes (15 Dec) followed `node.delete()` on clip nodes, but the same delete ran about 40 times without one that day, so the cause is not known and parking is a precaution, not a fix.

### Graph, node parameters and the lease

Live-tested on 2027.2 (2026-12-22): `get_graph`, `get_node_params` / `set_node_params`, the lease (refusals, `hand_over`, priority boot, `hold`, `restore_context` with `save_first`, audit log) and two subagents sharing one MCP server. Not yet run: a priority boot between real subagents of the main thread, and two separate sessions competing.

- **Connections** (`node.sockets`) hold bare node names, matched exactly (a name with a dot is a name like any other); `get_graph` works out each link's source socket from the source node's own output map, else null. Flame returns the same wrapper object for a node on every read of `batch.nodes` (checked on 2027.2), so the `is` comparisons in `park_node` and `get_graph` hold; recheck on a new Flame.
- **`get_graph`** (read action): every node of the open batch or a named group with sockets and links (`links_known` is false when `node.sockets` isn't in the assumed shape), and parameters only when asked (`attributes` names or a regex `filter`), capped by `max_chars` with a `truncated` flag.
- **`get_node_params` / `set_node_params`** go through a saved node setup: save to a private temp folder (700, removed in a `finally`), plain-text patch of `<name>.params.xml`, load back on the same node, save again and compare. Everything assumed about the file layout is in one `_params_*` block and was checked live on 2027.2: types Toggle, Popup, TextField and single-channel Float only (`Int` is refused); a Float stored without `<Value>` is the plugin default. A key not found exactly once refuses the whole call before anything loads. A failed load is reported with a half-state warning; a `True` from `load_node_setup` is never taken as success. `get_node_params` is a read action (it saves only to the temp folder).
- **The lease** (`acquire_flame`, `release_flame`, `hand_over`, `get_audit_log`; state in bridge memory under `_lease_cond`, which may be held while taking `_work_lock` or `_render_jobs_lock`, never the reverse). The gate sits in `do_POST` after the read-only check and before the work queue and refuses with 409; the drain checks again. With no lease held nothing changes for anyone, and reads are never gated.
  - **Identity** is the `X-Firestorm-Agent` header (regex-checked; malformed is 400). Claude Code doesn't tell an MCP server which subagent made a call, and subagents share the parent's server process (community sources, unchecked by us), so **every tool takes an optional `agent` argument** (added in one place in `server.py` by a wrapper over `mcp.tool`, held in a context variable for that call only, never process-wide). Order: the argument, else `FIRESTORM_AGENT`, else none. One process can acquire under several names. A call without a name while another agent holds the lease is refused with "pass agent='<your name>' on every Firestorm call": subagent briefs must say so. The argument costs about 5,000 tokens of tool schema across all tools (about 1,200 in core mode). `user` is reserved for the hand-over and the dashboard (`release_flame("user")` ends a hand-over). **The person at the dashboard (`user`) may release any lease**, with a button in its status bar while one is held (`/status` shows the holder to token holders only); an agent may release only its own; `get_audit_log` filters with `for_agent`. Agents declare their own class (`standard` / `priority`): honest-error protection, not security.
  - **Boot** (a priority acquire or `hand_over` against a standard holder) happens at the holder's natural break point: no call running or queued, no render still inside `render()`. No forced stop, no cancel. `max_wait` (default 300 s) and `queued_calls` ("reject" default, or "hold" for at most 100 s per call) are the asking agent's. A priority never boots a priority; they queue. A waiter silent for 60 s is dropped so an abandoned boot never fires. Defaults: ttl 600 s (renewed by any call of the holder), hand-over ttl 7200 s.
  - **`restore_context`** is owed once per grant (`restore_due`, cleared by whichever reply reports the grant: a tick may grant between two asks, and that ask then runs the restore). A restore still running when `_CONTEXT_TIMEOUT` ends is reported as `in_progress`, never as "nothing done", and `strict_context` keeps the lease then. It reuses `switch_batch_group` without `discard_changes` and never switches projects. Because `_may_have_unsaved_changes()` always says yes, the restore is refused unless `acquire_flame` is given `save_first=True` (default off), which iterates the group Flame is on before restoring (see `switch_batch_group`: it adds an iteration and keeps a person's unsaved work in that group), and, because the group to go back to is nearly always open in the background, `discard_changes=True` (default off) as well; otherwise it reports why and the lease is still granted.
  - The lease actions are in `_READ_ACTIONS` (they change only bridge memory, so they work in read-only) and in `_HTTP_ACTIONS`. Lease events and every mutating call go into the action log and a 500-entry audit log (no tokens; `run_python` is logged by length and first line).

### Skills

The Skills panel and the `get_skills`, `share_skill` and `sync_skills` actions work on files only: Claude Code's skills in `~/.claude/skills` (`SKILLS_DIR`) of the user running Flame, the account's skills Claude Code keeps in `~/.claude/skills/synced/<account>/` (the folder whose `.bucket-<account>` marker is newest), and the site's shared folder, `skills_folder` in `firestorm_config.json`. `sync_skills` runs at bridge start and from the panel's Refresh: it symlinks each shared skill into `~/.claude/skills`, skips a user's own skill of the same name (a conflict), and removes broken links that pointed into the shared folder. `share_skill` copies a skill's files into the shared folder (`_copy_skill`: plain copies, since metadata can't be set on network volumes), moves the original to `~/.config/logik_firestorm/skills_backup` and leaves a link. Claude Code follows the links and notices new skills without restarting. `get_skills` reports every skill with `flame` set when its `SKILL.md` matches `_FLAME_SKILL` (Flame, Firestorm, Logik, Wiretap, Autodesk, `mcp__firestorm`); the panel shows only those and the shared skills. `get_skills` is a read action; the other two are refused while read-only is on, and the panel's Refresh then just lists.

### API reference and run_python

`introspect` and `search_api` build the API reference from the running `flame` module, so it always matches that Flame's build. **Nothing from Autodesk's documentation is stored in the repository**: the reference is read at runtime, and `mcp_server/flame_api_guide.md` (the `flame_api_guide` tool) is in our own words, each note checked with a test call in a released Flame. Never use material from an unreleased Flame for either.

- **Signatures come from docstrings.** Methods are Boost.Python functions: `inspect.signature` fails on them, and the first docstring line is the signature (`name( (Type)arg1, ...) -> type :`). `_api_split_doc` takes the signature lines out and drops the "C++ signature :" blocks. Some `__doc__` values are property objects, so `_api_doc` returns only strings.
- **Members are read from the class**, never from the object (`_api_members`), so introspecting `flame.batch` evaluates none of its properties. A property's doc is on the class too: `flame.batch.name` gives the value and `PyBatch.name`'s doc.
- **`search_api`'s index** is built once per Flame process (`_api_index_cache`, keyed by version), in memory: walking the module takes milliseconds, so there is no file cache to go stale.
- **Batch node attributes exist only on a node.** `describe_node_type` creates one in the open batch, lists the attributes its class doesn't have, and deletes it with `flame.delete` in a `finally`. It is not a read action.
- **`run_python`** returns `{"ok", "result", "stdout"}`. Output is captured with `redirect_stdout`/`redirect_stderr` (cut at 64 KiB). A failure raises `_CodeError`, whose message carries the error, the frames inside the code (`File "<string>"`) and what was printed; the drain gives it no bridge traceback and logs only its first line. The optional `timeout` is a `sys.settrace` tracer that acts only in frames compiled from `"<string>"` (so it never fires inside `contextlib` or the bridge, which would leave stdout redirected) and raises `_RunTimeout`, a `BaseException`, so the code's own `except Exception` can't swallow it. A bare `except:` still can, and Python then drops the trace function (it does so whenever one raises), so the code runs on; there is no reliable way to re-arm it, so `run_python` reports that case as an error (`fired`). It can't stop one long call into Flame. `SystemExit` is caught with the other errors: let through, it would end `_idle_drain` before it reschedules, and no action would run again. It stays at most `_DISPATCH_TIMEOUT - 5`, or the caller would give up first and the code would carry on unseen.

### Frames and thumbnails

`GET /thumb` returns one frame of a clip as PNG, with what was read (frame, frame count, sizes, `blank`) as JSON in the `X-Frame-Info` header. It doesn't use the Flame API: it runs Flame's own command-line tools on the clip's Wiretap node id, which `browse_library`, `get_clip_info`, `get_media_panel_selection`, `get_reel_group_contents` and `get_desktop_clip_info` report as `node`. `wiretap_get_clip_format` gives the size, aspect and (from its Duration timecode) the frame count; `/opt/Autodesk/io/bin/read_frame -W -H -i` writes the frame scaled, as 8-bit RGB rows from the top (its `-O` flag turns them upside down, and logos can hide that: check against a frame with text), and `_png` wraps them with the standard library. Results are cached in `THUMB_DIR` (`~/Library/Caches/logik_firestorm/thumbs` on macOS, `$XDG_CACHE_HOME` or `~/.cache/logik_firestorm/thumbs` elsewhere; not the settings folder, and an old `thumbs` there is deleted at start) and served from there for 10 minutes before being checked against the clip's format text, which carries its modification time.

- **Wiretap tools lock each other out.** Two at once fail with "Locked by 'IfffsWiretapServ'", and so can Flame's own access. `_run_wiretap` runs them one at a time under `_WIRETAP_LOCK` and retries a lock.
- **`read_frame` always exits 134** (an assertion at shutdown) after writing a whole frame. Judge it by the size of its output.
- **Each tool start costs about a second**, so a frame that isn't cached takes 2 to 3 s.
- **Frames are read as rendered.** Unrendered timeline effects read as black; `blank` says every pixel is zero, and the automatic frame (middle) falls back to frame 0 when it is.
- **The HTTP server is threaded** (`ThreadingHTTPServer`) so frame reads don't hold up other requests. Actions still go through `_work_queue` one at a time.

## Commands

```bash
# Install the bridge into Flame's hooks folder (found from sysconfig; FIRESTORM_HOOKS_DIR overrides)
bash install_bridge.sh

# Build the Python package (the wheel carries the bridge); try it as a user would
uv build
uvx --from dist/logik_firestorm-*.whl logik-firestorm connect

# Acceptance tests (no Flame needed)
uv run pytest

# Syntax check
python3 -c "import ast,sys; [ast.parse(open(f).read()) for f in sys.argv[1:]]" *.py mcp_server/*.py
bash -n install_bridge.sh

# Menu bar app: build, build and copy to /Applications, or zip for another Mac (dist/, not in git)
cd app && ./build.sh
cd app && ./build.sh install
cd app && ./build.sh package

# App checks without clicking anything
"$TMPDIR/LogikFirestorm-build/Logik Firestorm.app/Contents/MacOS/LogikFirestorm" --check
"$TMPDIR/LogikFirestorm-build/Logik Firestorm.app/Contents/MacOS/LogikFirestorm" --screenshots <dir>
FIRESTORM_HOOKS_DIR=<scratch dir> "$TMPDIR/LogikFirestorm-build/Logik Firestorm.app/Contents/MacOS/LogikFirestorm" --install-bridge
```

After deploying, restart Flame to load the new code. Acceptance tests: `uv run pytest` (`tests/acceptance/`, no Flame needed; they also run in CI and gate every release). To try a changed action without restarting, `run_python` can re-`exec` that function's source from `firestorm_bridge.__file__` into `firestorm_bridge.__dict__`; the `@_action` decorator re-registers it.

Users install with `uv tool install git+https://github.com/flamelogik/logik-firestorm` (not on PyPI yet), then `logik-firestorm install-bridge` and `logik-firestorm connect`; from a checkout, `setup_mcp_client.sh` makes `~/.config/logik_firestorm/venv` (`--editable` runs it from the repo) and calls `connect`. It is registered as `firestorm`, so its tools are `mcp__firestorm__*`. Before the rename (2026-11-17) the project was "Flame MCP": registered as `flame`, installed in `~/.flame_mcp`, hooks folder `flame_mcp`. `connect`, `install-bridge`, `install_bridge.sh` and the app's installer remove those.

## Adding or changing an action

An action usually exists in three places; keep them in step:

1. `firestorm_bridge.py`: a handler `_act_<name>(p)` decorated with `@_action("<name>", "<one-line doc>")`, under the matching `# ACTIONS — …` section. `p` is the params dict.
2. `mcp_server/tools_<area>.py`: an `@mcp.tool()` function whose docstring is what the assistant reads, calling `_call("<name>", {...})`.
3. `web/docs.html`: the tool's card, and `web/dashboard.js` if the dashboard uses the action.
4. If the action only reads, add it to `_READ_ACTIONS` in `firestorm_bridge.py`, or it is refused while read-only is on.

The bridge has 136 actions and the MCP server 138 tools. They don't map one to one: `flame_status` is a tool with no action (it reads `/status`), `flame_api_guide` is a tool with no action (it reads `mcp_server/flame_api_guide.md`), `get_clip_frame` is a tool built on `get_clip_info` and `GET /thumb`, and `delete_clip` is an action with no tool, because the `delete_object` tool covers it. Some cards in `web/docs.html` document two related tools together.

## Conventions and gotchas

- **Flame attributes are `PyAttribute` objects**, whose `str()` comes wrapped in single quotes. Use `_s(obj)` to get a plain string and `_safe(obj, "attr")` to read an attribute that may be missing. `_FlameEncoder` applies `_s` to anything JSON can't encode.
- **Flame objects return `None` for attributes they don't have**, so `hasattr` is always true and a wrong method name fails with "'NoneType' object is not callable". Check `dir(obj)` or the method's `__doc__` (which carries the full signature) through `run_python`.
- **Don't trust a `True` from Flame.** Some calls report success without doing anything (`mediahub.archives.set_path`) or `False` after working (`trim_head`). Read the state back.
- **Probe unverified Flame API calls one at a time**, committing the project first. A bad call can crash Flame outright, and a script that batches several hides which one did it.
- **`import flame` goes inside functions**, not at the top of `firestorm_bridge.py`, so the module can be imported and tested outside Flame.
- **Raise `BridgeError` for anything the assistant should read.** `mcp` 2.x replaces the text of any other exception with a bare "Error executing tool <name>"; only `ToolError` (which `BridgeError` subclasses) gets through. `server.py` imports `MCPServer` on 2.x and falls back to `FastMCP` on 1.x.
- **Bridge errors come back as HTTP 500** with `error` and `traceback` in the JSON body. `_call` reads the body before looking at the status; don't put `raise_for_status()` back in front of that.
- **Don't open URLs with `webbrowser` on macOS.** Its AppleScript "open location" launches a closed browser without loading the URL. The hook uses `/usr/bin/open`.
- **Never patch files inside `/opt/Autodesk/flame_*/python`.** An earlier installer overwrote Autodesk's `hook.py` there with sudo, and every Flame update removed the bridge.
- **The execute bit is not tracked automatically.** The repo is on a network volume, so git set `core.fileMode=false`. For a new executable, run `git update-index --chmod=+x <file>` and check with `git ls-files -s`.
- **A TLS refusal must read the request body first.** Answering 401/403/404 to a POST (or a preflight OPTIONS with a body) over TLS and closing with the body unread resets the connection, and the client sees "Server disconnected without sending a response". `_RemoteHandler._respond` drains any unread body, whatever the method (up to 1 MiB); `do_POST` sets `_body_read` when it reads it. Plain HTTP on the local listener didn't show this.
- **The test stand-in's `get_version` is a lambda without `_action_doc`**, so `GET /actions` fails in the acceptance tests; use `/log` to probe auth.
- **Restarting a listener costs up to 0.5 s** (`serve_forever`'s poll interval), which is most of the remote tests' run time.

## Shared hooks folders and several users

- **A studio's hooks folder is often shared** between workstations, so installing a change there reaches every Flame that uses it at its next start. `firestorm_config.json` limits who gets the bridge; don't install into a shared folder without one if the site expects it.
- **Tokens are per user**, in each user's own `~/.config/logik_firestorm/token`. With two users' Flames running on one Mac, the second bridge takes the next port; the MCP server takes the first bridge it finds and will be refused if that is the other user's.
- **Test without touching real settings**: `HOME=<scratch dir> ./setup_mcp_client.sh` and `HOME=<scratch dir> uvx --from dist/*.whl logik-firestorm connect --client cursor` exercise setup without changing the real `~/.config/logik_firestorm` or assistant configs; `install-bridge --hooks-dir <scratch dir>` does the same for the bridge.

## Menu bar app notes

- **Polling must stay quiet and single-file.** The app checks the bridge every 5 s. Its `/execute` calls carry `"log": false` so they stay out of the dashboard's action log, and `BridgeModel.refresh()` never starts a check while one is waiting: when Flame's main thread is busy a call can hang for 120 s, and stacking more behind it would flood the queue.
- **The app is a regular app while a window is open** (Dock, Cmd-Tab, Force Quit, a main menu) and menu bar-only otherwise: `WebWindows` switches the activation policy. Without the main menu, Cmd-Q, Cmd-W and copy/paste do nothing.
- **A window waiting for the bridge loads by itself** when the state becomes ready (`bridgeChanged`), and a loaded page is never replaced by the placeholder.
- **The pages and the bridge can be out of step.** `web/` is read from disk on every request, but Flame keeps the `firestorm_bridge.py` it started with, and the hooks folder is shared. A page change that needs a new action reaches every running Flame at once, before those Flames have the action. The dashboard catches "Unknown action" in the Library Browser and says to restart Flame; do the same for any new dependency.
- **The assistant pane is a real terminal running the real command-line assistant** (`AssistantPane`, SwiftTerm's `LocalProcessTerminalView`): `claude`, `codex`, `gemini` or a custom command, chosen in the menu (`assistantCommand` default; `FIRESTORM_ASSISTANT_CMD` overrides), started through a login shell in `AssistantPane.folder` (default: the home folder). It starts when the dashboard window is first shown, not at app launch. Don't replace it with a headless chat: that loses the interactive permission prompts.
- **The divider is a custom `PaneSplitView`**, 7 points wide with a wider grab area. With `NSSplitView`'s thin style the user could not drag it between the web view and the terminal. `--screenshots <dir> --drag-divider` drags it with mouse events sent to the window and prints the widths before and after; it leaves a saved position behind, so delete the `NSSplitView Subview Frames LogikFirestorm.split2` default afterwards.
- **Test the pane without an assistant** by setting `FIRESTORM_ASSISTANT_CMD` to any shell command; `--screenshots` then writes `assistant.png` and prints the pane's size. `cacheDisplay` draws that image on white, because the terminal's background is a layer colour; to see the true look, capture the app's own window with `screencapture -l <window id>`.
- **The assistant pane belongs in the app, not in the web dashboard.** A page can't start a process, and the bridge inside Flame only answers while Flame is idle.
- **The app bundles the bridge** (`build.sh` copies `firestorm_hook.py`, `firestorm_bridge.py`, `firestorm_config.example.json` and `web/` into `Resources/bridge` with `cp -p`). `BridgeFiles.status()` compares them byte for byte with the hooks folder and uses modification dates only to say which side is newer, so keep the `-p`. A new file in the bridge must be added to `BridgeFiles.names`, `build.sh`, `install_bridge.sh`, `cli.BRIDGE_FILES` and the wheel's force-include in `pyproject.toml`.
- **`/status` reports `build`**, the first 12 hex digits of the SHA-256 of the `firestorm_bridge.py` Flame loaded. The app compares it with the installed file to say when Flame needs a restart. Loading a function into the running bridge by hand does not change it.
- **Installing from the menu has no confirmation dialog**, and reports its result in the menu itself. The first version asked with an `NSAlert`; on the one real attempt nothing was installed, and the user had no way to tell. Check the files on disk rather than taking a click as done.
- **The restart warning must not fire for an old bridge running an old file.** A bridge from before `build` existed reports nothing; `BridgeFiles.restartNeeded` then only warns if the installed file is new enough to contain `BUILD_ID`.
- **Opening the app by hand shows the dashboard** (`AppDelegate`), on launch and on reopen; launching as a login item or with a `--` flag does not. The first build showed nothing on double-click, which read as a failed launch.
- **The menu bar symbol is a link, not a flame.** FlameMonitor already shows a coloured flame there, and two identical icons could not be told apart.
- **Windows are plain AppKit `NSWindow`s**, as in FlameMonitor. SwiftUI's `openWindow` is unreliable from a menu bar-only (`LSUIElement`) app.
- **`WKWebView` needs a `WKUIDelegate`** or the dashboard's `alert()` and `confirm()` silently do nothing. `WebWindows` supplies both.
- **`Info.plist` sets `NSAllowsLocalNetworking`**, because the bridge is plain http on 127.0.0.1.
- **The app needs full Xcode.** Command Line Tools alone lack SwiftUI's macro plugin (`StateMacro` not found), and CLT 27.0's `swift build` fails on any package with "Unknown error parsing property list". With CLT selected, build with `DEVELOPER_DIR=/Applications/Xcode.app/Contents/Developer ./build.sh`.
- **The app ignores `HOME`**: Swift's `expandingTildeInPath` uses the account's home folder, so `HOME=<scratch>` doesn't isolate `--check`.
- **`build.sh` assembles the bundle in `$TMPDIR`**: codesign rejects the file metadata this network volume adds.
- **`--screenshots` renders the views itself** (`cacheDisplay`, `WKWebView.takeSnapshot`), so it needs no screen-recording permission. It is the way to check the UI after a change.
- **The icon** is drawn by `app/Icon/make_icon.swift`; `make_icon.sh` regenerates `Resources/AppIcon.icns`, which is committed.

## Testing without Flame

The HTTP layer, auth and the MCP client can be exercised with a stand-in `flame` module:

```python
import sys, types, threading
fake = types.ModuleType("flame")
fake.schedule_idle_event = lambda fn: threading.Timer(0.05, fn).start()
sys.modules["flame"] = fake
import firestorm_bridge; firestorm_bridge.start()
```

Run it with `HOME` pointed at a scratch folder and `XDG_CONFIG_HOME` unset so it doesn't touch the real token; `start()` also migrates the settings folder. `conftest.py` does this for the whole session, and a CLI test that runs `connect` or `install-bridge` must use the `home` fixture, since both migrate the home folder. `install-bridge --hooks-dir` needs the folder to exist. Actions that only use the standard library (`run_python`, unknown-action errors) work; anything touching the Flame API needs real Flame. To import `mcp_server.server` without the `mcp` package, stub `mcp.server.fastmcp.FastMCP`.

`conftest.py` has a `remote` fixture (the remote listener on 127.0.0.1, configured hostnames `flame01` and `localhost`), `remote_config(fb, entry)` to restart it with another config, `https_call`, and `flame_blocked()`, which holds the stand-in's idle events to imitate a busy main thread. `test_client.py` imitates a silent Flame with a socket that accepts and never answers.

Against real Flame, use a scratch project: many actions create, rename or delete things.

## Releases

The version is in `pyproject.toml`, with notes in `CHANGELOG.md`. Pushing a tag `v<version>` runs `.github/workflows/release.yml`: the menu bar app is built and zipped onto the GitHub release (unsigned: users allow it once in System Settings > Privacy & Security > Open Anyway; right-click > Open no longer works on current macOS), and, once a PyPI project exists and the repository variable `PUBLISH_TO_PYPI` is `true`, the package is published to PyPI with trusted publishing. `ci.yml` runs the acceptance tests, builds the package and builds the app (on `macos-latest`) for every pull request and every push to `main`.
