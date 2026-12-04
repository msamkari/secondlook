# -*- coding: utf-8 -*-
"""improver.py <project_root> [--today YYYY-MM-DD]
improver_external.py <project_root> [--config FILE] [--out DIR] [--today YYYY-MM-DD]

Reads a project's secondlook config and prints a JSON "brief" for the improver agent: the resolved files for every check,
the deterministic results (fact expiry, derived files older than their sources, missing item files) and the one report
path the agent may write. This script is read-only and offline: it writes nothing and starts no process.

improver.py is the entry the skill pre-approves, so it only works on the current folder or a folder inside it and takes
no --config and no --out. improver_external.py has no such limit and is not pre-approved (Claude Code asks first).

Default config: <project_root>/Jobs/secondlook.config.json
  --config  use a config stored elsewhere (the project is then left untouched)
  --out     directory for the report, chosen by the person running it (may be outside the project)
  --today   date used for expiry and for the report name (default: today)

Config keys (unknown keys are errors, so a typo never silently drops a check):
  project_name   short label (default: folder name)
  language       language of the report (default "English")
  read_first     list of files the agent reads before anything else
  output_dir     directory inside the project for reports (default "Jobs/_proposals")
  report_name    file name stem, letters/digits/_/- (default "secondlook")
  checks         list of {"id", "type", "title"?, "note"?, ...type fields}
      facts_expiry   files (glob), soon_days (default 5)
      derived_drift  pairs: [{"target": file, "sources": [files or globs]}]
      rule_slips     rules: [text], rules_files: [files], evidence: [globs]
      waste          logs: [globs], look_for: [text]
      pipeline       plan: file, items: glob, require: [name patterns]
      quality        topics: [text], evidence: [globs], max_suggestions (default 3)

Paths in the config must stay inside the project root. Exit 0 = brief printed, 1 = error.

Links (symlinks, junctions) found while searching are never followed or listed, inside the project or out. They are named
in one warning per check and do not make the check incomplete. The default config and output_dir may not lead outside the
project through a link. --out: below the project root no segment may start with a dot; elsewhere only .claude and .git
folders are refused (both also after resolving links); on Windows a device name (NUL, COM1, COM1: ...) and the
the //./ and //?/ prefixes (also written with backslashes) are refused (//?/ is allowed only before a drive letter or UNC/).
"complete": false on a check means the listing may miss things: a folder or file could not be read, a search hit its count
(more than 500 hits), entry or time limit, a result list was cut by the row cap (the counts stay exact), or a name was
skipped as invalid. It is listed in incomplete_checks and the check carries "incomplete_reasons" (up to 3, kept even when
the warning list is full). Facts files that are invalid or too large are listed under "invalid" with a reason; invalid files
alone do not make the check incomplete, but a cut "invalid" list (more than 300 rows) does. A failing listing of the
previous-report folder gives one warning and no incomplete check. The JSON is printed compactly with the completeness
fields (incomplete_checks, warnings_not_shown, warnings_summary) first, then previous_report_unknown (true when the
previous-report folder could not be listed) and incomplete_reasons (check id -> up to 2 reasons of 120 characters, for the
first 5 incomplete checks; the full reasons stay on each check), so a cut at the end cannot hide them. A search that stopped
at a limit or at a folder tree too deep to walk keeps the hits found before it stopped (up to 500) and does not also
warn "nothing matches"; neither does a search that met a folder it could not read.

Known limits: a project reached through a junction inside the current folder is refused by improver.py (use
improver_external.py); a folder can change between the check and the use (race); cloud placeholder reparse points are read
and may start a sync; hard links are not detected; one bad value can invalidate a whole facts file; what Claude Code
pre-approves for path forms or shell redirection around the pre-approved command is decided by Claude Code, not here.
Also: the 60 s deadline covers only the glob searches; the pipeline folder listings and the facts file parsing are not bounded
in time. Raw file and folder names and paths (items, evidence, logs, sources, facts file names, project_root, report_path)
are passed as they are on disk; only items_unreadable and config-sourced fields are cleaned. There is no cap on the total
output size. --out does not refuse .github, .vscode or .config folders outside the project (below the project root every dot
segment is refused). An explicit in-project link given as a drift target or read_first path is still read.
"""
import argparse
import datetime as dt
import fnmatch
import json
import os
import re
import stat
import sys
import time
import unicodedata

CONFIG_REL = os.path.join("Jobs", "secondlook.config.json")
MAX_CONFIG_BYTES = 200000
MAX_JSON_BYTES = 2000000
MAX_MATCHES = 500          # files listed per glob
MAX_SCAN = 100000          # directory entries visited per glob
MAX_SECONDS = 60           # wall clock for all globbing
MAX_RESULTS = 300          # rows per result list
MAX_CHECKS = 30
MAX_LIST = 100
_STRIP = ("Cc", "Cf", "Zl", "Zp", "Cs", "Co")
_BAD_NAME = ("Cc", "Cs", "Zl", "Zp")  # not Cf: RLM / ZWNJ occur in real Arabic and Persian file names
# Windows reserved device names (also with superscript digits, CONIN$ and CONOUT$), with or without extension, dot or space
_DEVICE = re.compile(r"(?i)(con|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³]|conin\$|conout\$)\s*([.:].*)?\Z")
MAX_LINKS_NAMED = 5        # skipped links named in one warning
MAX_REASONS = 3            # incomplete reasons kept inside one check
MAX_TOP_REASON_CHECKS = 5  # checks shown in the top-level incomplete_reasons map
MAX_TOP_REASONS = 2        # reasons per check in that map (each cut to 120 characters)
_CONFIG_DIRS = (".claude", ".git")  # folders a report must never be written into, wherever they are

TOP_KEYS = {"project_name", "language", "read_first", "output_dir", "report_name", "checks"}
COMMON_KEYS = {"id", "type", "title", "note"}
TYPE_KEYS = {
    "facts_expiry": {"files", "soon_days"},
    "derived_drift": {"pairs"},
    "rule_slips": {"rules", "rules_files", "evidence"},
    "waste": {"logs", "look_for"},
    "pipeline": {"plan", "items", "require"},
    "quality": {"topics", "evidence", "max_suggestions"},
}


class ConfigError(Exception):
    pass


def clean(s, n=200):
    """Text from config or project files is data: drop control/format/separator characters, collapse space, cap length."""
    out = []
    for ch in str(s):
        if unicodedata.category(ch) in _STRIP:
            if ch.isspace():
                out.append(" ")
            continue
        out.append(ch)
    s = " ".join("".join(out).split())
    return s if len(s) <= n else s[: n - 3] + "..."


def outside(rel):
    """True when a config path cannot stay inside the root, judged from the text alone (nothing is touched)."""
    if "\x00" in rel or rel.startswith(("/", "\\", "~")) or re.match(r"[A-Za-z]:", rel) or os.path.isabs(rel):
        return True
    return ".." in re.split(r"[\\/]+", rel)


def is_link(p):
    """Symlink or Windows directory junction."""
    try:
        st = os.lstat(p)
    except (OSError, ValueError):
        return False
    if stat.S_ISLNK(st.st_mode):
        return True
    if getattr(st, "st_file_attributes", 0) & 0x400:
        try:
            os.readlink(p)
            return True
        except (OSError, ValueError):
            return False
    return False


def real_path(p, what):
    """realpath, but a link loop or an unreadable link becomes a one-line config error instead of a crash."""
    try:
        return os.path.realpath(p)
    except (OSError, ValueError):
        raise ConfigError("%s cannot be resolved (link loop or unreadable link)" % what)


def has_device(text_path):
    """True when a path segment is a Windows reserved device name (NUL, COM1, COM1:, CONIN$ ...) or the \\\\.\\ prefix."""
    if re.match(r"[\\/]{2}\.[\\/]", text_path):
        return True
    # the \\?\ prefix reaches the same namespaces (pipe, GLOBALROOT ...): only a drive letter or UNC after it is a file path
    if re.match(r"[\\/]{2}\?[\\/]", text_path) and not re.match(r"[\\/]{2}\?[\\/]([A-Za-z]:([\\/]|\Z)|UNC[\\/])", text_path, re.I):
        return True
    return any(_DEVICE.match(x) for x in re.split(r"[\\/]+", text_path))


def below(base, form):
    """Path parts of `form` under `base`, or None when it is not below it."""
    try:
        rel = os.path.relpath(form, base)
    except ValueError:
        return None
    if rel == ".":
        return []
    parts = rel.split(os.sep)
    return None if parts[0] == ".." else parts


def dir_like(e):
    """A link entry that is (or may be) a folder; one that cannot be resolved (loop, no access) counts as one."""
    try:
        return e.is_dir(follow_symlinks=False) or e.is_dir()
    except OSError:
        return True


def inside(real_root, p):
    try:
        return os.path.commonpath([real_root, os.path.realpath(p)]) == real_root
    except (OSError, ValueError):
        return False


class Project:
    def __init__(self, root):
        self.root = os.path.abspath(root)
        self.real = real_path(self.root, "project root")
        self.deadline = time.monotonic() + MAX_SECONDS
        self.warnings = []
        self.dropped = 0  # warnings that did not fit
        self.gaps = 0     # times a listing came out incomplete; counted apart from warnings, which can be dropped
        self.linked = set()  # (check, link) pairs already named in a warning
        self.stopped = False  # the last glob() stopped early or could not read a folder
        self.previous_unknown = False  # the previous-report folder could not be listed
        self.reasons = []    # why the current check is incomplete; kept apart from warnings, which can be dropped

    def warn(self, text):
        if len(self.warnings) < MAX_RESULTS:
            self.warnings.append(clean(text, 300))
        else:
            self.dropped += 1

    def gap(self, where, msg):
        """A listing came out incomplete: counted, kept as a reason of the current check, and warned about."""
        self.gaps += 1
        full = "%s: %s" % (where, msg)
        if len(self.reasons) < MAX_REASONS:
            self.reasons.append(clean(full, 200))
        self.warn(full)

    def rel(self, path):
        return os.path.relpath(path, self.root).replace(os.sep, "/")

    def path(self, rel, where):
        """Absolute path for a config path, or None (with a warning) when it would leave the root."""
        if outside(rel):
            self.warn("%s: path outside the project root ignored: %s" % (where, rel))
            return None
        p = os.path.join(self.root, rel)
        if os.path.lexists(p) and not inside(self.real, p):
            self.warn("%s: path leads outside the project root, ignored: %s" % (where, rel))
            return None
        return p

    def glob(self, pattern, where, want_dirs=False):
        """Sorted matches inside the root. `*` `?` `[..]` and `**`; links are never entered; bounded by count and time.
        Hidden names match only a pattern segment that starts with a dot."""
        if outside(pattern):
            self.warn("%s: pattern outside the project root ignored: %s" % (where, pattern))
            return []
        segs = [x for x in re.split(r"[\\/]+", pattern) if x and x != "."]
        self.stopped = False
        found, seen, bad, links =[], [0], set(), []

        class Stop(Exception):
            pass

        def entries(d):
            try:
                with os.scandir(d) as it:
                    for e in it:
                        seen[0] += 1
                        if seen[0] > MAX_SCAN or time.monotonic() > self.deadline:
                            raise Stop()
                        yield e
            except OSError:
                self.stopped = True  # unread entries: this search cannot show that nothing matches
                if d not in bad:  # an unreadable folder is a gap, never a silent "nothing here"
                    bad.add(d)
                    self.gap(where, "folder could not be read, results are incomplete: %s" % self.rel(d))
                return

        def skip_link(p):
            if (where, p) not in self.linked:
                self.linked.add((where, p))
                links.append(p)

        def add(p):
            if is_link(p):  # links are never listed, inside the project or out
                skip_link(p)
                return
            if (os.path.isdir if want_dirs else os.path.isfile)(p):
                if not inside(self.real, p):
                    if is_link(p):
                        skip_link(p)
                    return
                try:
                    rel = self.rel(p)
                except ValueError:
                    return
                if any(unicodedata.category(ch) in _BAD_NAME for ch in rel):
                    self.gap(where, "skipped a name with control or invalid characters: %s" % rel)
                    return
                if len(found) >= MAX_MATCHES:  # only a 501st hit stops the search: exactly 500 stay complete
                    raise Stop()
                found.append(p)

        def rec(d, i):
            seg, last = segs[i], i == len(segs) - 1
            if seg == "**":
                if not last:
                    rec(d, i + 1)
                for e in entries(d):
                    if e.name.startswith("."):
                        continue
                    if is_link(e.path):
                        # never entered; a file link is judged by the next segment (add); a folder link, or one that
                        # cannot be resolved (loop, no access), is named here
                        if last or dir_like(e):
                            skip_link(e.path)
                        continue
                    if last:
                        add(e.path)
                    try:
                        is_folder = e.is_dir(follow_symlinks=False)
                    except OSError:  # defensive: POSIX file systems without d_type answer from a stat that can fail
                        self.gap(where, "an entry could not be inspected, results are incomplete: %s" % self.rel(e.path))
                        continue
                    if is_folder:
                        rec(e.path, i)
                return
            def visit(p):
                if last:
                    add(p)
                elif os.path.isdir(p):
                    if is_link(p):
                        skip_link(p)
                    else:
                        rec(p, i + 1)

            if re.search(r"[*?\[]", seg):
                # hits are used as they are found, so a search that hits the scan limit keeps what it had
                for e in entries(d):
                    if fnmatch.fnmatch(e.name, seg) and (seg.startswith(".") or not e.name.startswith(".")):
                        visit(e.path)
            else:
                p = os.path.join(d, seg)
                if os.path.lexists(p):
                    visit(p)

        if segs and os.path.isdir(self.root):
            try:
                rec(self.root, 0)
            except Stop:
                self.stopped = True
                self.gap(where, "search stopped at a limit, results are incomplete: %s" % pattern)
            except RecursionError:
                self.stopped = True
                self.gap(where, "folder tree too deep: %s" % pattern)
        if links:
            named = ", ".join(self.rel(x) for x in links[:MAX_LINKS_NAMED])
            more = " (and %d more)" % (len(links) - MAX_LINKS_NAMED) if len(links) > MAX_LINKS_NAMED else ""
            self.warn("%s: links are never followed; skipped %d: %s%s" % (where, len(links), named, more))
        return sorted(set(found))

    def cut(self, where, label, total):
        """A result list cut by the row cap is a gap: the check is incomplete (the count stays exact)."""
        if total > MAX_RESULTS:
            self.gap(where, "%s shows %d of %d rows, results are incomplete" % (label, MAX_RESULTS, total))

    def files(self, patterns, where):
        out = []
        for pat in patterns:
            hits = self.glob(pat, where)
            if not hits and not self.stopped:  # an unfinished search did not show that nothing matches
                self.warn("%s: nothing matches %s" % (where, pat))
            out.extend(self.rel(h) for h in hits)
        out = sorted(set(out))
        if len(out) > MAX_MATCHES:
            self.gap(where, "more than %d files match, results are incomplete" % MAX_MATCHES)
        return out[:MAX_MATCHES]


def str_list(v, where, required=False):
    if v is None and not required:
        return []
    if not isinstance(v, list) or not all(isinstance(x, str) and x.strip() for x in v) or (required and not v):
        raise ConfigError("%s must be a %slist of non-empty strings" % (where, "non-empty " if required else ""))
    if len(v) > MAX_LIST:
        raise ConfigError("%s has more than %d entries" % (where, MAX_LIST))
    return v


def text(v, where, default=None):
    if v is None and default is not None:
        return default
    if not isinstance(v, str) or not v.strip():
        raise ConfigError("%s must be a non-empty string" % where)
    return v


def whole(v, where, default, lo, hi):
    if v is None:
        return default
    if isinstance(v, bool) or not isinstance(v, int) or not lo <= v <= hi:
        raise ConfigError("%s must be a whole number from %d to %d" % (where, lo, hi))
    return v


def unique_keys(pairs):
    out = {}
    for k, v in pairs:
        if k in out:
            raise ValueError("duplicate key: %s" % clean(k, 80))
        out[k] = v
    return out


def read_json(path, limit):
    with open(path, "rb") as fh:
        raw = fh.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("file larger than %d bytes" % limit)
    try:
        return json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique_keys)
    except RecursionError:
        raise ValueError("JSON nested too deeply")


def load_config(path, real_root=None):
    """With real_root the file must really live inside it: a link (or a folder link on the way) leading out is refused."""
    if real_root is not None and not inside(real_root, path):
        raise ConfigError("config leads outside the project root through a link: %s" % CONFIG_REL.replace(os.sep, "/"))
    try:
        cfg = read_json(path, MAX_CONFIG_BYTES)
    except FileNotFoundError:
        raise ConfigError("config not found: %s (copy examples/secondlook.config.example.json and edit it)" % path)
    except (OSError, ValueError) as e:
        raise ConfigError("config unreadable: %s" % clean(e))
    if not isinstance(cfg, dict):
        raise ConfigError("config must be a JSON object")
    unknown = sorted(set(cfg) - TOP_KEYS)
    if unknown:
        raise ConfigError("unknown config keys: %s" % clean(", ".join(unknown)))
    checks = cfg.get("checks")
    if not isinstance(checks, list) or not checks or len(checks) > MAX_CHECKS:
        raise ConfigError("checks must be a list of 1 to %d objects" % MAX_CHECKS)
    ids = set()
    for c in checks:
        if not isinstance(c, dict):
            raise ConfigError("every check must be an object")
        cid = c.get("id")
        if not isinstance(cid, str) or not re.match(r"[A-Za-z0-9_-]{1,40}\Z", cid) or cid in ids:
            raise ConfigError("every check needs a unique id made of letters, digits, _ or -")
        ids.add(cid)
        kind = c.get("type")
        if not isinstance(kind, str) or kind not in TYPE_KEYS:
            raise ConfigError("check %s: type must be one of %s" % (cid, ", ".join(sorted(TYPE_KEYS))))
        extra = sorted(set(c) - COMMON_KEYS - TYPE_KEYS[kind])
        if extra:
            raise ConfigError("check %s: unknown keys: %s" % (cid, clean(", ".join(extra))))
    return cfg


def check_facts(pr, c, today):
    where = "check " + c["id"]
    soon = whole(c.get("soon_days"), where + ".soon_days", 5, 0, 3650)
    expired, expiring, invalid, valid, next_later = [], [], [], 0, None
    files = pr.files([text(c.get("files"), where + ".files")], where)
    for rel in files:
        try:
            data = read_json(os.path.join(pr.root, rel), MAX_JSON_BYTES)
            facts = data.get("facts") if isinstance(data, dict) else data
            if not isinstance(facts, list):
                raise ValueError("no facts list")
        except (OSError, ValueError) as e:
            invalid.append({"file": rel, "id": None, "why": clean(e)})
            continue
        for i, f in enumerate(facts):
            fid = clean(f.get("id", "#%d" % i), 80) if isinstance(f, dict) else "#%d" % i
            try:
                verified = dt.datetime.strptime(f["date_verified"], "%Y-%m-%d").date()
                days = f["expires_after_days"]
                if isinstance(days, bool) or not isinstance(days, int) or days < 0:
                    raise ValueError("expires_after_days")
                end = verified + dt.timedelta(days=days)
            except (KeyError, TypeError, ValueError, OverflowError):
                invalid.append({"file": rel, "id": fid, "why": "missing or invalid date_verified / expires_after_days"})
                continue
            left = (end - today).days
            row = {"file": rel, "id": fid, "expires": end.isoformat(), "days_left": left}
            if left < 0:
                expired.append(row)
            elif left <= soon:
                expiring.append(row)
            else:
                valid += 1
                if next_later is None or row["expires"] < next_later:
                    next_later = row["expires"]
    res = {"files_read": len(files), "soon_days": soon, "valid_beyond_window": valid, "next_expiry_after_window": next_later,
           "rule": "expiry = date_verified + expires_after_days; expired = expiry before today; days_left 0 = last valid day"}
    for key, rows in (("expired", expired), ("expiring", expiring), ("invalid", invalid)):
        rows.sort(key=lambda r: (r.get("expires") or "", r["file"], r["id"] or ""))
        res[key + "_count"] = len(rows)
        res[key] = rows[:MAX_RESULTS]
        pr.cut(where, key, len(rows))
    return res


def mtime(pr, path, where):
    """Modification time, or None (a gap) when the file vanished or cannot be inspected between the search and now."""
    try:
        return os.path.getmtime(path)
    except (OSError, ValueError):
        pr.gap(where, "a file could not be inspected for its modification time, results are incomplete: %s" % pr.rel(path))
        return None


def check_drift(pr, c):
    where = "check " + c["id"]
    pairs = c.get("pairs")
    if not isinstance(pairs, list) or not pairs or len(pairs) > MAX_LIST or not all(isinstance(p, dict) for p in pairs):
        raise ConfigError(where + ".pairs must be a non-empty list of {target, sources}")
    out = []
    for p in pairs:
        target = text(p.get("target"), where + ".target")
        sources = str_list(p.get("sources"), where + ".sources", required=True)
        t = pr.path(target, where)
        src = pr.files(sources, where)
        row = {"target": clean(target), "target_exists": bool(t) and os.path.isfile(t), "sources": src,
               "sources_newer_than_target": []}
        if t and not row["target_exists"]:
            pr.warn("%s: target is not an existing file (a target cannot be a pattern): %s" % (where, target))
        if row["target_exists"]:
            mt = mtime(pr, t, where)
            if mt is not None:
                times = [(s, mtime(pr, os.path.join(pr.root, s), where)) for s in src]
                row["sources_newer_than_target"] = [s for s, m in times if m is not None and m > mt + 1]
        out.append(row)
    return {"pairs": out, "rule": "modification times are only a hint: compare the contents before reporting drift"}


def check_rules(pr, c):
    where = "check " + c["id"]
    rules = [clean(r, 500) for r in str_list(c.get("rules"), where + ".rules")]
    rf = pr.files(str_list(c.get("rules_files"), where + ".rules_files"), where)
    if not rules and not c.get("rules_files"):
        raise ConfigError(where + " needs rules or rules_files")
    return {"rules": rules, "rules_files": rf, "evidence": pr.files(str_list(c.get("evidence"), where + ".evidence"), where)}


def check_waste(pr, c):
    where = "check " + c["id"]
    return {"logs": pr.files(str_list(c.get("logs"), where + ".logs", required=True), where),
            "look_for": [clean(x, 500) for x in str_list(c.get("look_for"), where + ".look_for")]}


def check_pipeline(pr, c):
    where = "check " + c["id"]
    plan = c.get("plan")
    res = {}
    if plan is not None:
        res["plan"] = pr.files([text(plan, where + ".plan")], where)
    require = str_list(c.get("require"), where + ".require")
    if c.get("items") is not None:
        dirs = pr.glob(text(c["items"], where + ".items"), where, want_dirs=True)
        missing, unreadable = [], []
        for d in dirs:
            try:
                names = os.listdir(d)
            except OSError:
                # not "missing files": the folder could not be looked at, so the check is incomplete
                pr.gap(where, "item folder could not be read, results are incomplete: %s" % pr.rel(d))
                unreadable.append(clean(pr.rel(d)))
                continue
            gap = [r for r in require if not fnmatch.filter(names, r)]
            if gap:
                missing.append({"item": pr.rel(d), "missing": [clean(r) for r in gap]})
        res["item_count"] = len(dirs)
        res["items"] = [pr.rel(d) for d in dirs][:MAX_RESULTS]
        res["items_missing_files_count"] = len(missing)
        res["items_missing_files"] = missing[:MAX_RESULTS]
        res["items_unreadable_count"] = len(unreadable)
        res["items_unreadable"] = unreadable[:MAX_RESULTS]
        pr.cut(where, "items", len(dirs))
        pr.cut(where, "items_missing_files", len(missing))
        pr.cut(where, "items_unreadable", len(unreadable))
    elif require or plan is None:
        raise ConfigError(where + " needs a plan or an items glob")
    return res


def check_quality(pr, c):
    where = "check " + c["id"]
    return {"topics": [clean(x, 500) for x in str_list(c.get("topics"), where + ".topics", required=True)],
            "evidence": pr.files(str_list(c.get("evidence"), where + ".evidence"), where),
            "max_suggestions": whole(c.get("max_suggestions"), where + ".max_suggestions", 3, 1, 10)}


def report_paths(pr, cfg, out_dir, today):
    """(report path, previous report or None). Never returns an existing file."""
    name = cfg.get("report_name", "secondlook")
    if not isinstance(name, str) or not re.match(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}\Z", name):
        raise ConfigError("report_name must be letters, digits, _ or - (max 64)")
    rel = text(cfg.get("output_dir"), "output_dir", "Jobs/_proposals")
    segs = [x for x in re.split(r"[\\/]+", rel) if x and x != "."]
    # a report inside .claude/ or .git/ could be loaded as configuration, so hidden folders are refused
    if outside(rel) or any(x.startswith(".") for x in segs) or has_device(rel):
        raise ConfigError("output_dir must be a visible folder inside the project")
    if out_dir:
        folder = os.path.abspath(out_dir)
        # the person chose --out, so folders above the project do not count: below the project no segment may start
        # with a dot, elsewhere only config folders are refused; device names are refused on Windows.
        # Both the path as given and where it really leads are judged.
        if os.name == "nt" and has_device(folder):  # before resolving: a device path may not resolve at all
            raise ConfigError("--out may not be a device name")
        for form, base in ((folder, pr.root), (real_path(folder, "--out"), pr.real)):
            parts = below(base, form)
            if parts is not None:
                if any(x.startswith(".") for x in parts):
                    raise ConfigError("--out must be a visible folder (no path segment below the project may start with a dot)")
            elif any(x.lower() in _CONFIG_DIRS for x in re.split(r"[\\/]+", os.path.splitdrive(form)[1])):
                raise ConfigError("--out may not be inside a .claude or .git folder")
            if os.name == "nt" and has_device(form):
                raise ConfigError("--out may not be a device name")
    else:
        folder = os.path.join(pr.root, *segs) if segs else pr.root
        if not inside(pr.real, folder):
            raise ConfigError("output_dir leads outside the project root")
        # the same hidden-folder rule on where the folder really is: a link inside the project must not lead into one
        real = os.path.relpath(real_path(folder, "output_dir"), pr.real)
        if real != "." and any(x.startswith(".") for x in real.split(os.sep)):
            raise ConfigError("output_dir leads into a hidden folder")
    pat = re.compile(r"\d{4}-\d{2}-\d{2}_%s(_[b-z])?\.md\Z" % re.escape(name), re.IGNORECASE)
    real_folder = real_path(folder, "the report folder")

    def earlier_report(f):
        p = os.path.join(folder, f)
        return (bool(pat.match(f)) and f[:10] <= today.isoformat() and not is_link(p) and os.path.isfile(p)
                and inside(real_folder if out_dir else pr.real, p))

    try:
        old = sorted((f for f in os.listdir(folder) if earlier_report(f)),
                     key=lambda f: (f[:10], (pat.match(f).group(1) or "").lower()))
    except (FileNotFoundError, NotADirectoryError):
        old = []  # no report folder yet: the first run
    except OSError:
        # not a check, so not a gap; the agent must not read "no previous report" as "first run"
        old = []
        pr.previous_unknown = True
        pr.warn("previous reports could not be listed, previous_report is unknown: %s" % (
            "the --out folder" if out_dir else pr.rel(folder)))
    stem = "%s_%s" % (today.isoformat(), name)
    for suffix in [""] + ["_" + chr(c) for c in range(ord("b"), ord("z") + 1)]:
        path = os.path.join(folder, stem + suffix + ".md")
        if not os.path.lexists(path):
            prev = os.path.join(folder, old[-1]) if old else None
            return path.replace(os.sep, "/"), prev.replace(os.sep, "/") if prev else None
    raise ConfigError("too many reports for %s" % today.isoformat())


def build_brief(root, config_path=None, out_dir=None, today=None):
    today = today or dt.date.today()
    if not os.path.isdir(root):
        raise ConfigError("project root not found: %s" % root)
    pr = Project(root)
    cfg = load_config(config_path, None) if config_path else load_config(os.path.join(pr.root, CONFIG_REL), pr.real)
    report, previous = report_paths(pr, cfg, out_dir, today)
    read_first = []
    for rel in str_list(cfg.get("read_first"), "read_first"):
        p = pr.path(rel, "read_first")
        if p:
            read_first.append({"path": clean(rel), "exists": os.path.isfile(p)})
    handlers = {"facts_expiry": lambda c: check_facts(pr, c, today), "derived_drift": lambda c: check_drift(pr, c),
                "rule_slips": lambda c: check_rules(pr, c), "waste": lambda c: check_waste(pr, c),
                "pipeline": lambda c: check_pipeline(pr, c), "quality": lambda c: check_quality(pr, c)}
    checks = []
    for c in cfg["checks"]:
        where = "check " + c["id"]
        item = {"id": c["id"], "type": c["type"], "title": clean(text(c.get("title"), where + ".title", c["id"]))}
        if c.get("note") is not None:
            item["note"] = clean(text(c["note"], where + ".note"), 600)
        before = pr.gaps
        pr.reasons = []
        item["data"] = handlers[c["type"]](c)
        item["complete"] = pr.gaps == before
        if not item["complete"]:
            item["incomplete_reasons"] = pr.reasons
        checks.append(item)
    incomplete = [x["id"] for x in checks if not x["complete"]]
    top_reasons = {x["id"]: [clean(r, 120) for r in x["incomplete_reasons"][:MAX_TOP_REASONS]]
                   for x in [y for y in checks if not y["complete"]][:MAX_TOP_REASON_CHECKS]}
    # completeness first: a long brief may be cut at the end by the tool that shows it
    return {
        "tool": "secondlook",
        "incomplete_checks": incomplete,
        "warnings_not_shown": pr.dropped,
        "warnings_summary": "%d warnings (%d not shown); %d of %d checks incomplete" % (
            len(pr.warnings) + pr.dropped, pr.dropped, len(incomplete), len(checks)),
        "previous_report_unknown": pr.previous_unknown,
        "incomplete_reasons": top_reasons,
        "today": today.isoformat(),
        "project_root": pr.root.replace(os.sep, "/"),
        "project_name": clean(text(cfg.get("project_name"), "project_name", os.path.basename(pr.root) or "project"), 80),
        "language": clean(text(cfg.get("language"), "language", "English"), 60),
        "report_path": report,
        "previous_report": previous,
        "read_first": read_first,
        "checks": checks,
        "warnings": pr.warnings,
    }


def main(argv=None, external=False):
    ap = argparse.ArgumentParser(description="Print the secondlook brief for a project (read-only).")
    ap.add_argument("root")
    if external:
        ap.add_argument("--config")
        ap.add_argument("--out")
    ap.add_argument("--today")
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
        sys.stderr.reconfigure(encoding="utf-8", errors="backslashreplace")
    except (AttributeError, ValueError):
        pass
    try:
        a = ap.parse_args(argv)
    except SystemExit as e:
        return 0 if e.code == 0 else 1
    try:
        today = dt.datetime.strptime(a.today, "%Y-%m-%d").date() if a.today else None
        if not external and not inside(os.path.realpath(os.getcwd()), a.root):
            raise ConfigError("the project root must be the current folder or inside it (use improver_external.py)")
        brief = build_brief(a.root, a.config if external else None, a.out if external else None, today)
        # a lone surrogate (possible in a Windows path) becomes a JSON \uXXXX escape instead of a crash
        print(json.dumps(brief, ensure_ascii=False, separators=(",", ":")).encode("utf-8", "backslashreplace").decode("utf-8"))
    except (ConfigError, ValueError, OSError, OverflowError) as e:
        print("improver: %s" % clean(e, 400), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
