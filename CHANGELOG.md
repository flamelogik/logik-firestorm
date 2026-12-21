# Changelog

Notable changes to this project, newest first. Versions follow [semantic versioning](https://semver.org): MAJOR for breaking changes, MINOR for new features, PATCH for fixes.

## Unreleased

- API reference from the running Flame: `introspect` now returns each object's kind, signature and docstring, and each member's signature and one-line summary, and the new `search_api` searches every name, signature and docstring in the `flame` module. Both read the Flame they are talking to, so they match its version exactly, and both work while Read-only is on.
- `describe_node_type` lists a batch node type's attributes, default values and sockets (they exist only on a node, so it creates one in the open batch and deletes it again).
- `flame_api_guide`: practical notes on traps in Flame's Python API that its docstrings don't mention, served by the MCP server itself, so it works while Flame is busy.
- Fix: on a Flame that takes only the colour coding table's labels (2027.2 on Linux), a render folder with any other name left the nodes coloured but not in the folder. The node's colour and its previous folder are now put back, and the error names the labels that Flame accepts.
- Fix: `sys.exit()` in `run_python` stopped the bridge from running any further action until Flame restarted. It is now reported as an error.
- Fix: a busy Flame was reported as down after a few tool calls. While Flame holds Python nothing accepts connections, and the listeners' queue (Python's default of 5) filled up, so connecting timed out. Both listeners now queue 128.
- `run_python` returns what the code printed (`stdout`) and `ok`, takes an optional `timeout` (stops loops in the code, at most 115 s; code that catches it with a bare `except:` is reported, not stopped), and on an error says the line in the code and what was printed before it, instead of the bridge's own traceback.
- The per-user folder (token, Read-only switch, remote access files, skills backup and the `setup_mcp_client.sh` environment) moves from `~/.logik_firestorm` to `~/.config/logik_firestorm` (`$XDG_CONFIG_HOME/logik_firestorm` if that is set). The bridge moves it at Flame's start, as do `install-bridge`, `connect` and both install scripts, and leaves a link at the old place so existing registrations keep working; the link may be deleted and is never made again. If both folders exist the new one is used and nothing is merged. The MCP server and the menu bar app read the old folder while it is the only one. The same folder is used on macOS.
- The frame cache moves to the platform's cache folder: `~/Library/Caches/logik_firestorm/thumbs` on macOS, `~/.cache/logik_firestorm/thumbs` (or `$XDG_CACHE_HOME`) on Linux. The old cache in the settings folder is deleted at Flame's start.
- Remote access: with `remote` in `firestorm_config.json`, the bridge opens a second listener for other machines, TLS only (a self-signed certificate made with `openssl` on first start), open only to the machines in `remote.allow_from` (names, addresses or networks), with its own token in `~/.config/logik_firestorm/remote_token`. Read-only can't be switched off through it unless `remote.allow_read_only_off` is set. Remote requests show the client's address in the action log. The local listener's address, port and auth are unchanged; it does gain the busy and expired-action changes below, which apply to every caller.
- The MCP server reaches a remote bridge with `FIRESTORM_BRIDGE` (its URL) and `FIRESTORM_REMOTE_DIR` (the folder with the copied `remote_token` and `cert.pem`; only that certificate is trusted).
- Busy Flame: tool calls fail within a few seconds with "Flame is busy … Nothing was sent" instead of waiting two minutes, and `flame_status` reports `state` (`ready`, `busy` with how long it has been silent, `down`, `unauthorized`). A bridge that takes connections but doesn't answer is no longer reported as missing.
- The remote listener starts beside Flame's start-up, not in its way (a slow reverse DNS lookup froze Flame's start for 5 s), prints each refused address once in Flame's shell, and its files (and the Read-only file) get explicit permissions, since Flame runs with umask 0.
- `/status` reports the action Flame is running for the bridge, for how long, and how many are queued.
- Fix: an action whose request had already timed out could still run later, when Flame became free. It is now skipped and logged as "expired, not run". The MCP server waits 130 s, longer than the bridge's 120 s, so the bridge always answers first.

## 0.9.0 — first public release

- Logik Firestorm: a bridge inside Autodesk Flame with 123 actions, an MCP server with 124 tools for AI assistants, a browser dashboard, and a macOS menu bar app.
- Works with any MCP client: `logik-firestorm connect` registers it with Claude Code, Claude Desktop, Cursor, VS Code, Codex CLI or Gemini CLI, and prints a config snippet for anything else. `--tools core` offers 32 essential tools for small or local models.
- Installed with `uv tool install git+https://github.com/flamelogik/logik-firestorm`. `logik-firestorm install-bridge` installs the bridge into the hooks folder Flame uses, found from its sysconfig.
- Read-only starts on for each new user; a site can change that, and limit hosts and users, in `firestorm_config.json`.
- Dashboard: library and desktop browsers with thumbnails and a frame viewer, batch render picker with render folders taken from Flame's colour labels, action log, Read-only switch.
- Skills: a Skills panel in the dashboard (between Batch Groups and the Action Log, with its own dividers) lists the site's shared skills and your Claude Code skills about Flame. With `skills_folder` in `firestorm_config.json`, shared skills are linked into every user's `~/.claude/skills`, and **Share** moves one of yours into the shared folder. New tools `get_skills`, `share_skill` and `sync_skills`.
- Linux: the bridge and the browser dashboard. The MCP server and the menu bar app are supported on macOS.
- Acceptance tests (pytest, run before every release) for the bridge's HTTP layer and Read-only mode, the hook's host and user rules, `connect`, `install-bridge` and the server's tool sets.
- Previously "Flame MCP": the installers remove the old install.
