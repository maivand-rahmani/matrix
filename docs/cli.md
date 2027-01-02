# Matrix CLI

The Python package installs both `matrix` and `matrix-alice`. With a source checkout, `python -m matrix_alice` uses the same CLI after installation.

## Use Matrix from any terminal

On Linux and macOS, the repository installer puts `matrix` in `~/.local/bin` for Docker and node installs. It adds that directory to new Bash, Zsh, or Fish sessions when needed. Open a new terminal and run:

```text
matrix --help
matrix runtime status --json
matrix node --help
```

For an existing Docker checkout, run `./install.sh --cli` to install the launcher without restarting the server. Run `./install.sh` if the server still needs a CLI token. The launcher connects to the existing Compose service from any directory.

## Everyday commands

```text
matrix tasks                        # the list
matrix task add Buy milk            # no quotes or field names needed
matrix task done 3
matrix note add Wifi is on the fridge
matrix remind завтра в 9 позвонить
matrix today                        # also: plan, weather, calendar
matrix chat                         # a conversation; or: matrix chat what is on today
matrix start                        # run the server; matrix stop stops it
matrix update                       # this computer
matrix update main                  # the main server
matrix update auto on               # keep this computer updated by itself
matrix update main auto on          # keep the main server updated by itself
```

A command given without an action shows something useful: `matrix node` and `matrix runtime` show the status, `matrix screen` shows today, `matrix config` lists the setting names, `matrix yandex` lists the speakers. `task`, `note`, `reminder`, `calendar`, `weather`, `speaker`, `watch`, `job`, `notify` and `settings` are short for `control FAMILY`. `matrix help COMMAND` is the same as `matrix COMMAND --help`, and `--local` and `--env-file` may go anywhere on the line.

## Update

`matrix update` needs no arguments. It finds the folder Matrix runs from, gets the new code and restarts what runs it:

| This computer | What `update` does |
| --- | --- |
| Node or source checkout | Fast-forwards the checkout and restarts the background node that uses it. |
| Docker checkout (`./install.sh`) | Pulls and rebuilds the container. |
| Server in `/srv/services/matrix-alice` or `/opt/matrix-alice` | Downloads `main`, tests it, deploys it with the repository's deploy script and restores the previous version if that fails. |
| pip or pipx | Installs the latest `main` into the same Python. |

`matrix update main` (or `remote`) does the same on the main server. From a node it connects over the SSH destination set with `node main`, asking for it once if it is missing, and sends its own update script, so a server with older code can be updated too. A server that is not a Git checkout needs root or `sudo`.

`matrix update --check` and `matrix update main --check` only report. Add `--json` for scripts. `--force` redeploys when nothing changed, and `--skip-tests` skips the tests before a copied deployment. If the server keeps Matrix somewhere unusual, set `MATRIX_DIR` to that folder.

## Automatic updates

Turn them on once on each computer that should update itself:

```bash
matrix update auto on
```

```bash
matrix update main auto on
```

The first is for this computer, the second for the main server (sent over SSH). Every 15 minutes the updater then looks for a new version on `main` and:

1. waits until GitHub's tests for that commit have all passed;
2. installs it: the node's checkout, or the server the way `matrix update` would (Docker Compose, systemd checkout, `/srv` or `/opt` copy);
3. checks that it works: the code compiles, the program starts, the node stays up, the server answers its health check;
4. goes back to the previous version if any of that fails, and does not try that commit again.

It runs on a systemd timer, a launchd agent or cron, whichever the computer has. Anything merged into `main` with passing tests is therefore live on its own, on both machines.

- `matrix update auto status` shows whether it is on and what the last check did; `auto run` does one check now; `auto off` stops it. Put `main` before `auto` for the server.
- Telegram tells you when a Docker or `/srv` server was updated or rolled back, and when a node or server needs you (local changes, a version given up). Other server layouts only write it to the updater's log.
- Local changes in a checkout are never overwritten: the update waits and says so.
- A server that is copied rather than cloned (`/srv`, `/opt`) follows `main`, so a branch deployed there by hand is replaced at the next check. It needs root or passwordless `sudo`.
- Automatic updates run on Linux and macOS. On Windows use `matrix update`.

## Run only a node

Install Matrix and run `matrix node connect` on the secondary computer. From a Linux or macOS checkout with Python 3.10+, `./install.sh --node` installs the launcher and opens the same wizard.

The wizard explains how to get a one-time code. On the main Matrix, run one of these:

```bash
matrix node pair
matrix node pair --invite https://YOUR-MATRIX-SERVER
```

Paste the invitation into the wizard to supply both the address and the code. If you enter the code by itself, the wizard asks for the server address. The address must be reachable from the node. Approve the resulting device on the main server with the `matrix node approve NAME` command the wizard prints.

The secondary computer runs the Python worker directly without Docker. Press `Ctrl+C` to stop it. Run `matrix node connect` again to start a paired node. Use `matrix node connect --join-only` to enroll without starting the worker.

To keep a paired node running without a terminal, run `matrix node run --background` (systemd user service on Linux, launchd agent on macOS). Stop it with `matrix node run --stop`. `matrix update` restarts the background service after pulling new code.

For unattended pairing, use `matrix node join --server URL --code CODE`. To install a background service in the same step, use `./install.sh --node --server URL --code CODE`.

### Use the main Matrix from a node

If you have owner SSH access to the primary machine, tell the node which SSH account should run owner commands:

```bash
matrix node main owner@matrix-main
matrix update main
matrix status
matrix screen today --json
matrix node list --json
```

To offer the SSH destination during guided setup, create the invitation with `matrix node pair --invite URL --ssh owner@matrix-main`. The wizard asks before saving it. The unattended installer also accepts `--main-ssh owner@matrix-main`. Use a host or alias from your SSH configuration. The main machine needs a working `matrix` command for that account. For a native main server, pass its environment file as needed, for example `matrix --env-file /path/on/main/.env runtime status`.

The pairing code registers a worker. SSH authorizes operator commands separately. Worker lifecycle commands such as `node run`, `node status`, and `node allow` work on the local device, as do `update`, `init`, `serve` and `runtime start`. Other commands run on the main machine once SSH is configured; on a terminal, Matrix asks for the destination the first time. Use `matrix --local COMMAND` when you specifically want to run a command on this device.

On macOS and Linux, forwarded commands share one SSH connection: after the first command, the next ones skip the login. The connection closes two minutes after the last command. While it is open, another program running as you can use it without logging in again; set `MATRIX_SSH_REUSE=0` if you want a fresh login every time, for example to confirm each one on a security key.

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

From a checkout, or on a server with a readable `/etc/matrix-alice.env`, commands read those settings by themselves, so `--env-file` is only needed for other folders such as the one above. The live commands connect directly to `127.0.0.1` on the server port. Use `--port` when needed. For an existing installation, configure a dedicated `MATRIX_CLI_TOKEN` on both sides. This is separate from the event and extension API token. When the application is running in Docker, run the live CLI inside the application container, for example `docker compose exec app python -m matrix_alice runtime status --port 8080`. Use the deployment supervisor to manage a supervised process.

## Commands by workflow

| Workflow | Commands |
| --- | --- |
| Install and configure | `onboard`, `init`, `config list/set/unset`, `doctor`, `--version` |
| Start, inspect, and stop | `runtime start/status/stop`, `status`, `screen system`, `logs`, `stats`, `history` |
| Agent conversation | `chat TEXT` or `chat -` for stdin. Send a separate message if Matrix asks for confirmation. Use `chat --cancel` to cancel the current agent turn or `chat --new` to start a fresh conversation. |
| OpenCode jobs and sessions | `control run options/prepare/browse/confirm/get/retry/cancel`, `control job show/retry/drop`, `control sessions stop`, `screen work` |
| Goals and planned steps | `goals`, `control goal`, `control step`, `autonomy`, `limits`, `executor` |
| Nodes | `node connect/join/start/run/status` on the device. `node list/pair/approve/grant/revoke/jobs/cancel/remove` on the main server. `node allow/deny` manages the device's own permissions. `nodes` remains available for the management-console commands. |
| Models, providers and usage | `models`, `providers`, `usage`, `control agents`, `control matrix`, `screen agents` |
| Personal tasks, notes, calendar, reminders | `control task`, `control note`, `control calendar`, `control reminder`, `screen today`, `screen plan` |
| Memory, preferences and notifications | `memory`, `control memory/pref/notify/settings`, `screen memory`, `screen settings` |
| Events and extensions | `events`, `publish`, `ext`, `control ext`, `screen server` |
| Watch, weather, and connected speaker | `control watch/weather/speaker`, `screen weather`, `login`, `yandex` |
| Telegram profile linking | `control profile link/unlink` for a configured Telegram owner. Telegram is needed to redeem a Telegram link. |
| Text workflows and exports | `command` reuses the existing jobs, sessions, search, notes, templates, digest, audit, and export commands. Redirect an export to a file with `matrix command export notes json > notes.json`. |
| Updates | `update` updates this computer and `update main` the main server; `--check` only reports. `--repo FOLDER` and `--pip` choose what to update on this computer. See [Update](#update). |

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

`matrix logs` (`-f` to follow, `-n 100` for more lines) reads the log file, and where there is none it asks Docker or systemd. To log to a file, use `runtime start --log-file PATH` and `logs --file PATH -f`. After an update, restart a native foreground service with `runtime stop` followed by `runtime start`. For a managed installation, use its existing restart or rebuild procedure.

The terminal shares application operations with the Mini App. Telegram and Yandex sign-in, provider credentials, external task execution, and outbound delivery still depend on their respective integrations.

## Finding commands and reading the output

- `matrix --help` lists the commands grouped by purpose. `matrix <command> --help` shows one of them, including the management commands (`matrix goals --help`).
- `matrix control FAMILY ACTION --help` names the `KEY=VALUE` fields an action takes.
- A mistyped command gets a "did you mean" suggestion. Errors print `error:` and, where there is a next step, `try:`. Both go to stderr. An unexpected failure is one line too; set `MATRIX_DEBUG=1` to see the traceback.
- Answers are readable text. Scripts and agents should pass `--json` where a command has it, because the readable layout can change.
- Colour is used only on a terminal. Piped output has none, and `NO_COLOR` turns it off.
- Bare `matrix` shows the help on a terminal and still starts the server when stdin or stdout is not one. Use `matrix serve` in services and scripts.

## For agents and maintainers

Operate a running Matrix through the CLI. Start with `matrix --help`, or run `matrix help` for management commands such as `models` and `providers`. Pass `--json` when available and check the exit code. Use `matrix runtime status --json` and `matrix screen system --json` for system state, `matrix models roles` for effective model assignments, `matrix providers` for provider readiness, and `matrix models list PROVIDER` for the provider catalog. Use the commands in the table for changes and honor any confirmation the application returns. A paired node routes owner commands through its configured main SSH destination.

When adding a capability, put the behavior in the application service, expose the CLI command and test it through the normal entry point. Then have Telegram, the Mini App, and other surfaces call that same use case. Keep transport-specific inputs and output formatting in their adapters. Existing shared boundaries include the management console in `services/control/console.py` and the owner operations in `services/miniapp/operations.py`. Gradually extract service logic from older Telegram handlers when changing those workflows. The bot does not need to launch a shell or parse terminal output.

### Coverage and integration boundaries

The command table covers runtime controls, models and providers, agent jobs, goals, node management, extensions, memory, and personal workflows. All action names referenced literally by the current Mini App JavaScript are represented in the CLI operation catalog. That check covers available entry points. It does not prove that every Telegram-specific flow works headlessly.

Telegram message delivery, attachments, bot menus and callbacks, and Telegram identity linking still depend on Telegram. Yandex QR sign-in and third-party provider authentication still depend on their providers. The bundled Compose launcher controls a running Matrix instance. Installation and supervisor settings are managed through the installer or host service manager. Some legacy text workflows still reuse Telegram handlers through `matrix command`.
