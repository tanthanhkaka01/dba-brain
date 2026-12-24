#!/usr/bin/env bash
# Entrypoint for the DBA Ops Assistant container.
#
#   daemon [args...]  run the app-command scheduler (default CMD). The decryption passphrase is
#                     never an argument, nor in the container's environment: `ps` and
#                     `docker inspect` would show it for the container's life. The compose file
#                     names an unlock file in memory, the daemon starts locked, and the passphrase
#                     is written there (docker-compose.yml says how).
#   shell             drop into an interactive bash shell
#   <command...>      exec verbatim, e.g.:
#                       docker run --rm dbabrain dbabrain --version
#                     One that reads a secret runs in the unlocked daemon's container, and asks it:
#                       docker exec dbabrain_daemon python -m dbabrain.metrics.cli --config config.json collect --dry-run
#
# DBABRAIN_CONFIG       config path passed to the daemon (default: config.json)
# DBABRAIN_DAEMON_DELAY daemon scan delay in seconds (default: 2)
#
# The decryption passphrase is never stored in the image, the compose file or any env file.
set -euo pipefail

CONFIG="${DBABRAIN_CONFIG:-config.json}"

# The image runs as a non-root user (uid 10001). `data/`, `logs/` and `runtime/` are bind mounts
# owned by whoever created them on the host, so an unwritable one is the first thing that goes
# wrong — and it surfaces as a traceback from whichever component wrote first, which reads as a
# broken toolkit rather than as a permission. Said once, here, with the fix in it.
for required in logs runtime; do
  if [ -d "$required" ] && [ ! -w "$required" ]; then
    cat >&2 <<UNWRITABLE
$required/ is not writable by uid $(id -u), which is what this image runs as.

It is a bind mount, so the host owns it. Either:
  chown -R $(id -u):$(id -g) <host path>      # give this user the directory
  docker run --user 0:0 ...                   # or run as root, as older images did
UNWRITABLE
    exit 1
  fi
done

case "${1:-daemon}" in
  # `docker run <image> --help` is how the documentation tells a reader to check the image before
  # trusting it with anything, and it used to fall through to `exec --help` and die on a
  # "command not found" that names neither the image nor what it can do. An image whose first
  # documented command fails is worse than one with no documented command.
  --help|-h|help)
    cat <<'USAGE'
dbabrain - DBA operations toolkit.

  docker run <image>                      run the scheduler (default; needs data/ and a config)
  docker run <image> shell                an interactive shell in the container
  docker run <image> dbabrain --help        any toolkit command; dbabrain is on the PATH
  docker run <image> dbabrain init          write a starter tool root into the working directory

The scheduler reads $DBABRAIN_CONFIG (default: config.json) and expects data/, logs/ and runtime/
to be present and writable. This image runs as a non-root user, so bind mounts must be writable
by it - the error names the uid and the fix if they are not.
USAGE
    exit 0
    ;;
  daemon)
    shift || true
    exec python -m dbabrain.jobs.daemon --config "$CONFIG" --delay-seconds "${DBABRAIN_DAEMON_DELAY:-2}" "$@"
    ;;
  shell)
    exec /bin/bash
    ;;
  *)
    exec "$@"
    ;;
esac
