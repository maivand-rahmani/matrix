# alisa-ai (Matrix Alice)

Read `../../AGENTS.md` (shared rules) first.

## Stack

- Python 3.10+ (stdlib `http.server`, `sqlite3`, `zoneinfo`, `threading`, `unittest`); no web framework or ORM.
- `requests` — runtime dependency for the direct Yandex Quasar client and QR login (`requirements.txt`); optional at import time so unit tests run without it and without network.
- SQLite (WAL) for long-term memory/transcript/summaries, reminders/todos/notes/calendar/named sessions, preferences, metrics and jobs. Yandex session cache is a JSON file.
- Deployment: systemd + Caddy on the old VPS (`deploy/matrix-alice.service`, `deploy/Caddyfile`, `scripts/deploy.sh`); Docker Compose target for the new VPS under `deploy/docker/` (`scripts/provision_new_server.sh`, `scripts/deploy_new.sh`).

## Commands

### Install

```bash
python3 -m pip install -r requirements.txt
# optional QR image for the one-time Yandex login:
python3 -m pip install 'qrcode[pil]'
```

### Run

```bash
PYTHONPATH=src python3 -m matrix_alice serve                 # 127.0.0.1:8080
PYTHONPATH=src python3 -m matrix_alice serve --host 0.0.0.0 --port 8080
python3 app.py                                               # compatibility launcher
PYTHONPATH=src python3 -m matrix_alice --help
PYTHONPATH=src python3 -m matrix_alice stats --days 7
PYTHONPATH=src python3 -m matrix_alice help                  # goals, models, nodes, ext, …
PYTHONPATH=src python3 -m matrix_alice node connect          # guided setup on a secondary computer
PYTHONPATH=src python3 -m matrix_alice yandex devices|command|say
PYTHONPATH=src python3 -m matrix_alice login --out <path> --qr <path>
```

### Test

```bash
./scripts/test.sh
```

### Build / deploy / CI checks

```bash
python3 -m compileall -q src app.py
bash -n scripts/*.sh
./scripts/deploy.sh                                          # old VPS: syntax + tests + upload + restart + smoke + rollback
./scripts/provision_new_server.sh                            # new VPS: one-time idempotent provisioning (no app deploy)
./scripts/deploy_new.sh                                      # new VPS: stage build context + /srv/bin/svc up matrix-alice + smoke
```

### Versioning

The product version is `0.2.2` (not `2.0`). Versions are kept in sync in
`pyproject.toml` and `src/matrix_alice/__init__.py` by `bump-my-version`
(`~/.local/bin/bump-my-version`, config under `[tool.bumpversion]` in
`pyproject.toml`; `allow_dirty = false`, `commit = false`, `tag = false`).

```bash
~/.local/bin/bump-my-version show current_version
~/.local/bin/bump-my-version check                           # every configured file matches
~/.local/bin/bump-my-version bump --dry-run patch            # preview patch|minor|major
~/.local/bin/bump-my-version bump patch                      # update both files, no commit/tag
~/.local/bin/bump-my-version bump --new-version 0.3.0        # set an explicit version
```

Commit the two version files yourself in the same change; never edit only one
of them by hand.

## CLI-first workflow

- Use `matrix` as the normal entry point for inspecting and operating Matrix. Start with `matrix --help` and the relevant command help. Run `matrix help` for management commands such as `models` and `providers`. Use `--json` when the command supports it and output will be consumed by an agent or script. See [the CLI guide](docs/cli.md) for examples and the coverage map.
- On a paired node, run owner commands against the primary instance through the configured SSH destination. Use local `node` commands for enrollment, worker status and device permissions. Keep worker enrollment and owner authentication separate.
- For a new operation, implement the use case in the existing application service, expose it in the CLI in the same change, and verify it through the public CLI entry point before adding a Mini App button, Telegram command, or other adapter. Include usage in command help and update the CLI guide. Preserve the service's authorization, confirmations, audit behavior, and error handling across surfaces.
- Telegram and the terminal call the same application service in-process or via their existing transport. Keep argument parsing and response formatting in each adapter. For older Telegram handlers, extract reusable behavior into a service as you touch the workflow. Do not have the Telegram bot spawn the terminal or make a second copy of the use case.

## Notes and gotchas

- **The agent (`docs/agent.md`):** `core/brain` is the tool loop and the confirmation policy, `services/brain` connects it to Telegram and Alice. Confirmation is decided in code (`core/brain/policy.py`), never by the model. A new tool goes in `services/brain/toolbox/` with the right `access` and `untrusted` flags. Keep the tool set small.
- **No personal data in code:** names, addresses and ids belong in `.env` or `data/workspace/*.md`.
- **Layers and dependency direction:** `core/` is pure logic (no I/O, network, `requests`, `urllib`, HTTP), `integrations/` talks to external systems (HTTP pool, OpenCode/Jev/OpenCode Go, SQLite stores, Yandex, Telegram, system health), `services/` orchestrates state and use cases, `web/` is only HTTP/webhook plumbing. `bootstrap.py` is the only composition root; `cli.py`, `__main__.py` and `app.py` are entry points. Subpackages:
  - `core/{brain,dialogue,agent,text,memory,planning,safety,preferences}`
  - `integrations/{http,llm,storage,yandex,telegram,system,web}`
  - `services/{brain,dialogue,agent,memory,personal,telegram,security,metrics,preferences,watchdog,jobs,notifications}`
  - `web/{http,yandex}`
  - Matrix 0.2 (`docs/matrix2.md`): `core/{ai,autonomy,goals,nodes,extensions}`, `integrations/{mcp,github}`, `services/{ai,config,control,goals,events,runtime,nodes,extensions}`, `node/` (runs on a secondary device). `autonomy_setup.py` and `control_setup.py` are parts of the composition root.
- **Matrix 0.2 rules:** what may run unasked is decided in `core/autonomy` and `core/brain/policy.py`, never by a model; there is no model tool that approves a goal step, enables an extension or registers a device; management actions go in `services/control/console.py` so CLI and Telegram stay equal; keys are only entered on the server.
- **Tests mirror the package layout** (`tests/core/...`, `tests/integrations/...`, `tests/services/...`, `tests/web/...`, `tests/test_config.py`) and use stdlib `unittest`. They must not require network or the `requests` package; the web test binds only a local ephemeral port. Keep tests deterministic.
- **Prompt snapshot:** `tests/core/dialogue/test_prompt_parity.py` compares prompts/constants with `tests/fixtures/prompt_snapshot.json`. Intentional prompt or constant changes require updating the fixture in the same change; never silently rewrite it to hide a regression.
- **Configuration:** every setting lives in `src/matrix_alice/config.py` (`Settings`, `load_settings()`). Services receive `Settings` explicitly; do not read environment variables or paths inside services/core.
- **State and secrets:** never commit `backups/`, `live-state/`, `.env`, `*.sqlite3*`, or anything under `/root/.secrets/`. Secret files: OpenCode password, OpenCode Go API key, Yandex x-token, optional Jev API key, Telegram bot token and chat id. `scripts/deploy.sh` uploads only the env *example*, never `/etc/matrix-alice.env`.
- **Degraded mode:** `bootstrap.py` tolerates SQLite init failure (logs `storage init failed`); memory, preferences, personal data, metrics, jobs and scheduler are disabled, while webhook/direct/agent/Yandex delivery still work. Do not make storage mandatory at import or startup.
- **Safety:** dangerous operations are gated by the deterministic lexical policy (`core/safety/risk.py`) plus Jev `risky` score; the user must confirm. The OpenCode agent itself still runs with broad permissions (`allow *`), so do not bypass or weaken confirmation paths. Debug endpoints `/test`, `/jev`, `/stats` are local-only (they reject forwarding headers) unless `DEBUG_ENDPOINTS_ALLOW_REMOTE=true`.
- **Telegram:** the bridge uses long polling (`getUpdates`). Only one process may poll a bot token — a second poller produces HTTP 409 Conflict. Use a dedicated bot token for the bridge; never log tokens. Only the owner and an explicit allowlist reach the assistant; set `TELEGRAM_OWNER_USER_IDS`.
- **Deployment:** old VPS uses `scripts/deploy.sh` with `deploy/matrix-alice.service` (`EnvironmentFile=-/etc/matrix-alice.env`, logs in `/var/log/matrix-alice.log`). New VPS Docker target stages `deploy/docker/` plus `src/`/`app.py`; on the server manage it with `/srv/bin/svc` (for example `/srv/bin/svc logs matrix-alice`), never raw `docker compose`. Do not deploy or commit unless the task asks for it.
- **Path conventions:** documentation and code references use the subpackage layout (`core/dialogue/prompts.py`, `integrations/llm/opencode.py`, `services/dialogue/conversation.py`, `web/http/handler.py`, etc.), not the historical flat modules.
