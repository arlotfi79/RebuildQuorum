# Notes on how the rule was applied (30 November 2026)

`RULE.md` was committed (`fc23a25`) before the ranking was downloaded. `select.py` applied it;
`selection-log.md` has one row per project the walk looked at. These notes record the places
where applying the rule needed a reading, and what was seen of the `heldout3` releases before
the code freeze. No comparison was run on any selected release while this was done.

## Readings of the rule

- **The ranking's address.** `hugovk.github.io/top-pypi-packages/...` answers with a redirect to
  `hugovk.dev/top-pypi-packages/...`, and the file was downloaded from there. Its sha256 is
  `3e958a64ebe1de0b6a4ab4c6b465d481f350fd1dfa926c639add36eb34dabc1e`, its `last_update`
  2026-11-01 06:41:05. The walk ended at rank 75 with 30 projects.
- **Check 3, read literally.** Every `github.com/<owner>/<name>` string among a project's URLs
  counts as a repository, so a `github.com/sponsors/<owner>` link or an organisation's `.github`
  repository makes a second one. Eleven projects did not qualify for that reason
  (typing-extensions, pydantic, uvicorn, jsonschema, referencing, jsonschema-specifications,
  pydantic-settings, multidict, yarl, propcache, frozenlist). A looser reading would have taken
  some of them and numbered the 30 differently. The literal reading was kept because it was the
  one fixed before the data was seen.
- **Check 5, two corrections of the licence recogniser.** The first run of `select.py` rejected
  aiohappyeyeballs (its licence file is CPython's, whose history text mentions the GPL) and
  sniffio (its `LICENSE` points to `LICENSE.APACHE2` and `LICENSE.MIT`). Both name only licences
  on the list (PSF-2.0; MIT or Apache-2.0), so the recogniser was corrected and the walk run
  again. That moved wrapt from number 28 to number 30, which is from `dev2` to `heldout3`. The
  licences of all 30 taken projects were then read back from `selected.json`: each is on the
  list.
- **Entry names.** An entry is named after the top-level directory of its sdist, so seven
  entries are spelled differently from PyPI (charset_normalizer, annotated_types,
  typing_inspection, python_dotenv, markdown_it_py, annotated_doc, pyjwt).

## What was seen of `heldout3` before the freeze

Writing the plant hints meant reading single files of the `heldout3` sdists and git trees. The
agent that wrote them reported, in passing, that several sdists carry build files that differ
from git (`PKG-INFO`, `setup.cfg`, egg-info), that annotated_doc's sdist has a rewritten
`pyproject.toml`, and that charset_normalizer builds with a backend kept in its own tree. Nothing
else about how these releases compare was known before the freeze. An explanation rule is
designed from `dev2` and the earlier sets only; where a rule also covers something named in this
paragraph, the decision log says on which `dev2` release it was designed.

## Hints

172 hint lines for the 20 `heldout3` projects, all checked by `check_hints.py` against both
releases' git trees and sdists. Four projects without a numeric constant to change get an inert
comment appended to a code line (aiosignal, tzdata, annotated_doc, sniffio). tzdata and sniffio
have one candidate per release for one hint each, because the line differs between the two
releases.
