# Operations

## Terminology

- **Vault** — a registered directory. Each maps to a **bank** (an isolated memory container in Hindsight).
- **Document** — a file synced to Hindsight. Processed into structured facts, not stored verbatim.
- **Reflection** — a pre-computed, LLM-generated synthesis of memories in a directory subtree. Created via `.rr.toml`. Internally called "mental models" in Hindsight.

For deeper details on how Hindsight processes memory, see [Hindsight documentation](https://hindsight.vectorize.io/).

## Environment

```bash
$ uv run agy daemon status

App Daemon           running
- logs: ~/.agy/logs/app-daemon.*

Hindsight Dashboard  running    http://localhost:9090
- logs: ~/.agy/logs/hindsight-dashboard.*

Hindsight            running    http://localhost:9443
- profile: agrasandhany
- logs: ~/.hindsight/profiles/agrasandhany.log
```

Key directories are visible in the output above — explore from there.

## App Logs

All under `~/.agy/logs/` unless configured otherwise.

- **`scheduler.log`** — the main log. Sync activity, background jobs, errors. Look here first.
- **`launcher.log`** — launchd startup. Check when the daemon doesn't start on login.
- **`~/.hindsight/profiles/agrasandhany.log`** — Hindsight's own log. LLM calls, extraction, embedding. Check when documents aren't processing.


## Background Jobs

The daemon runs periodic jobs. See them with `uv run agy job list`:

- **`sync_docs`** / **`sync_reflections`** — push file changes to Hindsight
- **`reprocess_docs`** — retry documents whose extraction failed (every 15 min)
- **`refresh_stale_reflections`** — propagate changes up the reflection hierarchy
- **`maintain_reflections`** — retry empty reflections, refresh those stale >7 days
- **`import_reflections`** — write finalized reflection content back as `.rr.md` files
- **`collect_metrics`** — log LLM usage stats
- **`cleanup_logs`** — remove log files older than 7 days

## Advanced

### Self-healing

The daemon recovers from transient failures without intervention:

- **Failed extractions** — retried every 15 minutes (`reprocess_docs`)
- **Stale reflections** — delta-mode and full-mode reflections rebuild after 7 days (`maintain_reflections`)
- **Cascade propagation** — when a child reflection refreshes, its parent is triggered automatically (`refresh_stale_reflections`)
- **Empty reflections** — reflections that failed their first generation are retried hourly

You can also trigger any job manually: `uv run agy job run <job_name>`

## Troubleshooting

### Daemon won't start

```bash
# Check Hindsight log — it must start first
tail -50 ~/.hindsight/profiles/agrasandhany.log
```

- AWS credentials expired → `aws sso login --profile your-profile`
- Port conflict → `lsof -i :9443`

### Vault not syncing

```bash
uv run agy daemon status    # Is the daemon running?
uv run agy vault list       # Is it paused?
```

### Files not appearing

- Files must be `.md` or `.txt`
- Underscore-prefix or dot-prefix names (`_todo.md`, `.scratch.md`) are excluded
- Dot-prefix directories (`.git/`) are excluded
- `.rr.md` files are excluded (generated output)

### Forcing a full re-sync

If local state drifts from what's in the bank (e.g. after a crash or manual database changes), reconcile rebuilds the mapping and the next sync re-processes everything that's out of date.

```bash
uv run agy sync reconcile --vault notes
uv run agy sync run --vault notes
```

### Documents not extracting / slow

Extraction depends on LLM calls — check Hindsight's log for errors or throttling:

```bash
tail -50 ~/.hindsight/profiles/agrasandhany.log
```

- Failed extractions are retried automatically by the `reprocess_docs` job (every 15 min)
- Large vaults are rate-limited by `doc_sync_batch_limit` in `vault.toml` (default: 10 docs per cycle)
- Check the dashboard to see processing queue and extraction status

### Model download fails (VPN / proxy)

On a VPN or behind a TLS-inspecting proxy, the daemon may fail to fetch models from Hugging Face on first load. Pre-cache them (the script downloads via the OS trust store, so it works where plain `huggingface_hub` fails cert verification), then run offline:

```bash
scripts/cache-hf-model BAAI/bge-small-en-v1.5
scripts/cache-hf-model cross-encoder/ms-marco-MiniLM-L-6-v2
```

Then set `HF_HUB_OFFLINE=1` in your `.env` so the daemon loads from cache and never reaches the network.

### Port conflict

```bash
lsof -i :9443
HINDSIGHT_API_PORT=9444 uv run agy daemon start
```

### launchd not working

```bash
launchctl list | grep com.agrasandhany
cat ~/.agy/logs/launcher.log

# Reinstall (re-bakes env)
uv run agy launchd install
```
