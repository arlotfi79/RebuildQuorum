# wordtally

Count words in text files and print the most common ones. A small pure
Python package used as a toy project for release verification.

## Install

    pip install .

Optional speed-up: the `fastcount` extension, listed in `requirements.txt`
and available from https://packages.example.org/fastcount/ .

## Use

    python -m wordtally notes.txt --top 10
    python -m wordtally a.txt b.txt --min-length 4

## Generated files

`python tools/gen.py` writes `src/wordtally/_version.py`, `ChangeLog` and
`docs/reference.txt`. They are not stored in git.
