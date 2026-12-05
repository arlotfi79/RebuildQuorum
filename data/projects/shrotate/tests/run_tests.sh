#!/bin/sh
# Minimal test runner: run with "sh tests/run_tests.sh".
set -eu
here=$(dirname "$0")
bin="$here/../bin/shrotate"

out=$(echo hello | sh "$bin" 13)
[ "$out" = "uryyb" ] || { echo "FAIL rot13"; exit 1; }
out=$(echo uryyb | sh "$bin" -d 13)
[ "$out" = "hello" ] || { echo "FAIL decode"; exit 1; }
out=$(echo Abc | sh "$bin" 0)
[ "$out" = "Abc" ] || { echo "FAIL zero"; exit 1; }
echo "all tests passed"
