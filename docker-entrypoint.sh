#!/bin/sh
# Volumes (Fly.io, docker -v) are mounted root-owned: hand /data to the unprivileged `app`
# user, then drop root and exec the command (uvicorn) as PID 1 so it receives SIGTERM.
set -e
if [ "$(id -u)" = "0" ]; then
    chown app /data
    exec setpriv --reuid=app --regid=app --init-groups "$@"
fi
exec "$@"
