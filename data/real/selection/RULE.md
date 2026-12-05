# Selection rule for the sets `dev2` and `heldout3`

Written on 2026-11-30, before the ranking was downloaded and before any of the releases it
selects was fetched, read or compared. It is applied mechanically by `select.py` in this
directory; `selection-log.md` records, for every project the walk looked at, whether it was
taken and, if not, the first check it failed. Nobody picks or drops a project by hand, and no
check looks at how a release compares with its rebuild.

## Why two new sets

The explanations of "explain or hold" (decision D-057) were first designed on releases that had
already been compared, including the second held-out set. To measure them fairly, new releases
are needed. They are split in two by position, before anything is compared:

- `dev2`: genuine releases only, compared with no model, used to see which floor-covered
  differences occur and to design explanations. It is development data.
- `heldout3`: the test. The code is frozen and tagged before any of its releases is compared,
  and nothing is changed afterwards because of what it shows.

## Source

The 30-day download ranking of PyPI published at
`https://hugovk.github.io/top-pypi-packages/top-pypi-packages.min.json`, as downloaded on the
day the rule is applied. The sha256 of the downloaded file and its first 400 rows are kept in
this directory.

## The walk

Projects are taken in ranking order, from rank 1, until 30 qualify or rank 400 is reached. A
project qualifies if it passes every check below, in this order. Names are compared in their
normalised form (PEP 503).

1. **Not used before.** The project is none of: six, idna, colorama, packaging, tomli, click,
   attrs, requests, urllib3, jinja2, flask, markupsafe, pyyaml, python-dateutil, pluggy.
2. **Two final releases with a small sdist and a pure-Python wheel.** Take the project's
   releases on PyPI whose version parses under PEP 440, is neither a pre-release nor a
   development release, and has no yanked file; order them by version; take the two highest.
   Each of the two must have an sdist ending in `.tar.gz` of at most 1,000,000 bytes and a wheel
   whose file name ends in `-none-any.whl`.
3. **One GitHub repository.** Among the project's URLs on PyPI (the `project_urls` of the
   highest release, and `home_page`) exactly one distinct `github.com/<owner>/<repository>` is
   named, ignoring a trailing `.git`, a trailing slash, letter case and anything after the
   repository name.
4. **A tag for each release.** For each of the two versions, the repository has exactly one tag
   among `v<version>`, `<version>`, `<name>-<version>`, `<name>-v<version>`,
   `<name>_<version>` and `release-<version>` (the name as on PyPI and in its normalised form).
   The pinned commit is the commit the tag points to (the peeled commit of an annotated tag).
5. **A permissive licence.** Every licence the highest release names on PyPI (licence
   expression, licence field or classifiers) is one of MIT, BSD-2-Clause, BSD-3-Clause,
   Apache-2.0, ISC, PSF-2.0, 0BSD, Unlicense, Zlib; and the licence file at the pinned commit of
   the highest release agrees. A project that names no licence on PyPI, or names any other, does
   not qualify.
6. **Built from the repository root.** At each of the two pinned commits the repository root has
   a `pyproject.toml`, `setup.cfg` or `setup.py` that names this project in a literal (`name` in
   `[project]`, in `[tool.poetry]`, in `[metadata]`, or a `name=` string argument in `setup.py`).

The checks keep the selection to what the existing tracked-files rebuild can compare (a
pure-Python project built from its repository root) and bound the cost of a run (the size
limit). They lean the selection towards small, simple projects; that is a limit of the result.

## The split

The qualifying projects are numbered 1 to 30 in the order found. Projects 1, 4, 7, ..., 28 form
`dev2` (10 projects, 20 releases). The other 20 form `heldout3` (40 releases).

## Pins

For each release: the sdist's URL, file name, size and sha256 as PyPI lists them, with the
sha256 checked against the downloaded file; the tag and the pinned commit. Nothing from a
downloaded file is executed. `heldout3` projects also get plant hints in the format of
`releases-heldout2.yaml`, each checked against both releases' git trees and sdists; the planted
text is inert (URLs on `packages.example.net` only). Reading a file to write a hint is allowed;
running the comparison tool on a `heldout3` release before the freeze is not.
