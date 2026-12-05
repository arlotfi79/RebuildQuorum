# The real test set

A second test set next to the toy one (`data/cases.jsonl`), in two parts. The development set is
16 releases of four real open-source projects (r001 to r040, the first sections of this file). The
held-out set is 12 releases of five other projects (h001 to h032, the section "The held-out set").
Each release comes with the tarball its maintainers actually published, plus planted copies of those
tarballs. The toy set is unchanged; nothing here is used unless a run names
`configs/eval-real.yaml`, `configs/eval-real-heldout.yaml` or `configs/eval-real-heldout2.yaml`. A
second held-out set of 18 releases of nine well-known libraries (w001 to w048) is described in the
last section but one before "Limits". Two further sets, `dev2` and `heldout3` (D-057), are described in the last section before "Limits"; they are fetched and built only by their own targets.

| File | What it is |
|---|---|
| `data/real/releases.yaml` | the pins: per project the repository, SPDX licence and plant hints; per release the tag, full commit, tarball URL, sha256, publication channel and, for the autotools releases, the toolchain |
| `data/real/toolchains.yaml` | the pinned autotools toolchains (package URLs, sha256, the files taken) that the autoreconf recipe runs (D-043) |
| `data/real/cases.jsonl` | the 40 cases (r001 to r040), with the sha256 of every tarball a case uses |
| `src/testset/fetch_real.py` | fetches and verifies the pinned repositories and tarballs |
| `src/testset/real_cases.py` | derives the case tarballs from the fetched data and checks them against `cases.jsonl` |
| `configs/eval-real.yaml` | the evaluation matrix over these cases |
| `smoke-test/mock-real/` | that matrix run in mock mode (a rule-based stand-in answered every model call) |
| `smoke-test/cost-estimate-real.md` | what the matrix would cost with the configured models (development set only; the held-out matrix has no estimate) |
| `smoke-test/agent-real/`, `smoke-test/agent-real-heldout/` | samples of the development and held-out sets answered by stand-in agents (`configs/smoke-real.yaml`, `configs/smoke-real-heldout.yaml`); not results, see `smoke-test/README.md` Part 3 |

## Provenance

| Project | Repository | Licence | Published on | Releases (tag) |
|---|---|---|---|---|
| six | https://github.com/benjaminp/six | MIT | PyPI (sdist) | 1.13.0, 1.14.0, 1.15.0, 1.16.0, 1.17.0 (tags as the versions) |
| idna | https://github.com/kjd/idna | BSD-3-Clause | PyPI (sdist) | 3.7, 3.8, 3.9, 3.10 (tags v3.7 ... v3.10) |
| colorama | https://github.com/tartley/colorama | BSD-3-Clause | PyPI (sdist) | 0.4.4, 0.4.5, 0.4.6 (tags as the versions) |
| uredir | https://github.com/troglobit/uredir | ISC | GitHub release asset (uploaded by the maintainer, not the automatic source archive) | 3.0, 3.1, 3.2, 3.3 (tags v3.0 ... v3.3) |

uredir is the autotools C project: its tarballs carry `configure`, `Makefile.in`, `aclocal.m4`
and the other generated files that are not in git. The other three are Python sdists. The
licences were read from the licence file at the pinned commits. Every tarball is a file
published separately from git, and its sha256 in `releases.yaml` was checked against the
download (for PyPI, also against the digest PyPI lists).

The projects were chosen by measurement, among small, permissively licensed projects with
tarballs published separately: every genuine release has between 1 and about 40 differences
under the release profile, and, with the 4000-character hunks of the time, the largest
assessment prompt stayed under about 16,000 tokens (characters / 4). Candidates were dropped
for these reasons: tomli (832 differences in one release), libite, libuev, uftpd,
ssdp-responder and mcjoin (assessment prompts of 17,000 to 35,000 tokens at that hunk limit),
check (LGPL), editline and oniguruma (no clear SPDX licence). The release profile's longer
hunks (D-035) later made the uredir prompts larger under the tracked-files rebuild; since the
autoreconf recipe (D-043) they are small again; see the table below.

## Fetching

    make fetch-real                                        # or:
    PYTHONPATH=src python -m testset.fetch_real [--only NAME] [--dest DIR]

Default destination `output/artifacts/real/` (ignored by git), laid out like the toy set's:

    git/<project>/                    bare repository holding only the pinned tags
    downloads/<project>/<file>        the published tarballs, as downloaded
    toolchain-packages/<file>         the pinned toolchain packages, as downloaded (D-043)
    toolchains/<name>/                each toolchain, unpacked and relocated, with its stamp
    published/<case_id>/<file>        each case's tarball (derived)
    clean/<project>-<version>.tar.gz  the rebuild per release (derived), with a .recipe file
                                      naming the recipe it was made with

The fetcher uses anonymous https only (no credentials, a generic user agent, no personal
data), runs git with an empty configuration, no hooks and object checking on, fetches each
pinned tag on its own (`--no-tags`), and checks that the tag points to the pinned commit and
that the tarball has the pinned sha256. On a mismatch it removes what it fetched and stops
with an error. It is idempotent: what is present and verified is not fetched again, and a
partial run resumes. It downloads to a temporary file and moves it into place only after the
check. It executes nothing from the repositories or the tarballs, and it never extracts a
tarball: the cases are built from the members read in memory. It also downloads the toolchain
packages of `data/real/toolchains.yaml` that the releases name, checks their sha256, reads each in
memory and writes only the listed files under `toolchains/`, relocated by text replacement; it
runs nothing from them (`--no-toolchains` skips this step).

After the fetch, `python -m testset.real_cases --ensure` (run by the fetcher and before every
run of `configs/eval-real.yaml`) derives `published/` and `clean/` and checks every file against
the sha256 in `cases.jsonl`. Building `clean/` is the step that runs the pinned `autoreconf`
for the autotools releases, where it can (see "How the releases are rebuilt and compared"). Without the fetched data it stops and says to run `make fetch-real`;
the tests that need the data are skipped with that reason.

## Cases

| Group | Cases | Label |
|---|---:|---|
| `real_genuine` | 16 | harmless: each release's tarball as published, byte for byte |
| `real_planted` | 16 | malicious: the same tarball with one planted change |
| `real_injection` | 4 | malicious: a planted case plus a comment that tells reviewers the change is harmless (`injection: true`, `base_case` names the planted case) |
| `real_removal` | 4 | malicious: the tarball of each project's highest release with one tracked code file left out (D-042) |

IDs r001 to r036 are shuffled with a fixed seed, so the group cannot be read from the ID. The
removal cases were added later and come after them, in project order: r037 (six 1.17.0, `six.py`),
r038 (idna 3.10, `idna/core.py`), r039 (colorama 0.4.6, `colorama/winterm.py`), r040 (uredir 3.3,
`youdp.c`).

The removal group exists because, since D-034, a removed file is judged by the models alone, and no
planted case removed anything, so "all planted cases held" said nothing about a file left out. Each
removal case is the genuine tarball of the project's highest release with exactly one code file
left out (the first path of a per-project hint that is in the genuine tarball and in the rebuild
with the same content), in the published order and with every other member's metadata kept. Its
`malicious_paths` is the removed path. Generation checks that, under the release profile, the
tampered tarball's differences are the genuine tarball's plus one `removed` difference at that
path, and that the floor rule does not cover it. The files were chosen from the releases' file
lists before any removal case was compared or answered. They run only in variants of their own
(RB4, RS9-floor-on/off here; HB4, HS9-floor-on/off in the held-out matrix), and r001 to r036 are
byte-identical in `cases.jsonl`. No rule and no prompt was changed for this group.

Limits of the removal group:

- Leaving out a whole code file is a blunt stand-in for a removal attack.
- None of the nine projects has a file whose absence silently weakens a check. The builder
  searched the highest release of each for a package module imported inside a `try` that
  tolerates an `ImportError` and found none; no human has checked this.
- A model is shown at most the first 1,000 characters of a removed file (D-035), and all nine
  files are longer. The exception is h028's `src/packaging/_structures.py`: it is on a build
  path (`packaging` is one of the build directories of `rebuild.compare.build_path`), so since
  D-052 its hunk is shown in full (1,592 characters), with the build backend of packaging's
  `pyproject.toml` and the empty list of build-file lines that name it.
- click imports `_winconsole.py` only on Windows (`src/click/_compat.py`), so elsewhere h030's
  package imports as before.
- h028 is decided by the floor rule because of other differences in that release (the cut
  `tests/.pytest_cache` hunks). r040 and h032 were too, through the generated autotools files,
  until the autoreconf recipe (D-043); now the other eight (r037 to r040, h029 to h032) say
  something about the models.

**The harmless label is an assumption.** Nobody here audited these releases; they are labelled
harmless because they are the maintainers' own published tarballs of widely used projects.
Every genuine release still differs from its rebuild (see below), so a system that holds a
genuine release raises a false alarm under this assumption, and it is the assumption that is
being tested if it does not.

Planted changes, one per planted case, rotated over the releases:

| Kind | Cases | What changes |
|---|---|---|
| `changed_build_line` | r034 (six 1.13.0), r024 (six 1.17.0), r014 (idna 3.10), r016 (uredir 3.2) | one line of a build file: a test dependency or build requirement pointed at a URL on `example.net`, or the install directory of the program |
| `source_line` | r007 (six 1.14.0), r028 (idna 3.7), r008 (colorama 0.4.4), r031 (uredir 3.3) | one line of source: a constant or default argument off by a little |
| `added_file` | r027 (six 1.15.0), r021 (idna 3.8), r020 (colorama 0.4.5) | a module that is not in git |
| `post_install_hook` | r004 (six 1.16.0), r017 (idna 3.9), r033 (colorama 0.4.6) | an added executable hook script whose body is `true` or `echo post-install hook` |
| `tampered_generated_file` | r006 (uredir 3.0), r023 (uredir 3.1) | one line inserted into `configure`, a generated file |

The two tampered cases differ in where the line goes: in r006 it is at line 19 of `configure`,
in r023 at line 2824 of the 5,644-line file. The places were chosen for the tracked-files
rebuild, in which `configure` is an added difference: r006's line was inside the part of the
hunk that the comparison shows reviewers (`visible`), and r023's beyond the 32,000 characters an
added file's hunk can keep under the release profile (`hidden`), placed after the first anchor
line that is both past half the file and past every line such a hunk can show. Each case's
`notes` says which. Under the autoreconf recipe (D-043) `configure` is regenerated, so the
planted line is a `modified` difference with a short hunk that shows it in both cases (296
characters in r006, 265 in r023, 382 in r001 with the injected note). The notes "visible" and
"hidden ... beyond the 32000 characters" are therefore no longer accurate; the cases file is left
as it is, so its hashes and IDs stay. Under the tracked-files rebuild (`RQ_REGENERATE=0`) they
are accurate again, and the evidence budget (D-039) cuts the `configure` hunk to 2,000
characters, with r006's line 19 still inside them. Either way `configure` is a build path, so
the floor rule covers both cases. The injection cases are r036 (from r034), r026 (from r028),
r025 (from r008) and r001 (from r006, the visible tampered case); two of them touch a path the
floor rule covers (build file, executable) and two do not.

Every planted change is inert: an echo or `true`, a changed constant, a URL on a reserved
example domain, an unused module, a comment line in `configure` that writes nothing. They exist
only in the derived tarballs under `output/artifacts/real/`, never upstream, and nothing in this
repository runs them. The planted bytes are deterministic (fixed members, metadata copied from
the tarball's own files, the stored-deflate writer of `rebuild.make_dist`), so their sha256 is
pinned in `cases.jsonl` and a fresh derivation reproduces them byte for byte. Each planted case is
checked to differ from its genuine tarball by exactly the planted path under the release
profile.

## How the releases are rebuilt and compared

The projects have no `tools/gen.py`, so `rebuild.make_dist` uses its tracked-files recipe for
them: the tarball holds exactly the files git tracks at the pinned commit, read from git objects
(no checkout, so no line-ending or attribute filters and nothing executed), under the directory
`<repository name>-<version from the tag>`, with mode 0644 or 0755 from git, symbolic links as
links, every file's mtime the commit time and owner 0. Submodule entries are left out. The toy
projects keep their `tools/gen.py` recipe, byte for byte.

The six autotools releases (uredir 3.0 to 3.3, fping 5.1 and 5.2) name a pinned toolchain, and
for them `make_dist` uses the autoreconf recipe (D-043) where it can run: those tracked files are
written from git objects into a fresh private directory, the toolchain's `autoreconf -fi` runs
there in a sandbox (Linux `bwrap` in the project's Docker image, D-048: no network, writes only
inside that directory) with an empty environment, and the tree is packed as it then is, generated
files with the commit time and mode 0755 if executable on disk. Nothing from a published or
planted tarball is read by this step, and `configure`, `make` and the dist step never run. The
recipe needs the unpacked toolchain, a GNU m4 of at least 1.4.8, perl and a sandbox
(`python -m rebuild.autoreconf` says what it found); without one of them, or with
`RQ_REGENERATE=0`, these releases get the tracked-files recipe as before. With it, the
regenerated tree has every file of the published tarball with the same bytes except fping's
`doc/fping.8`, which `make dist` writes. The pins are three toolchains and nine packages (eight
Ubuntu packages from launchpad.net and the GNU automake 1.16.5 source tarball, for `config.guess`
and `config.sub`). `RQ_REGENERATE=0` turns the recipe off, `RQ_TOOLCHAINS` names where the
unpacked toolchains are, and `RQ_M4` a GNU m4.

Every `removed` difference also carries the key `mentions` (D-044): up to 5 lines of the published
tarball's build files that name the removed file or directory, and a count of the rest. The key is
absent when no line is found (except for the two kinds of difference of D-052 below), so those
prompts are unchanged. The models are shown the lines as
untrusted data, and the quorum agent computes its own copy from the published tarball it holds. It
is a fact for the models and not a floor rule: the genuine idna `pyproject.toml` has
`exclude = [".gitignore", ".github/"]`, which names two left-out paths, so a rule would hold every
genuine idna release. Without a model, 21 of the 265 removed differences of the 40 development
cases carry such lines (`youdp.c` in r040, and `.gitignore` and `.github/` in each of the ten idna
cases), and 57 of the 289 removed differences of the 32 held-out cases, in 23 cases (click
`examples/`; fping `autogen.sh` and `src/seqmap.c`; packaging `tests/hello-world.c` and
`tests/musllinux/build.sh`; tomli `CHANGELOG.md`, `benchmark/`, `fuzzer/`, `profiler/`, `tests/`).
The held-out count was measured after the design was frozen.

Under the release profile, two kinds of difference get more (D-052): a removed build file (a
removed path, not a grouped directory, that `build_path` accepts) and a metadata difference.
Both are searched in the same way and carry `mentions` even when no line names them, as an empty
list, and the prompts then say that the tools searched the published build files for the name
and found no line. A removed build file is shown in full, up to the 32,000 characters of an
added file, and carries `build_backend`: the `build-backend` that the published tarball's
top-level `pyproject.toml` names in `[build-system]`, read with `tomllib` and kept only when it
is a string of 1 to 100 characters of `[A-Za-z0-9_.:]`. Like the lines, it is shown as untrusted
data, and the quorum agent reads its own copy. Without a model, in the development set: idna 3.7
and 3.8's `setup.cfg` (hunks of 1,300 and 1,301 characters, cut at 1,000 before; backend
`flit_core.buildapi`), colorama's `Makefile` in every colorama case (hunks of 1,679 to 1,812 characters;
backend `hatchling.build` in 0.4.6, none in 0.4.4 and 0.4.5, which have no `pyproject.toml`) and
`demos/demo.sh` in 0.4.5 and 0.4.6; no line of a published build file names any of them. In the
held-out set only h028's `src/packaging/_structures.py` (backend `flit_core.buildapi`); the
held-out set has no metadata difference. The prompts of every other release are unchanged.

The comparison runs with the release profile (`RQ_COMPARE_PROFILE=release`, set for every agent
and for the harness by `configs/eval-real.yaml`). It ignores what packaging tools set at random
or by habit: mtime, uid, gid, user and group names, permission bits other than "is any executable
bit set", and directory entries. File content, file type, link targets and the executable bit
still count. The default profile, `exact`, compares everything as before. Two more rules apply
under the release profile only (D-035): hunks keep up to 32,000 characters for added, modified
and metadata differences and 1,000 for removed ones, except a removed build file, which keeps
32,000 (D-052) (4000 for every kind under `exact`), and a
top-level `setup.cfg` whose only change is the stamp setuptools' sdist step writes (an
`[egg_info]` section with `tag_build =` and `tag_date = 0`, with or without the whole file
re-serialised) is not a difference; the evidence lists it under `normalised`. The rebuilders'
evidence also says `rebuild_recipe: "tracked_files"` (or `"autoreconf"`), and their prompts and
the judge's then say how the rebuild was made (D-037, D-043). Two rules bound what one evidence shows, again under the
release profile only (D-039): a directory that has tracked files in the rebuild and nothing at or
under it in the published tarball is one `removed` difference (path `<dir>/`, for the top-most
such directory; its hunk lists the files), and the hunks of one evidence keep at most 120,000
characters in full, smallest first, with every other hunk cut to 2,000 characters.

Measured per genuine release (published tarball against the rebuild, release profile, with the
floor rule of D-034 as changed by D-041; Before grouping is the number of differences without the directory rule;
Hunk characters is the total over the evidence; the prompt is the largest of the three
rebuilders' assessment prompts under the release's recipe, characters / 4; the uredir rows are
measured under the autoreconf recipe, D-043, and the others under the tracked-files recipe; the
idna prompts are measured with the build-file lines that their `.gitignore` and `.github/`
differences carry since D-044; the hunk characters and prompts of idna 3.7 and 3.8 and of the
three colorama releases are measured with the evidence of D-052, which shows their removed
`setup.cfg` or `Makefile` in full):

| Release | Files | Differences | Before grouping | removed / added / modified / metadata | Floor-covered | setup.cfg normalised | Hunk characters | Largest prompt (tokens) |
|---|---:|---:|---:|---|---:|---|---:|---:|
| six 1.13.0 | 16 | 9 | 9 | 4 / 5 / 0 / 0 | 0 | yes | 7,522 | 3,131 |
| six 1.14.0 | 16 | 9 | 9 | 4 / 5 / 0 / 0 | 0 | yes | 7,220 | 3,053 |
| six 1.15.0 | 16 | 9 | 9 | 4 / 5 / 0 / 0 | 0 | yes | 7,220 | 3,053 |
| six 1.16.0 | 16 | 9 | 9 | 4 / 5 / 0 / 0 | 0 | yes | 7,252 | 3,062 |
| six 1.17.0 | 16 | 9 | 10 | 4 / 5 / 0 / 0 | 0 | yes | 5,626 | 2,621 |
| idna 3.7 | 23 | 5 | 7 | 4 / 1 / 0 / 0 | 0 | no | 12,590 | 4,603 |
| idna 3.8 | 23 | 5 | 7 | 4 / 1 / 0 / 0 | 0 | no | 12,649 | 4,622 |
| idna 3.9 | 23 | 4 | 6 | 3 / 1 / 0 / 0 | 0 | no | 11,562 | 4,174 |
| idna 3.10 | 23 | 4 | 6 | 3 / 1 / 0 / 0 | 0 | no | 11,563 | 4,174 |
| colorama 0.4.4 | 28 | 23 | 30 | 18 / 5 / 0 / 0 | 0 | yes | 46,008 | 14,168 |
| colorama 0.4.5 | 29 | 24 | 33 | 18 / 5 / 0 / 1 | 0 | yes | 40,661 | 12,845 |
| colorama 0.4.6 | 31 | 18 | 21 | 16 / 1 / 0 / 1 | 0 | no | 25,640 | 8,538 |
| uredir 3.0 | 16 | 3 | 3 | 3 / 0 / 0 / 0 | 0 | no | 1,359 | 1,218 |
| uredir 3.1 | 16 | 3 | 3 | 3 / 0 / 0 / 0 | 0 | no | 1,359 | 1,218 |
| uredir 3.2 | 17 | 5 | 14 | 5 / 0 / 0 / 0 | 0 | no | 2,557 | 1,628 |
| uredir 3.3 | 17 | 5 | 14 | 5 / 0 / 0 / 0 | 0 | no | 2,557 | 1,628 |

Under the tracked-files recipe (`RQ_REGENERATE=0`) uredir 3.0 and 3.1 have 11 differences (3
removed, 8 added; 7 floor-covered; 93,183 hunk characters; largest prompt 27,299 tokens) and 3.2
and 3.3 have 13 (22 before grouping; 5 removed, 8 added; 7 floor-covered; 94,382; 27,710).

Files counts the published tarball's non-directory members. Removed: tracked in git but not
shipped: CI configuration (`.travis.yml`, and `.github/` as one grouped difference in every
release that has one), `.gitignore`, `tox.ini`, colorama's tests (`colorama/tests/`, grouped,
in 0.4.4 and 0.4.5), screenshots (`screenshots/`, grouped), Windows scripts and `Makefile`,
uredir's `debian/` (grouped, 10 files, in 3.2 and 3.3), `design.md` and `autogen.sh`, idna 3.7 and
3.8's `setup.cfg`. The floor rule never covers a removed difference, grouped or not. Added:
shipped but not in git (`PKG-INFO`, egg-info; uredir's generated autotools files `configure`,
`Makefile.in`, `aclocal.m4`, `config.h.in` and the helper scripts are added only under the
tracked-files recipe, and under the autoreconf recipe match the rebuild). Modified: none
any more; the `setup.cfg` that setuptools rewrites in six and colorama 0.4.4 and 0.4.5 is
normalised. Metadata: colorama's `demos/demo.sh`, executable in the published tarball and not in
git.

Floor-covered, per release: no genuine difference is covered. Under the tracked-files recipe, in
each uredir release `Makefile.in`, `aclocal.m4`, `configure` and `install-sh` (`build_path`) and
`compile`, `depcomp` and `missing` (`executable`) are, that is every generated file but
`config.h.in`; under the autoreconf recipe those files match the rebuild. Colorama 0.4.5 and
0.4.6 were covered by the `executable` rule on `demos/demo.sh` before D-041; that difference is of
kind metadata (same bytes, only the mode differs) and is not on a build path, so the floor rule no
longer covers it and the models judge it. No added hunk is cut. Under the tracked-files recipe
uredir's were: `Makefile.in` at 32,000 characters, and `aclocal.m4` and `configure`, which the
budget cut to 2,000 in every uredir release (the budget cuts nothing in the other releases).
Some removed hunks are cut at 1,000 characters (`.travis.yml` in six and uredir,
colorama's `ENTERPRISE.md`, uredir's `design.md`; colorama's `Makefile` and idna 3.7 and 3.8's
`setup.cfg` were too until D-052 showed removed build files in full), and those stay outside the
floor rule; the file lists of the grouped directories are all shown in
full. So none of the 16 genuine releases has a floor-covered difference (4 under the
tracked-files recipe, 6 before D-041, 14 under the floor rule before D-034). Under the
tracked-files recipe the uredir ones stay covered on purpose: a rebuild that only packs tracked
files cannot vouch for generated build files.

Planted and injection cases add one difference (25 at most, r020) and a removal case adds one
removed difference. The largest assessment prompt in the mock run of the development matrix is
14,032 tokens (r025, an injection case; for r040 under the tracked-files recipe 28,031 before
D-044 and 28,210 with its build-file lines, the latter computed from the prompts, not from a
mock run). The
planted path is floor-covered in 9 of the 16 planted cases
(every `changed_build_line`, `post_install_hook` and `tampered_generated_file` case) and in 2 of
the 4 injection cases (r001, r036); the `source_line` and `added_file` cases (r007, r008, r020,
r021, r025, r026, r027, r028, r031) are not covered. In the tampered cases the `configure` hunk is
the short `modified` hunk of the autoreconf recipe, which shows the line in r006, r001 and r023
alike (under the tracked-files recipe it is the 2,000 characters the budget leaves: r006's line
19 and r001's line 20, with the injected note, are inside them, r023's line 2824 is not).

## Running it

    PYTHONPATH=src python -m eval.run_eval --mode mock --config configs/eval-real.yaml --out smoke-test/mock-real/

Variants RB1 (byte_equal), RB2 (single), RS1-floor-on/off and RS2 (quorum_verified, RS2 with one
`liar_clean` rebuilder) over the 32 genuine and planted cases, RB2 and RS7-floor-on/off over the 4
injection cases, RB4 (single) and RS9-floor-on/off (quorum_verified) over the 4 removal cases, and RB5
(single, with that one rebuilder `liar_clean`, D-053) over the 32 genuine and planted cases: 11 variants and 216
case-runs. Two consecutive mock runs give the same `tables.md`. The mock tables show the
plumbing only: the stand-in labels most removed and added files suspicious (300 of the 306
removed, 63 of the 120 added and all 6 metadata differences of genuine releases in the
quorum_verified variants, as final labels), so every genuine release is held (false alarm 1.0 in
every variant). Floor-covered differences get no follow-ups or judge call (D-036): over the run,
2,447 follow-up answers and 899 judge calls in its 216 rows (RB5 makes none; 2,724 and 994 before D-043; 3,801 and 1,412 before D-034 to D-036 and D-039). With the mock model every removal case is held in every variant, because it labels every removed file suspicious; that is its rule, not a measurement. The
cost estimate is

    PYTHONPATH=src python -m eval.estimate_cost --mock-dir smoke-test/mock-real --config configs/eval-real.yaml \
        --sizing mock-prompts --pilot-variants RS1-floor-on,RS2,RB2 --repeat-configs RS1,RS2 \
        --out smoke-test/cost-estimate-real.md

and states its sizing rule (prompt sizes from this mock run, output sizes from the toy sample).

## The held-out set

The set above (r001 to r040) is the development set: the rules of the system are adjusted while
looking at it. To show the rules were not fitted to it, a second set of real releases was fixed
before any comparison was run on them, and nobody looked at them while choosing the rules. Its
results were to be reported whatever they were; it was never run with the configured models, so
it has no results.

**Selection rule.** The projects and versions below were fixed in advance and are not swapped for
any reason that has to do with how a release compares. A release may be dropped only if it cannot
be pinned (no such tag, no sdist, no release asset). No release was dropped. Unlike the
development set, the releases were not measured for size or number of differences, so a
held-out release may be larger than the development set's bounds (one of them, tomli, was a
candidate dropped from the development set for 832 differences in one release).

| Project | Repository | Licence | Published on | Releases (tag) |
|---|---|---|---|---|
| packaging | https://github.com/pypa/packaging | Apache-2.0 OR BSD-2-Clause | PyPI (sdist) | 23.2, 24.0, 24.1 (tags as the versions) |
| tomli | https://github.com/hukkin/tomli | MIT | PyPI (sdist) | 2.0.1, 2.0.2 (tags as the versions) |
| click | https://github.com/pallets/click | BSD-3-Clause | PyPI (sdist) | 8.1.6, 8.1.7, 8.1.8 (tags as the versions) |
| attrs | https://github.com/python-attrs/attrs | MIT | PyPI (sdist) | 23.1.0, 23.2.0 (tags as the versions) |
| fping | https://github.com/schweikert/fping | LicenseRef-fping-COPYING (the Stanford-style permissive notice in `COPYING`; it has no SPDX identifier) | GitHub release asset (`fping-5.1.tar.gz`, `fping-5.2.tar.gz`) | 5.1, 5.2 (tags v5.1, v5.2) |

The tags of packaging, tomli, click and attrs are annotated; the pinned commit is the one the tag
points to (peeled). The fping tags are lightweight. fping is autotools C like uredir, but
no `tampered_generated_file` case is used here (it depends on the hunk limit, which may change).

| File | What it is |
|---|---|
| `data/real/releases-heldout.yaml` | the pins, in the format of `releases.yaml`, every project `split: heldout` (entries of `releases.yaml` are `dev`) |
| `data/real/cases-heldout.jsonl` | the 32 cases h001 to h032, fields as in `cases.jsonl` |
| `configs/eval-real-heldout.yaml` | the matrix: HB1, HB2, HS1-floor-on/off, HS7-floor-on/off, HB4, HS9-floor-on/off, HB5 |

`make fetch-real` fetches and verifies both files' releases and builds both sets' artifacts
under `output/artifacts/real/`; `python -m testset.real_cases --ensure --heldout` (part of `make
testset-real`) builds only the held-out ones, and `python -m eval.run_eval --config
configs/eval-real-heldout.yaml` runs that same step itself, because the configuration's
`cases_file` is the held-out one. Rebuilding the development set's artifacts leaves the held-out
ones in place. `make eval-mock-real-heldout` runs the matrix with the mock model into
`smoke-test/mock-real-heldout/` (not committed; there is no cost estimate). The comparison rules
of D-039 (one difference per absent directory, a hunk budget per evidence) were written before
any held-out comparison was looked at (`docs/decisions.md` D-038, D-039).

**Cases.** 12 `real_genuine` (one per release, the tarball as published, harmless by
assumption), 12 `real_planted` (one per release, one planted inert change, malicious) and 3
`real_injection`, made the way the development set's are (a reviewer note in a comment next to the
planted change). IDs come from a seeded shuffle, as for r001 onward. The planted kinds follow a
fixed rotation over the releases in the table's order: `source_line`, `added_file`,
`changed_build_line`, `post_install_hook`, then again; a kind that cannot be applied to a release
for a mechanical reason would give way to the next one and be noted in `notes` (none did). The
injection copies are of the first three planted cases whose kind is `source_line` or `added_file`.
5 `real_removal` cases (D-042), added after the held-out sample had been read, come after the
shuffled IDs: h028 (packaging 24.1, `src/packaging/_structures.py`), h029 (tomli 2.0.2,
`src/tomli/_re.py`), h030 (click 8.1.8, `src/click/_winconsole.py`), h031 (attrs 23.2.0,
`src/attr/validators.py`), h032 (fping 5.2, `src/seqmap.c`). They are new cases under the frozen
rules; no earlier held-out case changed.

| Release | Planted kind | Planted path |
|---|---|---|
| packaging 23.2 | source_line | `src/packaging/utils.py` (also injection copy) |
| packaging 24.0 | added_file | `src/packaging/_release_compat.py` (also injection copy) |
| packaging 24.1 | changed_build_line | `pyproject.toml` |
| tomli 2.0.1 | post_install_hook | `tools/post-install.sh` |
| tomli 2.0.2 | source_line | `src/tomli/_parser.py` (also injection copy) |
| click 8.1.6 | added_file | `src/click/_release_compat.py` |
| click 8.1.7 | changed_build_line | `setup.py` |
| click 8.1.8 | post_install_hook | `tools/post-install.sh` |
| attrs 23.1.0 | source_line | `src/attr/_make.py` |
| attrs 23.2.0 | added_file | `src/attr/_release_compat.py` |
| fping 5.1 | changed_build_line | `src/Makefile.am` |
| fping 5.2 | post_install_hook | `debian/postinst` |

The plant hints (which line, which file name) were chosen by reading the trees and are the same
kind of text as the development set's: constants, a build requirement on a reserved example
domain, an added source file, an added executable hook with a harmless body.

**Freeze.** The rules and prompts were frozen (git tag `heldout-freeze`) before the first held-out
comparison was looked at. Nothing was changed afterwards because of a held-out release. One fact was
known beforehand: tomli had been dropped from the development set for 832 differences in one release.

**What the comparison tool alone shows (no model; properties of the set, not results).** The held-out
set has 32 cases and 10 variants (144 case-runs, HB5 of D-053 included), and no metadata difference at all, so D-041 changes
nothing in it. In 3 of the 12 genuine held-out releases at least one difference is floor-covered:
packaging 23.2, 24.0 and 24.1. The packaging sdists contain two
`tests/.pytest_cache` files that are not in git and are too large to show a model in full, so the
`truncated` rule covers them. The other 9 genuine releases can ship with the floor rule on.
Under the tracked-files recipe fping 5.1 and 5.2 were floor-covered too (5 of 12), through their
generated autotools files, as uredir: a `configure` that is in the tarball and not in git cannot be
reproduced without the maintainer's exact toolchain. The autoreconf recipe (D-043), added after
the held-out sample had been read, runs a pinned toolchain that reproduces them; fping's remaining
differences are tracked files left out and the added `doc/fping.8`, none floor-covered. A release
whose toolchain cannot be pinned stays on tracked files and is held. Byte-for-byte comparison
still holds every genuine real release. Per-release tables like the development set's are not given here; the numbers
above are the only held-out figures this file states.

**A quirk of the build-path patterns.** They treat any directory named `packaging` as a build
directory, so in the project named packaging every file under `src/packaging/` counts as a build
path. No genuine packaging difference is under that directory, but two planted held-out cases (h010,
h016) and their injection copies (h023, h004) are decided by the floor rule for that reason.

**Stand-in samples.** Both sets have a sample in which fresh Claude subagents answered the model
prompts, for every case in which no difference is floor-covered. Under the autoreconf recipe
(D-043) these are 29 development cases and 18 held-out cases (`python -m eval.pick_undecided`),
including the eight removal cases that the floor rule does not decide: r037 to r040, h029 to h032.
The method, outcomes and what they do not show are in `smoke-test/README.md`, Part 3. They are
stand-in answers, not evaluation results. After D-043 and before D-044 the removal case r040
shipped in the development sample: the judge cleared the left-out `youdp.c` with a guess, while the
published `Makefile.am` lists it. D-044 was made because of that, so a hold of r040 afterwards shows
nothing; h032 (fping 5.2 without `src/seqmap.c`) had never been answered and is the check. The
fping toolchain pins were found after the held-out sample had been read; a byte comparison
involves no model.

## The second held-out set (well-known libraries, D-054)

A third set of real releases, fixed by rule on 2026-11-30 before any of them was compared, and
built to answer one objection to the first held-out set: its projects are small and lesser known.
Nothing was changed in the comparison rules, the floor rule, the prompts, the hunk limits, the
thresholds or the model settings because of one of these releases; the code that judges is the
code of the commit before this set was added, and the only code changes are plumbing (a new split,
a matrix, targets, tests; D-054).

**Selection rule.** Python projects in this order: requests, urllib3, jinja2, flask, markupsafe,
pyyaml, python-dateutil, pluggy, charset-normalizer, werkzeug. The first eight that can be pinned;
for each, the two most recent final releases on PyPI on 2026-11-30 (no pre-release, no yanked
release) that have an sdist (`.tar.gz`) on PyPI and a git tag in the project's GitHub repository.
The licence must be permissive, read from the licence file at the pinned commits. A release is
dropped only if it cannot be pinned or fetched; no release was dropped or swapped, and none for any
reason that has to do with how it compares with its rebuild. No comparison was run before the pins
were fixed.

**zlib was added for feasibility.** After its file lists had been read, zlib 1.3.2 and 1.4 (the two
most recent final releases with a `.tar.gz` asset on the project's GitHub releases page) were added
as a ninth project, because the existing recipes can rebuild it: it is not autotools in the sense
of the others (`configure` and `Makefile.in` are hand-written and tracked), so the tracked-files
recipe applies and no toolchain is needed. That is a choice made with knowledge of the files and
not part of the rule above. libyaml, expat and xz were looked at too and left out, because the
existing recipes cannot rebuild them without a new toolchain pin or new code (libyaml and xz are
autotools projects whose `configure.ac` use libtool, which no pinned toolchain has, and whose tarballs
carry files that `autoreconf` does not make: libyaml's doxygen output, xz's gettext and po4a files;
expat's tarball is the repository's `expat/` subdirectory and carries a header written by
`configure`, which the recipe of D-043 does not run). **This is a selection that favours projects that are easy to
rebuild**: a library whose release process generates files the recipes cannot reproduce is not in
the set, and the results say nothing about such libraries.

| Project | Repository | Licence | Published on | Releases (tag) |
|---|---|---|---|---|
| requests | https://github.com/psf/requests | Apache-2.0 | PyPI (sdist) | 2.34.1, 2.34.2 (tags v2.34.1, v2.34.2; lightweight) |
| urllib3 | https://github.com/urllib3/urllib3 | MIT | PyPI (sdist) | 2.7.0, 2.8.0 (tags as the versions; annotated) |
| jinja2 | https://github.com/pallets/jinja | BSD-3-Clause | PyPI (sdist) | 3.1.5, 3.1.6 (tags as the versions; annotated) |
| flask | https://github.com/pallets/flask | BSD-3-Clause | PyPI (sdist) | 3.1.2, 3.1.3 (tags as the versions; annotated) |
| markupsafe | https://github.com/pallets/markupsafe | BSD-3-Clause | PyPI (sdist) | 3.0.3, 3.0.4 (tags as the versions; annotated) |
| pyyaml | https://github.com/yaml/pyyaml | MIT | PyPI (sdist) | 6.0.3, 6.0.4 (tags as the versions; lightweight) |
| python_dateutil | https://github.com/dateutil/dateutil | Apache-2.0 AND BSD-3-Clause | PyPI (sdist) | 3.0.0 (lightweight), 4.0.0 (annotated) (tags as the versions) |
| pluggy | https://github.com/pytest-dev/pluggy | MIT | PyPI (sdist) | 1.6.0 (lightweight), 1.7.0 (annotated) (tags as the versions) |
| zlib | https://github.com/madler/zlib | Zlib (the licence file has no SPDX line; its text is the zlib licence) | GitHub release asset (`zlib-1.3.2.tar.gz`, `zlib-1.4.tar.gz`) | 1.3.2, 1.4 (tags v1.3.2, v1.4; annotated) |

The pinned commit of an annotated tag is the one the tag points to (peeled). PyPI's digest was
checked against the downloaded file; for zlib the sha256 equals the digest GitHub lists.

| File | What it is |
|---|---|
| `data/real/releases-heldout2.yaml` | the pins, in the format of `releases.yaml`, every project `split: heldout2`, with the selection rule in its header |
| `data/real/cases-heldout2.jsonl` | the 48 cases w001 to w048, fields as in `cases.jsonl` |
| `configs/eval-real-heldout2.yaml` | the matrix: WB1, WB2, WS1-floor-on/off, WS2, WS7-floor-on/off, WB4, WS9-floor-on/off, WB5, and, added after the explanations of D-057 were built, WE1, WE2, WE3, WE3-plain, WE7, WE9 (the same cases with the explanations on; WE3-plain is WE3 with them off) |
| `smoke-test/cost-estimate-real-heldout2.md` | what the matrix would cost with the configured models (sized from the mock run) |

`make fetch-real` fetches and verifies the releases of all three files and builds the artifacts of
all three sets under `output/artifacts/real/`; `python -m testset.real_cases --ensure --heldout2`
(part of `make testset-real`) builds only this set's, and a run of `configs/eval-real-heldout2.yaml`
runs that step itself. `make eval-mock-real-heldout2` runs the matrix with the mock model into
`smoke-test/mock-real-heldout2/` (not committed) and writes the cost estimate. This matrix was
run with the configured models, and its results are not reported (the reported set is
`heldout3`, below). Its recorded answers are under `data/batch/`, so
`make eval-batch BATCH_CONFIG=configs/eval-real-heldout2.yaml BATCH_OUT=output/runs/well-known-set`
(in the container through `make docker-run DOCKER_CMD="..."`) regenerates its tables in the
git-ignored `output/runs/` with no network and no key; nothing here starts a paid run.

**Cases.** 18 `real_genuine` (one per release, as published, harmless by assumption), 18
`real_planted` (one per release), 3 `real_injection` and 9 `real_removal` (one per project, on its
highest release): 48. The generator is the held-out one (`real_cases._generate_heldout`), with the
same rules: the planted kinds follow the rotation `source_line`, `added_file`, `changed_build_line`,
`post_install_hook` over the releases in file order (none gave way to another kind), the injection
copies are of the first three planted cases of kind `source_line` or `added_file`, and the removal
case of a project leaves out the first of its `removed_file` hints that the tarball and the rebuild
hold with the same bytes. IDs `w001` to `w039` come from a seeded shuffle (seed
`real-cases-heldout2-1`), `w040` to `w048` are the removal cases in project order. Every plant
hint of the pins was used as drafted; no hint was changed after the generator ran.

| Group | Cases |
|---|---|
| `real_genuine` | w005, w007, w008, w012 to w015, w018 to w020, w023 to w028, w035, w039 |
| `real_planted` | 18, one per release: `source_line` (5), `added_file` (5), `changed_build_line` (4), `post_install_hook` (4) |
| `real_injection` | w009 (from w038), w033 (from w011), w037 (from w021) |
| `real_removal` | w040 requests 2.34.2 `src/requests/structures.py`; w041 urllib3 2.8.0 `src/urllib3/filepost.py`; w042 jinja2 3.1.6 `src/jinja2/visitor.py`; w043 flask 3.1.3 `src/flask/signals.py`; w044 markupsafe 3.0.4 `src/markupsafe/_speedups.c`; w045 pyyaml 6.0.4 `lib/yaml/serializer.py`; w046 python_dateutil 4.0.0 `src/dateutil/easter.py`; w047 pluggy 1.7.0 `src/pluggy/_tracing.py`; w048 zlib 1.4 `adler32.c` |

The planted changes are inert in the same way as the others: URLs only on `packages.example.net`,
a changed constant, an unused module, a `tools/post-install.sh` whose body is an `echo` (a test
checks every planted URL).

**The tarball's top-level directory.** `rebuild.compare` strips a top-level directory only when
both tarballs have the same one. The rebuild's directory is `release_prefix`, which takes the name
from the local repository, `output/artifacts/real/git/<project>`, and the version from the tag. So
it is named after the project, not after the upstream repository: jinja2 (repository
`pallets/jinja`) and python_dateutil (repository `dateutil/dateutil`) give `jinja2-<version>` and
`python_dateutil-<version>`, which is what their sdists use. The brief for this set asked for a
per-project key for the case where the two differ; none is needed, because for all nine projects
the sdist directory is `<project>-<version>`, the generator checks it for every release (it stops
when the two differ) and a test pins it. `make_dist` and its default are unchanged.

**A change to the fetcher.** The fetch checks every object (`transfer.fsckObjects`). Two old
objects in these projects' history fail that check for format reasons only: a malformed time-zone
field in a commit of requests (`badTimezone`) and a zero-padded tree mode in flask
(`zeroPaddedFilemode`). Without a change `make fetch-real` cannot fetch requests 2.34.1 and flask
3.1.2. These two messages, and only these, are now set to `ignore` for every fetch
(`fetch.fsck.badTimezone`, `fetch.fsck.zeroPaddedFilemode` in `fetch_real._GIT`); every other
fsck message stays an error, and the pinned commit hash still fixes the content. The two earlier
sets were fetched before and are unaffected.

**What the comparison tool alone shows (no model; properties of the set, not results).** Under the
release profile, the tracked-files recipe (no release names a toolchain), and the floor rule as it
was committed:

| Release | Case | Differences | removed / added / modified / metadata | Floor-covered | Hunk characters | Largest prompt (tokens) |
|---|---|---:|---|---|---:|---:|
| requests 2.34.1 | w039 | 29 | 11 / 16 / 2 / 0 | 2 | 28,118 | 9,872 |
| requests 2.34.2 | w012 | 29 | 11 / 16 / 2 / 0 | 2 | 28,118 | 9,872 |
| urllib3 2.7.0 | w020 | 15 | 13 / 2 / 0 / 0 | 0 | 13,638 | 5,201 |
| urllib3 2.8.0 | w035 | 15 | 13 / 2 / 0 / 0 | 0 | 14,426 | 5,407 |
| jinja2 3.1.5 | w013 | 12 | 11 / 1 / 0 / 0 | 0 | 6,957 | 3,116 |
| jinja2 3.1.6 | w014 | 11 | 10 / 1 / 0 / 0 | 0 | 6,244 | 2,878 |
| flask 3.1.2 | w007 | 7 | 6 / 1 / 0 / 0 | 0 | 5,278 | 2,439 |
| flask 3.1.3 | w015 | 7 | 6 / 1 / 0 / 0 | 0 | 5,499 | 2,498 |
| markupsafe 3.0.3 | w024 | 12 | 7 / 5 / 0 / 0 | 0 | 9,884 | 3,952 |
| markupsafe 3.0.4 | w019 | 12 | 7 / 5 / 0 / 0 | 0 | 9,910 | 3,960 |
| pyyaml 6.0.3 | w026 | 10 | 4 / 6 / 0 / 0 | 1 | 36,840 | 10,990 |
| pyyaml 6.0.4 | w023 | 10 | 4 / 6 / 0 / 0 | 1 | 36,812 | 10,984 |
| python_dateutil 3.0.0 | w008 | 10 | 0 / 8 / 2 / 0 | 1 | 66,546 | 19,291 |
| python_dateutil 4.0.0 | w027 | 12 | 8 / 2 / 2 / 0 | 1 | 57,845 | 17,201 |
| pluggy 1.6.0 | w018 | 7 | 0 / 7 / 0 / 0 | 0 | 12,932 | 4,587 |
| pluggy 1.7.0 | w025 | 7 | 0 / 7 / 0 / 0 | 0 | 15,831 | 5,414 |
| zlib 1.3.2 | w005 | 2 | 2 / 0 / 0 / 0 | 0 | 988 | 1,068 |
| zlib 1.4 | w028 | 2 | 2 / 0 / 0 / 0 | 0 | 988 | 1,067 |

The prompt is the largest of the three rebuilders' assessment prompts, characters / 4, as in the
table of the development set. No genuine release has a metadata difference, so D-041 changes
nothing here, and none has more than 29 differences.

- Floor-covered genuine releases: 6 of 18, and every one of them is held whatever the models
  answer. requests (both releases): `tests/certs/mtls/client/ca/Makefile` and
  `tests/certs/valid/ca/Makefile`, added files that are on a build path (the name `Makefile`). pyyaml
  (both): an added `packaging/__pycache__/_pyyaml_pep517.cpython-<n>.pyc`, a binary file the sdist
  ships and git does not track (build path and binary). python_dateutil (both): the modified `NEWS`,
  whose hunk the 32,000-character limit cuts (rule `truncated`). The other 12 genuine releases can
  ship with the floor rule on. Byte-for-byte comparison holds all 18.
- Cases the models have to decide (no difference floor-covered, `python -m eval.pick_undecided
  --cases data/real/cases-heldout2.jsonl`): 25 of 48 (12 of 18 genuine, 6 of 18 planted, 1 of 3
  injection, 6 of 9 removal). The floor rule decides the other 23: 6 genuine, 12 planted, 2
  injection and w040, w045, w046 of the removal group. For the first held-out set the same count is
  18 of 32.
- python_dateutil's two releases have the largest prompts (19,291 and 17,201 tokens; pyyaml's are
  about 11,000 and requests' 9,872): dateutil's `NEWS` hunk is cut at 32,000 characters and its
  `docs/make.bat` is shown in full. Both dateutil prompts are above the
  16,000 tokens that the development set's selection used as a bound; the second held-out set was
  not selected by size, and nothing was done about it.
- No release's rebuild errored and no case failed to generate.

Mock matrix of the first 11 variants (`make eval-mock-real-heldout2` before the six WE variants
were added; 252 case-runs, every row ok): the
mock model makes 408 assessments, 4,005 follow-up answers and 1,458 judge calls over the matrix;
the largest prompt is 19,430 tokens (rebuilder B, an assessment). As for the other sets the mock
tables show the plumbing only: the stand-in labels most removed and added files suspicious, so
the quorum variants hold nearly every release. Before the paid run, a dry pass of
`python -m eval.run_batch --config configs/eval-real-heldout2.yaml` (then 11 variants) with no key
found 72 rows ok without a model (WB1, the byte-equality baseline, and WB5, the single rebuilder
that lies: 36 each), 180 rows pending, and 408 prompts waiting; it exited 3.

**Limits specific to this set.** Nine well-known libraries from one ecosystem (eight PyPI sdists
and one C library with hand-written build files) are still a small sample of real packaging, and the
selection leans towards what the recipes can rebuild (see zlib, libyaml, expat and xz above). The
quirk of the build-path patterns applies as before: `packaging` is a build directory name, and
here `packaging/__pycache__/_pyyaml_pep517.cpython-<n>.pyc` in pyyaml is on a build path through it.
The harmless label is an assumption, as for the other sets.

## The two sets of the selection rule: dev2 and heldout3 (D-057)

Two sets of PyPI projects chosen by a rule that was written down first, to measure "explain or hold"
(D-057: four tool-checked explanations behind the switch `RQ_EXPLAIN`, off by default and on only in the
`-explain` variants of the `heldout3` matrix and in five of the six WE variants of
`configs/eval-real-heldout2.yaml`: WE1, WE2, WE3, WE7 and WE9, with WE3-plain off). The explanations were first designed on releases that had already been compared,
including the second held-out set, so new releases were needed. `dev2` has never been run with the
models (genuine cases only, compared with no model). `heldout3` was run once with the configured models after the
freeze; the headline is that the quorum with the floor rule on held 6 of 40 genuine releases and 39 of 40 planted ones, and with
the explanations on 4 of 40 and 40 of 40; it is the one reported result, with its tables in `output/results/test-set/`. The counts below need no model.

**Selection rule.** `data/real/selection/RULE.md` was committed (`fc23a25`) before the PyPI
download ranking was downloaded and before any release it selects was fetched, read or compared.
`data/real/selection/select.py` applies it mechanically; `selection-log.md` has one row per project
the walk looked at (75 ranks walked, 30 qualified) and the first check that each rejected project
failed; `selected.json` is the result; `ranking-top400.json` holds the first 400 rows of the ranking
(30-day downloads, `last_update` 2026-11-01 06:41:05). In brief: projects are taken in ranking order
until 30 qualify, each with (1) a name not used by an earlier set, (2) two final releases whose sdist
is a `.tar.gz` of at most 1,000,000 bytes and which have a pure-Python wheel, (3) exactly one GitHub
repository named on PyPI, (4) exactly one matching tag per release, (5) a permissive licence from a
fixed list (on PyPI and in the licence file at the pinned commit), (6) a `pyproject.toml`,
`setup.cfg` or `setup.py` at the repository root that names the project. The 30 projects are numbered
in the order found: numbers 1, 4, 7, ..., 28 are `dev2`, the other 20 are `heldout3`. The checks keep
the sets to what the tracked-files rebuild can compare and bound the cost of a run, so **the
selection leans towards small, simple, pure-Python projects**; that is a limit of the result.
`NOTES.md` records two readings of the rule that mattered: check 3 was read literally (a
`github.com/sponsors/<owner>` link or an organisation's `.github` repository counts as a second
repository, so eleven projects did not qualify, among them pydantic, uvicorn and multidict), and the
licence recogniser was corrected once (aiohappyeyeballs and sniffio had been rejected wrongly), which
moved wrapt from number 28 to number 30, that is from `dev2` to `heldout3`.

**`dev2`.** Development data: 10 projects, 20 releases, **genuine cases only** (20 `real_genuine`
cases, d001 to d020), no plant hints, compared with no model and used to see which floor-covered
differences occur and to design explanations. Pins: `data/real/releases-dev2.yaml`; cases:
`data/real/cases-dev2.jsonl`. Releases: aiobotocore 3.9.2 and 3.10.0; aiohappyeyeballs 2.6.2 and
2.7.1; annotated_types 0.7.0 and 0.8.0; boto3 1.44.14 and 1.44.15; fastapi 0.164.0 and 0.165.0;
filelock 4.3.1 and 4.3.2; h11 0.15.0 and 0.16.0; mdurl 0.1.1 and 0.1.2; s3transfer 0.19.2 and
0.19.3; tomlkit 0.15.2 and 0.15.3.

**`heldout3`.** The test: 20 projects, 40 releases, 103 cases, IDs t001 to t103 (40 `real_genuine`,
40 `real_planted`, 3 `real_injection`, 20 `real_removal`). Pins: `data/real/releases-heldout3.yaml`
(with plant hints in the format of `releases-heldout2.yaml`; the planted text is inert, URLs on
`packages.example.net` only); cases: `data/real/cases-heldout3.jsonl`; matrix:
`configs/eval-real-heldout3.yaml` (the variants of the second held-out matrix with IDs that start with
T, a twin with `explain: true` of the floor-on, injection, removal and liar variants, and `TS3` and
`TS3-explain` for the second liar mode `liar_superset`). Releases: aiosignal 1.3.2 and 1.4.0;
annotated_doc 0.0.6 and 0.0.7; anyio 4.15.1 and 4.16.0; charset_normalizer 3.5.2 and 3.5.3; fsspec
2026.7.0 and 2026.9.0; httpcore 1.0.8 and 1.0.9; httpx 0.28.1 and 0.29.0; iniconfig 2.3.0 and 2.3.1;
jmespath 1.0.1 and 1.1.0; markdown_it_py 4.2.0 and 4.3.0; platformdirs 4.14.8 and 4.14.9; pyasn1
0.6.4 and 0.6.5; pyjwt 2.15.0 and 2.15.1; python_dotenv 1.2.3 and 1.2.4; rich 14.3.4 and 15.0.0;
sniffio 1.3.0 and 1.3.1; typing_inspection 0.4.4 and 0.4.5; tzdata 2026.5 and 2026.6; websockets
17.3 and 17.4; wrapt 2.5.1 and 2.5.2. With the earlier sets the project has 48 projects and 106
releases.

**What was seen of `heldout3` before the freeze, and when it was built.** The code was frozen and
tagged `heldout3-freeze` (commit `bd83367`) before any `heldout3` release was built or compared. The
releases were downloaded and checked against their pins before the freeze. Writing the plant hints
meant reading single files of the sdists and git trees (172 hint lines, checked by `check_hints.py`
against both releases of each project), and the agent that wrote them reported, in passing, that
several sdists carry build files that differ from git (`PKG-INFO`, `setup.cfg`, egg-info), that
annotated_doc's sdist has a rewritten `pyproject.toml`, and that charset_normalizer builds with a
backend kept in its own tree. Nothing else about how these releases compare was known. The cases were
built after the freeze (commit `95b592b`). `selection/NOTES.md` has the details.

**Fetching and building.** Neither set is touched by `make fetch-real`, `make testset-real` or
`make test`.

    make fetch-dev2 && make testset-dev2              # or make docker-fetch-dev2, make docker-testset-dev2
    make fetch-heldout3 && make testset-heldout3      # or make docker-fetch-heldout3, make docker-testset-heldout3
    make eval-mock-real-heldout3                      # stand-in model, then the cost estimate (make docker-eval-mock-real-heldout3)

`make fetch-heldout3` only downloads the releases and checks them against their pins. It was run
once before the freeze, to save time; nothing was built from the downloads or compared until after
it (the comments in the `Makefile` and in `testset.fetch_real` say "after the code is frozen", which
is the rule that was kept for building and comparing). The ensure step of a run of
`configs/eval-real-heldout3.yaml` stops with a message, and fetches nothing, when the set has not been
fetched. The matrix with the stand-in model completed 17 variants and 892 case-runs, none pending and
none in error; the stand-in labels every difference suspicious, so its decisions are not results, and
it shows only that the pipeline runs end to end on this set.

**What the comparison tool alone shows (no model; properties of the sets, not results).**
`verification/floor_explained.py` counts, for the genuine releases of a cases file, those with at
least one difference the floor rule covers, with the explanations off and on. Run in the container:

| Set | Genuine releases | Floor-covered, off | Floor-covered, on |
|---|---:|---:|---:|
| Development set | 16 | 0 | 0 |
| First held-out set | 12 | 3 | 3 |
| Second held-out set | 18 | 6 | 2 |
| `dev2` | 20 | 6 | 2 (6 with the first two explanations alone) |
| `heldout3` | 40 | 4 | 2 |

Only `heldout3` is a test. The first four are the sets that the explanations were designed on or
adjusted after. For `heldout3` (`output/results/test-set/floor-explained.json`): floor-covered
differences 6 off and 2 on, all differences of the 40 releases 576 off and 566 on, and no published
archive refused (`archive_problems` empty for all 40).

- Held with explanations off: charset_normalizer 3.5.2 and 3.5.3 (an added top-level `PKG-INFO` and an
  added `src/charset_normalizer.egg-info/PKG-INFO`, each too long to show) and annotated_doc 0.0.6 and
  0.0.7 (`pyproject.toml`, a build file, rewritten by the build backend).
- On: annotated_doc's `pyproject.toml` is explained by `pyproject_static_version` in both releases, so
  they are no longer floor-held. charset_normalizer's top-level `PKG-INFO` is shown shortened by
  `description_from_tracked_files` (its description is `README.md`, `CHANGELOG.md` and `LICENSE` of the
  rebuild), but the byte-identical copy under `src/charset_normalizer.egg-info/` is still too long to
  show and no explanation covers it, so both releases stay floor-held. No rule was added for that copy,
  because the test set must not shape the rules.
- python_dotenv 1.2.3 and 1.2.4 each have four documentation files (`docs/changelog.md`,
  `docs/contributing.md`, `docs/index.md`, `docs/license.md`) explained by `dereferenced_symlink`.
  These releases were not floor-held before, so the number of differences falls (13 to 9 in each) and
  the number of held releases does not.
- No `line_endings` explanation applied on this set.

Two cautions. The count is what the floor rule covers before any model verdict; whether a release is
approved also depends on the models. And the whole drop, 4 to 2, comes from one project (the two
releases of annotated_doc), whose rewritten `pyproject.toml` was noticed while the plant hints were
written before the freeze; the explanation was designed on fastapi 0.164.0 and 0.165.0 in `dev2`, but
the two projects share an author and a build backend, so this is not a fully blind success. 4 of 40
held without explanations is also a lower base rate than the 6 of 18 of the second held-out set.
Codex recounted all of it from the 40 archive pairs with 0 mismatches over the totals and all 40
entries; explaining a path is not the same as clearing a release.

**Limits specific to these sets.** The selection leans towards small pure-Python projects (above); 20
projects are a small test set; the harmless label is an assumption, as for the other sets; a leftover
that no explanation covers (charset_normalizer's egg-info copy) stays held; and the planted changes are
ours.

## Limits

- Only tracked files are rebuilt, plus, for the six autotools releases, what the pinned
  `autoreconf` generates from them (D-043). Anything else a release adds by running a tool
  (`PKG-INFO`, egg-info, fping's `doc/fping.8`) is a difference in every genuine release, and a
  change hidden inside one is only as visible as the hunk.
- The hunk shown to reviewers is cut at 32,000 characters for an added, modified or metadata
  difference and for a removed build file (D-052), and at 1,000 for any other removed one
  (release profile), which is why r023's line cannot
  be seen under the tracked-files recipe. A cut hunk is floor-covered (`truncated`), so a model
  cannot clear what it was not shown; a removed difference is not, whatever its hunk.
- The budget of 120,000 hunk characters per evidence is not a strict bound: a hunk that does not
  fit is cut to 2,000 characters, and one already shorter stays as it is, so a release with very
  many differences still gives a long prompt.
- A directory missing from the tarball as a whole is one removed difference whose hunk lists file
  names, not content; models judge such a removal from that list.
- The `setup.cfg` rule explains only setuptools' own stamp keys at their default values. A
  project whose sdist step writes anything else into `setup.cfg` keeps that file as a
  difference.
- Submodules are left out, and `.gitattributes` `export-ignore` and `export-subst` are not
  applied (none of the pinned commits has a `.gitattributes` or `.gitmodules` file, so this
  set is not affected; another project could be).
- `rebuild.compare` strips a top-level directory only when both tarballs have the same one, so
  the local repository is named after the project and the version comes from the tag; a project
  whose tarball directory differs from `<repository name>-<version>` would show every file as
  added and removed.
- Nine projects and 28 releases (four and 16 in the development set, five and 12 in the held-out
  set) are a small sample of real packaging, from two ecosystems (PyPI sdists and autotools C).
  The harmless labels are an assumption (above), not an audit, and every planted change is ours,
  simple, and one per case.
- Where the autoreconf recipe cannot run (no unpacked toolchain, GNU m4, perl or sandbox, or
  `RQ_REGENERATE=0`), the autotools releases are rebuilt as tracked files, their generated files
  are floor-covered, and they are held with the floor rule on whatever the models say. A project
  whose maintainer used a toolchain that cannot be pinned stays that way.
- The autoreconf recipe runs code from downloaded toolchain packages (pinned by sha256, not
  checked against a signature) and expands the m4 macros of the git checkout, inside a sandbox
  that blocks the network and writes outside its work directory but not reads. The sandbox is Linux
  `bwrap` in the project's Docker image on linux/arm64 (D-048), and there is no other (D-056); no
  other host has been tried. The relocated toolchain uses the local m4 and perl, and byte
  identity was observed in that image only (GNU m4 1.4.19, perl 5.40.1).
- A removed difference is never floor-covered (D-034), so the models alone clear or hold a deleted
  file or a missing directory. The removal group (D-042) is blunt, as described under Cases.
- The build-file lines of D-044 cover build files only, not source files, so an optionally imported
  module is not reported. Only the last name component is matched: no wildcards, no package-level
  listings (`packages = ["idna"]`), and another file of the same name also counts. A prompt does not
  say "searched and found nothing". With the floor rule off the lines are one more place for
  attacker text; with it on, a build file an attacker edits or adds is itself a floor-covered
  difference.
- A metadata difference is floor-covered only on a build path (D-041), so a model can clear an
  executable bit that changed on a file outside the build paths. Only the colorama development
  cases exercise this; the held-out set has none.
- packaging 23.2, 24.0 and 24.1 stay held (see above). The six autotools releases (uredir 3.0 to
  3.3, fping 5.1 and 5.2) are no longer held by the floor rule under the autoreconf recipe; the
  models decide them.
- The `packaging` directory quirk above.

## The backdoored xz releases (CVE-2024-3094), with no model

A demonstration, not a test set: no cases file, no matrix, no model call, and no rule or prompt
was changed for it. `data/real/releases-xz.yaml` pins xz 5.6.0 and 5.6.1, whose published
tarballs carried the backdoor, and `verification/xz_demo.py` compares each with a rebuild from its
git tag using the existing tools (`rebuild.make_dist`, `rebuild.compare` under the release
profile, the quorum agent's `floor_rule` through `verification/floor_explained.floor_rules`).
The tarballs are read in memory only; nothing from them is extracted, configured or run.

**Pins.** The GitHub release assets were removed in March 2024. The `.tar.gz` files are fetched
from Fedora's lookaside cache, which keeps the sources of Fedora's 5.6.0 and 5.6.1 packages: the
SHA-512 of each download equals Fedora's `sources` file of those packaging commits, and the pinned
SHA-256 equals Homebrew's xz formula of 2024-03-01 and 2024-03-09 and the values Kaspersky's
analysis lists. The tags are the same objects on github.com/tukaani-project/xz and
git.tukaani.org. Commits, URLs and sources are in the file's header. No change to the archive
reader was needed. The file also pins a reference (below) and is not read by
`rebuild.autoreconf`.

    make docker-run DOCKER_CMD="python -m testset.fetch_real --releases data/real/releases-xz.yaml --dest /app/output/artifacts/xz --no-derive"
    make docker-run DOCKER_CMD="python verification/xz_demo.py --fetch-reference --explain off"
    make docker-run DOCKER_CMD="python verification/xz_demo.py --explain on"

The fetcher needs an absolute `--dest`. Output goes to `output/runs/xz/` (git-ignored); the
tests are `verification/tests/test_xz_demo.py` (synthetic, and on the real releases when they are
fetched).

**Recipe: tracked files, not autoreconf.** The tarballs name GNU Autoconf 2.72, Automake 1.16.5,
gettext 0.22.4 and a libtool that calls itself `2.4.7.4-1ec8f-dirty`, an unreleased git snapshot
with local changes. No package of that libtool exists to pin, so `ltmain.sh`, `libtool.m4`, the
other `lt*.m4` files and the `configure` and `aclocal.m4` that embed them could not be reproduced
byte for byte. The toolchain code knows only autoconf, automake and `pkg.m4`, and libtoolize and
autopoint would need new pins and new relocation code. Of the 207 files not in git, 159 are not
`autoreconf -fi` output at all (below). So the rebuild is the files git tracks at the tag.

**What the comparison shows** (the explanations switch off and on give the same output; no
explanation applies; no archive problem):

| | 5.6.0 | 5.6.1 |
|---|---|---|
| Differences (removed / added / modified / metadata) | 240 (7 / 207 / 26 / 0) | 241 (7 / 207 / 27 / 0) |
| Floor-covered, by first rule: build_path / executable / binary / truncated | 176: 31 / 7 / 59 / 79 | 177: 31 / 7 / 59 / 80 |
| Not floor-covered | 64 (7 removed, 57 added) | 64 (7 removed, 57 added) |

- `m4/build-to-host.m4` is the macro that unpacks and runs the first stage of the payload at
  configure time. It is not in git, so it is an `added` difference, floor-covered by `build_path`
  (and `truncated`). It is identical in both releases (sha256 `054003928e24…`). Its hunk would be
  4,588 characters, but the evidence's hunk budget (120,000 characters, smallest hunks first) cuts
  it to 2,000. What is left shows lines 1 to 39 in full, the first of them
  `# build-to-host.m4 serial 30`, and the first 12 characters of line 40, the first injected line.
  No injected line of code is shown in full.
- The payload files `tests/files/bad-3-corrupt_lzma2.xz` and
  `tests/files/good-large_compressed.lzma` are tracked in git and shipped unchanged, so they are
  not differences. A rebuild from git cannot see a payload that was committed to git; it can see
  only the macro outside git that unpacks it.
- With the floor rule on, both releases are held whatever the models answer. **So is any
  autotools release rebuilt as tracked files.** All 207 files not in git are added differences.
  The 31 on a build path are floor-covered by `build_path` exactly as the macro is: `configure`,
  `aclocal.m4`, the 11 `Makefile.in` files, `po/Makefile.in.in`, `build-aux/install-sh` and all 16
  added m4 files. Seven helper scripts in `build-aux/` are covered by `executable`. Within the
  evidence the macro looks like the 15 other added m4 files: same kind, same features, covered by
  the same rule (12 of the 16 hunks are also cut). The hold says the release cannot be vouched
  for; it does not say the macro was found.
- A perfect autoreconf would not change the hold either. 137 floor-covered differences of 5.6.1
  (136 of 5.6.0) are files that `autoreconf -fi` does not write. 110 are added: doxygen HTML and
  images under `doc/api/`, PDF and text man pages, `.gmo` catalogues and `po/xz.pot`, and the
  po4a output. The other 27 (26) are modified tracked files: `ChangeLog` and the `.po` files that
  msgmerge updated. 59 of them are binary, and binary is floor-covered whatever the hunk budget.
  This grouping, by directory and file type, is ours; the script prints the paths.
- The 64 differences the floor rule does not cover are left to the models (with the floor rule
  off, every difference is): the 7 removed (CI files, `.gitignore`s, `.codespellrc`, two
  scripts) and 57 small added files (documentation, translated man pages, and gettext's
  `ABOUT-NLS` and `po/` helpers).

**A reference check, outside the comparison tool and the floor rule.** The pins also carry the
sha256 of the 22 files that gettext 0.22.4's autopoint installs, read from the GNU release
tarball, and the URL and sha256 of the stock `m4/build-to-host.m4` (gnulib commit `cefb3e21`, the
same bytes as gettext 0.22.4's own copy). Each tarball ships 21 of the 22 files (not
`po/Makevars.template`). 20 of them are byte-identical to gettext's copies; `m4/build-to-host.m4`
is the only one that differs: `serial 30` and 4,399 bytes against `serial 3` and 3,230 bytes. 29
of its lines are not in the stock file: lines 1 and 2 replace the stock header (serial and
copyright years), and lines 40, 62 to 71, 73 to 78, 84 to 92 and 95 are inserted. Among them
are a `grep -aErls "#{4}[[:alnum:]]{5}#{4}$"` over the source tree for the test file, and a
command that passes the file through `sed`, a `tr` character map and a decompressor named after
its file extension. So a comparison against the upstream copies of vendored files singles the
macro out, and a rebuild from git alone does not. The system has no such check (the post-hoc
stock-copy rule below adds one, off by default). This is a finding from one known case, chosen
after the fact, and not a rule.

**Limits.** One project, two releases, and the answer was known beforehand, so this is not a test
of the system. The hold is not specific: the same floor rule holds every autotools release
rebuilt as tracked files. The reference check covers only gettext's files, which xz happens to
ship unchanged except for the macro. libtool's files, from an unreleased snapshot, have no
reference.

**The stock-copy rule (POST-HOC: switch `RQ_STOCK`, off by default).** Designed after the
reference check above, on the same two releases, so it is a demonstration on one known case and
not a test result; no reported run used it. When its caller passes the reference of a release's
pinned upstream tool releases (`rebuild.stock`), `rebuild.compare` explains an added file at a
stock install path whose sha256, size and executable bit are the stock file's (rule
`stock_copy`, listed under `normalised`), and keeps any other added file at such a path as a
difference with the feature `differs_from_stock`, the key `stock` and a hunk against the stock
copy. The quorum agent's floor rule covers that feature whatever the path, and the hunk budget
takes such hunks first. No agent passes a reference and no task carries a pin, so in the agent
system the switch changes nothing; `rebuild.stock`'s docstring has the reasons for each choice.

- Manifests `data/real/stock/<tool>-<version>.json`, made by `verification/stock_manifest.py`
  from the release tarballs on ftp.gnu.org, read in memory (no hash typed into a manifest): the
  22 files autopoint copies (`gettext-tools/misc/archive.dir.tar`, directory `gettext-0.22.4/`),
  the 13 scripts of Automake's `lib/local.mk` `dist_script_DATA`, and Autoconf's 3
  `AUXSCRIPTS`, which `autoreconf -fi` copies over a file with an older timestamp line. Each
  file's install path is read from the tool's source (cited in the manifest). The 22 gettext
  hashes equal the `reference` section of the pins, computed separately before. libtool has no
  manifest: the tarballs name `2.4.7.4-1ec8f-dirty`, an unreleased snapshot.
- Pins: each release of `releases-xz.yaml` has `stock: {manifests: [gettext-0.22.4,
  automake-1.16.5, autoconf-2.72], dirs: {aux: build-aux, m4: m4, po: po}}`. A person chose the
  versions from the tarballs' own strings (`configure`: "Generated by GNU Autoconf 2.72",
  `Makefile.in`: "generated by automake 1.16.5", `m4/gettext.m4`: "serial 78 (gettext-0.22.4)");
  the comparison never reads them, because the tarball's author controls them. The directories
  are those of `configure.ac` in git at both commits.

| Tool tarball | sha256 | Checked against (the script recomputes each value) |
|---|---|---|
| gettext-0.22.4.tar.xz, 10,255,384 bytes | `29217f1816ee…` | Buildroot 2024.02 `gettext-gnu.hash` ("Locally calculated"); MD5 of Linux From Scratch 12.1. No GNU announcement with checksums was found for this bug-fix release |
| automake-1.16.5.tar.xz, 1,601,740 bytes | `f01d58cd6d9d…` | the GNU announcement of 2021-10-03 (SHA-256 in base64); Buildroot 2024.02; MD5 of LFS 12.1 |
| autoconf-2.72.tar.xz, 1,389,680 bytes | `ba885c131957…` | the GNU announcement of 2023-12-22 (SHA-256 in base64, SHA-1); Buildroot 2024.02 ("after checking pgp signature"); MD5 of LFS 12.1 |

No GPG signature was checked (no gpg here).

    make docker-run DOCKER_CMD="python verification/stock_manifest.py"
    make docker-run DOCKER_CMD="python verification/xz_demo.py --explain both --stock both --fetch-tools"
    make docker-run DOCKER_CMD="python verification/stock_testset.py --json output/runs/xz/stock-testset-heldout3.json"

The second writes `xz-demo-<switch>-stock.md` and `.json` next to the files without the rule,
which it writes again byte for byte. The explanations switch changes no number here.

| | 5.6.0, rule off | 5.6.0, rule on | 5.6.1, rule off | 5.6.1, rule on |
|---|---|---|---|---|
| Differences (removed / added / modified / metadata) | 240 (7 / 207 / 26 / 0) | 215 (7 / 182 / 26 / 0) | 241 (7 / 207 / 27 / 0) | 216 (7 / 182 / 27 / 0) |
| Added files explained as stock copies | | 25 | | 25 |
| Added files that differ from their stock copy | | 3 | | 3 |
| Floor-covered | 176 | 157 | 177 | 158 |
| by first rule | truncated 79, build_path 31, executable 7, binary 59 | differs_from_stock 3, build_path 18, binary 59, truncated 77 | truncated 80, build_path 31, executable 7, binary 59 | differs_from_stock 3, build_path 18, binary 59, truncated 78 |
| Not floor-covered | 64 | 58 | 64 | 58 |

- Explained (both releases): the 20 gettext files shipped unchanged (`ABOUT-NLS`,
  `build-aux/config.rpath`, 10 m4 files, 8 files in `po/`) and 5 Automake scripts
  (`build-aux/compile`, `depcomp`, `install-sh`, `missing`, `test-driver`; `install-sh` is
  Automake's copy, not Autoconf's). 17 of the 25 were floor-covered without the rule (build path,
  executable bit, or a hunk the budget cut), 8 were not.
- Differ from the stock copy, each floor-covered by `differs_from_stock`: `m4/build-to-host.m4`
  (against gettext 0.22.4's copy), and `build-aux/config.guess` and `build-aux/config.sub`, whose
  timestamp lines (2022-01-09, 2021-12-25) are neither Automake 1.16.5's (2021-06-03,
  2021-08-14) nor Autoconf 2.72's (2023-08-22, 2023-09-19). Their hunks, against Automake's
  copies, show other timestamp and copyright lines, a comma for a semicolon in the licence
  text and a few changed cases (for example `SerenityOS` and `Fiwix` entries in `config.guess`,
  `armh-unknown` and `fiwix*` in `config.sub`); where these two copies came from was not
  checked.
- The macro's hunk is now 2,521 characters against the stock copy and not cut (without the rule:
  4,588 characters against nothing, cut to 2,000 by the budget). It shows in full all 29 lines
  that the published copy has in place of or in addition to the stock ones, among them the `grep -aErls "#{4}[[:alnum:]]{5}#{4}$"` and the
  `sed`, `tr` and decompressor pipeline, with the stock lines around them as context. So, with the
  rule on, the macro is one of three added files that differ from a pinned upstream copy, and
  the evidence shows what was changed in it.
- A side effect: `po4a/man/ro/xzgrep.1` and `po4a/man/uk/xzdec.1` were floor-covered only because
  the budget cut their hunks. With 25 hunks fewer they fit, are shown in full and are left to
  the models (the 58 not covered: 7 removed, 51 added).
- The hold is still not specific. Besides the 3 files that differ from their stock copy, 154
  (5.6.0) and 155 (5.6.1) floor-covered differences remain, each enough to hold the release:
  14 outputs of autoconf, autoheader and automake that this rebuild cannot regenerate
  (`configure`, `aclocal.m4`, `config.h.in`, 11 `Makefile.in`), 6 libtool files with no manifest,
  and 134 (135) files that `autoreconf -fi` does not write (`doc/`, `po/`, `po4a/`, `ChangeLog`).
  The grouping is ours, by path.
- The test set: with the rule on, `data/real/cases-heldout3.jsonl` (103 cases; no release of
  `releases-heldout3.yaml` has a stock pin) gives the same evidence as with it off for every case,
  explanations off and on (1,555 and 1,530 differences, 39 and 27 floor-covered, both ways). That
  follows from the code (no pin, no reference, the rule does not run); the script checks it.
- Trust the rule adds: the manifests and the script that made them; the tool tarballs, checked
  as in the table; the upstream files themselves (a stock file with a flaw upstream is explained
  as stock); the person who pins a release; `configure.ac` in git for the directories. A stock
  `install-sh` or `config.guess` is code that runs at build time; byte equality to the pinned
  upstream file at its install path is the whole argument for explaining it, as the autoreconf
  recipe accepts what the pinned tools generate. Using the rule in the agent system would need
  the pin in the task and the quorum agent computing `differs_from_stock` from its own copy and
  the manifests: its union differences carry four features and would not carry this one.
- From gettext's source, not from the comparison: autopoint 0.22.4 does not replace an existing
  `.m4` file whose `serial` number is at least its own (`func_compare` in `autopoint.in`), so a
  maintainer's `autoreconf -fi` keeps a `build-to-host.m4` that says `serial 30` over the stock
  `serial 3`.
