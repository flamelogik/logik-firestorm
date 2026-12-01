# Changelog

Notable changes to this project, newest first. Versions follow [semantic versioning](https://semver.org): MAJOR for breaking changes, MINOR for new features, PATCH for fixes.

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
