#!/bin/sh
set -eu
here=$(pwd -P)
script_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P)
if [ "$here" != "$script_dir" ] || [ ! -f compose.yaml ] || [ ! -f radar.py ]; then
    echo "Change into the event-scout checkout and run ./install.sh there." >&2
    exit 1
fi
docker compose version >/dev/null
docker info >/dev/null
umask 077
mkdir -p config data
if [ ! -e radar.env ]; then cp radar.env.example radar.env; fi
if [ ! -e config/sources.json ]; then cp sources.json config/sources.json; fi
docker compose --env-file ./radar.env config --quiet
# Recreate to reload Python and refresh file bind mounts after a Git checkout.
docker compose --env-file ./radar.env up -d --force-recreate
docker compose --env-file ./radar.env ps
