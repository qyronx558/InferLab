#!/bin/sh
# Turn mounted secret files into the environment variables the apps already read.
# Values never appear in `docker inspect`, image layers or Compose files.
set -eu

if [ -r /run/secrets/db-password ]; then
  INFERLAB_DATABASE_URL="postgresql+psycopg://inferlab:$(cat /run/secrets/db-password)@db:5432/inferlab"
  export INFERLAB_DATABASE_URL
fi
if [ -r /run/secrets/admin-password-hash ]; then
  INFERLAB_ADMIN_PASSWORD_HASH="$(cat /run/secrets/admin-password-hash)"
  export INFERLAB_ADMIN_PASSWORD_HASH
fi

# exec keeps the app as the signal target so `docker compose stop` is graceful.
exec "$@"
