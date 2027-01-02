#!/usr/bin/env bash
# Update the Matrix server on this computer, however it was installed.
#
#   bash update_server.sh check|apply
#
# `matrix update` runs it here; `matrix update main` sends it over SSH, so a
# server with older code can still be updated. It looks for what is actually
# running and updates exactly that.
#
# MATRIX_REPO, MATRIX_REF   where the code comes from
# MATRIX_DIR                the Matrix checkout, when it cannot be found
# MATRIX_FORCE=1            redeploy even when nothing changed
# MATRIX_JSON=1             print one JSON line on stdout
# MATRIX_COMMIT             install exactly this commit of MATRIX_REF
# MATRIX_HEALTH_URL         where the server answers, when it cannot be worked out
# SKIP_TESTS=1              do not run the tests before a copied deployment
#
# Exit status 3: the new version did not work and the previous one is back.
set -euo pipefail

ACTION="${1:-apply}"
REPO="${MATRIX_REPO:-https://github.com/maivand-rahmani/matrix.git}"
REF="${MATRIX_REF:-main}"
STAGED="${MATRIX_STAGED_DIR:-/srv/services/matrix-alice}"
LEGACY="${MATRIX_LEGACY_DIR:-/opt/matrix-alice}"
SVC="${MATRIX_SVC:-/srv/bin/svc}"
ENV_FILE="${MATRIX_ENV_FILE:-/etc/matrix-alice.env}"
STAMP=".matrix-commit"

# Progress goes to stderr, so stdout can carry the JSON answer.
exec 3>&1 1>&2

die() {
  printf 'error: %s\n' "$1"
  [ -z "${2:-}" ] || printf '  try: %s\n' "$2"
  exit 1
}

# The new version was switched on, did not work and has been taken out again.
rolled_back() {
  printf 'error: %s\n' "$1"
  [ -z "${2:-}" ] || printf '  try: %s\n' "$2"
  exit 3
}

need() {
  command -v "$1" >/dev/null 2>&1 || die "$1 is not installed on $(uname -n)" "install $1 and run again"
}

SUDO=""
as_root() {
  if [ "$(id -u)" != 0 ]; then
    command -v sudo >/dev/null 2>&1 ||
      die "updating this server needs root" "log in as root and run: matrix update"
    SUDO="sudo"
  fi
}

# ── what is running ─────────────────────────────────────────────────────────

has_code() { [ -f "$1/src/matrix_alice/cli.py" ]; }

unit_dir() {
  command -v systemctl >/dev/null 2>&1 || return 0
  systemctl is-active --quiet matrix-alice 2>/dev/null || return 0
  systemctl show matrix-alice -p WorkingDirectory --value 2>/dev/null || true
}

runs_from_unit() { [ "$(unit_dir)" -ef "$1" ]; }

# The compose file is part of the repository; only a container shows it is used.
compose_deployed() {
  [ -f "$DIR/.env" ] && [ -f "$DIR/compose.yaml" ] || return 1
  command -v docker >/dev/null 2>&1 || return 1
  local containers
  containers="$(cd "$DIR" && docker compose ps -a -q app 2>/dev/null)" ||
    die "cannot ask Docker what runs from $DIR" "start Docker, or run as a user who may use it"
  [ -n "$containers" ]
}

container_dir() {
  command -v docker >/dev/null 2>&1 || return 0
  local dir
  docker ps -a --filter label=com.docker.compose.service=app \
    --format '{{.Label "com.docker.compose.project.working_dir"}}' 2>/dev/null |
    while IFS= read -r dir; do
      if has_code "$dir" && [ -f "$dir/install.sh" ]; then
        printf '%s\n' "$dir"
        break
      fi
    done || true
}

launcher_dir() {
  local launcher="$HOME/.local/bin/matrix"
  [ -f "$launcher" ] || return 0
  sed -n 's/^# Matrix CLI checkout: //p' "$launcher" | sed 's/\\\(.\)/\1/g' | head -n 1
}

# Sets KIND and DIR.
find_server() {
  DIR=""
  KIND=""
  if [ -n "${MATRIX_DIR:-}" ]; then
    has_code "$MATRIX_DIR" || die "there is no Matrix in $MATRIX_DIR" "unset MATRIX_DIR"
    DIR="$MATRIX_DIR"
  elif [ -f "$STAGED/compose.yaml" ] && [ -x "$SVC" ]; then
    KIND="staged" DIR="$STAGED"
    return
  else
    DIR="$(unit_dir)"
    [ -n "$DIR" ] || DIR="$(container_dir)"
    [ -n "$DIR" ] || DIR="$(launcher_dir)"
    [ -n "$DIR" ] || { [ -e "$HOME/matrix/.git" ] && DIR="$HOME/matrix"; } || true
    [ -n "$DIR" ] || { [ -d "$LEGACY/src" ] && DIR="$LEGACY"; } || true
  fi
  [ -n "$DIR" ] || die "could not find Matrix on $(uname -n)" \
    "set MATRIX_DIR to its folder and run again"
  has_code "$DIR" || die "there is no Matrix in $DIR" "set MATRIX_DIR to its folder"
  if [ -e "$DIR/.git" ]; then
    if ! runs_from_unit "$DIR" && compose_deployed; then
      KIND="docker"
    else
      KIND="checkout"
    fi
  else
    KIND="copied"
  fi
}

# ── versions ────────────────────────────────────────────────────────────────

latest_commit() {
  need git
  if [ -n "${MATRIX_COMMIT:-}" ]; then
    printf '%s\n' "$MATRIX_COMMIT"
    return
  fi
  local listing
  listing="$(git ls-remote --exit-code "$REPO" "refs/heads/$REF")" ||
    die "could not read $REF from the Matrix repository" "check this server's network access"
  printf '%s\n' "${listing%%[[:space:]]*}"
}

installed_commit() {
  case "$KIND" in
    docker | checkout) git -C "$DIR" rev-parse HEAD 2>/dev/null || true ;;
    *) cat "$DIR/$STAMP" 2>/dev/null || true ;;
  esac
}

unquoted() {
  local value="$1"
  value="${value#[\"\']}"
  printf '%s' "${value%[\"\']}"
}

# The folder beside the running server's database, where it reads update news.
data_dir() {
  local db=""
  case "$KIND" in
    docker | staged)
      # Only /data is shared with the container.
      db="$(unquoted "$(env_value "$DIR/.env" MATRIX_DB_PATH)")"
      case "$db" in
        /data/*) dirname "$DIR$db" ;;
        *) printf '%s\n' "$DIR/data" ;;
      esac
      ;;
    *)
      db="$(unquoted "$(env_value "$ENV_FILE" MATRIX_DB_PATH)")"
      if [ -z "$db" ] && runs_from_unit "$DIR"; then
        db="$(systemctl show matrix-alice -p Environment --value 2>/dev/null |
          tr ' ' '\n' | sed -n 's/^MATRIX_DB_PATH=//p' | tail -n 1)"
      fi
      dirname "${db:-/root/.cache/matrix-alice/matrix.sqlite3}"
      ;;
  esac
}

report() { # status current latest
  if [ "${MATRIX_JSON:-}" = 1 ]; then
    printf '{"mode":"%s","dir":"%s","data":"%s","current":"%s","upstream":"%s","status":"%s"}\n' \
      "$KIND" "$DIR" "$(data_dir)" "$2" "$3" "$1" >&3
    return
  fi
  local current="${2:0:12}" latest="${3:0:12}"
  case "$1" in
    current) printf '✓ The server is up to date (%s)\n' "$current" ;;
    updated) printf '✓ The server is updated to %s\n' "$current" ;;
    *) printf '! An update is available: %s → %s\n' "${current:-unknown}" "$latest" ;;
  esac >&3
}

# ── health ──────────────────────────────────────────────────────────────────

env_value() { # file name
  [ -r "$1" ] || return 0
  sed -n "s/^$2=//p" "$1" | tail -n 1
}

health_base() {
  if [ -n "${MATRIX_HEALTH_URL:-}" ]; then
    printf '%s' "${MATRIX_HEALTH_URL%/}"
    return
  fi
  local host port=""
  host="$(env_value "$DIR/.env" BIND_ADDRESS)"
  case "$host" in "" | 0.0.0.0) host=127.0.0.1 ;; esac
  if [ "$KIND" != staged ]; then
    port="$(env_value "$DIR/.env" PORT)"
    [ -n "$port" ] || port="$(env_value "$ENV_FILE" PORT)"
  fi
  printf 'http://%s:%s' "$host" "${port:-8080}"
}

answers() {
  if command -v curl >/dev/null 2>&1; then
    curl -fsS -m 5 -o /dev/null "$1" 2>/dev/null
  else
    python3 -c 'import sys, urllib.request; urllib.request.urlopen(sys.argv[1], timeout=5)' "$1" 2>/dev/null
  fi
}

HEALTH=""

# Only a server that answered before the update can be judged by its answers.
health_before() {
  local base
  base="$(health_base)"
  if answers "$base/readyz"; then
    HEALTH="$base/readyz"
  elif answers "$base/health"; then
    HEALTH="$base/health"
  fi
}

# It must come up, and still be there a little later.
healthy() {
  [ -n "$HEALTH" ] || return 0
  local tries=$((${MATRIX_HEALTH_WAIT:-60} / 2 + 1))
  while ! answers "$HEALTH"; do
    tries=$((tries - 1))
    [ "$tries" -gt 0 ] || return 1
    sleep 2
  done
  sleep "${MATRIX_SETTLE:-15}"
  answers "$HEALTH"
}

# ── updating each kind ──────────────────────────────────────────────────────

clean_tree() {
  [ -z "$(git -C "$DIR" status --porcelain --untracked-files=no)" ] ||
    die "$DIR has local changes" "commit or stash them, then run again"
}

# Fast-forward to the newest commit, or to MATRIX_COMMIT.
advance_checkout() {
  git -C "$DIR" fetch --quiet "$REPO" "$REF" || die "could not download the update"
  git -C "$DIR" merge --quiet --ff-only "${MATRIX_COMMIT:-FETCH_HEAD}" ||
    die "$DIR has its own commits, so it cannot be fast-forwarded" "update that checkout by hand"
}

app_container() { (cd "$DIR" && docker compose ps -q app 2>/dev/null) || true; }

# The installer rebuilds the container, waits for it and checks the settings.
run_installer() { MATRIX_NONINTERACTIVE=1 bash "$DIR/install.sh" </dev/null; }

update_docker() {
  clean_tree
  local before old unit="$HOME/.config/systemd/user/matrix-node.service"
  local logs="cd $DIR && docker compose logs --tail 50"
  before="$(git -C "$DIR" rev-parse HEAD)"
  old="$(app_container)"
  health_before
  advance_checkout
  if run_installer && healthy; then
    [ ! -f "$unit" ] || systemctl --user restart matrix-node.service || true
    return 0
  fi
  printf 'The new version did not work. Going back…\n'
  git -C "$DIR" reset --quiet --keep "$before"
  # A failed build leaves the old container in place: nothing was switched.
  if [ -n "$old" ] && [ "$(app_container)" = "$old" ] && healthy; then
    die "the update did not finish; the previous version is still running" "read the lines above"
  fi
  { run_installer && healthy; } ||
    die "neither the new version nor the previous one started" "$logs"
  rolled_back "the new version did not work; the previous one is back" "$logs"
}

restart_unit() {
  as_root
  $SUDO systemctl restart matrix-alice || return 1
  sleep 2
  systemctl is-active --quiet matrix-alice
}

update_checkout() {
  clean_tree
  local before unit=""
  # Asked now: a new version that fails leaves the service inactive.
  if runs_from_unit "$DIR"; then unit=1; fi
  before="$(git -C "$DIR" rev-parse HEAD)"
  [ -z "$unit" ] || health_before
  advance_checkout
  if [ -z "$unit" ]; then
    [ "$(git -C "$DIR" rev-parse HEAD)" = "$before" ] ||
      printf '  Restart the server to use the new code.\n'
    return 0
  fi
  restart_unit && healthy && return 0
  git -C "$DIR" reset --quiet --keep "$before"
  # Repeated failures can hit systemd's start limit.
  $SUDO systemctl reset-failed matrix-alice 2>/dev/null || true
  restart_unit ||
    die "neither the new version nor the previous one started" "journalctl -u matrix-alice -n 50"
  rolled_back "the new version did not start; the previous one is back" "journalctl -u matrix-alice -n 50"
}

# The deploy scripts run the tests; this script's own settings must not reach them.
deploy_with() {
  $SUDO env -u PYTHONPATH -u MATRIX_JSON -u MATRIX_COMMIT -u MATRIX_FORCE \
    -u MATRIX_NONINTERACTIVE -u MATRIX_AUTO_HOME -u MATRIX_DIR -u MATRIX_REPO -u MATRIX_REF \
    -u MATRIX_HEALTH_URL -u MATRIX_ENV_FILE DEPLOY_LOCAL=1 SKIP_TESTS="${SKIP_TESTS:-0}" bash "$1" </dev/null
}

svc_up() { $SUDO sudo -u deploy bash -c "cd '$DIR' && exec '$SVC' up matrix-alice"; }

fetch_source() {
  need git
  WORK="$(mktemp -d "${TMPDIR:-/tmp}/matrix-update.XXXXXX")"
  trap '$SUDO rm -rf "$WORK"' EXIT
  git clone --quiet --depth 50 --branch "$REF" "$REPO" "$WORK/source" ||
    die "could not download the update" "check this server's network access"
  [ -z "${MATRIX_COMMIT:-}" ] ||
    git -C "$WORK/source" checkout --quiet --detach "$MATRIX_COMMIT" ||
    die "could not find commit ${MATRIX_COMMIT:0:12} on $REF"
  LATEST="$(git -C "$WORK/source" rev-parse HEAD)"
}

# deploy_new.sh builds and checks the container; keep a way back if it fails.
update_staged() {
  as_root
  fetch_source
  local item items=()
  for item in src app.py requirements.txt Dockerfile compose.yaml; do
    [ -e "$DIR/$item" ] && items+=("$item")
  done
  $SUDO tar -C "$DIR" -cf "$WORK/backup.tar" "${items[@]}"
  health_before
  if ! deploy_with "$WORK/source/scripts/deploy_new.sh" 2>&1 | tee "$WORK/deploy.log" ||
    ! healthy; then
    printf 'Restoring the previous version…\n'
    $SUDO rm -rf "$DIR/src"
    $SUDO tar -C "$DIR" -xf "$WORK/backup.tar"
    svc_up || die "the update failed and the previous version did not start" \
      "sudo -u deploy $SVC logs matrix-alice"
    # Without reaching `svc up` the running container was never replaced.
    ! grep -q 'svc up' "$WORK/deploy.log" ||
      rolled_back "the new version did not work; the previous one is back" "read the lines above"
    die "the update failed; the previous version is running again" "read the lines above"
  fi
  printf '%s\n' "$LATEST" | $SUDO tee "$DIR/$STAMP" >/dev/null
}

# deploy.sh backs up, restarts, checks and rolls back by itself.
update_copied() {
  [ "$DIR" = "$LEGACY" ] || die "Matrix in $DIR is not a Git checkout" "update it the way you installed it"
  as_root
  fetch_source
  grep -q DEPLOY_LOCAL "$WORK/source/scripts/deploy.sh" ||
    die "the $REF branch cannot deploy locally yet" "deploy it with scripts/deploy.sh"
  deploy_with "$WORK/source/scripts/deploy.sh" ||
    die "the update failed; see the lines above"
  printf '%s\n' "$LATEST" | $SUDO tee "$DIR/$STAMP" >/dev/null
}

main() {
  case "$ACTION" in
    check | apply) ;;
    *) die "use: update_server.sh check|apply" ;;
  esac
  find_server
  printf 'Matrix on %s: %s in %s\n' "$(uname -n)" "$KIND" "$DIR"
  local current latest
  current="$(installed_commit)"
  latest="$(latest_commit)"
  if [ "$ACTION" = check ]; then
    if [ "$current" = "$latest" ]; then
      report current "$current" "$latest"
    else
      report available "$current" "$latest"
    fi
    return
  fi
  # A checkout that already has the wanted commit, or is past it, stays as it is.
  if [ -n "${MATRIX_COMMIT:-}" ] && { [ "$KIND" = docker ] || [ "$KIND" = checkout ]; }; then
    git -C "$DIR" fetch --quiet "$REPO" "$REF" || die "could not download the update"
    if git -C "$DIR" merge-base --is-ancestor "$MATRIX_COMMIT" HEAD 2>/dev/null; then
      report current "$current" "$latest"
      return
    fi
  fi
  # A copied deployment is only rebuilt when there is something new. A checkout
  # is always applied, so what runs matches what was pulled.
  case "$KIND" in
    staged | copied)
      if [ "$current" = "$latest" ] && [ "${MATRIX_FORCE:-}" != 1 ]; then
        report current "$current" "$latest"
        return
      fi
      ;;
  esac
  # Anything started here must not hold the pipe that carries the answer.
  "update_$KIND" 3>&-
  local now
  now="$(installed_commit)"
  if [ "$now" = "$current" ] && [ "${MATRIX_FORCE:-}" != 1 ]; then
    report current "$now" "$latest"
  else
    report updated "$now" "$latest"
  fi
}

main
