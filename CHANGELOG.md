# Changelog

## 0.1.0 (unreleased)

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
