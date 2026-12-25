#!/usr/bin/env bash
#
# Regression harness for application.lib.signin's logout(): a request still running in the session, which saves its
# signed-in copy while the session is being signed out, doesn't sign the browser back in (docs/signin.md).
# Starts a throwaway PostgreSQL and RustCFML in Docker, sharing one container's network, with sessions kept in the
# database as a hosted project's are. scripts/signout_test/fixture.sql makes that late save happen every time. Nothing outside them and
# a temporary directory is touched.
#
# Needs Docker. Run from Moopa's root:
#   bash scripts/test_signout.sh
#   RUSTCFML_IMAGE=ghcr.io/rustcfml/rustcfml:<version> bash scripts/test_signout.sh

set -euo pipefail

root="$PWD"
engine_image="${RUSTCFML_IMAGE:-ghcr.io/rustcfml/rustcfml:v0.748.0}"
pg_image="${PG_IMAGE:-postgres:16-alpine}"

if [ ! -f "$root/lib/signin.cfc" ] || [ ! -f "$root/scripts/signout_test/fixture.sql" ]; then
  echo "Run from Moopa's root." >&2
  exit 2
fi
command -v docker > /dev/null || { echo "Docker is required." >&2; exit 2; }

name="moopa-signout-$$"
tmpdir="$(mktemp -d)"
cleanup() {
  docker rm -f "$name-app" "$name-db" > /dev/null 2>&1 || true
  rm -rf "$tmpdir"
}
trap cleanup EXIT
fail() {
  echo "FAIL $1" >&2
  docker logs "$name-app" >&2 2>&1 || true
  exit 1
}

# A throwaway database with no password, reachable only from the engine, which shares its network and whose port this is.
docker run -d --name "$name-db" -p 127.0.0.1::80 -e POSTGRES_DB=probe -e POSTGRES_USER=probe \
  -e POSTGRES_HOST_AUTH_METHOD=trust "$pg_image" > /dev/null
sql() { docker exec -i "$name-db" psql -X -q -A -t -v ON_ERROR_STOP=1 -h 127.0.0.1 -U probe -d probe; }
for _ in $(seq 1 60); do
  # The image's init runs a temporary server first, so wait for the real one on TCP.
  if docker exec "$name-db" pg_isready -h 127.0.0.1 -U probe -d probe > /dev/null 2>&1; then break; fi
  sleep 1
done
sql < "$root/scripts/signout_test/fixture.sql"

docker run -d --name "$name-app" --network "container:$name-db" -v "$root:/moopa:ro" \
  -e RUSTCFML_WEBROOT=/moopa/scripts/signout_test/www -e RUSTCFML_PORT=80 -e RUSTCFML_MODE=dev "$engine_image" > /dev/null
site="http://$(docker port "$name-db" 80/tcp | head -n 1)"
jar="$tmpdir/cookies"
page() { curl -sS -b "$jar" -c "$jar" "$site/$1"; }

for _ in $(seq 1 30); do
  if [ "$(page who.cfm 2> /dev/null || true)" = "no auth, no signin" ]; then break; fi
  sleep 1
done

page signin.cfm > /dev/null
[ "$(page who.cfm)" = "auth, signin" ] || fail "the probe didn't sign in: $(page who.cfm)"
cp "$jar" "$tmpdir/before"

[ "$(curl -sS -o /dev/null -w '%{http_code}' -b "$jar" -c "$jar" "$site/logout.cfm")" = "302" ] || fail "signing out didn't go home"
[ "$(echo 'SELECT count(*) FROM late_saves' | sql)" -ge 1 ] || fail "the session didn't move to a new id"
if cmp -s "$tmpdir/before" "$jar"; then fail "the browser kept its old session"; fi
[ "$(page who.cfm)" = "no auth, no signin" ] || fail "signed out, but the browser is still signed in: $(page who.cfm)"
[ "$(curl -sS -b "$tmpdir/before" "$site/who.cfm")" = "no auth, no signin" ] || fail "the old session is still signed in"

echo "PASS signing out holds against a late save of the session"
