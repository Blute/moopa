#!/usr/bin/env bash
#
# Regression harness for scripts/local-stacks.mjs. A stand-in docker reports two Compose projects, one whose folder
# exists and one whose folder is gone, and records what it is asked to stop. Real Docker is never called.
#
# Run from Moopa's root:
#   bash scripts/test_local_stacks.sh

set -euo pipefail

script="$PWD/scripts/local-stacks.mjs"
tmpdir="$(mktemp -d)"
trap 'rm -rf "$tmpdir"' EXIT
mkdir -p "$tmpdir/bin" "$tmpdir/kept"
cat > "$tmpdir/bin/docker" <<SH
#!/usr/bin/env bash
case "\$1" in
  ps) [ -n "\${DOCKER_DOWN:-}" ] && exit 1; [ -n "\${DOCKER_EMPTY:-}" ] || printf 'a1\nb1\nb2\nc1\nd1\ne1\n' ;;
  inspect)
    labels='{"com.docker.compose.project":"%s","com.docker.compose.project.working_dir":"%s"}'
    printf "a1 2020-01-01T00:00:00Z \$labels\n" kept "$tmpdir/kept"
    printf "b1 2020-01-01T00:00:00Z \$labels\n" left "$tmpdir/deleted"
    printf "b2 2020-01-01T00:00:00Z \$labels\n" left "$tmpdir/deleted"
    echo 'c1 2020-01-01T00:00:00Z {}'
    echo 'd1 2020-01-01T00:00:00Z null'
    echo 'e1 2020-01-01T00:00:00Z {"com.docker.compose.project":"nofolder"}' ;;
  *) echo "\$*" >> "$tmpdir/calls" ;;
esac
SH
chmod +x "$tmpdir/bin/docker"
export PATH="$tmpdir/bin:$PATH"

fail() { echo "FAIL: $1"; exit 1; }

out=$(node "$script")
grep -q '^FOLDER GONE  left  2 container' <<<"$out" || fail "a project whose folder is gone is marked"
grep -q '^running      kept  1 container' <<<"$out" || fail "a project whose folder exists is not marked"
! grep -q nofolder <<<"$out" || fail "a container with no folder label is left out"
[ ! -e "$tmpdir/calls" ] || fail "listing changes nothing"
echo "ok: lists, and stops nothing"

node "$script" --stop-gone >/dev/null
[ "$(cat "$tmpdir/calls")" = "stop b1 b2" ] || fail "--stop-gone stops only the project whose folder is gone"
echo "ok: --stop-gone stops only what has no folder"

if node "$script" --stop-all >/dev/null 2>&1; then fail "an unknown option is refused"; fi
if DOCKER_DOWN=1 node "$script" >/dev/null 2>&1; then fail "Docker not answering is an error"; fi
[ "$(DOCKER_EMPTY=1 node "$script")" = "No Compose projects are running." ] || fail "nothing running"
echo "ok: refuses unknown options, reports Docker being down"
