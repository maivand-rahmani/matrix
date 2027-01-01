# Matrix CLI

The Python package installs both `matrix` and `matrix-alice`. With a source checkout, `python -m matrix_alice` uses the same CLI after installation.

## Use Matrix from any terminal

On Linux and macOS, the repository installer puts `matrix` in `~/.local/bin` for Docker and node installs. It adds that directory to new Bash, Zsh, or Fish sessions when needed. Open a new terminal and run:

```text
matrix --help
matrix runtime status --json
matrix node --help
```

For an existing Docker checkout, run `./install.sh --cli` to install the launcher without restarting the server. Run `./install.sh` if the server still needs a CLI token. The launcher connects to the existing Compose service from any directory. Use `matrix update` to check the checkout and `matrix update --apply` to update and rebuild it.

## Run only a node

On a secondary Linux or macOS machine, use a checkout with Python 3.10+ and run:

```bash
./install.sh --node --foreground --server https://YOUR-MATRIX-SERVER --code PAIRING_CODE
```

Get the pairing code with `matrix node pair` on the main server and approve the device there with `matrix node approve NAME`. The secondary computer runs the Python node directly and needs no Docker. Press `Ctrl+C` to stop it. To start the paired node again, use `matrix node run`. For automatic startup, run the node installer without `--foreground`.

### Use the main Matrix from a node

If you have owner SSH access to the primary machine, tell the node which SSH account should run owner commands:

```bash
matrix node main owner@matrix-main
matrix status
matrix screen today --json
matrix node list --json
```

You can save the same SSH destination during setup with `--main-ssh owner@matrix-main`. Use a host or alias from your SSH configuration. The main machine needs a working `matrix` command for that account. For a native main server, pass its environment file as needed, for example `matrix --env-file /path/on/main/.env runtime status`.

The pairing code registers a worker. SSH authorizes operator commands separately. Worker lifecycle commands such as `node run`, `node status`, and `node allow` work on the local device. Other commands run on the main machine once SSH is configured. Use `matrix --local COMMAND` when you specifically want to run a command on this device.

## Native setup on Linux, macOS, and Windows

With [pipx](https://pipx.pypa.io/) installed, run these from the repository directory to install the command for your user:

```text
pipx install .
pipx ensurepath
```

Open a new terminal after `pipx ensurepath`. You can also use `python -m pip install .` inside a virtual environment and activate that environment whenever you use Matrix. Then run:

```text
matrix onboard ./local-matrix
matrix --env-file ./local-matrix/.env config set OPENCODE_GO_API_KEY
matrix --env-file ./local-matrix/.env doctor
matrix --env-file ./local-matrix/.env runtime start
```

`onboard` initializes the workspace, a native data path, and a random owner CLI token. Existing files are preserved. For other model providers, see `matrix providers` and the provider documentation. `config set` prompts without echoing the value. In scripts supply it on stdin with `--stdin`. Use `config list` to see configured names and `config unset NAME` to remove one. Process environment values take precedence over `--env-file`. Restart the server after changing startup settings.

Open another terminal with the same environment file:

```text
matrix --env-file ./local-matrix/.env runtime status --json
matrix --env-file ./local-matrix/.env chat "What do I have planned today?"
matrix --env-file ./local-matrix/.env runtime stop
```

The live commands connect directly to `127.0.0.1` on the server port. Use `--port` when needed. For an existing installation, configure a dedicated `MATRIX_CLI_TOKEN` on both sides. This is separate from the event and extension API token. When the application is running in Docker, run the live CLI inside the application container, for example `docker compose exec app python -m matrix_alice runtime status --port 8080`. Use the deployment supervisor to manage a supervised process.

## Commands by workflow

| Workflow | Commands |
| --- | --- |
| Install and configure | `onboard`, `init`, `config list/set/unset`, `doctor`, `--version` |
| Start, inspect, and stop | `runtime start/status/stop`, `status`, `screen system`, `logs`, `stats`, `history` |
| Agent conversation | `chat TEXT` or `chat -` for stdin. Send a separate message if Matrix asks for confirmation. Use `chat --cancel` to cancel the current agent turn. |
| OpenCode jobs and sessions | `control run options/prepare/browse/confirm/get/retry/cancel`, `control job show/retry/drop`, `control sessions stop`, `screen work` |
| Goals and planned steps | `goals`, `control goal`, `control step`, `autonomy`, `limits`, `executor` |
| Nodes | `node join/start/run/status` on the device. `node list/pair/approve/grant/revoke/jobs/cancel/remove` on the main server. `node allow/deny` manages the device's own permissions. `nodes` remains available for the management-console commands. |
| Models, providers and usage | `models`, `providers`, `usage`, `control agents`, `control matrix`, `screen agents` |
| Personal tasks, notes, calendar, reminders | `control task`, `control note`, `control calendar`, `control reminder`, `screen today`, `screen plan` |
| Memory, preferences and notifications | `memory`, `control memory/pref/notify/settings`, `screen memory`, `screen settings` |
| Events and extensions | `events`, `publish`, `ext`, `control ext`, `screen server` |
| Watch, weather, and connected speaker | `control watch/weather/speaker`, `screen weather`, `login`, `yandex` |
| Telegram profile linking | `control profile link/unlink` for a configured Telegram owner. Telegram is needed to redeem a Telegram link. |
| Text workflows and exports | `command` reuses the existing jobs, sessions, search, notes, templates, digest, audit, and export commands. Redirect an export to a file with `matrix command export notes json > notes.json`. |
| Updates | `update` checks the current checkout against its upstream. `update --apply` fast-forwards a clean checkout. `update --pip` checks GitHub main and `update --pip --apply` installs the reported revision into the current Python environment. |

Use `matrix control --help` and `matrix control FAMILY --help` to browse the operation catalog. Pass string arguments as `KEY=VALUE` and structured arguments as `--input-json OBJECT`. Use `--input-json -` to pass an object on stdin. Live commands support JSON output and return a nonzero exit code when an operation is refused.

```text
matrix --env-file ./local-matrix/.env control --json task add "text=Review the release"
matrix --env-file ./local-matrix/.env screen --json today
matrix --env-file ./local-matrix/.env node pair --json
matrix --env-file ./local-matrix/.env node approve workstation
matrix --env-file ./local-matrix/.env node jobs
matrix --env-file ./local-matrix/.env control run options
matrix --env-file ./local-matrix/.env control run prepare --input-json -
```

Preparing a job returns a preview. Review it and pass its token to `control run confirm token=TOKEN`. Inspect the resulting job with `control run get id=ID`. Nodes retain their existing pairing, approval, and local permission checks.

For file-based logs, use `runtime start --log-file PATH` and `logs --file PATH --follow`. Service and container logs remain with the supervisor. After an update, restart a native foreground service with `runtime stop` followed by `runtime start`. For a managed installation, use its existing restart or rebuild procedure.

The terminal shares application operations with the Mini App. Telegram and Yandex sign-in, provider credentials, external task execution, and outbound delivery still depend on their respective integrations.
