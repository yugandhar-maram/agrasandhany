# Configuration

All configurable knobs — environment variables and per-vault settings.

## Environment Variables

Control where **agy** stores internal state. Precedence: shell env > `.env` file > built-in defaults.

### App

| Variable | Default | Description |
|----------|---------|-------------|
| `AGY_ROOT` | `~/.agy` | Root directory for all internal state (vaults, logs, PIDs) |
| `AGY_LOG_LEVEL` | `INFO` | Log level: DEBUG, INFO, WARNING, ERROR |
| `AGY_ENV_FILE` | _(none)_ | Path to `.env` file (if not in project root) |

### Hindsight

| Variable | Default | Description |
|----------|---------|-------------|
| `HINDSIGHT_API_HOST` | `127.0.0.1` | Hindsight API host |
| `HINDSIGHT_API_PORT` | `9443` | Hindsight API port |
| `HINDSIGHT_DASHBOARD_PORT` | `9090` | Dashboard web UI port |

All `HINDSIGHT_*` env vars are passed through to the embedded Hindsight instance with no additional abstraction. For LLM provider, model selection, embeddings, reranker, worker slots, and concurrency settings, see [Hindsight configuration](https://hindsight.vectorize.io/developer/configuration).

### .env file

With many env vars to manage (especially Hindsight settings), a `.env` file is the recommended way to configure **agy**. It's loaded by both surfaces — the CLI (daemon, sync, launchd) and the MCP server.

Copy `.env.example` to `.env` to get started — it has sensible defaults.

## Vault Configuration (vault.toml)

Optional. Place a `vault.toml` at the vault root to configure the vault (bank configuration, sync control). Without it, safe defaults apply.

```bash
uv run agy vault create-config --vault notes
```

This generates a commented `vault.toml` with all available controls and their purpose.

**`[metadata]` — extra context for extraction.** Add `key = "value"` pairs, passed to the extractor alongside each note. For example, naming who the notes are about:

```toml
[metadata]
user = "alice"
```

This helps the extractor know who "I" refers to.

See also: [Hindsight bank configuration best practices](https://hindsight.vectorize.io/best-practices#bank-configuration).
