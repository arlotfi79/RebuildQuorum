# shrotate

Letter-rotation (Caesar cipher) filter written in POSIX shell. A toy
project for release verification.

## Use

    echo hello | bin/shrotate 13
    bin/shrotate -d 3 < message.txt

## Install

    ./install.sh              # installs under /usr/local
    PREFIX=$HOME/.local ./install.sh

## Generated files

`python tools/gen.py` writes `VERSION`, `ChangeLog` and `docs/reference.txt`.
They are not stored in git.

Homepage: https://example.org/shrotate
Source mirror: https://mirror.example.com/shrotate/
