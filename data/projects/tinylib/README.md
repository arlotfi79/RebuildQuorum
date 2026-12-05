# tinylib

A tiny C library with saturating arithmetic, a few string helpers and a
small string-keyed hash table. It exists as a toy project for testing
release verification.

## Building

    make            # runs tools/gen.py, then builds libtinylib.a
    make check      # builds and runs the unit tests

The generation step writes `include/tinylib_version.h`, `ChangeLog` and
`docs/API.md`. None of these are stored in git.

## Dependencies

None at run time. The optional test corpus can be fetched from
https://downloads.example.org/tinylib/corpus-1.2.tar.gz and unpacked into
`tests/corpus/`.

Project page: https://example.org/tinylib
