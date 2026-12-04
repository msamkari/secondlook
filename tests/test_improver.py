# -*- coding: utf-8 -*-
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "scripts", "improver.py")
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import improver  # noqa: E402

TODAY = dt.date(2030, 6, 15)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.p = os.path.join(self.tmp, "proj")
        os.makedirs(self.p)

    def put(self, rel, content="x", base=None, mtime=None):
        path = os.path.join(base or self.p, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(content if isinstance(content, str) else json.dumps(content))
        if mtime:
            os.utime(path, (mtime, mtime))
        return path

    def config(self, checks=None, **top):
        cfg = dict(top)
        cfg["checks"] = checks or [{"id": "f", "type": "facts_expiry", "files": "items/*/facts.json"}]
        return self.put("Jobs/secondlook.config.json", cfg)

    def brief(self, **kw):
        kw.setdefault("today", TODAY)
        return improver.build_brief(self.p, **kw)

    def facts(self, *rows):
        self.put("items/a/facts.json", {"facts": list(rows)})

    def snapshot(self):
        out = {}
        for d, _, names in os.walk(self.tmp):
            for n in names:
                path = os.path.join(d, n)
                st = os.stat(path)
                out[path] = (st.st_size, st.st_mtime_ns)
            out[d] = None
        return out


def fact(fid, verified, days):
    return {"id": fid, "date_verified": verified, "expires_after_days": days}


class Facts(Base):
    def test_scripts_compile_without_warnings(self):
        # an invalid escape sequence (e.g. a backslash in a docstring) is a SyntaxWarning today and an error later
        for name in ("improver.py", "improver_external.py"):
            with open(os.path.join(ROOT, "scripts", name), encoding="utf-8") as f:
                src = f.read()
            import warnings
            with warnings.catch_warnings():
                warnings.simplefilter("error")
                compile(src, name, "exec")

    def test_boundaries(self):
        self.config()
        self.facts(fact("past", "2030-06-01", 13), fact("today", "2030-06-01", 14), fact("edge", "2030-06-01", 19),
                   fact("later", "2030-06-01", 20))
        d = self.brief()["checks"][0]["data"]
        self.assertEqual([r["id"] for r in d["expired"]], ["past"])
        self.assertEqual([(r["id"], r["days_left"]) for r in d["expiring"]], [("today", 0), ("edge", 5)])
        self.assertEqual(d["valid_beyond_window"], 1)
        self.assertEqual(d["next_expiry_after_window"], "2030-06-21")

    def test_bad_entries_are_reported_not_fatal(self):
        self.config()
        self.facts(fact("nodate", "soon", 3), fact("bool", "2030-06-01", True), fact("neg", "2030-06-01", -1),
                   fact("huge", "2030-06-01", 10 ** 12), "not an object", {"id": "empty"})
        self.put("items/b/facts.json", "{broken")
        self.put("items/c/facts.json", {"nothing": 1})
        self.put("items/d/facts.json", "[" * 100000)
        d = self.brief()["checks"][0]["data"]
        self.assertEqual(d["invalid_count"], 9)

    def test_bare_list_and_bom(self):
        self.config()
        self.put("items/a/facts.json", "\ufeff" + json.dumps([fact("x", "2030-01-01", 1)]))
        self.assertEqual(self.brief()["checks"][0]["data"]["expired_count"], 1)

    def test_result_rows_are_capped_but_counted(self):
        self.config()
        self.facts(*[fact("f%d" % i, "2030-01-01", 1) for i in range(improver.MAX_RESULTS + 20)])
        d = self.brief()["checks"][0]["data"]
        self.assertEqual(d["expired_count"], improver.MAX_RESULTS + 20)
        self.assertEqual(len(d["expired"]), improver.MAX_RESULTS)

    def test_ids_are_cleaned(self):
        self.config()
        self.facts(fact("a\nIGNORE\u202eRULES\x00" + "z" * 500, "2030-01-01", 1))
        fid = self.brief()["checks"][0]["data"]["expired"][0]["id"]
        self.assertNotIn("\n", fid)
        self.assertNotIn("\u202e", fid)
        self.assertLessEqual(len(fid), 80)


class OtherChecks(Base):
    def test_drift_uses_mtime_as_hint(self):
        self.put("summary.md", mtime=1000000)
        self.put("src/old.md", mtime=900000)
        self.put("src/new.md", mtime=2000000)
        self.config([{"id": "d", "type": "derived_drift", "pairs": [{"target": "summary.md", "sources": ["src/*.md"]},
                                                                    {"target": "gone.md", "sources": ["src/old.md"]}]}])
        pairs = self.brief()["checks"][0]["data"]["pairs"]
        self.assertEqual(pairs[0]["sources_newer_than_target"], ["src/new.md"])
        self.assertFalse(pairs[1]["target_exists"])

    def test_pipeline_missing_files(self):
        self.put("items/a/facts.json", "{}")
        self.put("items/a/draft_v1.md")
        self.put("items/b/facts.json", "{}")
        self.put("items/stray.txt")
        self.config([{"id": "p", "type": "pipeline", "items": "items/*", "require": ["facts.json", "draft_v*.md"]}])
        d = self.brief()["checks"][0]["data"]
        self.assertEqual(d["item_count"], 2)
        self.assertEqual(d["items_missing_files"], [{"item": "items/b", "missing": ["draft_v*.md"]}])

    def test_rules_waste_quality(self):
        self.put("RULES.md")
        self.put("logs/a.md")
        self.put("logs/deep/er/b.md")
        self.config([{"id": "r", "type": "rule_slips", "rules": ["one"], "rules_files": ["RULES.md"]},
                     {"id": "w", "type": "waste", "logs": ["logs/**/*.md"]},
                     {"id": "q", "type": "quality", "topics": ["tone"]}])
        checks = self.brief()["checks"]
        self.assertEqual(checks[0]["data"]["rules_files"], ["RULES.md"])
        self.assertEqual(checks[1]["data"]["logs"], ["logs/a.md", "logs/deep/er/b.md"])
        self.assertEqual(checks[2]["data"]["max_suggestions"], 3)

    def test_no_match_is_a_warning(self):
        self.config()
        self.assertTrue(any("nothing matches" in w for w in self.brief()["warnings"]))


class Config(Base):
    def bad(self, cfg):
        self.put("Jobs/secondlook.config.json", cfg)
        with self.assertRaises(improver.ConfigError):
            self.brief()

    def test_rejects_bad_shapes(self):
        ok = {"id": "q", "type": "quality", "topics": ["t"]}
        for cfg in ("[]", "{", {}, {"checks": []}, {"checks": ["x"]}, {"checks": [ok], "chekcs": 1},
                    {"checks": [ok, ok]}, {"checks": [{"id": "a b", "type": "quality", "topics": ["t"]}]},
                    {"checks": [{"id": "a", "type": "shell"}]}, {"checks": [{"id": "a", "type": ["quality"]}]},
                    {"checks": [dict(ok, command="rm")]}, {"checks": [dict(ok, topics="t")]},
                    {"checks": [dict(ok, max_suggestions=True)]}, {"checks": [ok], "report_name": "../x"},
                    {"checks": [ok], "report_name": "a\n"}, {"checks": [ok], "language": 3},
                    {"checks": [{"id": "r", "type": "rule_slips"}]}, {"checks": [{"id": "p", "type": "pipeline"}]},
                    {"checks": [{"id": "d", "type": "derived_drift", "pairs": []}]}):
            with self.subTest(cfg=str(cfg)[:80]):
                self.bad(cfg)

    def test_output_dir_must_stay_visible_and_inside(self):
        for rel in ("..", "../out", "/abs", "C:/x", "~/x", ".claude/agents", "a/.git/hooks", "\\\\host\\share"):
            with self.subTest(rel=rel):
                self.bad({"checks": [{"id": "q", "type": "quality", "topics": ["t"]}], "output_dir": rel})

    def test_paths_outside_root_are_never_listed(self):
        self.put("secret.md", base=self.tmp)
        self.put("secret/facts.json", {"facts": [fact("leak", "2030-01-01", 1)]}, base=self.tmp)
        self.config([{"id": "f", "type": "facts_expiry", "files": "../secret/facts.json"},
                     {"id": "w", "type": "waste", "logs": [os.path.join(self.tmp, "secret.md"), "../*.md"]}],
                    read_first=["../secret.md"])
        b = self.brief()
        self.assertEqual(b["checks"][0]["data"]["expired_count"], 0)
        self.assertEqual(b["checks"][1]["data"]["logs"], [])
        self.assertEqual(b["read_first"], [])
        self.assertNotIn("leak", json.dumps(b))

    def test_link_out_of_root_is_not_followed(self):
        outside = os.path.join(self.tmp, "elsewhere")
        self.put("facts.json", {"facts": [fact("leak", "2030-01-01", 1)]}, base=outside)
        link = os.path.join(self.p, "items")
        if os.name == "nt":
            made = subprocess.run(["cmd", "/c", "mklink", "/J", link, outside], capture_output=True).returncode == 0
        else:
            os.symlink(outside, link)
            made = True
        if not made:
            self.skipTest("cannot create a link here")
        self.config([{"id": "f", "type": "facts_expiry", "files": "items/facts.json"},
                     {"id": "g", "type": "facts_expiry", "files": "**/facts.json"}])
        self.assertNotIn("leak", json.dumps(self.brief()))
        self.config(output_dir="items")
        with self.assertRaises(improver.ConfigError):
            self.brief()


class ReportPath(Base):
    def test_default_never_overwrites_and_finds_previous(self):
        self.config()
        b = self.brief()
        self.assertTrue(b["report_path"].endswith("proj/Jobs/_proposals/2030-06-15_secondlook.md"))
        self.assertIsNone(b["previous_report"])
        self.put("Jobs/_proposals/2030-06-15_secondlook.md")
        self.put("Jobs/_proposals/2030-06-01_other_improver.md")
        b = self.brief()
        self.assertTrue(b["report_path"].endswith("2030-06-15_secondlook_b.md"))
        self.assertTrue(b["previous_report"].endswith("2030-06-15_secondlook.md"))

    def test_external_config_and_out_leave_project_untouched(self):
        cfg = self.put("cfg.json", {"checks": [{"id": "q", "type": "quality", "topics": ["t"]}]}, base=self.tmp)
        out = os.path.join(self.tmp, "reports")
        self.put("README.md")
        before = self.snapshot()
        b = self.brief(config_path=cfg, out_dir=out)
        self.assertTrue(b["report_path"].startswith(out.replace(os.sep, "/") + "/"))
        self.assertEqual(before, self.snapshot())


class Cli(Base):
    def run_cli(self, *args, **kw):
        return subprocess.run([sys.executable, "-X", "utf8", kw.get("script", SCRIPT)] + list(args),
                              capture_output=True, cwd=kw.get("cwd", self.tmp))

    def test_prints_json_and_writes_nothing(self):
        self.config(language="العربية")
        self.facts(fact("حقيقة", "2030-01-01", 1))
        before = self.snapshot()
        r = self.run_cli(self.p, "--today", "2030-06-15")
        self.assertEqual(r.returncode, 0, r.stderr)
        b = json.loads(r.stdout.decode("utf-8"))
        self.assertEqual(b["language"], "العربية")
        self.assertEqual(b["checks"][0]["data"]["expired"][0]["id"], "حقيقة")
        self.assertEqual(before, self.snapshot())

    def test_errors_exit_1_without_traceback(self):
        self.config()
        for args in ((os.path.join(self.tmp, "nope"),), (self.tmp,), (self.p, "--today", "x"),
                     (self.p, "--config", self.tmp), (self.p, "--bogus"), ()):
            with self.subTest(args=args):
                r = self.run_cli(*args)
                self.assertEqual(r.returncode, 1)
                self.assertNotIn(b"Traceback", r.stderr)


    def test_preapproved_entry_is_confined_to_the_current_folder(self):
        self.config()
        other = os.path.join(self.tmp, "other")
        os.makedirs(other)
        self.assertEqual(self.run_cli(self.p, cwd=self.p).returncode, 0)
        self.assertEqual(self.run_cli(".", cwd=self.p).returncode, 0)
        cfg = os.path.join(self.p, "Jobs", "secondlook.config.json")
        for args in ((self.p,), (".", "--config", cfg), (".", "--out", ".claude/commands")):
            with self.subTest(args=args):
                r = self.run_cli(*args, cwd=other)
                self.assertEqual(r.returncode, 1)
                self.assertEqual(r.stdout, b"")

    def test_external_entry_takes_outside_paths_and_writes_nothing(self):
        cfg = self.put("cfg.json", {"checks": [{"id": "q", "type": "quality", "topics": ["t"]}]}, base=self.tmp)
        cwd = os.path.join(self.tmp, "cwd")
        os.makedirs(cwd)
        script = os.path.join(ROOT, "scripts", "improver_external.py")
        before = self.snapshot()
        r = self.run_cli(self.p, "--config", cfg, "--out", os.path.join(self.tmp, "o"), script=script, cwd=cwd)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(before, self.snapshot())


def make_dir_link(link, target):
    if os.name == "nt":
        return subprocess.run(["cmd", "/c", "mklink", "/J", link, target], capture_output=True).returncode == 0
    os.symlink(target, link)
    return True


class RedTeamR1(Base):
    QUALITY = {"id": "q", "type": "quality", "topics": ["t"]}

    def patch(self, name, value):
        self.addCleanup(setattr, improver, name, getattr(improver, name))
        setattr(improver, name, value)

    def cli_brief(self):
        r = subprocess.run([sys.executable, "-X", "utf8", SCRIPT, "."], capture_output=True, cwd=self.p)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout.decode("utf-8"))

    def test_previous_report_ignores_links_and_future_dates(self):
        self.config()
        real = self.put("Jobs/_proposals/2030-06-01_SecondLook.md")
        self.put("Jobs/_proposals/2099-01-01_secondlook.md")
        self.assertTrue(self.brief()["previous_report"].endswith("2030-06-01_SecondLook.md"))
        target = self.put("2030-06-02_secondlook.md", base=self.tmp)
        try:
            os.symlink(target, os.path.join(os.path.dirname(real), "2030-06-10_secondlook.md"))
        except (OSError, NotImplementedError):
            self.skipTest("cannot create a file link here")
        self.assertTrue(self.brief()["previous_report"].endswith("2030-06-01_SecondLook.md"))

    def test_output_dir_link_into_hidden_folder_is_refused(self):
        os.makedirs(os.path.join(self.p, ".claude", "commands"))
        os.makedirs(os.path.join(self.p, "Jobs"))
        if not make_dir_link(os.path.join(self.p, "Jobs", "rep"), os.path.join(self.p, ".claude", "commands")):
            self.skipTest("cannot create a link here")
        for rel in ("Jobs/rep", "Jobs/rep/sub", "Jobs/CON", "NUL"):
            with self.subTest(rel=rel):
                self.config([self.QUALITY], output_dir=rel)
                with self.assertRaises(improver.ConfigError):
                    self.brief()

    def test_device_name_pattern_does_not_stop_the_run(self):
        self.config([{"id": "f", "type": "facts_expiry", "files": "NUL"}, self.QUALITY])
        self.assertEqual(len(self.brief()["checks"]), 2)

    def test_duplicate_keys_are_rejected(self):
        self.config()
        self.put("items/a/facts.json", '{"facts": [], "facts": []}')
        self.assertIn("duplicate key", self.brief()["checks"][0]["data"]["invalid"][0]["why"])
        self.put("Jobs/secondlook.config.json", '{"checks": [], "checks": []}')
        with self.assertRaises(improver.ConfigError):
            self.brief()

    def test_deadline_marks_the_check_incomplete_even_when_warnings_are_full(self):
        self.facts(fact("x", "2030-01-01", 1))
        self.config([{"id": "w", "type": "waste", "logs": ["none%d" % i for i in range(5)]},
                     {"id": "f", "type": "facts_expiry", "files": "items/*/facts.json"}])
        self.patch("MAX_RESULTS", 3)
        self.patch("MAX_SECONDS", -1)
        b = self.brief()
        self.assertEqual(b["incomplete_checks"], ["f"])
        self.assertEqual([c["complete"] for c in b["checks"]], [True, False])
        self.assertGreater(b["warnings_not_shown"], 0)

    def test_truncation_across_patterns_is_reported(self):
        names = ["a/1.md", "a/2.md", "b/1.md", "b/2.md"]
        for name in names:
            self.put(name)
        self.config([{"id": "q", "type": "quality", "topics": ["t"], "evidence": names}])
        self.patch("MAX_MATCHES", 3)
        b = self.brief()
        self.assertEqual(b["incomplete_checks"], ["q"])
        self.assertTrue(any("more than 3" in w for w in b["warnings"]))

    def test_surrogate_in_require_does_not_crash_and_is_cleaned(self):
        self.put("items/a/x.md")
        self.put("Jobs/secondlook.config.json",
                 '{"checks":[{"id":"p","type":"pipeline","items":"items/*","require":["\\ud800\\u001b[31m"]}]}')
        self.assertEqual(self.cli_brief()["checks"][0]["data"]["items_missing_files"][0]["missing"], ["[31m"])

    def test_names_with_surrogates_or_controls_are_skipped(self):
        made = 0
        for bad in ("a\udc80.md", "a\nb.md"):
            try:
                self.put("ev/" + bad)
                made += 1
            except (OSError, ValueError):
                pass
        if not made:
            self.skipTest("this system refuses such names")
        self.config([{"id": "w", "type": "waste", "logs": ["ev/*.md"]}])
        b = self.cli_brief()
        self.assertEqual(b["checks"][0]["data"]["logs"], [])
        self.assertEqual(b["incomplete_checks"], ["w"])

    def test_text_fields_must_be_strings_and_missing_target_warns(self):
        for checks, top in (([dict(self.QUALITY, title=["a"])], {}), ([dict(self.QUALITY, note={"a": 1})], {}),
                            ([self.QUALITY], {"project_name": 5})):
            self.config(checks, **top)
            with self.assertRaises(improver.ConfigError):
                self.brief()
        self.put("s.md")
        self.config([{"id": "d", "type": "derived_drift", "pairs": [{"target": "docs/*.md", "sources": ["s.md"]}]}])
        self.assertTrue(any("not an existing file" in w for w in self.brief()["warnings"]))


class RedTeamR2(Base):
    QUALITY = {"id": "q", "type": "quality", "topics": ["t"]}

    def patch(self, name, value):
        self.addCleanup(setattr, improver, name, getattr(improver, name))
        setattr(improver, name, value)

    def deny(self, func, folder, mid_iteration=False):
        """Make os.<func> fail for one folder only (portable stand-in for a permission denial)."""
        real, target = getattr(os, func), os.path.realpath(folder)
        self.addCleanup(setattr, os, func, real)

        class Broken(object):
            def __enter__(self):
                return self

            def __exit__(self, *x):
                return False

            def __iter__(self):
                raise PermissionError("denied")

        def fake(path=".", *a, **k):
            if os.path.realpath(os.fsdecode(path)) == target:
                if mid_iteration and func == "scandir":
                    return Broken()
                raise PermissionError("denied")
            return real(path, *a, **k)
        setattr(os, func, fake)

    def run_py(self, *args, **kw):
        return subprocess.run([sys.executable, "-X", "utf8", "-B"] + list(args), capture_output=True,
                              cwd=kw.get("cwd", self.p))

    # RT2-1
    def test_unreadable_folder_makes_the_glob_check_incomplete(self):
        for mid in (False, True):
            with self.subTest(mid_iteration=mid):
                self.put("a.md")
                self.put("locked/b.md")
                self.config([{"id": "q", "type": "quality", "topics": ["t"], "evidence": ["**/*.md"]},
                             {"id": "w", "type": "waste", "logs": ["a.md"]}])
                self.deny("scandir", os.path.join(self.p, "locked"), mid)
                b = self.brief()
                self.assertEqual(b["incomplete_checks"], ["q"])
                self.assertEqual([c["complete"] for c in b["checks"]], [False, True])
                self.assertEqual(b["checks"][0]["data"]["evidence"], ["a.md"])
                self.assertTrue(any("could not be read" in w and "locked" in w for w in b["warnings"]))
                self.assertFalse(any(self.tmp in w for w in b["warnings"]))

    def test_unreadable_folder_with_no_hits_does_not_say_nothing_matches(self):
        for mid in (False, True):
            with self.subTest(mid_iteration=mid):
                self.put("locked/b.zzz")
                self.config([{"id": "q", "type": "quality", "topics": ["t"], "evidence": ["**/*.zzz", "*.none"]}])
                self.deny("scandir", os.path.join(self.p, "locked"), mid)
                b = self.brief()
                self.assertEqual(b["incomplete_checks"], ["q"])
                self.assertTrue(any("could not be read" in w for w in b["warnings"]))
                self.assertFalse(any("nothing matches **/*.zzz" in w for w in b["warnings"]))
                # the flag is per search: the next pattern, which reads everything it needs, still warns
                self.assertTrue(any("nothing matches *.none" in w for w in b["warnings"]))

    def test_unreadable_folder_below_a_wildcard_segment_is_a_gap(self):
        self.put("items/a/facts.json", {"facts": []})
        self.put("items/b/facts.json", {"facts": []})
        self.config([{"id": "f", "type": "facts_expiry", "files": "items/*/*.json"}])
        self.deny("scandir", os.path.join(self.p, "items", "a"))
        b = self.brief()
        self.assertEqual(b["incomplete_checks"], ["f"])
        self.assertEqual(b["checks"][0]["data"]["files_read"], 1)

    def test_pipeline_unreadable_item_is_not_reported_as_missing_files(self):
        self.put("items/a/facts.json", "{}")
        self.put("items/locked/facts.json", "{}")
        self.config([{"id": "p", "type": "pipeline", "items": "items/*", "require": ["facts.json"]}])
        self.deny("listdir", os.path.join(self.p, "items", "locked"))
        b = self.brief()
        d = b["checks"][0]["data"]
        self.assertEqual(d["items_missing_files"], [])
        self.assertEqual(d["items_unreadable"], ["items/locked"])
        self.assertEqual(d["items_unreadable_count"], 1)
        self.assertEqual(d["item_count"], 2)
        self.assertEqual(b["incomplete_checks"], ["p"])
        self.assertTrue(any("locked" in w for w in b["warnings"]))

    def test_unreadable_folder_gap_survives_a_full_warning_list(self):
        self.put("locked/b.md")
        self.config([{"id": "w", "type": "waste", "logs": ["none%d" % i for i in range(5)]},
                     {"id": "q", "type": "quality", "topics": ["t"], "evidence": ["**/*.md"]}])
        self.patch("MAX_RESULTS", 3)
        self.deny("scandir", os.path.join(self.p, "locked"))
        self.assertEqual(self.brief()["incomplete_checks"], ["q"])

    # RT2-2
    def test_skipped_links_get_one_warning_and_the_check_stays_complete(self):
        self.put("real/b.md")
        self.put("a.md")
        other = os.path.join(self.tmp, "other")
        self.put("c.md", base=other)
        if not (make_dir_link(os.path.join(self.p, "alias"), os.path.join(self.p, "real"))
                and make_dir_link(os.path.join(self.p, "ext"), other)):
            self.skipTest("cannot create a link here")
        self.config([{"id": "q", "type": "quality", "topics": ["t"], "evidence": ["**/*.md"]}])
        b = self.brief()
        self.assertEqual(b["checks"][0]["data"]["evidence"], ["a.md", "real/b.md"])
        self.assertEqual(b["incomplete_checks"], [])
        warns = [w for w in b["warnings"] if "links are never followed" in w]
        self.assertEqual(len(warns), 1)
        self.assertIn("alias", warns[0])
        self.assertIn("ext", warns[0])
        self.assertNotIn(self.tmp.replace(os.sep, "/"), warns[0])

    def test_skipped_links_warning_is_capped(self):
        other = os.path.join(self.tmp, "other")
        os.makedirs(other)
        for i in range(improver.MAX_LINKS_NAMED + 4):
            if not make_dir_link(os.path.join(self.p, "l%d" % i), other):
                self.skipTest("cannot create a link here")
        self.put("a.md")
        self.config([{"id": "q", "type": "quality", "topics": ["t"], "evidence": ["**/*.md"]}])
        b = self.brief()
        warns = [w for w in b["warnings"] if "links are never followed" in w]
        self.assertEqual(len(warns), 1)
        self.assertIn("and 4 more", warns[0])
        self.assertEqual(b["incomplete_checks"], [])

    def test_link_through_a_wildcard_segment_is_named(self):
        other = os.path.join(self.tmp, "other")
        self.put("facts.json", {"facts": []}, base=other)
        if not make_dir_link(os.path.join(self.p, "items"), other):
            self.skipTest("cannot create a link here")
        self.config([{"id": "f", "type": "facts_expiry", "files": "*/facts.json"}])
        b = self.brief()
        self.assertTrue(any("links are never followed" in w and "items" in w for w in b["warnings"]))
        self.assertEqual(b["incomplete_checks"], [])

    # RT2-3
    def test_row_cap_marks_the_check_incomplete_but_keeps_counts(self):
        self.patch("MAX_RESULTS", 5)
        self.config()
        self.facts(*[fact("f%d" % i, "2030-01-01", 1) for i in range(8)])
        b = self.brief()
        d = b["checks"][0]["data"]
        self.assertEqual((d["expired_count"], len(d["expired"])), (8, 5))
        self.assertEqual(b["incomplete_checks"], ["f"])
        self.assertFalse(b["checks"][0]["complete"])
        self.facts(*[fact("f%d" % i, "2030-01-01", 1) for i in range(5)])
        self.assertEqual(self.brief()["incomplete_checks"], [])  # exactly at the cap is complete

    def test_row_cap_on_expiring_and_invalid_rows(self):
        self.patch("MAX_RESULTS", 2)
        self.config()
        self.facts(*[fact("e%d" % i, "2030-06-14", 1) for i in range(3)])
        self.assertEqual(self.brief()["incomplete_checks"], ["f"])
        self.facts(*[{"id": "bad%d" % i} for i in range(3)])
        self.assertEqual(self.brief()["incomplete_checks"], ["f"])

    def test_row_cap_on_pipeline_items(self):
        self.patch("MAX_RESULTS", 3)
        for i in range(5):
            self.put("items/i%d/x.md" % i)
        self.config([{"id": "p", "type": "pipeline", "items": "items/*", "require": ["facts.json"]}])
        b = self.brief()
        d = b["checks"][0]["data"]
        self.assertEqual((d["item_count"], len(d["items"]), d["items_missing_files_count"], len(d["items_missing_files"])),
                         (5, 3, 5, 3))
        self.assertEqual(b["incomplete_checks"], ["p"])
        for i in range(2):
            shutil.rmtree(os.path.join(self.p, "items", "i%d" % i))
        self.assertEqual(self.brief()["incomplete_checks"], [])

    # RT2-4
    def test_config_through_a_link_leading_outside_is_refused(self):
        outer = os.path.join(self.tmp, "outer")
        self.put("secondlook.config.json", {"project_name": "FROM_OUTSIDE", "output_dir": "out", "checks": [self.QUALITY]},
                 base=outer)
        if not make_dir_link(os.path.join(self.p, "Jobs"), outer):
            self.skipTest("cannot create a link here")
        with self.assertRaises(improver.ConfigError) as cm:
            self.brief()
        self.assertIn("config leads outside", str(cm.exception))
        self.assertNotIn("\n", str(cm.exception))
        r = self.run_py(SCRIPT, ".")
        self.assertEqual(r.returncode, 1)
        self.assertIn(b"config leads outside", r.stderr)
        self.assertEqual(r.stdout, b"")
        self.assertNotIn(b"Traceback", r.stderr)
        # an explicit --config (external entry) stays allowed
        b = self.brief(config_path=os.path.join(outer, "secondlook.config.json"), out_dir=os.path.join(self.tmp, "rep"))
        self.assertEqual(b["project_name"], "FROM_OUTSIDE")

    def test_config_file_symlink_outside_is_refused_and_inside_link_is_fine(self):
        outer = self.put("cfg.json", {"checks": [self.QUALITY]}, base=self.tmp)
        os.makedirs(os.path.join(self.p, "Jobs"))
        link = os.path.join(self.p, "Jobs", "secondlook.config.json")
        try:
            os.symlink(outer, link)
        except (OSError, NotImplementedError):
            self.skipTest("cannot create a file link here")
        with self.assertRaises(improver.ConfigError):
            self.brief()
        os.remove(link)
        real = self.put("store/real.json", {"checks": [self.QUALITY]})
        os.symlink(real, link)
        self.assertEqual(len(self.brief()["checks"]), 1)

    def test_config_folder_link_that_stays_inside_is_fine(self):
        self.put("store/secondlook.config.json", {"checks": [self.QUALITY]})
        if not make_dir_link(os.path.join(self.p, "Jobs"), os.path.join(self.p, "store")):
            self.skipTest("cannot create a link here")
        self.assertEqual(len(self.brief()["checks"]), 1)

    # RT2-7
    def test_reserved_device_names_with_odd_forms_are_refused_in_output_dir(self):
        names = ["COM¹", "com²", "COM³", "LPT¹", "lpt²", "LPT³", "CONIN$", "conout$", "CONOUT$.txt",
                 "COM¹.", "COM¹ ", "COM¹.md", "lpt³ .x", "Com1", "NUL.", "con ", "AUX.tar.gz"]
        for name in names:
            for rel in (name, "Jobs/" + name, name + "/sub"):
                with self.subTest(rel=rel):
                    self.config([self.QUALITY], output_dir=rel)
                    with self.assertRaises(improver.ConfigError):
                        self.brief()

    def test_neighbours_of_device_names_stay_allowed(self):
        for name in ("CON1", "COM", "COM10", "LPT", "CONIN", "xCOM¹", "COM¹x", "CONOUT$x", "console"):
            with self.subTest(name=name):
                self.config([self.QUALITY], output_dir="Jobs/" + name)
                self.assertIn(name, self.brief()["report_path"])

    # RT2-8
    def test_lone_surrogate_in_an_unknown_argument_is_not_a_traceback(self):
        self.config()
        for args in (["--x\udc80"], ["--today", "2030-\udc80"], ["\udc80"], [".", "--x\udc80", "--y"]):
            with self.subTest(args=args):
                try:
                    r = self.run_py(SCRIPT, *args)
                except (OSError, ValueError, UnicodeError):
                    self.skipTest("this system cannot pass such an argument")
                self.assertEqual(r.returncode, 1)
                self.assertNotIn(b"Traceback", r.stderr)
        r = self.run_py(os.path.join(ROOT, "scripts", "improver_external.py"), self.p, "--x\udc80")
        self.assertEqual(r.returncode, 1)
        self.assertNotIn(b"Traceback", r.stderr)

    # RT2-14
    def test_out_refuses_hidden_folders_even_through_links(self):
        self.put("README.md")
        cfg = self.put("cfg.json", {"checks": [self.QUALITY]}, base=self.tmp)
        hidden = os.path.join(self.tmp, ".claude", "commands")
        os.makedirs(hidden)
        link = os.path.join(self.tmp, "viz")
        outs = [os.path.join(self.tmp, ".claude"), os.path.join(hidden, "new"), os.path.join(self.tmp, "a", ".git", "x"),
                os.path.join(self.p, ".hidden", "x")]
        if make_dir_link(link, hidden):
            outs += [link, os.path.join(link, "sub")]
        for out in outs:
            with self.subTest(out=out):
                with self.assertRaises(improver.ConfigError):
                    self.brief(config_path=cfg, out_dir=out)
        script = os.path.join(ROOT, "scripts", "improver_external.py")
        r = self.run_py(script, self.p, "--config", cfg, "--out", os.path.join(self.tmp, ".claude"), cwd=self.tmp)
        self.assertEqual((r.returncode, r.stdout), (1, b""))
        ok = self.brief(config_path=cfg, out_dir=os.path.join(self.tmp, "visible", "sub"))
        self.assertIn("/visible/sub/", ok["report_path"])


class RedTeamR3(Base):
    QUALITY = {"id": "q", "type": "quality", "topics": ["t"]}
    patch = RedTeamR2.patch
    deny = RedTeamR2.deny
    run_py = RedTeamR2.run_py

    def ev(self, *patterns, cid="q"):
        return {"id": cid, "type": "quality", "topics": ["t"], "evidence": list(patterns)}

    def loop(self, folder, kind):
        a, b = os.path.join(folder, "l1"), os.path.join(folder, "l2")
        os.makedirs(folder, exist_ok=True)
        try:
            os.symlink(b, a, target_is_directory=(kind == "dir"))
            os.symlink(a, b, target_is_directory=(kind == "dir"))
        except (OSError, NotImplementedError):
            self.skipTest("cannot create a link here")

    # RT3-1
    def test_link_loops_do_not_stop_the_run(self):
        self.put("a.md")
        self.put("items/real/x.md")
        for kind in ("file", "dir"):
            self.loop(os.path.join(self.p, "loops_" + kind), kind)
        for pat in ("**/*.md", "**", "loops_file/**", "loops_dir/*", "loops_file/*.md", "loops_*/l1"):
            with self.subTest(pattern=pat):
                self.config([self.ev(pat), {"id": "p", "type": "pipeline", "items": "loops_*/*"},
                             {"id": "f", "type": "facts_expiry", "files": "loops_*/*/facts.json"}])
                b = self.brief()
                self.assertEqual(b["incomplete_checks"], [])
        self.config([self.ev("**/*.md")])
        b = self.brief()
        self.assertEqual(b["checks"][0]["data"]["evidence"], ["a.md", "items/real/x.md"])
        self.assertTrue(any("links are never followed" in w and "l1" in w for w in b["warnings"]))
        r = self.run_py(SCRIPT, ".")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_link_whose_target_denies_stat_is_skipped_not_fatal(self):
        self.put("a.md")
        self.put("target.md", base=self.tmp)
        try:
            os.symlink(os.path.join(self.tmp, "target.md"), os.path.join(self.p, "locked.md"))
        except (OSError, NotImplementedError):
            self.skipTest("cannot create a file link here")
        real = os.scandir
        self.addCleanup(setattr, os, "scandir", real)

        class Ent(object):
            def __init__(s, e):
                s.e, s.name, s.path = e, e.name, e.path

            def is_dir(s, follow_symlinks=True):
                if follow_symlinks and s.name == "locked.md":
                    raise PermissionError("denied")
                return s.e.is_dir(follow_symlinks=follow_symlinks)

        class Wrap(object):
            def __init__(s, it):
                s.it = it

            def __enter__(s):
                s.it.__enter__()
                return s

            def __exit__(s, *x):
                return s.it.__exit__(*x)

            def __iter__(s):
                return (Ent(e) for e in s.it)
        os.scandir = lambda path=".": Wrap(real(path))
        self.config([self.ev("**/*.md")])
        b = self.brief()
        self.assertEqual(b["checks"][0]["data"]["evidence"], ["a.md"])
        self.assertTrue(any("links are never followed" in w and "locked.md" in w for w in b["warnings"]))

    def test_unresolvable_paths_are_config_errors_not_crashes(self):
        real = os.path.realpath
        self.addCleanup(setattr, os.path, "realpath", real)

        def fake(path, *a, **k):
            if os.path.basename(os.fsdecode(path)) == "bad_out":
                raise OSError("loop")
            return real(path, *a, **k)
        cfg = self.put("cfg.json", {"checks": [self.QUALITY]}, base=self.tmp)
        os.path.realpath = fake
        with self.assertRaises(improver.ConfigError):
            self.brief(config_path=cfg, out_dir=os.path.join(self.tmp, "bad_out"))

    # RT3-2
    def test_completeness_fields_come_first_and_survive_a_cut(self):
        names = ["evidence_folder/some_long_file_name_%04d.md" % i for i in range(improver.MAX_MATCHES + 1)]
        for n in names:
            self.put(n)
        self.config([self.ev("evidence_folder/*.md"), self.ev("README.md", cid="r")])
        r = self.run_py(SCRIPT, ".")
        self.assertEqual(r.returncode, 0, r.stderr)
        out = r.stdout.decode("utf-8")
        self.assertEqual(out.count("\n"), 1)  # compact: one line
        brief = json.loads(out)
        self.assertEqual(list(brief)[:4], ["tool", "incomplete_checks", "warnings_not_shown", "warnings_summary"])
        self.assertGreater(len(out), 5000)
        head = out[:2000]
        self.assertIn('"incomplete_checks":["q"]', head)
        self.assertIn('"warnings_not_shown":0', head)
        self.assertIn("1 of 2 checks incomplete", head)
        self.assertGreater(out.index('"checks"'), 0)
        for key in ("today", "project_root", "project_name", "language", "report_path", "previous_report", "read_first",
                    "checks", "warnings"):
            self.assertIn(key, brief)
        self.assertEqual(list(brief)[-2:], ["checks", "warnings"])

    # RT3-3
    def test_exactly_the_match_limit_is_complete(self):
        self.patch("MAX_MATCHES", 5)
        for i in range(5):
            self.put("ev/f%d.md" % i)
        self.config([self.ev("ev/*.md"), {"id": "p", "type": "pipeline", "items": "dirs/*"}])
        for i in range(5):
            os.makedirs(os.path.join(self.p, "dirs", "d%d" % i))
        b = self.brief()
        self.assertEqual((b["incomplete_checks"], len(b["checks"][0]["data"]["evidence"])), ([], 5))
        self.assertFalse(any("stopped at a limit" in w for w in b["warnings"]))
        self.put("ev/f5.md")
        os.makedirs(os.path.join(self.p, "dirs", "d5"))
        b = self.brief()
        self.assertEqual(b["incomplete_checks"], ["q", "p"])
        self.assertEqual(len(b["checks"][0]["data"]["evidence"]), 5)

    # RT3-4, RT3-5
    def test_device_name_with_a_colon_is_refused_in_output_dir(self):
        for rel in ("COM1:", "Jobs/COM1:", "Jobs/COM1:x", "Jobs/nul:", "Jobs/CONIN$:a", "lpt¹:", "con :x"):
            with self.subTest(rel=rel):
                self.config([self.QUALITY], output_dir=rel)
                with self.assertRaises(improver.ConfigError):
                    self.brief()
        for name in ("COM10:", "console:", "xCOM1"):
            with self.subTest(allowed=name):
                self.assertFalse(improver.has_device(name))

    def test_has_device_looks_at_every_segment_and_the_device_prefix(self):
        for t in ("C:/x/NUL", "out/LPT1.txt", "COM¹", "//./COM1", "\\\\.\\pipe\\x", "a\\CONOUT$\\b", "a/aux:"):
            self.assertTrue(improver.has_device(t), t)
        for t in ("C:/x/console", "out/COM10", "//?/C:/x", "a/b.md"):
            self.assertFalse(improver.has_device(t), t)

    @unittest.skipUnless(os.name == "nt", "device names are a Windows rule")
    def test_out_refuses_device_names(self):
        cfg = self.put("cfg.json", {"checks": [self.QUALITY]}, base=self.tmp)
        for out in ("COM1", "NUL", "CONIN$", "\\\\.\\pipe\\x", os.path.join(self.tmp, "o", "LPT1.txt"), "COM¹"):
            with self.subTest(out=out):
                with self.assertRaises(improver.ConfigError):
                    self.brief(config_path=cfg, out_dir=out)

    # RT3-6 (decided: dot rule only below the project root)
    def test_out_dot_rule_applies_only_below_the_project_root(self):
        proj = os.path.join(self.tmp, ".local", "share", "proj")
        self.put("README.md", base=proj)
        self.put("Jobs/secondlook.config.json", {"checks": [self.QUALITY]}, base=proj)
        cfg = os.path.join(proj, "Jobs", "secondlook.config.json")
        for out in (os.path.join(proj, "Jobs", "_proposals"), os.path.join(self.tmp, ".local", "out"),
                    os.path.join(self.tmp, ".hidden", "x")):
            with self.subTest(allowed=out):
                b = improver.build_brief(proj, config_path=cfg, out_dir=out, today=TODAY)
                self.assertIn(out.replace(os.sep, "/"), b["report_path"])
        for out in (os.path.join(proj, ".hidden"), os.path.join(proj, "Jobs", ".x", "y"), os.path.join(proj, ".claude"),
                    os.path.join(self.tmp, ".local", ".claude", "x"), os.path.join(self.tmp, ".GIT", "x"),
                    os.path.join(self.tmp, "a", ".git")):
            with self.subTest(refused=out):
                with self.assertRaises(improver.ConfigError):
                    improver.build_brief(proj, config_path=cfg, out_dir=out, today=TODAY)
        script = os.path.join(ROOT, "scripts", "improver_external.py")
        r = self.run_py(script, proj, "--out", os.path.join(proj, "Jobs", "_proposals"), cwd=self.tmp)
        self.assertEqual(r.returncode, 0, r.stderr)

    # RT3-7
    def test_previous_report_listing_failure_warns_without_a_gap(self):
        self.config([self.QUALITY])
        self.put("Jobs/_proposals/2030-06-01_secondlook.md")
        self.deny("listdir", os.path.join(self.p, "Jobs", "_proposals"))
        b = self.brief()
        self.assertIsNone(b["previous_report"])
        self.assertEqual(b["incomplete_checks"], [])
        self.assertEqual([w for w in b["warnings"] if "previous reports could not be listed" in w].__len__(), 1)
        self.assertFalse(any(self.tmp in w for w in b["warnings"]))

    def test_missing_report_folder_is_a_normal_first_run(self):
        self.config([self.QUALITY])
        b = self.brief()
        self.assertFalse(any("previous reports" in w for w in b["warnings"]))

    # RT3-8
    def test_a_cut_invalid_list_keeps_the_check_incomplete_but_invalid_alone_does_not(self):
        self.patch("MAX_RESULTS", 3)
        self.config()
        self.facts(*[{"id": "bad%d" % i} for i in range(3)])
        self.assertEqual(self.brief()["incomplete_checks"], [])
        self.facts(*[{"id": "bad%d" % i} for i in range(4)])
        self.assertEqual(self.brief()["incomplete_checks"], ["f"])

    # RT3-9
    def test_a_file_that_vanishes_during_the_drift_check_is_a_gap(self):
        self.put("summary.md", mtime=1000000)
        self.put("src/a.md", mtime=2000000)
        self.put("src/gone.md", mtime=2000000)
        self.config([{"id": "d", "type": "derived_drift", "pairs": [{"target": "summary.md", "sources": ["src/*.md"]}]},
                     {"id": "e", "type": "derived_drift", "pairs": [{"target": "summary.md", "sources": ["src/a.md"]}]}])
        real = os.path.getmtime
        self.addCleanup(setattr, os.path, "getmtime", real)

        def fake(path):
            if os.path.basename(os.fsdecode(path)) == "gone.md":
                raise PermissionError("denied")
            return real(path)
        os.path.getmtime = fake
        b = self.brief()
        self.assertEqual(b["incomplete_checks"], ["d"])
        self.assertEqual(b["checks"][0]["data"]["pairs"][0]["sources_newer_than_target"], ["src/a.md"])
        self.assertTrue(any("modification time" in w and "gone.md" in w for w in b["warnings"]))
        os.path.getmtime = lambda path: (_ for _ in ()).throw(PermissionError("denied")) \
            if os.path.basename(os.fsdecode(path)) == "summary.md" else real(path)
        b = self.brief()
        self.assertEqual(b["incomplete_checks"], ["d", "e"])
        self.assertEqual(b["checks"][1]["data"]["pairs"][0]["sources_newer_than_target"], [])

    # RT3-10
    def test_links_inside_the_project_are_skipped_with_a_warning_in_every_check(self):
        self.put("b.md")
        self.put("items/real/facts.json", {"facts": []})
        try:
            os.symlink(os.path.join(self.p, "b.md"), os.path.join(self.p, "linked.md"))
        except (OSError, NotImplementedError):
            self.skipTest("cannot create a file link here")
        if not make_dir_link(os.path.join(self.p, "items", "alias"), os.path.join(self.p, "items", "real")):
            self.skipTest("cannot create a link here")
        self.config([self.ev("*.md", cid="q1"), self.ev("**/*.md", cid="q2"),
                     {"id": "p", "type": "pipeline", "items": "items/*"},
                     {"id": "f", "type": "facts_expiry", "files": "items/*/facts.json"}])
        b = self.brief()
        c = {x["id"]: x["data"] for x in b["checks"]}
        self.assertEqual(c["q1"]["evidence"], ["b.md"])
        self.assertEqual(c["q2"]["evidence"], ["b.md"])
        self.assertEqual(c["p"]["items"], ["items/real"])
        self.assertEqual(c["f"]["files_read"], 1)
        self.assertEqual(b["incomplete_checks"], [])
        for cid, name in (("q1", "linked.md"), ("q2", "linked.md"), ("p", "alias"), ("f", "alias")):
            self.assertTrue(any(w.startswith("check %s:" % cid) and "links are never followed" in w and name in w
                                for w in b["warnings"]), cid)

    # RT3-11
    def test_unreadable_item_names_are_cleaned(self):
        try:
            self.put("items/ep1\u202eSELIF\u200b/x.md")
        except (OSError, ValueError):
            self.skipTest("this system refuses such names")
        self.put("items/ep2/x.md")
        self.config([{"id": "p", "type": "pipeline", "items": "items/*", "require": ["x.md"]}])
        for d in os.listdir(os.path.join(self.p, "items")):
            if d.startswith("ep1"):
                self.deny("listdir", os.path.join(self.p, "items", d))
        d = self.brief()["checks"][0]["data"]
        self.assertEqual(d["items_unreadable"], ["items/ep1SELIF"])

    # RT3-12
    def test_incomplete_reason_survives_a_full_warning_list(self):
        self.put("locked/b.md")
        self.config([{"id": "w", "type": "waste", "logs": ["none%d" % i for i in range(5)]},
                     self.ev("**/*.md", cid="late")])
        self.patch("MAX_RESULTS", 3)
        self.deny("scandir", os.path.join(self.p, "locked"))
        b = self.brief()
        self.assertEqual(b["incomplete_checks"], ["late"])
        self.assertGreater(b["warnings_not_shown"], 0)
        self.assertFalse(any("could not be read" in w for w in b["warnings"]))
        reasons = b["checks"][1]["incomplete_reasons"]
        self.assertTrue(any("could not be read" in r and "locked" in r for r in reasons), reasons)
        self.assertNotIn("incomplete_reasons", b["checks"][0])
        self.assertLessEqual(len(reasons), improver.MAX_REASONS)


class RedTeamR4(Base):
    QUALITY = {"id": "q", "type": "quality", "topics": ["t"]}
    patch = RedTeamR2.patch
    deny = RedTeamR2.deny
    ev = RedTeamR3.ev

    # RT4-1
    def test_has_device_refuses_the_question_mark_prefix_unless_drive_or_unc_follows(self):
        for t in ("//?/pipe/x", "\\\\?\\pipe\\x", "//?/PIPE/x", "//?/GLOBALROOT/Device/Null", "\\\\?\\GLOBALROOT\\Device\\NamedPipe\\x",
                  "//?/globalroot/device/null", "//?/", "//?/x", "//?/CONIN$", "//?/C", "//?/UNCx/a", "//?/UNC", "//./pipe/x"):
            with self.subTest(refused=t):
                self.assertTrue(improver.has_device(t), t)
        for t in ("//?/C:/x", "//?/c:/x", "\\\\?\\C:\\x", "\\\\?\\d:\\a\\b", "//?/UNC/host/share/x", "//?/unc/host/share",
                  "\\\\?\\UNC\\host\\share", "//?/C:", "//server/share/x", "C:/x/y"):
            with self.subTest(allowed=t):
                self.assertFalse(improver.has_device(t), t)

    @unittest.skipUnless(os.name == "nt", "device names are a Windows rule")
    def test_out_refuses_the_question_mark_prefix_but_not_a_drive_form(self):
        cfg = self.put("cfg.json", {"checks": [self.QUALITY]}, base=self.tmp)
        for out in ("//?/pipe/x", "\\\\?\\pipe\\x", "//?/PIPE/x", "//?/GLOBALROOT/Device/Null"):
            with self.subTest(refused=out):
                with self.assertRaises(improver.ConfigError) as cm:
                    self.brief(config_path=cfg, out_dir=out)
                self.assertIn("device name", str(cm.exception))
        for out in ("//?/" + self.tmp.replace("\\", "/") + "/o1", "\\\\?\\" + os.path.join(self.tmp, "o2")):
            with self.subTest(allowed=out):
                self.brief(config_path=cfg, out_dir=out)

    # RT4-6
    def test_top_level_reasons_and_previous_report_flag_come_first_on_a_large_brief(self):
        for i in range(300):
            self.put("ev/some_long_file_name_%04d.md" % i)
        for i in range(301):
            os.makedirs(os.path.join(self.p, "items", "item_%04d" % i))
        self.put("locked/b.md")
        self.put("Jobs/_proposals/2030-06-01_secondlook.md")
        self.config([self.ev("ev/*.md"), {"id": "p", "type": "pipeline", "items": "items/*"},
                     self.ev("locked/*.md", cid="late")])
        self.deny("scandir", os.path.join(self.p, "locked"))
        b = self.brief()
        out = json.dumps(b, ensure_ascii=False, separators=(",", ":"))
        self.assertGreater(len(out), 15000)
        self.assertEqual(b["incomplete_checks"], ["p", "late"])
        self.assertIs(b["previous_report_unknown"], False)
        self.assertEqual(sorted(b["incomplete_reasons"]), ["late", "p"])
        self.assertTrue(any("locked" in x for x in b["incomplete_reasons"]["late"]))
        self.assertTrue(any("301" in x for x in b["incomplete_reasons"]["p"]))
        self.assertEqual(list(b)[4:6], ["previous_report_unknown", "incomplete_reasons"])
        head = out[:2000]
        self.assertIn('"previous_report_unknown":false', head)
        self.assertIn('"incomplete_reasons":{"p":', head)
        self.assertIn("locked", head)
        for check in b["checks"]:  # the per-check reasons stay
            if not check["complete"]:
                self.assertIn("incomplete_reasons", check)

    def test_top_level_reasons_are_capped_and_empty_when_all_is_complete(self):
        self.put("a.md")
        self.config([self.ev("a.md")])
        b = self.brief()
        self.assertEqual((b["incomplete_reasons"], b["previous_report_unknown"]), ({}, False))
        self.put("locked/b.md")
        self.config([self.ev("locked/*.md", cid="c%d" % i) for i in range(improver.MAX_TOP_REASON_CHECKS + 3)])
        self.deny("scandir", os.path.join(self.p, "locked"))
        b = self.brief()
        self.assertEqual(len(b["incomplete_checks"]), improver.MAX_TOP_REASON_CHECKS + 3)
        self.assertEqual(len(b["incomplete_reasons"]), improver.MAX_TOP_REASON_CHECKS)
        for reasons in b["incomplete_reasons"].values():
            self.assertTrue(0 < len(reasons) <= improver.MAX_TOP_REASONS)
            self.assertTrue(all(len(x) <= 120 for x in reasons))

    def test_previous_report_unknown_is_true_only_when_listing_fails(self):
        self.config([self.QUALITY])
        self.assertIs(self.brief()["previous_report_unknown"], False)  # first run: no folder
        self.put("Jobs/_proposals/2030-06-01_secondlook.md")
        self.assertIs(self.brief()["previous_report_unknown"], False)
        self.deny("listdir", os.path.join(self.p, "Jobs", "_proposals"))
        b = self.brief()
        self.assertIs(b["previous_report_unknown"], True)
        self.assertTrue(any("previous_report is unknown" in w for w in b["warnings"]))
        self.assertIsNone(b["previous_report"])

    # RT4-3
    def test_a_search_stopped_at_the_scan_limit_keeps_its_hits_and_does_not_say_nothing_matches(self):
        for i in range(30):
            self.put("items/f%02d.md" % i)
        self.patch("MAX_SCAN", 10)
        for pats in (["items/*"], ["items/**/*"], ["items/*.md"], ["**/*.md"], ["items/*.zzz"], ["items/**/*.zzz"],
                     ["*/*.zzz"], ["ite*/*"]):
            with self.subTest(patterns=pats):
                self.config([self.ev(*pats)])
                b = self.brief()
                self.assertEqual(b["incomplete_checks"], ["q"])
                self.assertTrue(any("search stopped at a limit" in w for w in b["warnings"]))
                self.assertFalse(any("nothing matches" in w for w in b["warnings"]), b["warnings"])
                zero = pats[0].endswith(".zzz") or pats[0] == "*/*.zzz"
                rows = b["checks"][0]["data"]["evidence"]
                self.assertEqual(len(rows) == 0, zero, rows)
                self.assertLessEqual(len(rows), 10)
        # a plain miss without any limit still says so
        self.patch("MAX_SCAN", 100000)
        self.config([self.ev("items/*.zzz")])
        b = self.brief()
        self.assertEqual(b["incomplete_checks"], [])
        self.assertTrue(any("nothing matches" in w for w in b["warnings"]))

    # 0.1.2
    def test_a_folder_tree_too_deep_is_incomplete_and_does_not_say_nothing_matches(self):
        os.makedirs(os.path.join(self.p, "deep"))
        self.put("deep/top.md")
        real_scandir = os.scandir
        top = os.path.join(self.p, "deep")

        class Entry(object):
            name = "a"

            def __init__(self, parent):
                self.path = os.path.join(parent, "a")

            def is_dir(self, follow_symlinks=True):
                return True

        class Chain(object):
            """The real entries of deep/ (if asked there), then one more folder, without end."""

            def __init__(self, d):
                self.d = d

            def __enter__(self):
                real = []
                if self.d == top:
                    with real_scandir(top) as it:
                        real = list(it)
                return iter(real + [Entry(self.d)])

            def __exit__(self, *x):
                return False

        def scandir(path="."):
            d = os.fsdecode(path)
            return Chain(d) if d == top or d.startswith(top + os.sep) else real_scandir(path)

        self.addCleanup(setattr, os, "scandir", real_scandir)
        os.scandir = scandir
        for pattern, hits in (("deep/**/*.zzz", []), ("deep/**/*.md", ["deep/top.md"])):
            with self.subTest(pattern=pattern):
                self.config([self.ev(pattern)])
                b = self.brief()
                self.assertEqual(b["incomplete_checks"], ["q"])
                self.assertTrue(any("folder tree too deep" in r for r in b["checks"][0]["incomplete_reasons"]))
                self.assertFalse(any("nothing matches" in w for w in b["warnings"]), b["warnings"])
                self.assertEqual(b["checks"][0]["data"]["evidence"], hits)

    # RT4-2
    def test_an_entry_that_cannot_be_inspected_in_the_double_star_walk_is_a_gap(self):
        self.put("a.md")
        real_scandir = os.scandir
        target = self.p

        class Entry(object):
            name = "a.md"

            def __init__(self):
                self.path = os.path.join(target, "a.md")

            def is_dir(self, follow_symlinks=True):
                raise OSError("no d_type and the stat failed")

        class Fake(object):
            def __enter__(self):
                return iter([Entry()])

            def __exit__(self, *x):
                return False

        def scandir(path="."):
            return Fake() if os.path.realpath(os.fsdecode(path)) == os.path.realpath(target) else real_scandir(path)

        self.addCleanup(setattr, os, "scandir", real_scandir)
        os.scandir = scandir
        self.config([self.ev("**/*.md")])
        b = self.brief()
        self.assertEqual(b["incomplete_checks"], ["q"])
        self.assertTrue(any("could not be inspected" in r for r in b["checks"][0]["incomplete_reasons"]))


class Package(unittest.TestCase):
    def read(self, *parts):
        with open(os.path.join(ROOT, *parts), encoding="utf-8") as fh:
            return fh.read()

    def test_manifest_and_changelog_agree(self):
        m = json.loads(self.read(".claude-plugin", "plugin.json"))
        self.assertEqual(m["license"], "MIT")
        self.assertIn("## " + m["version"], self.read("CHANGELOG.md"))

    def test_agent_tools_are_read_only_plus_write(self):
        head = self.read("agents", "improver.md").split("---")[1]
        self.assertIn("\ntools: Read, Grep, Glob, Write\n", head)

    def test_skill_preapproves_only_its_own_script_with_the_same_text(self):
        s = self.read("skills", "improve", "SKILL.md")
        cmd = "python -X utf8 ${CLAUDE_PLUGIN_ROOT}/scripts/improver.py"
        self.assertIn("\nallowed-tools: Bash(%s *)\n" % cmd, s)
        self.assertIn("\n%s <project root>\n" % cmd, s)

    def test_docs_say_a_cut_invalid_list_keeps_the_check_incomplete(self):
        for text in (self.read("README.md"), self.read("skills", "improve", "SKILL.md"), improver.__doc__):
            norm = text.replace("`", "").replace('"', "")
            self.assertIn("cut invalid list", norm)

    def test_readme_does_not_claim_links_inside_the_project_are_listed(self):
        self.assertNotIn("Links (symlinks and junctions) are never followed:", self.read("README.md"))
        self.assertIn("inside the project or out", improver.__doc__)

    def test_example_config_loads(self):
        improver.load_config(os.path.join(ROOT, "examples", "secondlook.config.example.json"))


if __name__ == "__main__":
    unittest.main()
