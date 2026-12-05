#!/usr/bin/env bash
# Clean-clone reproduction check: clone the committed state, install, test and rerun the
# evaluation in the given mode. In replay mode the regenerated tables are compared with the
# committed copy; in mock mode (stand-in model, no committed copy) the run must finish and
# write its tables.
#   verification/clean_clone.sh [mock|replay]      ALLOW_DIRTY=1  KEEP_CLONE=1
# The clone is made from the local path; nothing is fetched or pushed. The clone runs under
# `env -i` with only PATH, HOME, LANG, TMPDIR and PYTHON, so nothing else from the caller's
# environment (keys, RQ_ variables) reaches it.
set -eu

MODE="${1:-mock}"
case "$MODE" in mock|replay) ;; *) echo "usage: $0 [mock|replay]" >&2; exit 2;; esac

ROOT="$(cd "$(dirname "$0")/.." && pwd)"

dirty="$(git -C "$ROOT" status --porcelain --untracked-files=no)"
if [ -n "$dirty" ] && [ "${ALLOW_DIRTY:-0}" != "1" ]; then
  echo "Refusing to run: tracked files have uncommitted changes, and this check clones the" >&2
  echo "committed state only, so they would not be tested. Commit them, or set ALLOW_DIRTY=1." >&2
  echo "$dirty" >&2
  exit 2
fi

TMP="$(mktemp -d)"
cleanup() {
  if [ "${KEEP_CLONE:-0}" = "1" ]; then echo "clone kept at $TMP/clone"; else rm -rf "$TMP"; fi
}
trap cleanup EXIT

CLONE="$TMP/clone"
FAILED=""

# in_clone <command...>: run in the clone under a scrubbed environment.
in_clone() {
  ( cd "$CLONE" && env -i PATH="$PATH" HOME="$HOME" LANG="${LANG:-C.UTF-8}" \
      ${TMPDIR:+TMPDIR="$TMPDIR"} ${PYTHON:+PYTHON="$PYTHON"} "$@" )
}

# step <name> <command...>: run, print one line with the duration.
step() {
  name="$1"; shift
  log="$TMP/step.log"
  t0="$(date +%s)"
  if "$@" >"$log" 2>&1; then rc=0; else rc=$?; fi
  t1="$(date +%s)"
  if [ "$rc" -eq 0 ]; then
    printf '  %-28s ok    %4ss\n' "$name" "$((t1 - t0))"
  else
    printf '  %-28s FAIL  %4ss\n' "$name" "$((t1 - t0))"
    tail -n 40 "$log" | sed 's/^/    | /'
    FAILED="$name"
    return 1
  fi
}

finish() {
  if [ -n "$FAILED" ]; then echo "clean-clone check ($MODE): FAIL: $FAILED"; exit 1; fi
  echo "clean-clone check ($MODE): PASS"
  exit 0
}

compare_tables() {  # compare_tables <committed> <regenerated>
  if [ ! -f "$1" ]; then
    echo "committed copy $1 does not exist; run the matrix first and commit its tables" >&2
    return 1
  fi
  if [ ! -f "$2" ]; then echo "regenerated tables $2 not found" >&2; return 1; fi
  cmp "$1" "$2" || { diff -u "$1" "$2" | head -n 40 >&2; return 1; }
}

echo "clean-clone check ($MODE): cloning committed state of $ROOT"
step "git clone" git clone --quiet "$ROOT" "$CLONE" || finish
step "make setup" in_clone make setup || finish
step "make test" in_clone make test || finish

if [ "$MODE" = "mock" ]; then
  step "make eval-mock" in_clone make eval-mock || finish
  step "mock tables written" test -s "$CLONE/output/mock/tables.md" || finish
else
  SAVED="$TMP/committed-tables.md"
  if [ -f "$CLONE/output/results/tables.md" ]; then cp "$CLONE/output/results/tables.md" "$SAVED"; fi
  step "make eval-replay" in_clone make eval-replay || finish
  step "compare replay tables" compare_tables "$SAVED" "$CLONE/output/results/tables.md" || finish
fi
finish
