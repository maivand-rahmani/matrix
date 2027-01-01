#!/usr/bin/env bash
# Matrix installer.
#
#   ./install.sh                  server: ask for your keys, then docker compose up
#   ./install.sh --cli            install only the user-local matrix command
#   ./install.sh update           pull the newest code and restart
#   ./install.sh uninstall        stop Matrix; your settings and data stay
#   ./install.sh --node           guided setup and foreground run without Docker
#   ./install.sh --node --server URL --code CODE [--name N] [--allow-shell]
#                [--allow-opencode] [--read DIR] [--write DIR] [--foreground] [--main-ssh USER@HOST]
#                                 second computer: let your main Matrix use it
#
# Without a clone (needs a public repository):
#   curl -fsSL https://raw.githubusercontent.com/maivand-rahmani/matrix/main/install.sh | bash
#
# MATRIX_DIR, MATRIX_REPO, MATRIX_REF choose where and what to clone.
# MATRIX_LANG=ru|en chooses the language of the messages.
# MATRIX_NONINTERACTIVE=1 asks nothing (for scripts and AI agents).
set -euo pipefail

REPO_URL="${MATRIX_REPO:-https://github.com/maivand-rahmani/matrix.git}"
REPO_REF="${MATRIX_REF:-main}"

t() { # russian english
  case "${MATRIX_LANG:-${LC_ALL:-${LANG:-}}}" in
    ru*) printf '%s\n' "$1" ;;
    *) printf '%s\n' "$2" ;;
  esac
}

die() {
  t "Ошибка: $1" "Error: $2" >&2
  exit 1
}

need() {
  command -v "$1" >/dev/null 2>&1 || die "нужна программа $1" "$1 is required"
}

# The folder of this script, when it is run from a clone.
own_clone() {
  local source="${BASH_SOURCE[0]:-}" dir
  [ -n "$source" ] && [ -f "$source" ] || return 1
  dir="$(cd "$(dirname "$source")" && pwd)"
  [ -f "$dir/compose.yaml" ] && [ -d "$dir/src/matrix_alice" ] || return 1
  printf '%s\n' "$dir"
}

# Piped from curl: fetch the code, then run the installer from it.
bootstrap() {
  need git
  local dir="${MATRIX_DIR:-$HOME/matrix}"
  if [ -d "$dir/.git" ] && [ -f "$dir/install.sh" ]; then
    t "Код уже есть в $dir" "The code is already in $dir"
  elif [ -e "$dir" ] && [ -n "$(ls -A "$dir" 2>/dev/null)" ]; then
    die "папка $dir занята, задайте MATRIX_DIR" "$dir is not empty, set MATRIX_DIR"
  else
    git clone --branch "$REPO_REF" "$REPO_URL" "$dir"
  fi
  exec bash "$dir/install.sh" "$@"
}

# ── settings ────────────────────────────────────────────────────────────────

has_terminal() {
  [ -z "${MATRIX_NONINTERACTIVE:-}" ] && { : </dev/tty; } 2>/dev/null
}

# ask NAME RU EN [default] [secret] — the environment wins over the question.
ask() {
  local name="$1" default="${4:-}" secret="${5:-}" value="${!1:-}"
  if [ -z "$value" ] && has_terminal; then
    local prompt
    prompt="$(t "$2" "$3")"
    [ -n "$default" ] && prompt="$prompt [$default]"
    if [ -n "$secret" ]; then
      read -r -s -p "$prompt: " value </dev/tty || value=""
      printf '\n' >/dev/tty
    else
      read -r -p "$prompt: " value </dev/tty || value=""
    fi
  fi
  printf -v "$name" '%s' "${value:-$default}"
}

# Replace one KEY=value line of .env without interpreting the value.
set_env() {
  local key="$1" value="$2" temporary
  case "$value" in
    # docker compose expands $ and cuts at #, unless the value is quoted.
    *'$'* | *'#'* | *'"'*) value="'$value'" ;;
  esac
  temporary="$(mktemp "$DIR/.env.XXXXXX")"
  KEY="$key" VALUE="$value" awk '
    BEGIN { key = ENVIRON["KEY"]; value = ENVIRON["VALUE"] }
    index($0, key "=") == 1 { print key "=" value; found = 1; next }
    { print }
    END { if (!found) print key "=" value }
  ' "$DIR/.env" >"$temporary"
  cat "$temporary" >"$DIR/.env"
  rm -f "$temporary"
}

local_timezone() {
  local zone=""
  if [ -f /etc/timezone ]; then
    zone="$(head -n 1 /etc/timezone)"
  elif [ -L /etc/localtime ]; then
    zone="$(readlink /etc/localtime)"
    zone="${zone#*zoneinfo/}"
  fi
  case "$zone" in
    "" | UTC | Etc/UTC) printf 'Europe/Moscow\n' ;;
    *) printf '%s\n' "$zone" ;;
  esac
}

create_settings() {
  local user group
  user="$(id -u)"
  group="$(id -g)"
  # Never run the assistant as root inside the container.
  if [ "$user" = 0 ]; then
    user=1000
    group=1000
  fi
  (umask 077 && cp "$DIR/src/matrix_alice/templates/env.example" "$DIR/.env")
  set_env PUID "$user"
  set_env PGID "$group"

  t "Несколько вопросов. Пустой ответ пропускает пункт, всё можно изменить потом в .env." \
    "A few questions. Enter skips one; you can change everything later in .env."
  ask OPENCODE_GO_API_KEY "Ключ OpenCode Go (обязательно)" "OpenCode Go key (required)" "" secret
  ask TELEGRAM_BOT_TOKEN "Токен Telegram-бота от @BotFather" "Telegram bot token from @BotFather" "" secret
  if [ -n "$TELEGRAM_BOT_TOKEN" ]; then
    ask TELEGRAM_OWNER_USER_IDS \
      "Ваш числовой id в Telegram (не знаете: пропустите, бот сам его назовёт)" \
      "Your numeric Telegram id (unknown: skip it, the bot will tell you)"
    ask TELEGRAM_MINIAPP_URL \
      "Публичный https-адрес Mini App, например https://ваш-домен/app" \
      "Public https address of the Mini App, e.g. https://your-domain/app"
  fi
  ask ASSISTANT_NAME "Имя ассистента" "Assistant name" "Матрикс"
  ask USER_TIMEZONE "Часовой пояс" "Time zone" "$(local_timezone)"
  ask OPENCODE_BASE_URL \
    "Адрес OpenCode для задач на сервере, например http://host.docker.internal:4096" \
    "OpenCode address for server tasks, e.g. http://host.docker.internal:4096"
  if [ -n "$OPENCODE_BASE_URL" ]; then
    ask OPENCODE_PASSWORD "Пароль OpenCode" "OpenCode password" "" secret
  fi

  local key
  for key in OPENCODE_GO_API_KEY TELEGRAM_BOT_TOKEN TELEGRAM_OWNER_USER_IDS \
    TELEGRAM_MINIAPP_URL ASSISTANT_NAME USER_TIMEZONE OPENCODE_PASSWORD; do
    set_env "$key" "${!key:-}"
  done
  # Empty switches OpenCode off.
  set_env OPENCODE_BASE_URL "$OPENCODE_BASE_URL"
}

# The container writes only here, so it must own the folder.
prepare_data() {
  mkdir -p "$DIR/data"
  if [ "$(id -u)" = 0 ]; then
    local user group
    user="$(sed -n 's/^PUID=//p' "$DIR/.env")"
    group="$(sed -n 's/^PGID=//p' "$DIR/.env")"
    chown -R "${user:-1000}:${group:-1000}" "$DIR/data"
  fi
}

# ── user command ────────────────────────────────────────────────────────────

cli_path_line() {
  local file="$1" line="$2"
  mkdir -p "$(dirname "$file")"
  if ! grep -Fxq "$line" "$file" 2>/dev/null; then
    printf '\n# Matrix CLI\n%s\n' "$line" >>"$file"
  fi
}

configure_cli_path() {
  local bin="$HOME/.local/bin" profile
  local login_line='case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) export PATH="$PATH:$HOME/.local/bin" ;; esac'
  case ":${PATH}:" in *":$bin:"*) return ;; esac
  local shell="${SHELL:-sh}"
  case "${shell##*/}" in
    fish)
      cli_path_line "${XDG_CONFIG_HOME:-$HOME/.config}/fish/conf.d/matrix-cli.fish" \
        'contains -- "$HOME/.local/bin" $PATH; or set -gx PATH $PATH "$HOME/.local/bin"'
      ;;
    zsh) cli_path_line "${ZDOTDIR:-$HOME}/.zshrc" "$login_line" ;;
    bash)
      cli_path_line "$HOME/.bashrc" "$login_line"
      for profile in "$HOME/.bash_profile" "$HOME/.bash_login" "$HOME/.profile"; do
        [ -f "$profile" ] && break
      done
      cli_path_line "$profile" "$login_line"
      ;;
    *) cli_path_line "$HOME/.profile" "$login_line" ;;
  esac
  t "Откройте новый терминал, чтобы выполнить matrix." \
    "Open a new terminal to use matrix."
}

install_cli() {
  local mode="$1" bin="$HOME/.local/bin" launcher temporary marker
  launcher="$bin/matrix"
  marker="$(printf '# Matrix CLI checkout: %q' "$DIR")"
  if [ -L "$launcher" ] || { [ -e "$launcher" ] && ! grep -Fxq "$marker" "$launcher"; }; then
    t "Файл $launcher уже существует. Оставляю его." \
      "$launcher already exists and belongs to another installation. It was kept."
    return
  fi
  mkdir -p "$bin"
  temporary="$(mktemp "$bin/.matrix.XXXXXX")"
  {
    printf '#!/usr/bin/env bash\n%s\n' "$marker"
    if [ "$mode" = docker ]; then
      printf 'cd %q || exit 1\n' "$DIR"
      cat <<'LAUNCHER'
if [ "${1:-}" = update ]; then
  shift
  exec bash ./install.sh --cli-update "$@"
fi
if [ -t 0 ] && [ -t 1 ]; then
  exec docker compose exec -e PORT=8080 app python3 -m matrix_alice "$@"
fi
exec docker compose exec -T -e PORT=8080 app python3 -m matrix_alice "$@"
LAUNCHER
    else
      printf 'export PYTHONPATH=%q${PYTHONPATH:+:"$PYTHONPATH"}\n' "$DIR/src"
      printf 'exec %q -m matrix_alice "$@"\n' "$PYTHON_BIN"
    fi
  } >"$temporary"
  chmod 755 "$temporary"
  mv -f "$temporary" "$launcher"
  configure_cli_path
  t "CLI: $launcher" "CLI installed at $launcher"
}

# ── server ──────────────────────────────────────────────────────────────────

compose() { (cd "$DIR" && docker compose "$@" </dev/null); }

need_docker() {
  command -v docker >/dev/null 2>&1 && docker compose version >/dev/null 2>&1 ||
    die "нужен Docker с Compose: https://docs.docker.com/engine/install/" \
      "Docker with Compose is required: https://docs.docker.com/engine/install/"
  docker info >/dev/null 2>&1 ||
    die "Docker не запущен или нет прав (группа docker или sudo)" \
      "Docker is not running or you may not use it (docker group or sudo)"
}

install_server() {
  need_docker
  if [ -f "$DIR/.env" ]; then
    t "Настройки уже есть: $DIR/.env (не меняю)" "Settings already exist: $DIR/.env (kept)"
  else
    create_settings
  fi
  if ! grep -q '^OPENCODE_GO_API_KEY=.' "$DIR/.env"; then
    t "Впишите OPENCODE_GO_API_KEY в $DIR/.env и запустите ./install.sh ещё раз." \
      "Put OPENCODE_GO_API_KEY into $DIR/.env and run ./install.sh again."
    exit 1
  fi
  if ! grep -q '^MATRIX_CLI_TOKEN=' "$DIR/.env"; then
    chmod go-rwx "$DIR/.env"
    set_env MATRIX_CLI_TOKEN "$(od -An -N32 -tx1 /dev/urandom | tr -d '[:space:]')"
  fi
  prepare_data
  compose up -d --build --wait
  install_cli docker
  t "Проверка настроек:" "Checking the settings:"
  compose exec -T app python3 -m matrix_alice doctor ||
    t "Внимание: строки missing выше нужно исправить." "Note: fix the lines marked missing above."
  t "
Matrix запущен.
  Настройки:  $DIR/.env
  О вас:      $DIR/data/workspace/
  Логи:       cd $DIR && docker compose logs -f
  После изменений: ./install.sh" "
Matrix is running.
  Settings:  $DIR/.env
  About you: $DIR/data/workspace/
  Logs:      cd $DIR && docker compose logs -f
  After changes: ./install.sh"
}

# ── second computer ─────────────────────────────────────────────────────────

UNIT="$HOME/.config/systemd/user/matrix-node.service"
PLIST="$HOME/Library/LaunchAgents/matrix.node.plist"

find_python() {
  local candidate
  for candidate in "${PYTHON:-}" python3 python3.14 python3.13 python3.12 python3.11 python3.10; do
    [ -n "$candidate" ] && command -v "$candidate" >/dev/null 2>&1 || continue
    if "$candidate" -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; then
      command -v "$candidate"
      return
    fi
  done
  die "нужен Python 3.10 или новее" "Python 3.10 or newer is required"
}

matrix() { PYTHONPATH="$DIR/src" "$PYTHON_BIN" -m matrix_alice "$@" </dev/null; }

# A value inside a quoted systemd setting.
unit_value() { printf '%s' "$1" | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g' -e 's/%/%%/g'; }

xml_value() { printf '%s' "$1" | sed -e 's/&/\&amp;/g' -e 's/</\&lt;/g' -e 's/>/\&gt;/g'; }

start_node_service() {
  local folder="${MATRIX_NODE_DIR:-$HOME/.matrix-node}"
  case "$(uname -s)" in
    Darwin)
      mkdir -p "$(dirname "$PLIST")"
      cat >"$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>matrix.node</string>
  <key>ProgramArguments</key><array>
    <string>$(xml_value "$PYTHON_BIN")</string><string>-m</string><string>matrix_alice</string>
    <string>node</string><string>run</string>
  </array>
  <key>EnvironmentVariables</key><dict>
    <key>PYTHONPATH</key><string>$(xml_value "$DIR/src")</string>
    <key>PATH</key><string>$(xml_value "$PATH")</string>
    <key>MATRIX_NODE_DIR</key><string>$(xml_value "$folder")</string>
  </dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>StandardOutPath</key><string>$(xml_value "$folder/node.log")</string>
  <key>StandardErrorPath</key><string>$(xml_value "$folder/node.log")</string>
</dict></plist>
EOF
      launchctl bootout "gui/$(id -u)/matrix.node" >/dev/null 2>&1 || true
      launchctl bootstrap "gui/$(id -u)" "$PLIST"
      t "Узел работает в фоне. Лог: $folder/node.log" \
        "The node runs in the background. Log: $folder/node.log"
      ;;
    Linux)
      if ! systemctl --user show-environment >/dev/null 2>&1; then
        t "Здесь нет systemd для пользователя. Запускайте узел так:" \
          "No user systemd here. Run the node like this:"
        printf '  PYTHONPATH=%q %q -m matrix_alice node run\n' "$DIR/src" "$PYTHON_BIN"
        return
      fi
      mkdir -p "$(dirname "$UNIT")"
      cat >"$UNIT" <<EOF
[Unit]
Description=Matrix node
After=network-online.target

[Service]
Environment="PYTHONPATH=$(unit_value "$DIR/src")"
Environment="PATH=$(unit_value "$PATH")"
Environment="MATRIX_NODE_DIR=$(unit_value "$folder")"
Environment="PYTHONUNBUFFERED=1"
ExecStart="$(unit_value "$PYTHON_BIN")" -m matrix_alice node run
Restart=always
RestartSec=5

[Install]
WantedBy=default.target
EOF
      systemctl --user daemon-reload
      systemctl --user enable matrix-node.service >/dev/null
      systemctl --user restart matrix-node.service
      t "Узел работает в фоне. Лог: journalctl --user -u matrix-node -f
Чтобы он работал и без входа в систему: sudo loginctl enable-linger $(id -un)" \
        "The node runs in the background. Log: journalctl --user -u matrix-node -f
To keep it running while logged out: sudo loginctl enable-linger $(id -un)"
      ;;
    *)
      t "Автозапуск тут не настраиваю. Запускайте: python -m matrix_alice node run" \
        "No autostart on this system. Run: python -m matrix_alice node run"
      ;;
  esac
}

install_node() {
  local server="" code="" name="" main_ssh="" foreground=0 allow=() flags=()
  if [ $# -eq 0 ]; then
    PYTHON_BIN="$(find_python)"
    install_cli source
    PYTHONPATH="$DIR/src" exec "$PYTHON_BIN" -m matrix_alice node connect
  fi
  while [ $# -gt 0 ]; do
    case "$1" in
      --foreground) foreground=1 ;;
      --allow-shell) allow+=("shell") flags+=("$1") ;;
      --allow-opencode) allow+=("opencode") flags+=("$1") ;;
      --server | --code | --name | --main-ssh | --read | --write)
        [ $# -ge 2 ] || die "нет значения у $1" "$1 needs a value"
        case "$1" in
          --server) server="$2" ;;
          --code) code="$2" ;;
          --name) name="$2" ;;
          --main-ssh) main_ssh="$2" ;;
          *) allow+=("${1#--}=$2") flags+=("$1" "$2") ;;
        esac
        shift
        ;;
      *) die "неизвестный параметр $1" "unknown option $1" ;;
    esac
    shift
  done

  PYTHON_BIN="$(find_python)"
  matrix node status >/dev/null ||
    die "в этой версии Matrix ещё нет узлов" "this version of Matrix has no nodes yet"

  if [ -n "$server$code" ]; then
    [ -n "$server" ] && [ -n "$code" ] || die "нужны оба: --server и --code" "give both --server and --code"
    if ! matrix node join --server "$server" --code "$code" --name "$name" ${flags[@]+"${flags[@]}"}; then
      # The same command run twice: the code is used up, the registration stays.
      matrix node status | grep -qxF "server: ${server%/}" || exit 1
      t "Это устройство уже подключено, оставляю прежнюю регистрацию." \
        "This device is already joined, keeping its registration."
    fi
  else
    local item
    for item in ${allow[@]+"${allow[@]}"}; do
      case "$item" in
        *=*) matrix node allow "${item%%=*}" "${item#*=}" ;;
        *) matrix node allow "$item" ;;
      esac
    done
    matrix node status | grep -q 'not joined' &&
      die "узел не подключён: добавьте --server и --code" "not joined yet: add --server and --code"
  fi
  if [ -n "$main_ssh" ]; then
    matrix node main "$main_ssh" >/dev/null
  fi
  install_cli source
  if [ "$foreground" = 1 ]; then
    PYTHONPATH="$DIR/src" exec "$PYTHON_BIN" -m matrix_alice node run
  fi
  start_node_service
}

remove_node_service() {
  if [ -f "$UNIT" ]; then
    systemctl --user disable --now matrix-node.service >/dev/null 2>&1 || true
    rm -f "$UNIT"
    systemctl --user daemon-reload >/dev/null 2>&1 || true
  fi
  if [ -f "$PLIST" ]; then
    launchctl bootout "gui/$(id -u)/matrix.node" >/dev/null 2>&1 || true
    rm -f "$PLIST"
  fi
}

# ── commands ────────────────────────────────────────────────────────────────

update() {
  need git
  git -C "$DIR" pull --ff-only </dev/null
  if [ -f "$UNIT" ]; then
    systemctl --user restart matrix-node.service
  elif [ -f "$PLIST" ]; then
    launchctl kickstart -k "gui/$(id -u)/matrix.node"
  fi
  if [ -f "$DIR/.env" ]; then
    # The new installer, not the one already read into memory.
    exec bash "$DIR/install.sh"
  fi
  exec bash "$DIR/install.sh" --cli
}

cli_update() {
  local check=0 json=0 branch remote ref current upstream status word
  # Automatic updates are managed by the program itself.
  for word in "$@"; do
    [ "$word" = auto ] || continue
    PYTHON_BIN="$(find_python)"
    PYTHONPATH="$DIR/src" MATRIX_DIR="$DIR" exec "$PYTHON_BIN" -m matrix_alice update "$@"
  done
  while [ $# -gt 0 ]; do
    case "$1" in
      --check) check=1 ;;
      --json) json=1 ;;
      # Updating is the default, and this is the server: every target is here.
      --apply | --force | --skip-tests | here | self | local | main | server | remote) ;;
      -h | --help)
        printf '%s\n' 'Usage: matrix update [--check] [--json]'
        return
        ;;
      *) die "неизвестный параметр $1" "unknown option $1" ;;
    esac
    shift
  done
  if [ "$check" = 0 ]; then
    [ "$json" = 0 ] || die "с --json добавьте --check" "add --check to use --json here"
    [ -z "$(git -C "$DIR" status --porcelain --untracked-files=no)" ] ||
      die "сначала сохраните локальные изменения" "commit or stash local changes before updating"
    update
    return
  fi
  branch="$(git -C "$DIR" branch --show-current)"
  remote="$(git -C "$DIR" config --get "branch.$branch.remote")"
  ref="$(git -C "$DIR" config --get "branch.$branch.merge")"
  current="$(git -C "$DIR" rev-parse HEAD)"
  upstream="$(git -C "$DIR" ls-remote --exit-code "$remote" "$ref")"
  upstream="${upstream%%[[:space:]]*}"
  status=current
  [ "$current" = "$upstream" ] || status=different
  if [ "$json" = 1 ]; then
    printf '{"mode":"compose","current":"%s","upstream":"%s","status":"%s"}\n' "$current" "$upstream" "$status"
  else
    printf 'Matrix %s (local %s, upstream %s)\n' "$status" "$current" "$upstream"
  fi
}

uninstall() {
  local launcher="$HOME/.local/bin/matrix" marker
  marker="$(printf '# Matrix CLI checkout: %q' "$DIR")"
  if [ ! -L "$launcher" ] && grep -Fxq "$marker" "$launcher" 2>/dev/null; then
    rm -f "$launcher"
  fi
  remove_node_service
  if [ -f "$DIR/.env" ]; then
    need_docker
    compose down
  fi
  t "Остановлено. Настройки и данные остались: $DIR/.env, $DIR/data, ~/.matrix-node" \
    "Stopped. Your settings and data remain: $DIR/.env, $DIR/data, ~/.matrix-node"
}

usage() {
  t "Использование: ./install.sh [--cli | update | uninstall | --node [--foreground --server URL --code CODE ...]]" \
    "Usage: ./install.sh [--cli | update | uninstall | --node [--foreground --server URL --code CODE ...]]"
}

main() {
  DIR="$(own_clone)" || bootstrap "$@"
  case "${1:-}" in
    "") install_server ;;
    --cli)
      if [ -f "$DIR/.env" ]; then
        install_cli docker
      else
        PYTHON_BIN="$(find_python)"
        install_cli source
      fi
      ;;
    --cli-update) shift; cli_update "$@" ;;
    update) update ;;
    uninstall) uninstall ;;
    --node)
      shift
      install_node "$@"
      ;;
    -h | --help) usage ;;
    *)
      usage >&2
      exit 2
      ;;
  esac
}

main "$@"
