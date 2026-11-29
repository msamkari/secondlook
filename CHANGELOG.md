# Changelog

## 0.1.0 (unreleased)

- First version: the `improver` agent (tools: Read, Grep, Glob, Write), the `improve` skill and a read-only script that turns `Jobs/secondlook.config.json` into a brief.
- Check types: `facts_expiry`, `derived_drift`, `rule_slips`, `waste`, `pipeline`, `quality`.
- Config paths are confined to the project root; reports are never overwritten; `--config` and `--out` allow a run that leaves the project untouched.
