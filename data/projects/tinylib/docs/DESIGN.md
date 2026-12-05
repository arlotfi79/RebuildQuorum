# tinylib design notes

## Goals

- Stay under a thousand lines of C.
- No global state, so the library is safe to use from several threads as
  long as a given hash table is used by one thread at a time.
- Keep the public headers readable without the documentation.

## Saturating arithmetic

`tl_add_sat` checks for overflow before adding, so it never relies on
undefined behaviour of signed overflow.

## Hash table

Chained buckets, djb2 hashing, no resizing. Callers choose the bucket count
when they create the table. Keys are copied; values are plain ints.

## Generated files

The generation step (`tools/gen.py`) produces three files that are not kept
in git:

1. `include/tinylib_version.h`
2. `ChangeLog`
3. `docs/API.md`

## Non-goals

- Unicode awareness.
- A stable ABI between minor versions.
