# Logik Firestorm

Let AI assistants (Claude, Codex, Gemini, Cursor and others) work in a running Autodesk Flame through MCP, with a browser dashboard and a macOS menu bar app.

**Status:** Maintained
**Acceptance tests:** Simple
**Maintainer:** @BayleyBY

## What it does

A small bridge runs inside Flame and exposes about 120 actions over Flame's Python API: projects, libraries, reels, clips, sequences and segments, Batch nodes and rendering, import and export. It can also read frames from the framestore, so an assistant can see the picture. An MCP server presents those actions as tools to any assistant that speaks the Model Context Protocol, so you can ask in plain language ("import these plates into a new IN folder", "render only the Final Comp nodes in the background") and the assistant does it in the running Flame.

| Part | Runs where | What it does |
|------|------------|--------------|
| **Bridge** (`firestorm_bridge.py`, `firestorm_hook.py`) | Inside Flame | A small HTTP server on localhost exposing Flame's Python API as actions, plus a **Logik Firestorm** menu in Flame. |
| **Dashboard** (`web/`) | Your browser | Library and desktop browsers with thumbnails and a frame viewer, a Batch render picker, a live action log and a Read-only switch. Useful without an assistant too. |
| **MCP server** (`mcp_server/`) | Next to your assistant | 127 tools, one of which returns a clip's frame as an image. |
| **Menu bar app** (`app/`) | macOS menu bar | Status, one-click install and connect, and the dashboard in a window with your assistant's terminal beside it. |

**Safety:** it starts in Read-only mode for each new user, so an assistant can look but not change anything until you switch Read-only off. The bridge listens on localhost only and needs a per-user token.

## Compatibility

Only combinations that have actually been tested are marked.

| Flame version | macOS | Rocky Linux | Notes |
|---|---|---|---|
| 2027.2 | ✅ | ✅ (9.7) | The MCP server has been tested on macOS and Linux (including Ubuntu). The menu bar app is macOS only. |

✅ tested and working · ⚠️ works with issues (see Known issues) · ❌ not working · ❔ untested

The menu bar app needs macOS 14 or later on Apple silicon.

## Installation

You need [uv](https://docs.astral.sh/uv/) (`curl -LsSf https://astral.sh/uv/install.sh | sh`) and, for the assistant part, an AI assistant that supports MCP.

### macOS

**1. Install Logik Firestorm** (once per user; `uv tool upgrade logik-firestorm` updates it later):

```bash
uv tool install git+https://github.com/flamelogik/logik-firestorm
```

This puts a `logik-firestorm` command in `~/.local/bin`. If your shell can't find it, run `uv tool update-shell` and open a new terminal.

**2. Install the bridge** into Flame's Python hooks folder, then restart Flame:

```bash
logik-firestorm install-bridge
```

It finds the hooks folder Flame uses (the `python` folder of the shared folder in Flame's `sysconfig.cfg`, normally `/opt/Autodesk/shared/python`); `--hooks-dir` picks another. Flame's main menu gains **Logik Firestorm**, and the bridge starts when a project loads.

**3. Connect your assistant:**

```bash
logik-firestorm connect                       # lists the assistants it finds, and prints a config snippet
logik-firestorm connect --client claude-code  # or claude-desktop, cursor, vscode, codex, gemini
```

**4. Try it.** With a project open in Flame, ask your assistant *"Which Flame project is open?"*

To run it once without installing, put `uvx --from git+https://github.com/flamelogik/logik-firestorm` in front of `logik-firestorm`.

### The menu bar app (optional)

Download `LogikFirestorm.zip` from the [releases](https://github.com/flamelogik/logik-firestorm/releases), unzip it, and move **Logik Firestorm** to Applications. It is built from this repo by GitHub Actions but isn't signed or notarized by Apple, so macOS blocks it the first time. Try to open it, then go to **System Settings > Privacy & Security** and click **Open Anyway**. Or run `xattr -dr com.apple.quarantine "/Applications/Logik Firestorm.app"` once.

Its menu can do steps 2 and 3 for you: **Install** puts the bridge in the hooks folder, and **Connect tools to…** registers the tools with your assistant.

To build it yourself: `cd app && ./build.sh install` (needs Xcode's command line tools).

### Rocky Linux

On Linux you get the bridge, the browser dashboard and the MCP server; only the menu bar app is macOS only. The bridge and dashboard are tested on Rocky Linux 9.7. The MCP server can also run on another machine and reach Flame through [Remote access](#remote-access).

```bash
uv tool install git+https://github.com/flamelogik/logik-firestorm
logik-firestorm install-bridge        # or, from a copy of this repo: bash install_bridge.sh
```

Restart Flame, then use **Logik Firestorm > Open Dashboard** in Flame's main menu, which opens it in your default browser.

The dashboard covers browsing, rendering and housekeeping: the library and desktop browsers with thumbnails and a frame viewer, search, clip info, rename and delete, new folders and reels, import, commit, Batch rendering with the render picker and render folders, and the action log (see [The dashboard](#the-dashboard)). The rest of the 127 tools, such as timeline editing, segment effects, building batch setups, exporting, `run_python` and an API reference read from the running Flame (`search_api`, `introspect`, `flame_api_guide`), are reached through an assistant. The MCP server has been tested on macOS and Linux (including Ubuntu).

### A shared hooks folder

A hooks folder shared between workstations can limit who gets the bridge, and whether Read-only starts on. Copy `firestorm_config.example.json` to `firestorm_config.json` in the `logik_firestorm` hooks folder:

```json
{
    "hosts": ["flame01", "flame02"],
    "users": ["artist1", "artist2"],
    "read_only_default": true,
    "skills_folder": "/Volumes/shared/firestorm_skills"
}
```

An empty or missing list means any host or any user. The installers never overwrite this file.

### Sharing skills

Claude Code skills (folders with a `SKILL.md` in `~/.claude/skills`) can be shared between everyone at a site. Set `skills_folder` in `firestorm_config.json` to a folder every workstation mounts at the same path. Each user's bridge links every skill in it into their `~/.claude/skills` when Flame starts and when they press **Refresh** in the dashboard's Skills panel, and removes the link when a shared skill is deleted. The Skills panel lists the shared skills and your own skills about Flame (those whose `SKILL.md` mentions Flame, Firestorm, Logik, Wiretap or Autodesk, or uses the Firestorm tools); other skills aren't shown. **Share** (on hover) moves one of your own skills into the shared folder and leaves a link in its place, keeping the original in `~/.config/logik_firestorm/skills_backup`. Click a skill's name to copy `/name` for your assistant. To stop sharing a skill, delete its folder from the shared folder. A skill of your own with the same name as a shared one is left alone.

### Remote access

By default the bridge only listens on `127.0.0.1`, so the assistant has to run on the Flame workstation. To drive Flame from an assistant on another machine, a site can switch on a second listener, for other machines only, in `firestorm_config.json`:

```json
{
    "remote": {
        "enabled": true,
        "listen": "0.0.0.0",
        "port": 9900,
        "allow_from": ["192.168.10.0/24"],
        "hostnames": [],
        "allow_read_only_off": false
    }
}
```

- **`allow_from`** lists the machines allowed to connect, by name, address or network (CIDR), mixed as you like (`["workstation01", "192.168.10.0/24"]`); anything else is dropped before a request is read. It is required: with an empty list the remote listener doesn't start. Names are looked up when Flame starts, so if a machine's address changes (DHCP), restart Flame; a name that can't be looked up is left out, with a warning in Flame's shell.
- **TLS only.** On its first start the bridge makes a self-signed certificate with the `openssl` command, in `~/.config/logik_firestorm/tls/` (`cert.pem`, and `key.pem` readable only by you).
- **Its own token**, in `~/.config/logik_firestorm/remote_token`. The local token doesn't work remotely, and the remote token doesn't work locally.
- **`hostnames`**: the listener answers to the workstation's own host name, full name and addresses. Add any other name you reach it by (an alias in DNS, say).
- **`allow_read_only_off`**: Read-only can always be switched on remotely, but switched off only on the workstation unless this is `true`.
- Remote requests show in the dashboard's action log with the address they came from.

Restart Flame. Its shell then shows the remote address, the certificate's SHA-256 fingerprint and the commands to run on the other machine. Open the port in the workstation's firewall; on Rocky Linux:

```bash
sudo firewall-cmd --permanent --add-port=9900/tcp
sudo firewall-cmd --reload
```

On the machine running the assistant, copy the token and the certificate (here from a workstation called `flame01`) and register the server with both:

```bash
mkdir -p ~/.config/logik_firestorm/remotes/flame01
scp flame01:.config/logik_firestorm/remote_token flame01:.config/logik_firestorm/tls/cert.pem ~/.config/logik_firestorm/remotes/flame01/
chmod 600 ~/.config/logik_firestorm/remotes/flame01/remote_token
openssl x509 -noout -fingerprint -sha256 -in ~/.config/logik_firestorm/remotes/flame01/cert.pem
claude mcp add firestorm-flame01 -e FIRESTORM_BRIDGE=https://flame01:9900 \
    -e FIRESTORM_REMOTE_DIR=~/.config/logik_firestorm/remotes/flame01 -- logik-firestorm
```

Check that the fingerprint matches the one Flame's shell printed. `FIRESTORM_BRIDGE` names the bridge, so the server doesn't look on this machine. `FIRESTORM_REMOTE_DIR` is the folder with `remote_token` and `cert.pem`; the server trusts that certificate and no other, and refuses a bridge presenting anything else. Register one server per workstation. Without these two variables the server works exactly as before, with the bridge on its own machine.

The dashboard works remotely too: open `https://flame01:9900/#token=<the contents of remote_token>`. Import `cert.pem` into the browser's trusted certificates first (in its certificate settings, as an authority), after checking its fingerprint as above. Clicking through the browser's warning instead works, but then nothing checks that you are talking to the workstation, which is what keeps the token safe on the network.

To issue a new remote token, delete `~/.config/logik_firestorm/remote_token` on the workstation and restart Flame (the bridge reads it only when it starts), then copy it again. The local token and local assistants are not affected. To make a new certificate (after renaming the machine, say), delete `~/.config/logik_firestorm/tls/` the same way; it is valid for 825 days.

### The settings folder

Each user's token, Read-only switch and remote access files live in `~/.config/logik_firestorm` (in `$XDG_CONFIG_HOME/logik_firestorm` if that is set; the paths on this page assume it isn't, and Flame's shell prints the real ones). Earlier versions used `~/.logik_firestorm`. The bridge moves that folder when Flame starts, as do `install-bridge`, `connect`, `install_bridge.sh` and `setup_mcp_client.sh`, and leaves a link at the old place, so registrations that name it, such as `FIRESTORM_REMOTE_DIR=~/.logik_firestorm/remotes/flame01`, keep working. Once you have run `connect` (or `setup_mcp_client.sh`) again and updated any `FIRESTORM_REMOTE_DIR`, you can delete the link; it is not made again. If both folders exist, nothing is merged: the new one is used, and the old one is left for you to delete.

The folder is the same on macOS, on purpose: one path on every platform, no space in it for the shell commands on this page, and it is what command-line tools commonly use there. The frame cache is not settings, so it goes to each platform's cache folder: `~/Library/Caches/logik_firestorm` on macOS, `~/.cache/logik_firestorm` (or `$XDG_CACHE_HOME`) on Linux. A frame cache left in the settings folder by an earlier version is deleted when Flame starts.

### Upgrading from Flame MCP

Logik Firestorm was previously called Flame MCP, with a menu bar app called Flame Bridge. `install-bridge` (and `install_bridge.sh`, and the app's **Install**) removes the old `flame_mcp` hooks folder; `connect` removes the old `flame` registration and `~/.flame_mcp`. Restart Flame afterwards.

## Usage

### Choosing an assistant

Any MCP client can use Logik Firestorm. `connect` knows these:

| Assistant | `--client` | Where it is registered |
|-----------|------------|------------------------|
| Claude Code | `claude-code` | `claude mcp add` (`--scope user`, or `local` for one folder) |
| Claude Desktop | `claude-desktop` | `claude_desktop_config.json` (restart Claude Desktop) |
| Cursor | `cursor` | `~/.cursor/mcp.json` |
| VS Code | `vscode` | `code --add-mcp` |
| Codex CLI | `codex` | `~/.codex/config.toml` |
| Gemini CLI | `gemini` | `~/.gemini/settings.json` |

For anything else, add the snippet `connect` prints to that assistant's MCP configuration. It is registered under the name `firestorm`, and a config file is backed up (`.bak`) before it is changed.

- **Small or local models.** 127 tools are more than a small model chooses from reliably. `connect --tools core` registers 32 essential tools instead: browsing, clip info and frames, the desktop, batch rendering, the timeline's structure, import and export.
- **Seeing frames.** `get_clip_frame` returns an image, which only models that accept images can look at.

### Read-only and safety

The tools can rename, delete, overwrite, render and run Python inside Flame (`run_python`, `execute_command`).

- **Read-only starts on.** While it is on, only actions that read are allowed; everything else is refused with a message saying so, and logged as "blocked: read-only". Switch it in the dashboard header or the menu bar app when you want the assistant to make changes. It is per user and survives restarts (it is the file `~/.config/logik_firestorm/read_only`).
- **Commit the project** before asking for anything destructive.
- Assistants are told never to switch Read-only off themselves. It guards against mistakes, not against someone determined: an assistant with shell access could delete the file.

### The dashboard

Open it from **Logik Firestorm > Open Dashboard** in Flame, or from the menu bar app. It is a live window onto the open project, and the place to watch what your assistant does.

- **Header.** Search (⌘K) finds clips, reels and folders anywhere in the project. **Tools Reference** lists every tool with example prompts. The **Read-only** switch, and a green dot while the bridge answers.
- **Project (top left).** The open project's name, workspace, desktop and folders.
- **Batch Groups (left).** Every batch group, with **Open** and **Render All**; **Refresh** picks up groups added in Flame. Click a group's name to choose what to render: its Render and Write File nodes are listed by name, ticked unless bypassed in Flame. Tick the ones you want, pick **Foreground**, **Background Reactor** or **Burn**, and press **Render**. The bridge bypasses the unticked nodes for that render and restores every node's Bypass afterwards.
- **Render folders.** Sort nodes into folders such as "Pre Comp" or "Final Comp": tick them, choose a folder, and press **Move ticked**. The folders offered are the colour labels already used in the batch and Flame's preset Batch colour labels (`colour_coding.cfg`). A folder is stored as the nodes' colour label in Flame and colours them, so it shows in the schematic and is saved with the batch. Each folder can be folded away, ticked as a whole, or rendered on its own with **Render folder**.
- **Action Log (bottom left).** Every action sent to Flame, with its time, result and duration. Drag the bar above it to resize.
- **Desktop Browser (top right).** Reel groups and their reels, with thumbnails of their clips and sequences.
- **Library Browser (bottom right).** A tree like a Finder list view: click a library, folder, reel group or reel to unfold it, Option-click to unfold everything below. Clips and sequences show a thumbnail of their middle frame. Right-click a clip for **View Frames** (the frame large, with a slider), Get Info, Copy Clip Name or File Path, Reveal in Finder, Rename and Delete.
- **Toolbar (bottom).** **Import** (⌘I), **Commit**, **Refresh All**, and a line to send a message to Flame's message bar.

The browsers are snapshots: after you change something in Flame, press **Refresh** on that panel.

### The menu bar app

The link icon is green when the app can talk to Flame, orange when the bridge is there but something is wrong (Flame busy, or a token problem), grey when no bridge is running, and a lock while Read-only is on.

- **Install / Update** keeps the bridge in the hooks folder in step with the app's own copy; **Change…** picks another hooks folder. Flame loads the bridge at startup, so after an update the menu says to restart Flame.
- **Assistant** picks what runs in the pane beside the dashboard (Claude Code, Codex CLI, Gemini CLI or none) and the folder it starts in. **Connect tools to…** registers the tools with an assistant.
- In the dashboard window, drag the divider between the dashboard and the assistant; **View > Hide Assistant** (⌘J) and **View > Restart Assistant** (⇧⌘R).

### Things to ask

- "Create folders IN, OUT and WIP in the Default Library, and import everything from this path into IN."
- "List every clip in the PLATES reel with its resolution and colour space."
- "Look at the clip I have selected. Is the slate text spelled right?"
- "Put the two Write File nodes in a Final Comp folder and render just that folder in the background."

### Security

The bridge can run arbitrary Python inside Flame, so access is restricted. It listens on `127.0.0.1` only, on the first free port from 9876 to 9890. Everything except `/status` needs a bearer token, created the first time the bridge starts in `~/.config/logik_firestorm/token` and readable only by you. No CORS headers are sent and preflight requests are refused, so web pages can't call the bridge, and requests with a foreign `Host` header are refused, which blocks DNS rebinding. Each user has their own token, so one person's assistant can't drive another person's Flame. To issue a new token, delete `~/.config/logik_firestorm/token` and restart Flame.

[Remote access](#remote-access) is off unless a site switches it on. It is a second listener, TLS only, open only to the addresses in `remote.allow_from`, with its own token (`~/.config/logik_firestorm/remote_token`) that works only there and a self-signed certificate the MCP server pins; it answers only to the workstation's own names, and by default Read-only can't be switched off through it. `/status` answers there without a token, as it does locally, but only behind the address check and TLS.

Only connect assistants you trust to run Python inside Flame. Don't expose the local port beyond the workstation, and keep `allow_from` to the machines that need it.

## Known issues

- **The bridge only answers while Flame is idle.** During a render, with a dialog open, mid-drag, or while Flame waits for a key to be released after you switch apps, nothing in Flame can reply. Click into Flame. The menu bar app shows this as "Flame isn't answering". The MCP server checks first: a tool call to a busy Flame fails within a few seconds with "Flame is busy … Nothing was sent", and `flame_status` reports `state` as `ready`, `busy` (with how long it has been silent), `down` or `unauthorized` (the token was refused). An action still waiting when the bridge gives up (after 120 s) is never run later; the action log shows it as "expired, not run".
- **Thumbnails take 2 to 3 seconds each the first time** (Flame's frame-reading tools are slow to start), then come from a cache. Frames are read as rendered, so clips with unrendered timeline effects show black.
- **Two users running Flame on one Mac at once:** the second bridge takes the next port, and the MCP server may find the other user's bridge first and be refused.
- `set_mediahub_archives_path` reports success without changing the path; `execute_shortcut` and `set_context_variable` have not been confirmed to work.
- `reformat_clip` can't set ratio, scan mode or frame rate, and `create_marker` can't set a colour.
- The menu bar app isn't signed or notarized (see Installation).

## Contributing

Bug reports, testing on other Flame versions, and pull requests are welcome. See the Logik [contributing guide](https://github.com/flamelogik/.github/blob/main/CONTRIBUTING.md). `CLAUDE.md` describes how the parts fit together, and the Flame API's gotchas found so far.

- **Working from a copy:** `bash install_bridge.sh` installs the bridge from the repo, and `./setup_mcp_client.sh --editable` sets up the server to run from it (registering with Claude Code unless given `--client`). Restart Flame to load bridge changes; dashboard pages reload in the browser.
- **Adding a tool:** a handler with `@_action` in `firestorm_bridge.py` (add it to `_READ_ACTIONS` if it only reads), an `@mcp.tool()` function in `mcp_server/tools_<area>.py`, and a card in `web/docs.html`.
- **Try Flame API calls on a scratch project, one at a time.** A bad call can crash Flame.
- **Acceptance tests** (`tests/acceptance/`, pytest) run without Flame, on a GitHub runner, before every release. Run them with `uv run pytest`. They cover the bridge's HTTP layer, token and Read-only mode with a stand-in Flame, the hook's host and user rules, `connect` and `install-bridge` in temporary folders, and the server's tool sets. Note in each pull request what you tested by hand in Flame (version, OS, what you checked).

## Credits and provenance

The original concept and design are courtesy of Christopher Noellert. The code was written for this project by @BayleyBY, developed with the help of Claude Code; nothing is ported or adapted from other projects. Frames are read with Flame's own command-line tools (`read_frame`, Wiretap) as installed with Flame; nothing from Autodesk is included in this repo.

## License

[MIT](LICENSE). Part of the [Logik](https://github.com/flamelogik) community tools.

Components used at runtime that have their own licence:

| Component | Used by | License | Commercial use |
|---|---|---|---|
| [mcp](https://github.com/modelcontextprotocol/python-sdk) | MCP server | MIT | Allowed |
| [httpx](https://github.com/encode/httpx) | MCP server | BSD-3-Clause | Allowed |
| Their dependencies (pydantic, anyio, starlette, uvicorn, rich, click, cryptography, certifi and others) | MCP server | MIT, BSD-3-Clause, Apache-2.0, ISC, PSF-2.0, MPL-2.0 (certifi) | Allowed |
| [SwiftTerm](https://github.com/migueldeicaza/SwiftTerm) | Menu bar app | MIT | Allowed |

The bridge and dashboard use only Python's standard library and Flame. No models or model files are used.
