# secondlook

[العربية](README.ar.md)

A recurring second pair of eyes for any project. You describe what matters in one JSON file; a read-only reviewer checks it and writes **one ranked proposals report**. It never applies, publishes or spends anything.

## What you get

- `improve` skill (`/secondlook:improve`).
- `improver` agent, limited to `Read, Grep, Glob, Write`.
- `scripts/improver.py`: stdlib-only, offline, writes nothing. It validates the config, computes the mechanical parts (fact expiry, sources newer than a derived file, missing item files) and picks the report path.
- `scripts/improver_external.py`: the same, for paths outside the current folder; not pre-approved, so Claude Code asks first.

## Install

Not listed in the marketplace yet, so the two commands below will not find it until it is. Until then, load it locally: `claude --plugin-dir /path/to/secondlook`.

```
/plugin marketplace add msamkari/samkari-plugins
/plugin install secondlook@samkari-plugins
```

## Setup

1. Copy `examples/secondlook.config.example.json` to `<project>/Jobs/secondlook.config.json` and edit it, or ask the skill to propose one.
2. Run `/secondlook:improve`. The report goes to `Jobs/_proposals/<date>_secondlook.md` and never replaces an existing file.

To check the mechanical results without a model:

```
python -X utf8 scripts/improver_external.py <project root> [--config FILE] [--out DIR] [--today YYYY-MM-DD]
```

`--config` and `--out` let you review a project without adding or changing anything in it. The pre-approved `scripts/improver.py` takes only `<project root> [--today]`, and the root must be the current folder or inside it.

## Config

Top-level keys: `project_name`, `language` (default English), `read_first`, `output_dir` (default `Jobs/_proposals`), `report_name`, `checks`. Every check has `id`, `type`, and optionally `title` and `note`.

| type | fields |
|---|---|
| `facts_expiry` | `files` (glob of JSON), `soon_days` (default 5) |
| `derived_drift` | `pairs`: `[{target, sources}]` |
| `rule_slips` | `rules`, `rules_files`, `evidence` |
| `waste` | `logs`, `look_for` |
| `pipeline` | `plan`, `items` (folder glob), `require` (name patterns) |
| `quality` | `topics`, `evidence`, `max_suggestions` (default 3) |

Facts files look like `{"facts": [{"id": "x", "date_verified": "2030-01-31", "expires_after_days": 30}]}`. A fact is expired when `date_verified + expires_after_days` is before today.

Unknown and duplicate keys are errors. Paths must stay inside the project. Links (symlinks and junctions) found while searching are never followed or listed, whether they lead inside the project or out: each check names the links it skipped in one warning (the check stays complete). The default config and `output_dir` may not lead outside the project through a link. `--out` is your choice: below the project root no path segment may start with a dot; elsewhere only `.claude` and `.git` folders are refused (also after resolving links), so a project under `~/.local/...` works; on Windows a device name such as `NUL` or `COM1` is refused.

## Scheduling

Point a scheduled task at the project folder with the prompt: *Run the secondlook improve skill and report the top 3 proposals. Do not apply anything.* Scheduled runs use your plan's usage like any other session.

## Limits (read before trusting it)

- The agent has the `Write` tool, and Claude Code cannot restrict that tool to one path from inside a plugin agent. "Write only the report" is an instruction, not a sandbox. Keep your permission mode or deny rules on if the project matters.
- Project files and the config are untrusted input. The agent is told to treat them as data; that lowers prompt-injection risk, it does not remove it. Do not run it unattended on a project you did not write.
- The config can name any file inside the project, and the agent reads what it is pointed at. Do not list secrets or private documents.
- Only the mechanical results are deterministic. Drift, rule slips, waste and quality are model judgement and need your review.
- Searches are capped (500 files per list, plus a time and entry limit). A check is marked `"complete": false`, carries up to 3 `incomplete_reasons` and is listed in `incomplete_checks` when a folder or file could not be read, a search hit a limit (more than 500 hits), a result list was cut by the row cap (300 rows; the counts stay exact) or a name was skipped as invalid. Skipped links only produce a warning. Facts files that are invalid or over 2 MB are listed under `invalid` with a reason; invalid files alone do not make the check incomplete, but a cut `invalid` list (more than 300 rows) does. If the previous-report folder cannot be listed you get one warning and `previous_report` is null; that does not mark a check incomplete.
- The brief is printed as one compact JSON line with `incomplete_checks`, `warnings_not_shown` and `warnings_summary` first, then `previous_report_unknown` (true when the previous-report folder could not be listed) and `incomplete_reasons` (check id to up to 2 reasons of 120 characters, for the first 5 incomplete checks; each check still carries its own list), so a cut at the end of a long output hides only lists. It can still be long (each list holds up to 500 rows); there is no total size limit.
- A search that stopped at a limit keeps the hits it found before it stopped (up to 500) and does not also say "nothing matches".
- The 60 second deadline covers only the glob searches. Listing pipeline item folders and parsing facts files are not bounded in time.
- File and folder names and paths are passed raw, including `project_root` and `report_path`; only `items_unreadable` and the fields that come from the config (titles, notes, rules, topics, fact ids, project name) are cleaned.
- `--out` refuses the `\\.\` and `\\?\` prefixes on Windows (`\\?\` is allowed only before a drive letter or `UNC\`). Outside the project it does not refuse `.github`, `.vscode` or `.config` folders (below the project root every dot segment is refused).
- An explicit link inside the project given as a drift `target` or a `read_first` path is still read; only links found while searching are skipped.
- The pre-approved command can list names and read facts anywhere under the folder you start it in. Starting in your home folder means your whole home folder.
- "Stay inside the project" is an instruction for the agent's `Read` tool too, not a sandbox.
- Containment is by path: hard links to outside files are not detected.
- One unreadable value (for example an enormous number) can make a whole facts file invalid.
- File names are passed to the agent as they are on disk.
- The pre-approved command does not work if the plugin's install path contains a space.
- A project reached through a junction inside the current folder (for example a redirected Documents or Dropbox folder) is refused by the pre-approved script; use `improver_external.py`.
- A folder can change between the check and the use (race windows); a local attacker racing the run is not covered.
- Cloud placeholder files (OneDrive Files-On-Demand, Dropbox online-only) are read like any file and may make the sync client download them.
- What Claude Code pre-approves around the command (path forms such as `improver.py/../improver_external.py`, shell redirection, `cd x &&`) is decided by Claude Code, not by this plugin. It was judged by reading only, never tested with a real permission check.

## Privacy

No network calls and no telemetry from the script. The agent runs inside your Claude Code session, so what it reads goes to the model like any other file you open there.

## License

MIT
