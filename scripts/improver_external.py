# -*- coding: utf-8 -*-
"""improver_external.py <project_root> [--config FILE] [--out DIR] [--today YYYY-MM-DD]

Same brief as improver.py, for a project, config or report folder outside the current folder. The skill does not
pre-approve this script, so Claude Code asks before it runs. Read-only and offline.
"""
import sys

sys.dont_write_bytecode = True  # importing improver must not leave a __pycache__ behind
import improver  # noqa: E402

if __name__ == "__main__":
    sys.exit(improver.main(external=True))
