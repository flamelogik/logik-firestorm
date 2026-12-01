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
| **MCP server** (`mcp_server/`) | Next to your assistant | 124 tools, one of which returns a clip's frame as an image. |
| **Menu bar app** (`app/`) | macOS menu bar | Status, one-click install and connect, and the dashboard in a window with your assistant's terminal beside it. |

**Safety:** it starts in Read-only mode for each new user, so an assistant can look but not change anything until you switch Read-only off. The bridge listens on localhost only and needs a per-user token.

## Compatibility

Only combinations that have actually been tested are marked.

| Flame version | macOS | Rocky Linux | Notes |
|---|---|---|---|
| 2027.2 | ✅ | ❔ | On Linux only the bridge and the browser dashboard are supported; the MCP server and menu bar app are macOS only. |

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

On Linux, Logik Firestorm is the bridge and the browser dashboard, without an assistant. Both use only Python's standard library, but they are untested on Rocky so far: reports are welcome.

```bash
uv tool install git+https://github.com/flamelogik/logik-firestorm
logik-firestorm install-bridge        # or, from a copy of this repo: bash install_bridge.sh
```

Restart Flame, then use **Logik Firestorm > Open Dashboard** in Flame's main menu, which opens it in your default browser.

The dashboard covers browsing, rendering and housekeeping: the library and desktop browsers with thumbnails and a frame viewer, search, clip info, rename and delete, new folders and reels, import, commit, Batch rendering with the render picker and render folders, and the action log (see [The dashboard](#the-dashboard)). The rest of the 124 tools, such as timeline editing, segment effects, building batch setups, exporting and `run_python`, are reached through an assistant. The MCP server is plain Python and may well work on Linux too, but that is untested.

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

Claude Code skills (folders with a `SKILL.md` in `~/.claude/skills`) can be shared between everyone at a site. Set `skills_folder` in `firestorm_config.json` to a folder every workstation mounts at the same path. Each user's bridge links every skill in it into their `~/.claude/skills` when Flame starts and when they press **Refresh** in the dashboard's Skills panel, and removes the link when a shared skill is deleted. The Skills panel lists the shared skills and your own skills about Flame (those whose `SKILL.md` mentions Flame, Firestorm, Logik, Wiretap or Autodesk, or uses the Firestorm tools); other skills aren't shown. **Share** (on hover) moves one of your own skills into the shared folder and leaves a link in its place, keeping the original in `~/.logik_firestorm/skills_backup`. Click a skill's name to copy `/name` for your assistant. To stop sharing a skill, delete its folder from the shared folder. A skill of your own with the same name as a shared one is left alone.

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

- **Small or local models.** 124 tools are more than a small model chooses from reliably. `connect --tools core` registers 32 essential tools instead: browsing, clip info and frames, the desktop, batch rendering, the timeline's structure, import and export.
- **Seeing frames.** `get_clip_frame` returns an image, which only models that accept images can look at.

### Read-only and safety

The tools can rename, delete, overwrite, render and run Python inside Flame (`run_python`, `execute_command`).

- **Read-only starts on.** While it is on, only actions that read are allowed; everything else is refused with a message saying so, and logged as "blocked: read-only". Switch it in the dashboard header or the menu bar app when you want the assistant to make changes. It is per user and survives restarts (it is the file `~/.logik_firestorm/read_only`).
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

The bridge can run arbitrary Python inside Flame, so access is restricted. It listens on `127.0.0.1` only, on the first free port from 9876 to 9890. Everything except `/status` needs a bearer token, created the first time the bridge starts in `~/.logik_firestorm/token` and readable only by you. No CORS headers are sent and preflight requests are refused, so web pages can't call the bridge, and requests with a foreign `Host` header are refused, which blocks DNS rebinding. Each user has their own token, so one person's assistant can't drive another person's Flame. To issue a new token, delete `~/.logik_firestorm/token` and restart Flame.

Only connect assistants you trust to run Python inside Flame, and don't expose the bridge's port beyond the workstation.

## Known issues

- **The bridge only answers while Flame is idle.** During a render, with a dialog open, mid-drag, or while Flame waits for a key to be released after you switch apps, requests wait. Click into Flame. The menu bar app shows this as "Flame isn't answering".
- **Thumbnails take 2 to 3 seconds each the first time** (Flame's frame-reading tools are slow to start), then come from a cache. Frames are read as rendered, so clips with unrendered timeline effects show black.
- **Two users running Flame on one Mac at once:** the second bridge takes the next port, and the MCP server may find the other user's bridge first and be refused.
- `set_mediahub_archives_path` reports success without changing the path; `execute_shortcut` and `set_context_variable` have not been confirmed to work.
- `reformat_clip` can't set ratio, scan mode or frame rate, and `create_marker` can't set a colour.
- The menu bar app isn't signed or notarized (see Installation).
- Rocky Linux is untested.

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
