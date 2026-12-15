#!/usr/bin/env bash
#
# Updates this OpenBench server to the newest commit of its branch. Meant to run
# every 10 minutes from cron, see "Updating this server" in README.md.
#
# When the branch has new commits, it pulls them, installs the requirements if they
# changed, applies the migrations, collects the static files and only then restarts
# the service. If any step fails, the service keeps running and the next run tries
# the whole update again.
#
# Settings, all optional, as environment variables:
#   OPENBENCH_PYTHON   Python of the server's virtual environment  (default: <repo>/.venv/bin/python)
#   OPENBENCH_SERVICE  systemd service that runs the server         (default: openbench)
#   OPENBENCH_REMOTE   Git remote to pull from                      (default: origin)
#   OPENBENCH_BRANCH   Branch to follow                             (default: master)

set -u

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PYTHON="${OPENBENCH_PYTHON:-$REPO_DIR/.venv/bin/python}"
SERVICE="${OPENBENCH_SERVICE:-openbench}"
REMOTE="${OPENBENCH_REMOTE:-origin}"
BRANCH="${OPENBENCH_BRANCH:-master}"

cd "$REPO_DIR" || exit 1

GIT_DIR="$(git rev-parse --absolute-git-dir)" || exit 1
DEPLOYED_FILE="$GIT_DIR/openbench-deployed" # Last commit that was fully deployed

log() {
    echo "$(date '+%Y-%m-%d %H:%M:%S') $*"
}

fail() {
    log "FAILED: $* (the service keeps running, the next run tries again)"
    exit 1
}

# Never run twice at once, e.g. when an update takes longer than 10 minutes
command -v flock > /dev/null || fail "flock is missing, it is part of util-linux"
exec 9> "$GIT_DIR/openbench-update.lock"
flock -n 9 || exit 0

git fetch --quiet "$REMOTE" "$BRANCH" || fail "git fetch $REMOTE $BRANCH"

target="$(git rev-parse "$REMOTE/$BRANCH")" || fail "no branch $REMOTE/$BRANCH"
deployed="$(cat "$DEPLOYED_FILE" 2> /dev/null || true)"

# Nothing new, and the last update went through completely
[ "$target" = "$deployed" ] && [ "$(git rev-parse HEAD)" = "$target" ] && exit 0

before="$(git rev-parse HEAD)"
log "Updating $(git rev-parse --short "$before") to $(git rev-parse --short "$target")"

# Only fast-forwards, so that local changes on the server, such as the
# settings, are never overwritten. Git refuses if a new commit touches them.
git merge --quiet --ff-only "$target" || fail "git merge --ff-only $REMOTE/$BRANCH"

# The commit the requirements were last installed for, or the one before this update
base="${deployed:-$before}"
if ! git cat-file -e "$base^{commit}" 2> /dev/null || ! git diff --quiet "$base" "$target" -- requirements.txt; then
    log "Installing the requirements"
    "$PYTHON" -m pip install --quiet -r requirements.txt || fail "pip install -r requirements.txt"
fi

log "Applying the migrations"
"$PYTHON" manage.py migrate --noinput || fail "manage.py migrate"

log "Collecting the static files"
"$PYTHON" manage.py collectstatic --noinput > /dev/null || fail "manage.py collectstatic"

log "Restarting $SERVICE"
if [ "$(id -u)" -eq 0 ]; then
    systemctl restart "$SERVICE" || fail "systemctl restart $SERVICE"
else
    sudo -n systemctl restart "$SERVICE" || fail "sudo systemctl restart $SERVICE"
fi

echo "$target" > "$DEPLOYED_FILE"
log "Done"
