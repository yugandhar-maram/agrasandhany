# Usage

## Setup

```bash
git clone https://github.com/yugandhar-maram/agrasandhany.git ~/agrasandhany
cd ~/agrasandhany

# Copy and edit to match your setup
cp .env.example .env

# Point to the env file (absolute path — works from any directory)
export AGY_ENV_FILE=~/agrasandhany/.env
```

We recommend keeping an env file and always exporting `AGY_ENV_FILE` when running `agy` commands. Unset means nothing is loaded (no error); set-but-missing fails at startup.

## Start on Login (macOS)

Install as a launchd agent so the daemon starts automatically on login:

```bash
uv run agy launchd install
uv run agy launchd uninstall   # Remove and stop
```

The environment is baked at install time. If you change env vars, re-run `install` — it uninstalls and reinstalls automatically.

## Daemon

Manual control:

```bash
uv run agy daemon start     # Start all services
uv run agy daemon status    # Show what's running
uv run agy daemon stop      # Stop everything
uv run agy daemon restart   # Stop then start
```

If Hindsight fails to start, the command aborts with an error. Dashboard failures are non-critical — a warning is logged and the daemon continues.

### Dashboard

The Hindsight Dashboard is a web UI for browsing documents and mental models. It starts automatically with the daemon if `npx` is available.

To install `npx` (comes with Node.js):

```bash
# macOS
brew install node

# Or via nvm
nvm install --lts
```

Once the daemon is running, open `http://localhost:9090` (or your configured `HINDSIGHT_DASHBOARD_PORT`).

The dashboard is read-only for exploration — use it to visualize what's been synced, check extraction quality, and monitor reflection freshness.

> **Important:**
> Do not modify the bank through the dashboard.
> The filesystem is the source of truth — changes made elsewhere will be overwritten on the next sync.

## Vault

Register a directory as a vault to sync its contents to Hindsight:

```bash
# Register a vault
uv run agy vault add ~/notes --name notes

# Remove a vault (deletes its bank, clears state, unregisters)
uv run agy vault remove notes

# Scaffold a vault.toml with default settings
uv run agy vault create-config --vault notes

# Scaffold a .rr.toml reflection file
uv run agy vault create-reflection --vault notes --dir projects --name overview
```

### Good to know

- **`_prefix` files are excluded** — use underscore-prefixed files (`_todo.md`, `_scratch.md`) to organize without polluting tags.
- **`.rr.md` files are output, not input** — generated reflections written back to the vault for local visibility. Excluded from sync automatically.

## MCP Server

The MCP server gives AI agents access to your memories. Add to your agent's MCP config (e.g. `.claude/settings.json`):

```json
{
  "mcpServers": {
    "agrasandhany": {
      "command": "uv",
      "args": ["run", "--project", "/path/to/agrasandhany", "python", "-m", "agy.mcp"],
      "env": {
        "AGY_ENV_FILE": "/path/to/agrasandhany/.env",
        "AGY_VAULT": "notes"
      }
    }
  }
}
```

> **Tip:** The tools already nudge your agent to search memory when relevant. For an additional boost, add a line to its standing instructions (`CLAUDE.md` for Claude Code, the system prompt elsewhere):

```markdown
`agrasandhany` MCP is my long-term memory. Get oriented to what's in it with `list_memory_scopes`.
Then `search_user_memories` before answering anything about me or my work — don't make me repeat myself.
```

## Troubleshooting

**MCP server / launchd can't find config** — `AGY_ENV_FILE` not set. The MCP server and launchd agent don't run from the project root, so they need an explicit path to `.env`.

**Daemon won't start** — check `uv run agy daemon status` and Hindsight's log.

**Files not appearing** — only `.md` and `.txt` files are synced. Underscore-prefix or dot-prefix names (`_todo.md`, `.scratch.md`), dot-prefix directories (`.git/`), and `.rr.md` files (generated output) are excluded.

For more: [operations](operations.md)
