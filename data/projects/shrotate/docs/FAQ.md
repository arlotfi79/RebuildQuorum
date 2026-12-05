# shrotate FAQ

## Is this encryption?

No. A rotation cipher is trivially broken. Use it for puzzles only.

## Why shell?

To keep the toy project free of build steps. The only generated pieces
are the `VERSION` file, the `ChangeLog` and the reference document.

## Where do I report problems?

The issue tracker lives at https://example.org/shrotate/issues .

## How do I install somewhere else?

Set `PREFIX`:

    PREFIX=$HOME/.local ./install.sh

The script only copies three files and creates directories under the
prefix.

## Does it work on macOS?

Yes, with the system `tr` and `cut`.
