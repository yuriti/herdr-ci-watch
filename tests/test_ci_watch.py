"""Tests for bin/ci-watch: temp HOME/AM_HOME, fake gh/glab/git/ssh in PATH. No real configs, no network.

Run: python3 -m unittest discover -s tests -v
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

BIN = Path(__file__).resolve().parent.parent / "bin" / "ci-watch"
PY = sys.executable

FAKE_GH = f"""#!{PY}
import json, os, re, sys
d = os.environ["FAKE_DIR"]
args = sys.argv[1:]
open(d + "/gh.log", "a").write(json.dumps({{"args": args[:2] if args[:1] == ["api"] else args, "cfg": os.environ.get("GH_CONFIG_DIR")}}) + "\\n")
fx = json.load(open(d + "/gh.json"))
if fx.get("fail"):
    sys.stderr.write("HTTP 502 bad gateway"); sys.exit(1)
if args[:2] == ["api", "graphql"]:
    q = [a for a in args if a.startswith("query=")][0]
    data = {{"rateLimit": fx.get("rate", {{"limit": 5000, "remaining": 4990, "resetAt": "2026-11-27T12:00:00Z"}})}}
    for m in re.finditer(r'(e\\d+): repository\\(owner: "([^"]*)", name: "([^"]*)"\\) \\{{ (pullRequest\\(number: (\\d+)\\)|pullRequests\\(headRefName: "([^"]*)")', q):
        alias, key = m.group(1), m.group(2) + "/" + m.group(3)
        key += ("#" + m.group(5)) if m.group(5) else ("@" + m.group(6))
        v = fx["graphql"].get(key)
        data[alias] = {{"pullRequest": v}} if (m.group(5) and v) else v
    print(json.dumps({{"data": data}}))
elif args[:2] == ["api", "-X"]:
    print(json.dumps({{"items": fx.get("search", [])}}))
elif args[:2] == ["run", "list"]:
    print(json.dumps(fx.get("runs", [])))
else:
    sys.stderr.write("unexpected " + repr(args)); sys.exit(2)
"""

FAKE_GLAB = f"""#!{PY}
import json, os, sys, urllib.parse
d = os.environ["FAKE_DIR"]
path = sys.argv[2]
open(d + "/glab.log", "a").write(path + "\\n")
fx = json.load(open(d + "/glab.json"))
key = urllib.parse.unquote(path)
if key not in fx:
    sys.stderr.write("404 not found " + key); sys.exit(1)
print(json.dumps(fx[key]))
"""

FAKE_GIT = f"""#!{PY}
import json, os, sys
a = sys.argv[1:]
fx = json.load(open(os.environ["FAKE_DIR"] + "/git.json"))
cwd = a[1]; rest = a[2:]
r = fx.get(cwd)
if r is None: sys.exit(128)
if rest[:2] == ["remote", "get-url"]: print(r["remote"])
elif rest[:1] == ["rev-parse"] and "HEAD" in rest: print(r["sha"])
elif rest[:1] == ["rev-parse"]:
    if not r.get("upstream"): sys.exit(128)
    print(r["upstream"])
else: sys.exit(2)
"""


def rollup(state, ctx=()):
    return {"state": state, "contexts": {"nodes": list(ctx)}}


def run_node(name, concl, status="COMPLETED"):
    return {"__typename": "CheckRun", "name": name, "status": status, "conclusion": concl,
            "detailsUrl": f"https://github.com/x/runs/{name}"}


def pr_node(number=12, state="OPEN", head=None, merge=None, owner="acme/app"):
    return {"number": number, "url": f"https://github.com/{owner}/pull/{number}", "title": "T", "state": state,
            "mergedAt": None, "mergeCommit": merge, "commits": {"nodes": [{"commit": head or {"oid": "aaa", "statusCheckRollup": None}}]}}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.home = self.tmp / "home"
        self.fake = self.tmp / "fake"
        bindir = self.tmp / "fakebin"
        for p in (self.home, self.fake, bindir):
            p.mkdir()
        for name, src in (("gh", FAKE_GH), ("glab", FAKE_GLAB), ("git", FAKE_GIT)):
            (bindir / name).write_text(src)
            (bindir / name).chmod(0o755)
        (bindir / "ssh").write_text(f"#!{PY}\nimport sys\nprint('hostname ' + {{'gitlab-work': 'gitlab.example.ru'}}.get(sys.argv[-1], sys.argv[-1]))\n")
        (bindir / "ssh").chmod(0o755)
        self.env = {"HOME": str(self.home), "AM_HOME": str(self.home / "am"), "FAKE_DIR": str(self.fake),
                    "PATH": f"{bindir}:/usr/bin:/bin", "CI_WATCH_NOW": "1000"}
        cfg = self.home / ".config/ci-watch/config.json"
        cfg.parent.mkdir(parents=True)
        cfg.write_text(json.dumps({"github_accounts": [{"name": "work", "gh_config_dir": "~/.config/gh-work", "paths": ["~/Sites/work/open/*"], "owners": ["work"], "ssh_hosts": ["github-work"]}]}))
        self.gh({})
        self.glab({})
        self.git({})
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def gh(self, fx): (self.fake / "gh.json").write_text(json.dumps(fx))
    def glab(self, fx): (self.fake / "glab.json").write_text(json.dumps(fx))
    def git(self, fx): (self.fake / "git.json").write_text(json.dumps(fx))

    def now(self, t): self.env["CI_WATCH_NOW"] = str(t)

    def cli(self, *args, stdin=None, code=0):
        r = subprocess.run([PY, "-I", str(BIN), *args], capture_output=True, text=True, env=self.env, input=stdin)
        self.assertEqual(r.returncode, code, r.stderr + r.stdout)
        return json.loads(r.stdout)

    def sync(self, spaces):
        return self.cli("sync", "--spaces", "-", stdin=json.dumps({"spaces": spaces}))

    def calls(self, name="gh"):
        p = self.fake / f"{name}.log"
        return p.read_text().splitlines() if p.exists() else []

    def state(self):
        return json.loads((self.home / "am/state/ci-watch.json").read_text())

    def space(self, cwd, addr="t1", sid="s1", branch="feat"):
        return [{"id": sid, "name": "Space " + sid, "terminals": [{"address": addr, "cwd": cwd, "branch": branch}]}]


class TestAddAndCwd(Base):
    def test_add_url_no_network_and_idempotent(self):
        r = self.cli("add", "--terminal", "t1", "--cwd", "/x", "--url", "https://github.com/acme/app/pull/12")
        self.assertTrue(r["added"])
        self.assertEqual(r["id"], "github:acme/app#12")
        self.assertEqual(r["entry"]["pr"]["number"], 12)
        self.assertEqual(self.calls(), [])
        r2 = self.cli("add", "--terminal", "t2", "--cwd", "/x", "--url", "https://github.com/acme/app/pull/12")
        self.assertFalse(r2["added"])
        self.assertEqual(len(self.state()["entries"]), 1)
        self.assertEqual(self.state()["entries"]["github:acme/app#12"]["terminal"], "t2")

    def test_add_push_uses_remote_arg_and_alias(self):
        r = self.cli("add", "--terminal", "t1", "--cwd", "/x", "--push", "--branch", "feat", "--sha", "abc",
                     "--remote", "git@github-work:work/app.git")
        self.assertEqual((r["entry"]["repo"], r["entry"]["account"], r["entry"]["host"]), ("work/app", "work", "github"))
        r = self.cli("add", "--cwd", "/x", "--push", "--branch", "b", "--sha", "1", "--remote", "git@gitlab-work:team/proj.git")
        self.assertEqual((r["entry"]["host"], r["entry"]["hostname"]), ("gitlab", "gitlab.example.ru"))

    def test_add_bad_input(self):
        self.cli("add", "--terminal", "t", "--url", "https://example.com/nope", code=2)
        self.cli("add", "--terminal", "t", code=2)

    def test_open_path_uses_work_account(self):
        cwd = str(self.home / "Sites/work/open/app")
        self.git({cwd: {"remote": "git@github.com:someone/else.git", "sha": "s1", "upstream": "origin/feat"}})
        self.gh({"graphql": {"someone/else@feat": {"pullRequests": {"nodes": []}, "ref": {"target": {"oid": "s1", "statusCheckRollup": None}}}}})
        self.sync(self.space(cwd))
        log = [json.loads(x) for x in self.calls()]
        self.assertEqual(log[0]["cfg"], str(self.home / ".config/gh-work"))

    def test_other_path_uses_default_account(self):
        cwd = str(self.home / "Sites/work/private/sm")
        self.git({cwd: {"remote": "https://github.com/o/r.git", "sha": "s1", "upstream": "origin/feat"}})
        self.gh({"graphql": {"o/r@feat": {"pullRequests": {"nodes": []}, "ref": {"target": {"oid": "s1", "statusCheckRollup": None}}}}})
        self.sync(self.space(cwd))
        self.assertIsNone(json.loads(self.calls()[0])["cfg"])

    def test_config_order_owner_and_alias(self):
        cfg = self.home / ".config/ci-watch/config.json"
        cfg.write_text(json.dumps({"github_accounts": [
            {"name": "first", "owners": ["acme"]},
            {"name": "second", "ssh_hosts": ["github-work"], "owners": ["acme"]}]}))
        r = self.cli("add", "--cwd", "/x", "--push", "--branch", "a", "--sha", "1",
                     "--remote", "git@github-work:acme/repo.git")
        self.assertEqual(r["entry"]["account"], "first")
        r = self.cli("add", "--cwd", "/x", "--push", "--branch", "b", "--sha", "1",
                     "--remote", "git@github-work:other/repo.git")
        self.assertEqual(r["entry"]["account"], "second")

    def test_missing_config_and_state_home_precedence(self):
        self.env["CI_WATCH_CONFIG"] = str(self.home / "missing.json")
        self.env["CI_WATCH_HOME"] = str(self.home / "new-state")
        r = self.cli("add", "--cwd", "/x", "--push", "--branch", "a", "--sha", "1",
                     "--remote", "git@github.com:work/app.git")
        self.assertEqual(r["entry"]["account"], "default")
        self.assertTrue((self.home / "new-state/state/ci-watch.json").exists())
        self.assertFalse((self.home / "am/state/ci-watch.json").exists())

    def test_custom_idle_poll(self):
        cfg = self.home / ".config/ci-watch/config.json"
        cfg.write_text(json.dumps({"poll": {"idle": 17}}))
        self.git({"/w": {"remote": "git@github.com:acme/app.git", "sha": "s", "upstream": "origin/feat"}})
        self.gh({"graphql": {"acme/app@feat": {"pullRequests": {"nodes": []}, "ref": {"target": {"oid": "s", "statusCheckRollup": None}}}}})
        r = self.sync(self.space("/w"))
        self.assertEqual(r["items"][0]["next_poll"], 1017)

    def test_unpushed_and_main_branches_ignored(self):
        self.git({"/a": {"remote": "git@github.com:o/r.git", "sha": "1"},
                  "/b": {"remote": "git@github.com:o/r.git", "sha": "1", "upstream": "origin/main"}})
        r = self.sync([{"id": "s1", "name": "n", "terminals": [{"address": "a", "cwd": "/a"}, {"address": "b", "cwd": "/b"}]}])
        self.assertEqual(r["items"], [])


class TestGithubFlow(Base):
    def setUp(self):
        super().setUp()
        self.git({"/w": {"remote": "git@github.com:acme/app.git", "sha": "aaa", "upstream": "origin/feat"}})

    def test_branch_to_pr_failure_then_merge_then_done(self):
        # 1. pushed, no PR, checks running
        self.gh({"graphql": {"acme/app@feat": {"pullRequests": {"nodes": []},
                 "ref": {"target": {"oid": "aaa", "statusCheckRollup": rollup("PENDING", [run_node("t", None, "IN_PROGRESS")])}}}}})
        r = self.sync(self.space("/w"))
        e = r["items"][0]
        self.assertEqual((e["phase"], e["result"], e["checks"]["state"]), ("pushed", "running", "running"))
        self.assertEqual((e["space"], e["space_name"]), ("s1", "Space s1"))
        self.assertEqual(r["rate"]["github:default"]["remaining"], 4990)
        self.assertEqual(r["synced_at"], 1000)
        # not due yet: no new call
        n = len(self.calls())
        self.now(1005)
        self.sync(self.space("/w"))
        self.assertEqual(len(self.calls()), n)
        # 2. PR opened, check failed
        self.gh({"graphql": {"acme/app@feat": {"pullRequests": {"nodes": [pr_node(head={"oid": "bbb", "statusCheckRollup": rollup("FAILURE", [run_node("lint", "FAILURE"), run_node("ok", "SUCCESS")])})]}, "ref": None}}})
        self.now(1030)
        e = self.sync(self.space("/w"))["items"][0]
        self.assertEqual(e["id"], "github:acme/app#12")
        self.assertEqual((e["phase"], e["result"], e["sha"]), ("checks", "failure", "bbb"))
        self.assertEqual(e["checks"]["failing"], ["lint"])
        self.assertEqual(e["checks"]["url"], "https://github.com/x/runs/lint")
        self.assertEqual(len(self.state()["entries"]), 1)
        # 3. green, merged, post-merge pipeline running
        head = {"oid": "bbb", "statusCheckRollup": rollup("SUCCESS")}
        merge = {"oid": "mmm", "statusCheckRollup": rollup("PENDING", [run_node("deploy", None, "IN_PROGRESS")])}
        self.gh({"graphql": {"acme/app#12": pr_node(state="MERGED", head=head, merge=merge)}})
        self.now(1300)
        e = self.sync(self.space("/w"))["items"][0]
        self.assertEqual((e["phase"], e["result"], e["pr"]["state"], e["pr"]["merge_sha"]), ("post_merge", "running", "merged", "mmm"))
        # 4. post-merge success -> done, final
        merge["statusCheckRollup"] = rollup("SUCCESS")
        self.gh({"graphql": {"acme/app#12": pr_node(state="MERGED", head=head, merge=merge)}})
        self.now(1330)
        e = self.sync(self.space("/w"))["items"][0]
        self.assertEqual((e["phase"], e["result"], e["next_poll"]), ("done", "success", None))
        gq = lambda: len([c for c in self.calls() if "graphql" in c])
        n = gq()
        self.now(5000)
        self.sync(self.space("/w"))
        self.assertEqual(gq(), n, "done entries must not be polled")

    def test_open_pr_with_conflict_is_failure(self):
        self.cli("add", "--terminal", "t1", "--cwd", "/w", "--url", "https://github.com/acme/app/pull/12")
        node = pr_node(head={"oid": "b", "statusCheckRollup": rollup("SUCCESS")})
        node["mergeable"] = "CONFLICTING"
        self.gh({"graphql": {"acme/app#12": node}})
        e = self.sync(self.space("/w"))["items"][0]
        self.assertEqual((e["result"], e["pr"]["conflict"], e["checks"]["state"]), ("failure", True, "success"))

    def test_merged_long_ago_without_pipeline_is_not_running(self):
        self.cli("add", "--terminal", "t1", "--cwd", "/w", "--url", "https://github.com/acme/app/pull/12")
        node = pr_node(state="MERGED", head={"oid": "b", "statusCheckRollup": None}, merge={"oid": "m", "statusCheckRollup": None})
        node["mergedAt"] = "1970-01-01T00:00:10Z"  # test clock is 1000 s: merged 1000 s ago, past the grace
        self.gh({"graphql": {"acme/app#12": node}, "runs": []})
        e = self.sync(self.space("/w"))["items"][0]
        self.assertEqual((e["phase"], e["result"]), ("done", "none"))

    def test_post_merge_failure(self):
        self.cli("add", "--terminal", "t1", "--cwd", "/w", "--url", "https://github.com/acme/app/pull/12")
        head = {"oid": "b", "statusCheckRollup": rollup("SUCCESS")}
        merge = {"oid": "m", "statusCheckRollup": rollup("FAILURE", [run_node("deploy", "FAILURE")])}
        self.gh({"graphql": {"acme/app#12": pr_node(state="MERGED", head=head, merge=merge)}})
        e = self.sync(self.space("/w"))["items"][0]
        self.assertEqual((e["phase"], e["result"], e["post_merge"]["failing"]), ("done", "failure", ["deploy"]))

    def test_merged_without_rollup_falls_back_to_run_list_then_grace(self):
        self.cli("add", "--terminal", "t1", "--cwd", "/w", "--url", "https://github.com/acme/app/pull/12")
        merge = {"oid": "m", "statusCheckRollup": None}
        self.gh({"graphql": {"acme/app#12": pr_node(state="MERGED", head={"oid": "b", "statusCheckRollup": rollup("SUCCESS")}, merge=merge)},
                 "runs": [{"name": "ci", "status": "in_progress", "conclusion": "", "url": "u"}]})
        e = self.sync(self.space("/w"))["items"][0]
        self.assertEqual((e["phase"], e["post_merge"]["state"]), ("post_merge", "running"))
        self.gh({"graphql": {"acme/app#12": pr_node(state="MERGED", head={"oid": "b", "statusCheckRollup": rollup("SUCCESS")}, merge=merge)}, "runs": []})
        self.now(1100)
        e = self.sync(self.space("/w"))["items"][0]
        self.assertEqual(e["phase"], "merged")  # still within grace
        self.now(1000 + 700)
        e = self.sync(self.space("/w"))["items"][0]
        self.assertEqual((e["phase"], e["result"]), ("done", "success"))

    def test_network_error_goes_to_errors_not_crash(self):
        self.gh({"fail": True})
        r = self.sync(self.space("/w"))
        self.assertEqual(len(r["items"]), 1)
        self.assertTrue(r["errors"] and "graphql" in r["errors"][0]["message"])
        self.gh({"graphql": {"acme/app@feat": {"pullRequests": {"nodes": []}, "ref": {"target": {"oid": "aaa", "statusCheckRollup": rollup("SUCCESS")}}}}})
        e = self.sync(self.space("/w"))["items"][0]  # still not due (error backoff)
        self.now(1100)
        e = self.sync(self.space("/w"))["items"][0]
        self.assertEqual(e["result"], "success")

    def test_missing_repo_reported_per_entry(self):
        self.gh({"graphql": {}})
        r = self.sync(self.space("/w"))
        self.assertIn("not found", r["errors"][0]["message"])

    def test_rate_pause_and_slowdown(self):
        self.gh({"graphql": {"acme/app@feat": {"pullRequests": {"nodes": []}, "ref": {"target": {"oid": "a", "statusCheckRollup": rollup("SUCCESS")}}}},
                 "rate": {"limit": 5000, "remaining": 100, "resetAt": "1970-01-01T01:00:00Z"}})  # reset = 3600
        r = self.sync(self.space("/w"))
        self.assertEqual(r["paused_until"], 3600)
        n = len(self.calls())
        self.now(2000)
        r = self.sync(self.space("/w"))
        self.assertEqual(len(self.calls()), n)
        self.assertEqual(r["paused_until"], 3600)
        self.gh({"graphql": {"acme/app@feat": {"pullRequests": {"nodes": []}, "ref": {"target": {"oid": "a", "statusCheckRollup": rollup("SUCCESS")}}}},
                 "rate": {"limit": 5000, "remaining": 800, "resetAt": "1970-01-01T05:00:00Z"}})  # 16% -> 2x slower
        self.now(3700)
        r = self.sync(self.space("/w"))
        self.assertIsNone(r["paused_until"])
        self.assertEqual(r["items"][0]["next_poll"] - 3700, 240 * 2)

    def test_branch_deleted_without_pr_finishes(self):
        self.gh({"graphql": {"acme/app@feat": {"pullRequests": {"nodes": []}, "ref": None}}})
        e = self.sync(self.space("/w"))["items"][0]
        self.assertEqual((e["phase"], e["result"]), ("done", "none"))


class TestLifecycle(Base):
    def setUp(self):
        super().setUp()
        self.git({"/w": {"remote": "git@github.com:acme/app.git", "sha": "aaa", "upstream": "origin/feat"}})
        self.gh({"graphql": {"acme/app@feat": {"pullRequests": {"nodes": []}, "ref": {"target": {"oid": "aaa", "statusCheckRollup": None}}}}})

    def test_closed_space_removes_entries(self):
        self.sync(self.space("/w"))
        self.assertEqual(len(self.state()["entries"]), 1)
        r = self.sync(self.space("/w", sid="s2", addr="t9"))  # s1 gone
        self.assertEqual({e["space"] for e in r["items"]}, {"s2"} if r["items"] else set())
        self.assertNotIn("s1", {e["space"] for e in r["items"]})

    def test_empty_space_list_does_not_wipe(self):
        self.sync(self.space("/w"))
        r = self.sync([])
        self.assertEqual(len(r["items"]), 1)

    def test_hook_entry_gets_space_from_terminal(self):
        self.cli("add", "--terminal", "tX", "--cwd", "/nowhere", "--url", "https://github.com/o/r/pull/1")
        self.gh({"graphql": {"o/r#1": pr_node(number=1, owner="o/r")}})
        r = self.sync([{"id": "sp", "name": "Name", "terminals": [{"address": "tX", "cwd": "/nowhere"}]}])
        self.assertEqual(r["items"][0]["space"], "sp")

    def test_remove_dismisses_until_new_push(self):
        r = self.sync(self.space("/w"))
        eid = r["items"][0]["id"]
        self.assertTrue(self.cli("remove", eid)["removed"])
        self.assertEqual(self.sync(self.space("/w"))["items"], [])
        self.git({"/w": {"remote": "git@github.com:acme/app.git", "sha": "new", "upstream": "origin/feat"}})
        self.assertEqual(len(self.sync(self.space("/w"))["items"]), 1)

    def test_clear_space(self):
        self.sync(self.space("/w"))
        self.assertEqual(len(self.cli("clear", "--space", "s1")["removed"]), 1)
        self.assertEqual(self.cli("status")["items"], [])

    def test_status_no_network(self):
        self.sync(self.space("/w"))
        n = len(self.calls())
        r = self.cli("status")
        self.assertEqual(len(r["items"]), 1)
        self.assertEqual(r["synced_at"], 1000)
        self.assertEqual(len(self.calls()), n)

    def test_search_fallback_other_group_and_known_repo_space(self):
        sr = [{"repository_url": "https://api.github.com/repos/zed/zzz", "number": 5, "html_url": "https://github.com/zed/zzz/pull/5", "title": "x", "state": "open"},
              {"repository_url": "https://api.github.com/repos/acme/app", "number": 7, "html_url": "https://github.com/acme/app/pull/7", "title": "y", "state": "open"}]
        self.gh({"graphql": {"zed/zzz#5": pr_node(5, owner="zed/zzz"), "acme/app#7": pr_node(7, owner="acme/app"),
                             "acme/app@feat": {"pullRequests": {"nodes": []}, "ref": None}}, "search": sr})
        r = self.sync(self.space("/w"))
        by = {e["id"]: e for e in r["items"]}
        self.assertEqual(by["github:zed/zzz#5"]["space"], "other")
        self.assertEqual(by["github:zed/zzz#5"]["source"], "search")
        self.assertEqual(by["github:acme/app#7"]["space"], "s1")
        # search not repeated before the period elapses
        n = len([c for c in self.calls() if '"api", "-X"' in c])
        self.now(1100)
        self.sync(self.space("/w"))
        self.assertEqual(len([c for c in self.calls() if '"api", "-X"' in c]), n)

    def test_bad_spaces_input(self):
        self.cli("sync", "--spaces", "-", stdin="not json", code=2)


class TestGitlab(Base):
    def test_mr_flow(self):
        p = "projects/team%2Fproj"
        self.git({"/g": {"remote": "git@gitlab-work:team/proj.git", "sha": "s", "upstream": "origin/feat"}})
        fx = {
            "projects/team/proj/merge_requests?source_branch=feat&order_by=updated_at&sort=desc&per_page=1": [{"iid": 3}],
            "projects/team/proj/merge_requests/3": {"iid": 3, "state": "merged", "web_url": "https://gitlab.example.ru/team/proj/-/merge_requests/3",
                                                    "title": "MR", "sha": "s2", "merge_commit_sha": "mm",
                                                    "head_pipeline": {"id": 10, "status": "failed", "web_url": "https://gl/p/10"}},
            "projects/team/proj/pipelines/10/jobs?scope[]=failed&per_page=30": [{"name": "rspec"}],
            "projects/team/proj/pipelines?sha=mm&per_page=1": [{"id": 11, "status": "running", "web_url": "https://gl/p/11"}],
            "projects/team/proj/merge_requests?scope=created_by_me": [],
        }
        fx = {k: v for k, v in fx.items() if "scope=created" not in k}
        self.glab(fx)
        # search path is "merge_requests?scope=created_by_me&updated_after=...": make the fake tolerant
        fx_search = {}
        self.glab(fx)
        r = self.sync(self.space("/g"))
        e = next(i for i in r["items"] if i["source"] == "cwd")
        self.assertEqual(e["id"], "gitlab:team/proj#3")
        self.assertEqual((e["phase"], e["result"]), ("post_merge", "running"))
        self.assertEqual(e["checks"]["failing"], ["rspec"])
        self.assertEqual(e["hostname"], "gitlab.example.ru")
        self.assertTrue(any("search" in x["scope"] for x in r["errors"]))  # unknown in fake -> reported, not fatal
        fx["projects/team/proj/pipelines?sha=mm&per_page=1"] = [{"id": 11, "status": "success", "web_url": "https://gl/p/11"}]
        self.glab(fx)
        self.now(1100)
        e = next(i for i in self.sync(self.space("/g"))["items"] if i["source"] == "cwd")
        self.assertEqual((e["phase"], e["result"]), ("done", "failure"))  # PR checks failed + merged


if __name__ == "__main__":
    unittest.main()
