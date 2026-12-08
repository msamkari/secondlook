# Changelog

## 0.1.3

- Fix: a search that met a folder it could not read no longer also warns "nothing matches" (seen on macOS with a very long path); the check stays incomplete with "could not be read".
- No change to permissions, limits, licence or name.

## 0.1.2

- Fix: a search that stopped on a folder tree too deep to walk no longer also warns "nothing matches"; the check stays incomplete with "folder tree too deep", and hits found before it stopped are kept.
- The author name in the manifest is now `Mohammad Samkari` (same URL).
- No change to permissions, limits, licence or name.

## 0.1.1

- Docs only: the README no longer says the plugin is missing from the marketplace (it is listed), and the 0.1.0 entry is marked released. No code, permission or licence change.

## 0.1.0

- First version: the `improver` agent (tools: Read, Grep, Glob, Write), the `improve` skill and a read-only script that turns `Jobs/secondlook.config.json` into a brief.
- Check types: `facts_expiry`, `derived_drift`, `rule_slips`, `waste`, `pipeline`, `quality`.
- Config paths are confined to the project root; reports are never overwritten; `--config` and `--out` allow a run that leaves the project untouched.

Fixes after the first adversarial review (checked by unit tests only; not re-attacked yet):

- The pre-approved `improver.py` now accepts only the current folder or a folder inside it, with no `--config` / `--out`; those moved to `improver_external.py`, which is not pre-approved.
- Each check carries `complete`; the brief lists `incomplete_checks` and `warnings_not_shown`. Truncation across several patterns is reported.
- `previous_report` ignores links, folders and future dates and matches the name regardless of case.
- A link inside the project can no longer put the report in a hidden folder; device names are refused in `output_dir` and no longer stop a run.
- Names with control or invalid characters are skipped and reported instead of crashing the run; `require` entries are cleaned.
- Duplicate JSON keys are errors; `project_name`, `title` and `note` must be strings; a missing drift target gives a warning.

Fixes after the second adversarial review (unit tests only; not re-attacked yet):

- A folder that cannot be listed (search or pipeline item) now makes the check `complete: false`, is listed in `incomplete_checks` and is named in a warning. A pipeline item whose folder cannot be listed is reported under `items_unreadable` (with `items_unreadable_count`) instead of "missing files".
- Links skipped inside the tree (in the project or leading outside) are named in one capped warning; the check stays complete.
- A result list cut by the row cap (expired, expiring, invalid, items, items_missing_files) makes the check `complete: false`; the counts are unchanged.
- The default config may not be a link, or sit under a link, that leads outside the project root (one-line error); an explicit `--config` of `improver_external.py` is still allowed.
- `output_dir` also refuses COM/LPT with superscript digits, CONIN$ and CONOUT$ (any case, with or without extension, trailing dot or space).
- stdout and stderr use `errors="backslashreplace"`: a lone surrogate in an unknown argument no longer gives a traceback.
- `--out` of `improver_external.py` refuses a path with a segment that starts with a dot, also after resolving links.
- README, SKILL and docstring now describe `complete:false`, skipped links and `invalid` facts files as they really behave.

Known limits (new in this round, behaviour unchanged): a project reached through a junction inside the current folder is refused by `improver.py` (use `improver_external.py`); race windows between check and use; cloud placeholder reparse points are read and may trigger a sync; what Claude Code pre-approves for path forms such as `improver.py/../improver_external.py`, shell redirection and `cd x &&` is decided by Claude Code and was judged by reading only; unreadable or oversized facts files are listed under `invalid` and do not make the check incomplete (on purpose).

Fixes after the third adversarial review (unit tests only; not re-attacked yet):

- A symlink loop or a link whose target cannot be inspected under a `**` pattern no longer stops the run: the link is skipped and named in the link warning. Link loops or unreadable links in `output_dir` / `--out` give a one-line config error.
- The brief is printed as one compact JSON line, with `incomplete_checks`, `warnings_not_shown` and a new `warnings_summary` first (all existing keys and meanings kept). An incomplete check also carries `incomplete_reasons` (up to 3), so the reason survives a full warning list.
- Exactly 500 hits no longer count as incomplete (only a 501st hit does).
- The `NAME:` form of a device name (`COM1:`, `COM1:x`) is refused in `output_dir`; `--out` refuses device names and the `\\.\` prefix on Windows.
- A file that vanishes or denies stat during the drift check is a gap and a warning, not a crash.
- Links are skipped uniformly, inside the project too (the README claim is now true), and named once per check instead of once per run.
- `items_unreadable` names are cleaned like the warnings.
- Decided: `--out` checks dot segments only below the project root; outside it only `.claude` and `.git` are refused (a project under `~/.local/...` works). A failing listing of the previous-report folder gives one warning and no incomplete check. A cut `invalid` list keeps the check incomplete (invalid files alone do not); docs say so.
- Known limits unchanged or new: no total size limit on the brief (each list up to 500 rows; a very large brief can still be cut, now at the tail); `.github`, `.vscode` and `.config` are not refused for `--out`; a link given as a single explicit path (drift target, `read_first`) that stays inside the project is still read; the device rule for `--out` applies on Windows only.

Known limits: hard links are not detected; one unreadable value can invalidate a whole facts file; config text reaches the agent and only its instructions hold it back; file names are passed as they are on disk (format characters included); the pre-approved command fails when the plugin path contains a space.


Fixes after the fourth adversarial review (unit tests only; not re-attacked yet):

- RT4-1: `--out` also refuses the `//?/` prefix and its backslash form on Windows (named pipes, GLOBALROOT ...), unless a drive letter (`//?/C:/...`) or `UNC/` follows; same message and exit code as the `//./` refusal. The refusal now happens before the path is resolved.
- RT4-6: the brief carries `previous_report_unknown` (true when the previous-report folder could not be listed) and a top-level `incomplete_reasons` map (check id to up to 2 reasons of 120 characters, first 5 incomplete checks) right after the completeness fields. Every existing key and the per-check `incomplete_reasons` are unchanged. SKILL step 4 and the agent text mention the new fields.
- RT4-3: a search that stopped at a limit keeps the hits found before it stopped (up to 500; wildcard segments add hits as found) and no longer also warns "nothing matches". No limit value changed.
- RT4-2: a unit test with a mocked directory entry covers the `try/except` around `is_dir` in the `**` walk (checked by hand: it fails when the `try/except` is removed); the code carries a comment that it is defensive (POSIX file systems without d_type).

Known limits (documented, behaviour unchanged):

- RT4-4: the 60 s deadline covers only the glob searches; pipeline folder listings and facts file parsing are not bounded in time.
- RT4-5: raw file and folder names and paths (items, evidence, logs, sources, facts file names, `project_root`, `report_path`) are passed as they are on disk; only `items_unreadable` and config-sourced fields are cleaned.
- There is no cap on the total output size; the completeness fields and the new fields come first, so a cut hides only lists.
- `--out` does not refuse `.github`, `.vscode` or `.config` folders outside the project (below the project root every dot segment is refused).
- An explicit in-project link given as a drift `target` or a `read_first` path is still read.
