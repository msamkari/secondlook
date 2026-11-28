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
        return self.put("Jobs/improver.config.json", cfg)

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
        self.put("Jobs/improver.config.json", cfg)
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
        self.assertTrue(b["report_path"].endswith("proj/Jobs/_proposals/2030-06-15_project_improver.md"))
        self.assertIsNone(b["previous_report"])
        self.put("Jobs/_proposals/2030-06-15_project_improver.md")
        self.put("Jobs/_proposals/2030-06-01_other_improver.md")
        b = self.brief()
        self.assertTrue(b["report_path"].endswith("2030-06-15_project_improver_b.md"))
        self.assertTrue(b["previous_report"].endswith("2030-06-15_project_improver.md"))

    def test_external_config_and_out_leave_project_untouched(self):
        cfg = self.put("cfg.json", {"checks": [{"id": "q", "type": "quality", "topics": ["t"]}]}, base=self.tmp)
        out = os.path.join(self.tmp, "reports")
        self.put("README.md")
        before = self.snapshot()
        b = self.brief(config_path=cfg, out_dir=out)
        self.assertTrue(b["report_path"].startswith(out.replace(os.sep, "/") + "/"))
        self.assertEqual(before, self.snapshot())


class Cli(Base):
    def run_cli(self, *args):
        return subprocess.run([sys.executable, "-X", "utf8", SCRIPT] + list(args), capture_output=True)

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

    def test_example_config_loads(self):
        improver.load_config(os.path.join(ROOT, "examples", "improver.config.example.json"))


if __name__ == "__main__":
    unittest.main()
