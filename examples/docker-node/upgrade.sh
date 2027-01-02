#!/usr/bin/env bash
# Upgrade the dbabrain node of this folder, and the way back.
#
#   ./upgrade.sh 2.11.0            to that version (or: latest)
#   ./upgrade.sh --back <archive>  back to what an upgrade saved: its files, its store, its version
#
# Run it in the tool root, beside docker-compose.yml and .env. It stops before the node is touched when something is not as it needs,
# saves everything the node is made of while it is stopped, and starts the version before again when the new one refuses the files.
#
#   --yes                  ask nothing (the passphrase must then be in DBABRAIN_SECRET_KEY)
#   --store-is-backed-up   a store on PostgreSQL is not in the archive: this says that you have a pg_dump of it
set -euo pipefail

IMAGE=ghcr.io/tanthanhkaka01/dbabrain
KEPT=${DBABRAIN_BACKUPS:-$HOME/dbabrain_backups}
YES=0 STORE_KEPT=0 BACK="" TO=""

say()  { printf '%s\n' "$*" >&2; }
stop() { say "NOT DONE: $*"; exit 1; }
sure() { [ "$YES" = 1 ] && return 0; local a; read -rp "$1 [y/N] " a </dev/tty; [ "$a" = y ] || stop "answered no; the node is as it was"; }
once() { docker compose run --rm --no-deps -T dbabrain dbabrain "$@" </dev/null; }
pin()  { if grep -q '^DBABRAIN_TAG=' .env; then sed -i "s|^DBABRAIN_TAG=.*|DBABRAIN_TAG=$1|" .env; else printf 'DBABRAIN_TAG=%s\n' "$1" >> .env; fi; }

while [ $# -gt 0 ]; do
  case "$1" in
    --yes) YES=1 ;;
    --store-is-backed-up) STORE_KEPT=1 ;;
    --back) BACK=${2:?--back needs the archive an upgrade saved}; shift ;;
    -*) stop "no option $1" ;;
    *) TO=$1 ;;
  esac
  shift
done
[ -n "$TO$BACK" ] || { sed -n '2,13s/^# \{0,1\}//p' "$0"; exit 2; }
for f in docker-compose.yml .env config.json data; do [ -e "$f" ] || stop "$f is not here: run this in the tool root"; done
docker compose version >/dev/null || stop "docker compose does not answer"
# data/ belongs to the container's user: without this the archive has no secret store in it.
SUDO=""; [ "$(id -u)" = 0 ] || SUDO=sudo
$SUDO true || stop "sudo is needed: data/ belongs to uid 10001"

if [ -z "${DBABRAIN_SECRET_KEY:-}" ]; then
  [ "$YES" = 0 ] || stop "DBABRAIN_SECRET_KEY is not set, and --yes asks nothing"
  read -rsp 'Passphrase: ' DBABRAIN_SECRET_KEY </dev/tty; echo >&2
fi
export DBABRAIN_SECRET_KEY

healthy() { # the version that answers, after the container has stayed up
  local want=$1 i
  for i in $(seq 1 30); do
    sleep 2
    if [ "$(docker inspect dbabrain --format '{{.State.Running}} {{.RestartCount}}' 2>/dev/null)" = "true 0" ] && [ "$i" -ge 5 ]; then
      [ "$(docker compose exec -T dbabrain dbabrain --version </dev/null)" = "$want" ] && return 0
    fi
  done
  return 1
}

if [ -n "$BACK" ]; then
  $SUDO test -r "$BACK" || stop "$BACK cannot be read"
  WAS=$($SUDO tar -xzOf "$BACK" ./.dbabrain_upgrade | sed -n 's/^version=//p')
  [ -n "$WAS" ] || stop "$BACK was not saved by this script"
  docker image inspect "$IMAGE:$WAS" >/dev/null 2>&1 || docker pull "$IMAGE:$WAS"
  sure "Back to $WAS, with the files and the store of that moment? What the node recorded since is set aside, not kept in the store."
  docker compose stop
  trap 'say "STOPPED HALFWAY, and the node is down. What was here is in $ASIDE; what goes back is in $BACK"' ERR
  ASIDE=before_back_$(date -u +%Y%m%dT%H%M%SZ)
  (umask 077; $SUDO mkdir "$ASIDE")
  # Moved, never written over: a file the archive does not have would stay beside the older ones and be read with them.
  $SUDO tar -tzf "$BACK" | sed 's|^\./||; s|/$||' | grep -xE 'config\.json|data|assets|\.env|docker-compose\.yml|runtime/dbabrain\.sqlite' | while read -r f; do
    if $SUDO test -e "$f"; then $SUDO mkdir -p "$ASIDE/$(dirname "$f")"; $SUDO mv "$f" "$ASIDE/$f"; fi
    for more in "$f-wal" "$f-shm"; do if $SUDO test -e "$more"; then $SUDO mv "$more" "$ASIDE/$more"; fi; done
  done
  $SUDO tar -xzpf "$BACK" --numeric-owner --exclude=./.dbabrain_upgrade
  pin "$WAS"
  docker compose up -d
  healthy "$WAS" || stop "$WAS did not come up: docker compose logs dbabrain. What was here is in $ASIDE"
  say "DONE: $WAS runs, with its files and store of that moment. What was here before is in $ASIDE"
  exit 0
fi

docker compose ps --status running --services | grep -qx dbabrain || stop "the node does not run: start it first, so that what is saved is known to work"
OLD=$(docker compose exec -T dbabrain dbabrain --version </dev/null)
# With the image that runs now: a passphrase that does not open this store stops here, before anything is stopped.
docker compose exec -T -e DBABRAIN_SECRET_KEY dbabrain python -c 'from dbabrain.lib.secret_text import load_secret_text; load_secret_text("data")' </dev/null >/dev/null 2>&1 \
  || stop "that passphrase does not open data/encrypted_secret_text.json of this node"
BACKEND=$(docker compose exec -T dbabrain dbabrain db --config config.json store-info </dev/null | sed -n 's/^backend *: *//p' | tr -d '\r')
case "$BACKEND" in
  sqlite) ;;
  postgresql) [ "$STORE_KEPT" = 1 ] || stop "the store is on PostgreSQL and is not in the archive: take a pg_dump of it, then --store-is-backed-up" ;;
  *) stop "store-info names no backend this script knows: '$BACKEND'" ;;
esac

docker tag "$(docker inspect dbabrain --format '{{.Image}}')" "$IMAGE:$OLD"     # by what runs, before a pull moves the name
docker pull "$IMAGE:$TO"
NEW=$(docker run --rm "$IMAGE:$TO" dbabrain --version)
[ "$NEW" != "$OLD" ] || { say "$OLD runs already: nothing to do"; exit 0; }
say "From $OLD to $NEW. Read its 'Upgrading' first: https://github.com/tanthanhkaka01/dba-brain/blob/main/docs/releases/v$NEW.md"
say "What runs now is cut when the node stops:"
docker compose exec -T dbabrain sh -c 'for p in /proc/[0-9]*/cmdline; do tr "\0" " " < "$p"; echo; done' </dev/null 2>/dev/null \
  | grep -oE 'dbabrain\.[a-z_]+\.cli .*' | grep -v '^dbabrain\.webhost' | sort -u >&2 || say "  nothing but the daemon and the web host"
sure "Stop the node, save it and upgrade?"

(umask 077; mkdir -p "$KEPT") || stop "$KEPT cannot be made, and the archive goes there"
docker compose stop
# From here the node is down: whatever ends this script says so.
trap 'say "STOPPED HALFWAY, and the node is down. Start $OLD again: DBABRAIN_TAG=$OLD in .env, then docker compose up -d. The archive, if it was written: ${ARCHIVE:-none}"' ERR
ARCHIVE=$KEPT/$(date -u +%Y%m%dT%H%M%SZ)_$OLD.tgz
printf 'version=%s\nstore=%s\n' "$OLD" "$BACKEND" > .dbabrain_upgrade
WHAT="./.dbabrain_upgrade ./config.json ./data ./assets ./docker-compose.yml ./.env"
[ "$BACKEND" = sqlite ] && for f in runtime/dbabrain.sqlite runtime/dbabrain.sqlite-wal runtime/dbabrain.sqlite-shm; do if $SUDO test -e "$f"; then WHAT="$WHAT ./$f"; fi; done
again() { pin "$OLD"; docker compose up -d; stop "$*. $OLD runs again; the archive is $ARCHIVE"; }
(umask 077; $SUDO tar -czf - --numeric-owner $WHAT > "$ARCHIVE") || again "the archive could not be written"
rm -f .dbabrain_upgrade
IN=$(tar -tzf "$ARCHIVE")
grep -qx './data/encrypted_secret_text.json' <<<"$IN" || again "the archive has no secret store in it"
[ "$BACKEND" != sqlite ] || grep -qx './runtime/dbabrain.sqlite' <<<"$IN" || again "the archive has no store in it: this node's is not runtime/dbabrain.sqlite"
say "Saved: $ARCHIVE"

pin "$TO"
undo() { $SUDO tar -xzpf "$ARCHIVE" --numeric-owner ./data; pin "$OLD"; docker compose up -d; stop "$*. The files are back and $OLD runs again; the archive is $ARCHIVE"; }
once common upgrade-config '{}' >/dev/null || undo "$NEW cannot take this node's files"
once common upgrade-config '{"dry_run": false}' >/dev/null || undo "upgrade-config stopped at a conflict"
once db --config config.json init >/dev/null || stop "the store did not take $NEW: ./upgrade.sh --back $ARCHIVE"
once db --config config.json sync-config '{}' >/dev/null || stop "sync-config failed: ./upgrade.sh --back $ARCHIVE"
docker compose up -d
healthy "$NEW" || stop "$NEW did not come up: docker compose logs dbabrain, or ./upgrade.sh --back $ARCHIVE"
say "DONE: $NEW runs. The way back, store included: ./upgrade.sh --back $ARCHIVE"
