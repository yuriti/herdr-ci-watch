"""Tests for the PostToolUse hook using a fake ci-watch executable."""
from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
HOOK = HERE.parent / "bin" / "ci-watch-hook"

FAKE_CIW = """\
import json, os, sys, time
with open(os.environ["CIW_LOG"], "a") as f:
    f.write(json.dumps(sys.argv[1:]) + "\\n")
if os.environ.get("CIW_FAIL"):
    sys.exit(1)
if os.environ.get("CIW_SLEEP"):
    time.sleep(float(os.environ["CIW_SLEEP"]))
"""


def bash_event(command, cwd, stdout="", stderr="", exit_code=None, **extra):
    resp = {"stdout": stdout, "stderr": stderr, "interrupted": False}
    if exit_code is not None:
        resp["exit_code"] = exit_code
    event = {
        "session_id": "s1",
        "transcript_path": "/tmp/t.jsonl",
        "hook_event_name": "PostToolUse",
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "tool_response": resp,
        "cwd": cwd,
    }
    event.update(extra)
    return event


class HookTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ciw-hook-"))
        self.log = self.tmp / "calls.log"
        self.fake = self.tmp / "ci-watch"
        self.fake.write_text(f"#!{sys.executable} -I\n" + FAKE_CIW)
        self.fake.chmod(self.fake.stat().st_mode | stat.S_IXUSR)
        self.cwd = self.tmp / "repo"
        self.cwd.mkdir()

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def env(self, **extra):
        env = {k: v for k, v in os.environ.items() if k not in ("HC_TERMINAL_ID", "CI_WATCH_BIN")}
        env.update({"HC_TERMINAL_ID": "term-1", "CI_WATCH_BIN": str(self.fake), "CIW_LOG": str(self.log)})
        env.update(extra)
        return env

    def run_hook(self, payload=None, raw=None, env=None):
        data = raw if raw is not None else json.dumps(payload)
        proc = subprocess.run(
            [sys.executable, "-I", str(HOOK)],
            input=data,
            capture_output=True,
            text=True,
            env=env if env is not None else self.env(),
            timeout=20,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(proc.stdout, "", "hook must not print to stdout")
        return proc

    def calls(self):
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text().splitlines() if line.strip()]

    def assertNoCalls(self):
        self.assertEqual(self.calls(), [])


class PullRequestTests(HookTestCase):
    def test_gh_pr_create_adds_pr_url(self):
        ev = bash_event("gh pr create --title t --body b", str(self.cwd),
                        stdout="https://github.com/o/r/pull/12\n")
        self.run_hook(ev)
        self.assertEqual(self.calls(), [[
            "add", "--terminal", "term-1", "--cwd", str(self.cwd),
            "--url", "https://github.com/o/r/pull/12",
        ]])

    def test_gh_with_flags_before_subcommand(self):
        ev = bash_event("gh -R o/r pr create", str(self.cwd), stdout="https://github.com/o/r/pull/3")
        self.run_hook(ev)
        self.assertEqual(self.calls()[0][-1], "https://github.com/o/r/pull/3")

    def test_gh_api_post_pulls_takes_html_url_from_json(self):
        out = json.dumps({
            "url": "https://api.github.com/repos/o/r/pulls/7",
            "html_url": "https://github.com/o/r/pull/7",
            "diff_url": "https://github.com/o/r/pull/7.diff",
        })
        ev = bash_event("gh api repos/o/r/pulls -f title=x -f head=b -f base=main", str(self.cwd), stdout=out)
        self.run_hook(ev)
        self.assertEqual(self.calls(), [[
            "add", "--terminal", "term-1", "--cwd", str(self.cwd),
            "--url", "https://github.com/o/r/pull/7",
        ]])

    def test_gh_api_post_with_method_flag(self):
        out = '{"html_url": "https://github.com/o/r/pull/8"}'
        ev = bash_event("gh api -X POST repos/o/r/pulls --input body.json", str(self.cwd), stdout=out)
        self.run_hook(ev)
        self.assertEqual(self.calls()[0][-1], "https://github.com/o/r/pull/8")

    def test_gh_api_get_pulls_ignored(self):
        out = '{"html_url": "https://github.com/o/r/pull/7"}'
        self.run_hook(bash_event("gh api repos/o/r/pulls", str(self.cwd), stdout=out))
        self.assertNoCalls()

    def test_gh_api_patch_pull_ignored(self):
        out = '{"html_url": "https://github.com/o/r/pull/7"}'
        self.run_hook(bash_event("gh api -X PATCH repos/o/r/pulls/7 -f title=x", str(self.cwd), stdout=out))
        self.assertNoCalls()

    def test_gh_api_comment_on_pull_ignored(self):
        out = '{"html_url": "https://github.com/o/r/pull/7#discussion_r1"}'
        self.run_hook(bash_event("gh api repos/o/r/pulls/7/comments -f body=x", str(self.cwd), stdout=out))
        self.assertNoCalls()

    def test_help_ignored(self):
        self.run_hook(bash_event("gh pr create --help", str(self.cwd), stdout="https://github.com/o/r/pull/1"))
        self.assertNoCalls()

    def test_failed_command_ignored(self):
        ev = bash_event("gh pr create", str(self.cwd), stdout="https://github.com/o/r/pull/1", exit_code=1)
        self.run_hook(ev)
        self.assertNoCalls()

    def test_interrupted_ignored(self):
        ev = bash_event("gh pr create", str(self.cwd), stdout="https://github.com/o/r/pull/1")
        ev["tool_response"]["interrupted"] = True
        self.run_hook(ev)
        self.assertNoCalls()

    def test_no_url_in_output_adds_nothing(self):
        self.run_hook(bash_event("gh pr create", str(self.cwd), stderr="GraphQL: boom"))
        self.assertNoCalls()

    def test_cd_prefix_sets_cwd(self):
        sub = self.tmp / "wt"
        sub.mkdir()
        ev = bash_event(f"cd {sub} && gh pr create", str(self.tmp), stdout="https://github.com/o/r/pull/5")
        self.run_hook(ev)
        self.assertEqual(self.calls()[0][:6], ["add", "--terminal", "term-1", "--cwd", str(sub), "--url"])


class MergeRequestTests(HookTestCase):
    def test_glab_mr_create_adds_gitlab_url(self):
        out = "Creating merge request...\nhttps://gitlab.example.com/grp/proj/-/merge_requests/5\n"
        self.run_hook(bash_event("glab mr create --fill", str(self.cwd), stdout=out))
        self.assertEqual(self.calls()[0][-1], "https://gitlab.example.com/grp/proj/-/merge_requests/5")

    def test_glab_mr_new_with_group_path(self):
        out = "https://gitlab.example.com/a/b/c/-/merge_requests/9"
        self.run_hook(bash_event("glab mr new", str(self.cwd), stdout=out))
        self.assertEqual(self.calls()[0][-1], "https://gitlab.example.com/a/b/c/-/merge_requests/9")

    def test_glab_mr_help_ignored(self):
        out = "https://gitlab.example.com/a/b/-/merge_requests/9"
        self.run_hook(bash_event("glab mr create --help", str(self.cwd), stdout=out))
        self.assertNoCalls()


class CodexFormatTests(HookTestCase):
    def test_string_tool_response(self):
        ev = bash_event("gh pr create", str(self.cwd))
        ev["tool_response"] = "https://github.com/o/r/pull/3\n"
        self.run_hook(ev)
        self.assertEqual(self.calls()[0][-1], "https://github.com/o/r/pull/3")

    def test_output_dict_with_exit_code(self):
        ev = bash_event("gh pr create", str(self.cwd))
        ev["tool_response"] = {"output": "https://github.com/o/r/pull/4\n", "exit_code": 0}
        self.run_hook(ev)
        self.assertEqual(self.calls()[0][-1], "https://github.com/o/r/pull/4")

    def test_output_dict_nonzero_exit_ignored(self):
        ev = bash_event("gh pr create", str(self.cwd))
        ev["tool_response"] = {"output": "https://github.com/o/r/pull/4\n", "exit_code": 2}
        self.run_hook(ev)
        self.assertNoCalls()

    def test_codex_push_with_string_response(self):
        repo = make_repo(self.tmp / "codex-repo", "feature", "https://github.com/o/r.git")
        ev = bash_event("git push origin feature", str(repo))
        ev["tool_response"] = "To https://github.com/o/r.git\n * [new branch] feature -> feature\n"
        self.run_hook(ev)
        self.assertEqual(self.calls()[0][:5], ["add", "--terminal", "term-1", "--cwd", str(repo)])


class PushTests(HookTestCase):
    def setUp(self):
        super().setUp()
        self.repo = make_repo(self.tmp / "repo-git", "feature", "https://github.com/o/r.git")
        self.sha = git(self.repo, "rev-parse", "HEAD")

    def test_git_push_adds_branch_sha_and_remote(self):
        ev = bash_event("git push -u origin feature", str(self.repo),
                        stderr="To https://github.com/o/r.git\n * [new branch] feature -> feature\n")
        self.run_hook(ev)
        self.assertEqual(self.calls(), [[
            "add", "--terminal", "term-1", "--cwd", str(self.repo),
            "--push", "--branch", "feature", "--sha", self.sha,
            "--remote", "https://github.com/o/r.git",
        ]])

    def test_git_push_without_args_uses_current_branch(self):
        self.run_hook(bash_event("git push", str(self.repo), stderr="Everything up-to-date"))
        args = self.calls()[0]
        self.assertEqual(args[args.index("--branch") + 1], "feature")
        self.assertEqual(args[args.index("--sha") + 1], self.sha)

    def test_git_push_in_chain_uses_last_push(self):
        ev = bash_event("git add -A && git commit -m x && git push", str(self.repo))
        self.run_hook(ev)
        args = self.calls()[0]
        self.assertEqual(args[args.index("--branch") + 1], "feature")

    def test_git_push_with_c_option_uses_that_repo(self):
        ev = bash_event(f"git -C {self.repo} push origin feature", str(self.tmp))
        self.run_hook(ev)
        self.assertEqual(self.calls()[0][4], str(self.repo))

    def test_git_push_refspec_destination(self):
        ev = bash_event("git push origin HEAD:refs/heads/feature", str(self.repo))
        self.run_hook(ev)
        args = self.calls()[0]
        self.assertEqual(args[args.index("--branch") + 1], "feature")

    def test_rejected_push_ignored(self):
        ev = bash_event("git push origin feature", str(self.repo),
                        stderr=" ! [rejected] feature -> feature (fetch first)\nerror: failed to push some refs")
        self.run_hook(ev)
        self.assertNoCalls()

    def test_push_with_nonzero_exit_ignored(self):
        ev = bash_event("git push origin feature", str(self.repo), exit_code=1)
        self.run_hook(ev)
        self.assertNoCalls()

    def test_dry_run_ignored(self):
        self.run_hook(bash_event("git push --dry-run origin feature", str(self.repo)))
        self.assertNoCalls()

    def test_push_help_ignored(self):
        self.run_hook(bash_event("git push --help", str(self.repo)))
        self.assertNoCalls()

    def test_non_repo_cwd_adds_nothing(self):
        self.run_hook(bash_event("git push origin feature", str(self.cwd)))
        self.assertNoCalls()

    def test_push_remote_url_argument(self):
        ev = bash_event("git push https://example.com/x.git feature", str(self.repo))
        self.run_hook(ev)
        args = self.calls()[0]
        self.assertEqual(args[args.index("--remote") + 1], "https://example.com/x.git")


class GuardTests(HookTestCase):
    def test_non_bash_tool_ignored(self):
        ev = bash_event("gh pr create", str(self.cwd), stdout="https://github.com/o/r/pull/1")
        ev["tool_name"] = "Edit"
        self.run_hook(ev)
        self.assertNoCalls()

    def test_unrelated_command_ignored(self):
        self.run_hook(bash_event("ls -la && echo https://github.com/o/r/pull/1", str(self.cwd),
                                 stdout="https://github.com/o/r/pull/1"))
        self.assertNoCalls()

    def test_no_terminal_id_ignored(self):
        env = self.env()
        env.pop("HC_TERMINAL_ID")
        self.run_hook(bash_event("gh pr create", str(self.cwd), stdout="https://github.com/o/r/pull/1"), env=env)
        self.assertNoCalls()

    def test_bad_json_exits_zero_silently(self):
        self.run_hook(raw="{not json")
        self.assertNoCalls()

    def test_empty_stdin_exits_zero_silently(self):
        self.run_hook(raw="")
        self.assertNoCalls()

    def test_missing_command_exits_zero_silently(self):
        ev = bash_event("gh pr create", str(self.cwd), stdout="https://github.com/o/r/pull/1")
        ev["tool_input"] = {}
        self.run_hook(ev)
        self.assertNoCalls()

    def test_missing_ci_watch_exits_zero_silently(self):
        env = self.env(CI_WATCH_BIN=str(self.tmp / "no-such-binary"))
        self.run_hook(bash_event("gh pr create", str(self.cwd), stdout="https://github.com/o/r/pull/1"), env=env)

    def test_failing_ci_watch_exits_zero_silently(self):
        env = self.env(CIW_FAIL="1")
        self.run_hook(bash_event("gh pr create", str(self.cwd), stdout="https://github.com/o/r/pull/1"), env=env)
        self.assertEqual(len(self.calls()), 1)

    def test_total_budget_is_bounded(self):
        env = self.env(CIW_SLEEP="10")
        ev = bash_event("gh pr create", str(self.cwd), stdout="https://github.com/o/r/pull/1")
        started = time.monotonic()
        self.run_hook(ev, env=env)
        self.assertLess(time.monotonic() - started, 4.0)


def git(repo, *args):
    return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True).stdout.strip()


def make_repo(path: Path, branch: str, remote_url: str) -> Path:
    path.mkdir(parents=True)
    git(path, "init", "-q", "-b", "main")
    git(path, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "--allow-empty", "-m", "init")
    git(path, "checkout", "-q", "-b", branch)
    git(path, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "--allow-empty", "-m", "work")
    git(path, "remote", "add", "origin", remote_url)
    return path


if __name__ == "__main__":
    unittest.main()
