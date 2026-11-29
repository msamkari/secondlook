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

Known limits: hard links are not detected; one unreadable value can invalidate a whole facts file; config text reaches the agent and only its instructions hold it back; file names are passed as they are on disk (format characters included); the pre-approved command fails when the plugin path contains a space.
