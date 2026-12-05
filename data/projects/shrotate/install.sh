#!/bin/sh
# Install shrotate under $PREFIX (default /usr/local).
set -eu

PREFIX=${PREFIX:-/usr/local}
src=$(dirname "$0")

mkdir -p "$PREFIX/bin" "$PREFIX/lib/shrotate" "$PREFIX/share/man/man1"
cp "$src/bin/shrotate" "$PREFIX/bin/shrotate"
cp "$src/lib/shrotate/rot.sh" "$PREFIX/lib/shrotate/rot.sh"
cp "$src/man/shrotate.1" "$PREFIX/share/man/man1/shrotate.1"
echo "installed shrotate to $PREFIX"
