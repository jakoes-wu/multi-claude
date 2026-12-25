"""方案 feature-artifact-list §8：跨账号列出已发布的 artifact，以及 handoff 写交接记录。

会话记录按 Claude Code 的实际形态构造：assistant 行带 Artifact 的 tool_use，user 行带 tool_result，
发布成功时顶层有 toolUseResult（url、title、path、audience）。
"""

import contextlib
import io
import json
import os
import sys
import time
import unittest
from unittest import mock

from helpers import SRC, CliTestCase

sys.path.insert(0, SRC)

from multi_claude import artifacts, cli, sessions  # noqa: E402

SID = "11111111-aaaa-bbbb-cccc-000000000001"
OTHER = "22222222-aaaa-bbbb-cccc-000000000002"
URL1 = "https://claude.ai/artifact/AAAAAAAAAAAAAAAAAAAAA1"
URL2 = "https://claude.ai/artifact/BBBBBBBBBBBBBBBBBBBBB2"
URL3 = "https://claude.ai/code/artifact/0b8f4c2e-1111-2222-3333-444455556666"


class ArtifactTestCase(CliTestCase):
    def setUp(self):
        super().setUp()
        self.ok("add", "a")
        self.ok("add", "b")
        self.dir_a = os.path.join(self.root, "a")
        self.dir_b = os.path.join(self.root, "b")
        self.project = os.path.join(self.tmp, "proj")
        os.makedirs(self.project)
        self.encoded = sessions.encode(os.path.realpath(self.project))
        self.counter = 0

    # ---- 构造会话记录 ----

    def publish(self, url, title="Title", when="2026-10-01T00:00:00.000Z", description="desc", path=None,
                error=False, result=True, name="Artifact", cwd=None):
        """一次发布的两行：tool_use 与 tool_result。result=False 时 toolUseResult 不是带 url 的对象。"""
        self.counter += 1
        tool_id = "toolu_{:04d}".format(self.counter)
        cwd = self.project if cwd is None else cwd
        use = {"type": "assistant", "uuid": "use-{}".format(self.counter), "timestamp": when, "cwd": cwd,
               "message": {"role": "assistant", "content": [
                   {"type": "tool_use", "id": tool_id, "name": name,
                    "input": {"file_path": "/tmp/x.html", "description": description}}]}}
        block = {"type": "tool_result", "tool_use_id": tool_id, "content": "published " + url}
        if error:
            block["is_error"] = True
        done = {"type": "user", "uuid": "res-{}".format(self.counter), "timestamp": when, "cwd": cwd,
                "message": {"role": "user", "content": [block]}}
        if result:
            done["toolUseResult"] = {"url": url, "title": title, "path": path, "audience": "owner"}
        else:
            done["toolUseResult"] = "published " + url
        return json.dumps(use) + "\n" + json.dumps(done) + "\n"

    def project_dir(self, account_dir):
        return os.path.join(account_dir, "projects", self.encoded)

    def session(self, account_dir, *chunks, sid=SID):
        path = os.path.join(self.project_dir(account_dir), sid + ".jsonl")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as handle:
            handle.write("".join(chunks) or "{}\n")
        return path

    def append(self, path, *chunks):
        with open(path, "a") as handle:
            handle.write("".join(chunks))

    def seed_log(self):
        """写一条更早、与被测会话无关的有效交接记录，让开始记录时刻 T0 早于被测发布（方案 §8 前置说明）。"""
        entry = {"v": 1, "time": "2000-01-01T00:00:00.000000Z", "session_id": OTHER, "project": "-unrelated",
                 "source_dir": os.path.realpath(self.dir_a), "target_dir": os.path.realpath(self.dir_b),
                 "files": {OTHER + ".jsonl": [1, "0" * 64]}}
        os.makedirs(self.state, exist_ok=True)
        with open(os.path.join(self.state, "handoffs.jsonl"), "a") as handle:
            handle.write(json.dumps(entry) + "\n")

    def log_lines(self):
        path = os.path.join(self.state, "handoffs.jsonl")
        if not os.path.exists(path):
            return []
        with open(path, "rb") as handle:
            return handle.read().split(b"\n")

    def handoff(self, target, source, *extra):
        return self.run_cli("handoff", target, "--from", source, "--session", SID, *extra, cwd=self.project)

    def listing(self, *args):
        result = self.ok("artifacts", "--json", *args)
        return {item["url"]: item for item in json.loads(result.out)["artifacts"]}


class ParseTest(ArtifactTestCase):
    def scan(self, text, relpath=SID + ".jsonl"):
        path = os.path.join(self.tmp, "s.jsonl")
        with open(path, "w") as handle:
            handle.write(text)
        result = artifacts.scan_file(path, "-p", relpath)
        return result.complete + result.partial

    def test_r1_publish_fields(self):
        found = self.scan(self.publish(URL1, title="T1", path="/tmp/a.html") + self.publish(URL3, title="T3"))
        self.assertEqual([item.url for item in found], [URL1, URL3])
        first = found[0]
        self.assertEqual((first.title, first.path, first.audience, first.description, first.session_id),
                         ("T1", "/tmp/a.html", "owner", "desc", SID))
        self.assertEqual(first.cwd, self.project)
        self.assertEqual(first.record_id, "res-1")
        self.assertEqual(first.timestamp.year, 2026)
        # 偏移指向结果行的开头
        self.assertEqual(first.offset, len(self.publish(URL1).split("\n")[0]) + 1)

    def test_r2_not_publishes(self):
        text = (self.publish(URL1, error=True) + self.publish(URL1, result=False)
                + self.publish(URL1, name="Bash") + self.publish(URL1 + "\n")
                + self.publish("https://claude.ai/artifact/bad id") + "{not json claude.ai/\n" + '"Artifact"\n')
        self.assertEqual(self.scan(text), [])

    def test_r3_subagent(self):
        found = self.scan(self.publish(URL1), relpath=SID + "/subagents/agent-1.jsonl")
        self.assertEqual((found[0].session_id, found[0].relpath), (SID, SID + "/subagents/agent-1.jsonl"))

    def test_r9c_only_session_files(self):
        project = self.project_dir(self.dir_a)
        self.session(self.dir_a, self.publish(URL1))
        self.write(os.path.join(project, SID, "subagents", "agent-1.jsonl"), self.publish(URL2))
        # 不扫：备份文件与备份目录、半途留下的 tmp 目录、- 开头的 ID
        self.write(os.path.join(project, SID + ".jsonl.multi-claude-bak.20261015"), self.publish(URL3))
        self.write(os.path.join(project, SID + ".multi-claude-bak.20261015", "subagents", "x.jsonl"),
                   self.publish(URL3))
        self.write(os.path.join(project, ".multi-claude-" + SID + ".tmp", "subagents", "x.jsonl"),
                   self.publish(URL3))
        self.write(os.path.join(project, "-" + SID[1:] + ".jsonl"), self.publish(URL3))
        found = sorted((relpath for _project, relpath, _path in artifacts.session_files(self.dir_a)))
        self.assertEqual(found, [SID + ".jsonl", SID + "/subagents/agent-1.jsonl"])
        self.assertEqual(sorted(self.listing()), [URL1, URL2])

    def test_r12_control_characters_cleaned(self):
        self.session(self.dir_a, self.publish(URL1, title="bad\x1b[31mred\x07"))
        out = self.ok("artifacts").out
        self.assertNotIn("\x1b", out)
        self.assertNotIn("\x07", out)
        self.assertNotIn("\x1b", self.listing()[URL1]["title"])


class OwnershipTest(ArtifactTestCase):
    def test_r4_single(self):
        self.session(self.dir_a, self.publish(URL1))
        item = self.listing()[URL1]
        self.assertEqual((item["accounts"], item["ownership"], item["publishes"]), (["a"], "single", 1))

    def test_r5_copies_without_record(self):
        text = self.publish(URL1)
        self.session(self.dir_a, text)
        self.session(self.dir_b, text)
        item = self.listing()[URL1]
        self.assertEqual((item["accounts"], item["ownership"], item["publishes"]), (["a", "b"], "uncertain", 1))
        out = self.ok("artifacts").out
        self.assertRegex(out, r"a,b \?")
        self.assertIn("? = owner unknown", out)

    def test_r6_handoff_records_owner(self):
        self.seed_log()
        self.session(self.dir_a, self.publish(URL1))
        self.ok("handoff", "b", "--from", "a", "--session", SID, cwd=self.project)
        self.append(os.path.join(self.project_dir(self.dir_b), SID + ".jsonl"),
                    self.publish(URL2, when="2026-10-02T00:00:00.000Z"))
        found = self.listing()
        self.assertEqual((found[URL1]["accounts"], found[URL1]["ownership"]), (["a"], "recorded"))
        self.assertEqual((found[URL2]["accounts"], found[URL2]["ownership"]), (["b"], "single"))
        self.assertEqual(self.listing("b").keys(), {URL2})

    def test_r7_round_trip_force(self):
        self.seed_log()
        path_a = self.session(self.dir_a, self.publish(URL1))
        self.ok("handoff", "b", "--from", "a", "--session", SID, cwd=self.project)
        self.append(os.path.join(self.project_dir(self.dir_b), SID + ".jsonl"),
                    self.publish(URL2, when="2026-10-02T00:00:00.000Z"))
        # A 也继续写，两边分叉，回传需要 --force
        self.append(path_a, self.publish(URL3, when="2026-10-03T00:00:00.000Z"))
        self.ok("handoff", "a", "--from", "b", "--session", SID, "--force", cwd=self.project)
        found = self.listing()
        self.assertEqual(found[URL1]["accounts"], ["a"])
        self.assertEqual(found[URL1]["ownership"], "recorded")
        self.assertEqual(found[URL2]["accounts"], ["b"])
        # URL3 只在 A 的备份里，备份不扫
        self.assertNotIn(URL3, found)

    def round_trip_with_times(self, times):
        """跑完 R7 后把两条真实交接记录的时间改掉：先后只认行序，结果不变。"""
        self.test_r7_round_trip_force()
        path = os.path.join(self.state, "handoffs.jsonl")
        entries = [json.loads(line) for line in self.log_lines() if line]
        for entry, moment in zip(entries[1:], times):
            entry["time"] = moment
        with open(path, "w") as handle:
            handle.write("".join(json.dumps(entry) + "\n" for entry in entries))
        found = self.listing()
        self.assertEqual((found[URL1]["accounts"], found[URL1]["ownership"]), (["a"], "recorded"))
        self.assertEqual(found[URL2]["accounts"], ["b"])

    def test_r9b_same_second_round_trip(self):
        self.round_trip_with_times(("2026-10-05T00:00:00.000000Z",) * 2)

    def test_r9b_clock_went_back(self):
        self.round_trip_with_times(("2026-10-05T00:00:01.000000Z", "2026-10-05T00:00:00.000000Z"))

    def test_owner_without_copy_falls_back(self):
        self.seed_log()
        path_a = self.session(self.dir_a, self.publish(URL1))
        self.ok("handoff", "b", "--from", "a", "--session", SID, cwd=self.project)
        os.unlink(path_a)
        item = self.listing()[URL1]
        self.assertEqual((item["accounts"], item["ownership"]), (["a"], "recorded"))
        self.assertIn("claude-b --resume " + SID, item["resume"])
        self.assertIn(URL1, self.ok("artifacts").out)

    def test_r8_rewritten_prefix_is_uncertain(self):
        self.seed_log()
        path_a = self.session(self.dir_a, self.publish(URL1, title="Abc"))
        self.ok("handoff", "b", "--from", "a", "--session", SID, cwd=self.project)
        os.unlink(path_a)
        path_b = os.path.join(self.project_dir(self.dir_b), SID + ".jsonl")
        with open(path_b, "r+b") as handle:
            data = handle.read()
            handle.seek(0)
            handle.write(data.replace(b"/tmp/x.html", b"/tmp/y.html", 1))
        self.assertEqual(self.listing()[URL1]["ownership"], "uncertain")

    def test_r11b_merge_takes_certain_copy(self):
        self.seed_log()
        self.session(self.dir_a, self.publish(URL1))
        self.ok("handoff", "b", "--from", "a", "--session", SID, cwd=self.project)
        path_b = os.path.join(self.project_dir(self.dir_b), SID + ".jsonl")
        with open(path_b, "r+b") as handle:
            data = handle.read()
            handle.seek(0)
            handle.write(data.replace(b"/tmp/x.html", b"/tmp/y.html", 1))
        item = self.listing()[URL1]
        self.assertEqual((item["accounts"], item["ownership"]), (["a"], "recorded"))

    def test_r9e_unrecorded_history_is_uncertain(self):
        # 上线前 A→B：手工复制，不写记录
        text = self.publish(URL1)
        self.session(self.dir_a, text)
        self.session(self.dir_b, text)
        self.append(os.path.join(self.project_dir(self.dir_b), SID + ".jsonl"),
                    self.publish(URL2, when="2026-10-02T00:00:00.000Z"))
        self.ok("handoff", "a", "--from", "b", "--session", SID, "--force", cwd=self.project)
        item = self.listing()[URL1]
        self.assertEqual(item["ownership"], "uncertain")
        self.assertEqual(item["accounts"], ["a", "b"])

    def test_r9f_after_t0(self):
        self.seed_log()
        self.session(self.dir_a, self.publish(URL1))
        self.ok("handoff", "b", "--from", "a", "--session", SID, cwd=self.project)
        self.assertEqual(self.listing()[URL1]["ownership"], "recorded")

    def test_r9g_first_handoff_is_uncertain(self):
        self.session(self.dir_a, self.publish(URL1))
        self.ok("handoff", "b", "--from", "a", "--session", SID, cwd=self.project)
        self.assertEqual(self.listing()[URL1]["ownership"], "uncertain")


class HandoffLogTest(ArtifactTestCase):
    def test_record_format(self):
        self.session(self.dir_a, self.publish(URL1))
        self.write(os.path.join(self.project_dir(self.dir_a), SID, "subagents", "agent-1.jsonl"), "sub\n")
        self.ok("handoff", "b", "--from", "a", "--session", SID, cwd=self.project)
        path = os.path.join(self.state, "handoffs.jsonl")
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
        entry = json.loads(self.log_lines()[0])
        self.assertEqual(entry["session_id"], SID)
        self.assertEqual(entry["project"], self.encoded)
        self.assertEqual(entry["source_dir"], os.path.realpath(self.dir_a))
        self.assertEqual(entry["target_dir"], os.path.realpath(self.dir_b))
        self.assertEqual(sorted(entry["files"]), [SID + ".jsonl", SID + "/subagents/agent-1.jsonl"])
        self.assertEqual(entry["files"][SID + "/subagents/agent-1.jsonl"][0], 4)

    def test_r9_no_record_when_nothing_copied(self):
        self.session(self.dir_a, self.publish(URL1))
        self.ok("handoff", "b", "--from", "a", "--session", SID, "--dry-run", cwd=self.project)
        self.assertEqual(self.log_lines(), [])
        self.ok("handoff", "b", "--from", "a", "--session", SID, cwd=self.project)
        self.ok("handoff", "b", "--from", "a", "--session", SID, cwd=self.project)  # UNCHANGED
        self.assertEqual(len([line for line in self.log_lines() if line]), 1)

    def test_r9_unwritable_state_only_warns(self):
        self.session(self.dir_a, self.publish(URL1))
        os.makedirs(self.state, exist_ok=True)
        os.mkdir(os.path.join(self.state, "handoffs.jsonl"))  # 打不开：是个目录
        result = self.handoff("b", "a")
        self.assertEqual(result.code, 0, result)
        self.assertIn("continue with:", result.out)
        self.assertIn("warning: could not record the handoff", result.err)
        self.assertIn("wrong owner", result.err)

    def test_r9_record_error_in_process(self):
        # run_cli 走子进程打不了桩，这条在进程内调用 cli.main
        self.session(self.dir_a, self.publish(URL1))
        out, err = io.StringIO(), io.StringIO()
        cwd = os.getcwd()
        os.chdir(self.project)
        try:
            with mock.patch.dict(os.environ, self._merged({"PWD": self.project}), clear=True), \
                    mock.patch("multi_claude.artifacts.record_handoff", side_effect=OSError("boom")), \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = cli.main(["handoff", "b", "--from", "a", "--session", SID])
        finally:
            os.chdir(cwd)
        self.assertEqual(code, 0, err.getvalue())
        self.assertIn("continue with:", out.getvalue())
        self.assertIn("could not record the handoff", err.getvalue())
        self.assertTrue(os.path.exists(os.path.join(self.project_dir(self.dir_b), SID + ".jsonl")))

    def test_r9d_half_line_then_append(self):
        self.seed_log()
        path = os.path.join(self.state, "handoffs.jsonl")
        with open(path, "a") as handle:
            handle.write('{"v": 1, "session_id": "half')
        self.session(self.dir_a, self.publish(URL1))
        self.ok("handoff", "b", "--from", "a", "--session", SID, cwd=self.project)
        result = self.ok("artifacts", "--json")
        self.assertIn("ignored 1 unreadable line", result.err)
        item = {entry["url"]: entry for entry in json.loads(result.out)["artifacts"]}[URL1]
        self.assertEqual((item["accounts"], item["ownership"]), (["a"], "recorded"))

    def test_r10_bad_lines_skipped(self):
        os.makedirs(self.state, exist_ok=True)
        with open(os.path.join(self.state, "handoffs.jsonl"), "w") as handle:
            handle.write("garbage\n" + json.dumps({"v": 2, "session_id": SID}) + "\n[]\n")
        self.session(self.dir_a, self.publish(URL1))
        result = self.ok("artifacts")
        self.assertIn("ignored 3 unreadable line", result.err)
        self.assertIn(URL1, result.out)


class CliTest(ArtifactTestCase):
    def test_r11_name_filter(self):
        self.session(self.dir_a, self.publish(URL1))
        self.session(self.dir_b, self.publish(URL2), sid=OTHER)
        shared = self.publish(URL3)
        self.session(self.dir_a, shared, sid="33333333-aaaa-bbbb-cccc-000000000003")
        self.session(self.dir_b, shared, sid="33333333-aaaa-bbbb-cccc-000000000003")
        self.assertEqual(set(self.listing("a")), {URL1, URL3})
        self.assertEqual(set(self.listing("b")), {URL2, URL3})
        result = self.run_cli("artifacts", "nobody")
        self.assertEqual(result.code, 1, result)
        self.assertIn("not registered", result.err)
        self.assertEqual(self.run_cli("artifacts", "--limit", "-1").code, 2)

    def test_r11_grep_fields(self):
        self.session(self.dir_a, self.publish(URL1, title="Quarterly Report", description="numbers",
                                              path="/tmp/scratch/report.html"))
        self.session(self.dir_b, self.publish(URL2, title="Other", cwd=self.tmp), sid=OTHER)
        for needle in ("quarterly", "NUMBERS", "AAAAAAAA", self.project[-6:], "scratch/report", SID[:8]):
            self.assertEqual(set(self.listing("--grep", needle)), {URL1}, needle)

    def test_r11_limit_and_order(self):
        chunks = [self.publish("https://claude.ai/artifact/X{:02d}".format(index),
                               when="2026-10-01T00:{:02d}:00.000Z".format(index)) for index in range(32)]
        self.session(self.dir_a, *chunks)
        out = self.ok("artifacts").out.splitlines()
        self.assertTrue(out[0].startswith("TITLE"))
        self.assertIn("X31", out[1])
        self.assertEqual(len([line for line in out if "claude.ai/artifact/X" in line]), 30)
        self.assertIn("showing 30 of 32 artifacts", out[-1])
        payload = json.loads(self.ok("artifacts", "--json").out)
        self.assertEqual((len(payload["artifacts"]), payload["total"], payload["skipped"]), (32, 32, 0))
        self.assertEqual(len(json.loads(self.ok("artifacts", "--json", "--limit", "2").out)["artifacts"]), 2)

    def test_r11_json_fields(self):
        source = os.path.join(self.tmp, "page.html")
        self.write(source, "<p>")
        self.session(self.dir_a, self.publish(URL1, title="Old", when="2026-10-01T00:00:00.000Z", path=source),
                     self.publish(URL1, title="New", when="2026-10-02T00:00:00.000Z", path=source))
        payload = json.loads(self.ok("artifacts", "--json").out)
        self.assertEqual(payload["schema_version"], 1)
        item = payload["artifacts"][0]
        self.assertEqual(sorted(item), sorted([
            "url", "title", "description", "accounts", "ownership", "first_published", "last_published",
            "publishes", "directory", "project", "session_id", "path", "path_exists", "audience", "resume"]))
        self.assertEqual((item["title"], item["publishes"], item["path_exists"]), ("New", 2, True))
        self.assertEqual(item["first_published"][:10], "2026-10-01")
        self.assertEqual(item["last_published"][:10], "2026-10-02")
        self.assertEqual(item["directory"], self.project)
        self.assertEqual(item["resume"], "cd {} && claude-a --resume {}".format(self.project, SID))

    def test_r11_cmd(self):
        self.session(self.dir_a, self.publish(URL1))
        self.session(self.dir_b, self.publish(URL2, cwd="relative/dir"), sid=OTHER)
        out = self.ok("artifacts", "--cmd").out
        self.assertIn("claude-a --resume " + SID, out)
        self.assertIn("  claude-b --resume {}  (start directory unknown; project".format(OTHER), out)
        self.assertNotIn("--resume", self.ok("artifacts").out)

    def test_cmd_uses_the_directory_of_the_session_file(self):
        # 方案 fix-sessions-resume-dir：在子目录或换目录前发布的，续聊命令仍要进到会话记录所在项目的目录
        self.encoded = sessions.encode(self.project)
        sub = os.path.join(self.project, "sub")
        start = json.dumps({"type": "user", "cwd": self.project}) + "\n"
        self.session(self.dir_a, self.publish(URL1, cwd=sub), start)
        item = self.listing()[URL1]
        self.assertEqual(item["directory"], sub)
        self.assertEqual(item["resume"], "cd {} && claude-a --resume {}".format(self.project, SID))
        self.assertIn("claude-a --resume " + SID, self.ok("artifacts", "--cmd").out)
        # 发布那一行没有可信的目录：会话记录里有相符的就用它，不报“目录未知”
        self.session(self.dir_a, start, self.publish(URL1, cwd="relative/dir"))
        item = self.listing()[URL1]
        self.assertEqual((item["directory"], item["resume"]),
                         (None, "cd {} && claude-a --resume {}".format(self.project, SID)))
        self.assertNotIn("start directory unknown", self.ok("artifacts", "--cmd").out)
        # 记录里没有相符的目录时，仍用发布时的目录
        self.session(self.dir_a, json.dumps({"type": "user", "cwd": self.tmp}) + "\n", self.publish(URL1, cwd=sub))
        self.assertEqual(self.listing()[URL1]["resume"], "cd {} && claude-a --resume {}".format(sub, SID))

    def test_cmd_when_the_main_session_file_is_gone(self):
        self.encoded = sessions.encode(self.project)
        sub = os.path.join(self.project, "sub")
        path = os.path.join(self.project_dir(self.dir_a), SID, "subagents", "agent-1.jsonl")
        self.write(path, self.publish(URL1, cwd=sub))
        self.assertEqual(self.listing()[URL1]["resume"], "cd {} && claude-a --resume {}".format(sub, SID))

    def test_path_option(self):
        source = os.path.join(self.tmp, "page.html")
        self.write(source, "<p>")
        self.session(self.dir_a, self.publish(URL1, path=source, when="2026-10-03T00:00:00.000Z"),
                     self.publish(URL2, path="/gone/x.html", when="2026-10-02T00:00:00.000Z"),
                     self.publish(URL3, when="2026-10-01T00:00:00.000Z"))
        lines = self.ok("artifacts", "--path", "--cmd").out.splitlines()
        # 每条下面先是路径、再是续聊命令
        self.assertEqual(lines[2], "  " + source)
        self.assertTrue(lines[3].endswith("--resume " + SID))
        self.assertEqual(lines[5], "  /gone/x.html  (missing)")
        self.assertEqual(lines[8], "  (no source file)")
        self.assertNotIn(source, self.ok("artifacts").out)

    def test_r11_subagent_resumes_parent(self):
        self.write(os.path.join(self.project_dir(self.dir_a), SID, "subagents", "agent-1.jsonl"), self.publish(URL1))
        item = self.listing()[URL1]
        self.assertEqual(item["session_id"], SID)
        self.assertTrue(item["resume"].endswith("--resume " + SID))

    def test_r11_empty_and_no_config(self):
        self.assertIn("no artifacts found", self.ok("artifacts").out)
        os.unlink(os.path.join(self.state, "config.json"))
        default = os.path.join(self.home, ".claude")
        self.session(default, self.publish(URL1))
        item = self.listing()[URL1]
        self.assertEqual(item["accounts"], ["default"])
        self.assertIn("--resume " + SID, item["resume"])


class LocalIndexTest(ArtifactTestCase):
    """本地产物清单：登记、合并列出、坏清单（方案 feature-local-artifacts §8）。"""

    def setUp(self):
        super().setUp()
        self.notes = os.path.join(self.home, "notes")
        self.page = self.write(os.path.join(self.notes, "pages", "replays.html"), "<p>")
        self.index = os.path.join(self.notes, "_index", "artifacts.json")

    def write_index(self, items, base="..", **extra):
        data = dict(extra, items=items)
        if base is not None:
            data["base"] = base
        self.write(self.index, json.dumps(data))

    def config_bytes(self):
        with open(os.path.join(self.state, "config.json"), "rb") as handle:
            return handle.read()

    def three_items(self):
        self.write_index([
            {"title": "Replays 6019", "entry": "pages/replays.html", "date": "2026-10-02", "desc": "runs",
             "tags": ["dlzy"], "project": "catkin_ws", "task": "pullfix"},
            {"title": "Gone page", "entry": "pages/gone.html", "date": "2026-10-04"},
            {"title": "No entry", "date": "2026-10-05"}])

    def test_no_index_output_unchanged(self):
        self.session(self.dir_a, self.publish(URL1))
        before = self.config_bytes()
        out = self.ok("artifacts").out
        self.assertNotIn("local", out)
        payload = json.loads(self.ok("artifacts", "--json").out)
        self.assertEqual((payload["local"], payload["local_total"]), ([], 0))
        self.assertNotIn("local_artifacts", self.config_data())
        self.assertEqual(self.config_bytes(), before)

    def test_rows_missing_and_skipped(self):
        self.three_items()
        result = self.ok("artifacts", "--add-index", self.index)
        self.assertIn("2 page(s), 1 item(s) skipped", result.err + result.out)
        result = self.ok("artifacts")
        rows = [line for line in result.out.splitlines() if "  local  " in line]
        self.assertEqual(len(rows), 2, result)
        # 更新的在前；不存在的标 (missing)，主目录写成 ~
        self.assertIn("Gone page", rows[0])
        self.assertTrue(rows[0].endswith(os.path.join("~", "notes", "pages", "gone.html") + "  (missing)"), rows[0])
        self.assertIn("2026-10-02", rows[1])
        self.assertTrue(rows[1].endswith(os.path.join("~", "notes", "pages", "replays.html")), rows[1])
        self.assertIn("skipped 1 item(s) without title or entry", result.err)

    def test_base_forms(self):
        cases = [(None, "../pages/replays.html"), ("..", "pages/replays.html"),
                 (self.notes, "pages/replays.html"), ("..", self.page), ("..", "~/notes/pages/replays.html")]
        for base, entry in cases:
            self.write_index([{"title": "T", "entry": entry}], base=base)
            self.ok("artifacts", "--add-index", self.index)
            item = json.loads(self.ok("artifacts", "--json").out)["local"][0]
            self.assertEqual((item["path"], item["path_exists"]), (self.page, True), (base, entry))

    def test_mixed_order_and_limit(self):
        self.session(self.dir_a, self.publish(URL1, when="2026-10-01T12:00:00.000Z"),
                     self.publish(URL2, when="2026-10-03T12:00:00.000Z"))
        self.write_index([{"title": "Local mid", "entry": "pages/replays.html", "date": "2026-10-02"},
                          {"title": "Local undated", "entry": "pages/replays.html"}])
        self.ok("artifacts", "--add-index", self.index)
        lines = self.ok("artifacts").out.splitlines()
        self.assertIn(URL2, lines[1])
        self.assertIn("Local mid", lines[2])
        self.assertIn(URL1, lines[3])
        self.assertIn("Local undated", lines[4])
        lines = self.ok("artifacts", "--limit", "2").out.splitlines()
        self.assertEqual(lines[-1], "showing 2 of 4 artifacts; use --limit 0 for all, or --grep TEXT to narrow")
        payload = json.loads(self.ok("artifacts", "--json", "--limit", "2").out)
        self.assertEqual((len(payload["artifacts"]), payload["total"], len(payload["local"]), payload["local_total"]),
                         (1, 2, 1, 2))

    def test_grep_no_local_and_name(self):
        self.three_items()
        self.ok("artifacts", "--add-index", self.index)
        self.session(self.dir_a, self.publish(URL1, title="Other"))
        for needle in ("DLZY", "catkin_ws", "pullfix", "runs", "replays.html"):
            payload = json.loads(self.ok("artifacts", "--json", "--grep", needle).out)
            self.assertEqual(([item["title"] for item in payload["local"]], payload["artifacts"]),
                             (["Replays 6019"], []), needle)
        self.assertNotIn("  local  ", self.ok("artifacts", "--no-local").out)
        result = self.ok("artifacts", "a")
        self.assertNotIn("  local  ", result.out)
        self.assertNotIn("skipped", result.err)

    def test_broken_index_only_warns(self):
        self.three_items()
        self.ok("artifacts", "--add-index", self.index)
        self.session(self.dir_a, self.publish(URL1))
        for content, reason in (("not json", "not valid JSON"), ('{"items": {}}', "no 'items' list"),
                                ('{"base": 3, "items": []}', "'base' must be a non-empty string")):
            self.write(self.index, content)
            result = self.ok("artifacts")
            self.assertIn(URL1, result.out)
            self.assertIn("could not read local artifact index {}: {}".format(self.index, reason), result.err)
        os.unlink(self.index)
        result = self.ok("artifacts")
        self.assertIn(URL1, result.out)
        self.assertIn("could not read local artifact index", result.err)
        self.assertIn("unreadable: ", self.ok("artifacts", "--indexes").out)

    def test_add_repeat_and_remove(self):
        before = self.config_bytes()
        result = self.run_cli("artifacts", "--add-index", os.path.join(self.notes, "nope.json"))
        self.assertEqual(result.code, 1, result)
        self.assertIn("cannot register local index", result.err)
        self.write(self.index, "not json")
        self.assertEqual(self.run_cli("artifacts", "--add-index", self.index).code, 1)
        self.assertEqual(self.config_bytes(), before)
        self.three_items()
        self.ok("artifacts", "--add-index", "~/notes/_index/artifacts.json")
        self.assertEqual(self.config_data()["local_artifacts"], {"indexes": ["~/notes/_index/artifacts.json"]})
        added = self.config_bytes()
        # 每次出完交互页都会自动重跑：同一份清单的任意写法都只报条数、不改配置
        for spelling in (self.index, "~/notes/_index/artifacts.json"):
            result = self.ok("artifacts", "--add-index", spelling)
            self.assertIn("already registered (2 page(s), 1 item(s) skipped", result.err + result.out)
        result = self.ok("artifacts", "--add-index", "_index/artifacts.json", cwd=self.notes)
        self.assertIn("already registered", result.err + result.out)
        self.assertEqual(self.config_bytes(), added)
        out = self.ok("artifacts", "--indexes").out.splitlines()
        self.assertEqual(out[1].split(), ["~/notes/_index/artifacts.json", "2", "1", "item(s)", "skipped"])
        self.ok("artifacts", "--remove-index", self.index)
        self.assertEqual(self.config_bytes(), before)
        result = self.ok("artifacts", "--remove-index", self.index)
        self.assertIn("is not registered", result.err + result.out)
        self.assertIn("no local indexes registered", self.ok("artifacts", "--indexes").out)

    def test_relative_path_stored_absolute(self):
        self.three_items()
        self.ok("artifacts", "--add-index", "_index/artifacts.json", cwd=self.notes)
        self.assertEqual(self.config_data()["local_artifacts"]["indexes"], [self.index])

    def test_option_conflicts(self):
        self.three_items()
        for extra in (["--grep", "x"], ["--json"], ["a"], ["--no-local"], ["--remove-index", self.index],
                      ["--indexes"]):
            result = self.run_cli("artifacts", "--add-index", self.index, *extra)
            self.assertEqual(result.code, 2, (extra, result))
        self.assertEqual(self.run_cli("artifacts", "--indexes", "--limit", "3").code, 2)

    def test_json_local_fields(self):
        self.three_items()
        self.ok("artifacts", "--add-index", self.index)
        self.session(self.dir_a, self.publish(URL1))
        payload = json.loads(self.ok("artifacts", "--json").out)
        self.assertEqual(sorted(payload["artifacts"][0]), sorted([
            "url", "title", "description", "accounts", "ownership", "first_published", "last_published",
            "publishes", "directory", "project", "session_id", "path", "path_exists", "audience", "resume"]))
        self.assertEqual((payload["total"], payload["local_total"]), (1, 2))
        item = next(item for item in payload["local"] if item["title"] == "Replays 6019")
        self.assertEqual(item, {"title": "Replays 6019", "description": "runs", "path": self.page,
                                "path_exists": True, "date": "2026-10-02", "tags": ["dlzy"],
                                "project": "catkin_ws", "task": "pullfix", "index": self.index})

    def test_apply_keeps_indexes(self):
        self.three_items()
        self.ok("artifacts", "--add-index", self.index)
        data = self.config_data()
        data["local_artifacts"] = {"indexes": ["/elsewhere/x.json"]}
        path = self.write(os.path.join(self.tmp, "other.json"), json.dumps(data))
        result = self.ok("apply", "-f", path)
        self.assertIn("'local_artifacts' in", result.err)
        self.assertEqual(self.config_data()["local_artifacts"], {"indexes": [self.index]})

    def test_bad_config_value_rejected(self):
        data = self.config_data()
        data["local_artifacts"] = {"indexes": ["relative.json"]}
        self.write(os.path.join(self.state, "config.json"), json.dumps(data))
        result = self.run_cli("artifacts")
        self.assertEqual(result.code, 1, result)
        self.assertIn("must be an absolute path or start with ~", result.err)


class ScanCacheTest(ArtifactTestCase):
    """方案 feature-artifacts-cache §8：有缓存时的结果必须与删掉缓存重跑完全相同。"""

    def cache_path(self):
        return os.path.join(self.state, artifacts.SCAN_CACHE)

    def collect(self):
        with mock.patch.object(artifacts.platform, "state_dir", return_value=self.state):
            return artifacts.collect([("a", self.dir_a), ("b", self.dir_b)])

    def check(self):
        """先用缓存跑，再删缓存重跑，两次结果必须相同；返回用缓存那次的结果。"""
        cached = self.collect()
        if os.path.exists(self.cache_path()):
            os.unlink(self.cache_path())
        self.assertEqual(cached, self.collect())
        return cached

    def urls(self, result):
        return sorted(item.url for item in result[0])

    def scans(self):
        """记录 _scan_handle 的调用：(文件名, 起点)。"""
        calls = []
        real = artifacts._scan_handle

        def spy(handle, project, relpath, expected, start, uses):
            calls.append((os.path.basename(handle.name), start))
            return real(handle, project, relpath, expected, start, uses)
        return calls, mock.patch.object(artifacts, "_scan_handle", side_effect=spy)

    def age(self, path):
        old = time.time() - 3600
        os.utime(path, (old, old))

    def test_c1_unchanged_file_not_read(self):
        path = self.session(self.dir_a, self.publish(URL1, title="中文标题", when=None))
        sub = os.path.join(self.project_dir(self.dir_a), SID, "subagents", "agent-x.jsonl")
        os.makedirs(os.path.dirname(sub))
        with open(sub, "w") as handle:
            handle.write(self.publish(URL2, cwd=""))
        self.age(path)
        self.age(sub)
        first = self.collect()
        calls, patch = self.scans()
        with patch, mock.patch.object(artifacts, "_range_digest", wraps=artifacts._range_digest) as digest:
            second = self.collect()
        self.assertEqual((calls, digest.call_count), ([], 0))
        self.assertEqual(first, second)
        self.assertEqual(self.urls(second), [URL1, URL2])
        self.assertEqual(self.check(), second)

    def test_c2_appended_publish_read_incrementally(self):
        path = self.session(self.dir_a, self.publish(URL1))
        self.collect()
        self.append(path, self.publish(URL2, when="2026-10-02T00:00:00.000Z"))
        calls, patch = self.scans()
        with patch:
            result = self.collect()
        self.assertEqual(len(calls), 1)
        self.assertGreater(calls[0][1], 0)
        self.assertEqual(self.urls(result), [URL1, URL2])
        self.assertEqual(self.check(), result)

    def test_c3_tool_use_before_result_after(self):
        use, done, _ = self.publish(URL1).split("\n")
        path = self.session(self.dir_a, use + "\n")
        self.assertEqual(self.urls(self.collect()), [])
        self.append(path, done + "\n")
        self.assertEqual(self.urls(self.check()), [URL1])

    def test_c4_result_line_repeated_after_cache(self):
        use, done, _ = self.publish(URL1).split("\n")
        path = self.session(self.dir_a, use + "\n" + done + "\n")
        self.collect()
        self.append(path, done.replace('"res-', '"res2-') + "\n")
        result = self.check()
        self.assertEqual(self.urls(result), [URL1])
        self.assertEqual(result[0][0].publishes, 2)

    def test_c5_last_line_without_newline(self):
        text = self.publish(URL1)
        path = self.session(self.dir_a, text[:-1])
        self.assertEqual(self.urls(self.collect()), [URL1])
        self.assertEqual(self.urls(self.collect()), [URL1])
        with open(self.cache_path()) as handle:
            entry = json.load(handle)["files"][path]
        self.assertEqual(entry["publishes"], [])
        self.age(path)
        self.assertEqual(self.urls(self.collect()), [URL1])
        self.append(path, "\n" + self.publish(URL2, when="2026-10-02T00:00:00.000Z"))
        self.assertEqual(self.urls(self.check()), [URL1, URL2])

    def test_c6_replaced_file(self):
        path = self.session(self.dir_a, self.publish(URL1))
        self.collect()
        other = path + ".new"
        with open(other, "w") as handle:
            handle.write(self.publish(URL2))
        os.replace(other, path)
        self.assertEqual(self.urls(self.check()), [URL2])

    def test_c7_truncated_file(self):
        path = self.session(self.dir_a, self.publish(URL1) + self.publish(URL2))
        self.collect()
        with open(path, "w") as handle:
            handle.write(self.publish(URL3))
        self.assertEqual(self.urls(self.check()), [URL3])

    def test_c8_rewritten_tail_rescanned(self):
        """改写落在开头 4 KB 之外、上次读到处之前 4 KB 以内，长度不变：靠末尾核对发现，整份重读。"""
        pad = json.dumps({"type": "x", "pad": "a" * 9000}) + "\n"
        path = self.session(self.dir_a, pad + self.publish(URL1, title="Abc"))
        self.collect()
        with open(path, "r+b") as handle:
            data = handle.read()
            self.assertGreater(data.index(b'"Abc"'), len(data) - 4096)
            handle.seek(0)
            handle.write(data.replace(b'"Abc"', b'"Xyz"'))
        self.append(path, self.publish(URL2, when="2026-10-02T00:00:00.000Z"))
        calls, patch = self.scans()
        with patch:
            result = self.collect()
        self.assertEqual(calls, [(os.path.basename(path), 0)])
        self.assertEqual(sorted(item.title for item in result[0]), ["Title", "Xyz"])
        self.assertEqual(self.check(), result)

    def test_c8b_same_size_rewrite_right_after_cache(self):
        """缓存后马上等长改写（修改时间可能落在同一时钟刻度）：不能凭大小和修改时间判没变。"""
        path = self.session(self.dir_a, self.publish(URL1, title="Abc"))
        self.collect()
        stat = os.stat(path)
        with open(path, "r+b") as handle:
            data = handle.read()
            handle.seek(0)
            handle.write(data.replace(b'"Abc"', b'"Xyz"'))
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        self.assertEqual([item.title for item in self.collect()[0]], ["Xyz"])

    def test_c8c_record_id_fallback(self):
        """结果行没有 uuid 时 record_id 用 url|timestamp；缓存读回后仍能与副本合并。"""
        use, done, _ = self.publish(URL1).split("\n")
        record = json.loads(done)
        del record["uuid"]
        path = self.session(self.dir_a, use + "\n" + json.dumps(record) + "\n")
        self.collect()
        self.append(path, self.publish(URL2, when="2026-10-02T00:00:00.000Z"))
        self.assertEqual(self.urls(self.check()), [URL1, URL2])

    def test_c8d_lone_surrogate_in_description(self):
        """截断的 emoji 在会话里是孤立代理字符；写缓存不能让命令失败。"""
        use, done, _ = self.publish(URL1, description="bad \ud83d end").split("\n")
        self.session(self.dir_a, use + "\n")
        self.assertEqual(self.urls(self.collect()), [])
        self.assertTrue(os.path.exists(self.cache_path()))
        self.assertEqual(self.urls(self.collect()), [])

    def test_c9_rewritten_prefix_head(self):
        self.seed_log()
        path_a = self.session(self.dir_a, self.publish(URL1))
        self.ok("handoff", "b", "--from", "a", "--session", SID, cwd=self.project)
        os.unlink(path_a)
        self.collect()
        path_b = os.path.join(self.project_dir(self.dir_b), SID + ".jsonl")
        with open(path_b, "r+b") as handle:
            data = handle.read()
            handle.seek(0)
            handle.write(data.replace(b"/tmp/x.html", b"/tmp/y.html", 1))
        self.assertEqual(self.check()[0][0].ownership, artifacts.OWNERSHIP_UNCERTAIN)

    def test_c9b_rewritten_prefix_middle(self):
        """改写落在开头 4 KB 之后、交接复制的范围内、又不碰末尾 4 KB：走增量，靠重算前缀判出来。"""
        self.seed_log()
        pad = json.dumps({"type": "x", "pad": "a" * 12000}) + "\n"
        path_a = self.session(self.dir_a, pad + self.publish(URL1))
        self.ok("handoff", "b", "--from", "a", "--session", SID, cwd=self.project)
        os.unlink(path_a)
        self.assertEqual(self.collect()[0][0].ownership, artifacts.OWNERSHIP_RECORDED)
        path_b = os.path.join(self.project_dir(self.dir_b), SID + ".jsonl")
        with open(path_b, "r+b") as handle:
            handle.seek(5000)
            handle.write(b"b")
        self.append(path_b, self.publish(URL2, when="2026-10-02T00:00:00.000Z"))
        calls, patch = self.scans()
        with patch:
            result = self.collect()
        self.assertEqual(len(calls), 1)
        self.assertGreater(calls[0][1], 0)
        owners = {item.url: item.ownership for item in result[0]}
        self.assertEqual(owners[URL1], artifacts.OWNERSHIP_UNCERTAIN)
        self.assertEqual(self.check(), result)

    def test_c10_new_handoff_after_cache(self):
        self.seed_log()
        self.session(self.dir_a, self.publish(URL1))
        self.collect()
        self.ok("handoff", "b", "--from", "a", "--session", SID, cwd=self.project)
        item = self.check()[0][0]
        self.assertEqual((item.accounts, item.ownership), (["a"], artifacts.OWNERSHIP_RECORDED))

    def test_c11_unreadable_after_cache(self):
        path = self.session(self.dir_a, self.publish(URL1))
        self.age(path)
        self.collect()
        real_open = open

        def fake_open(name, *args, **kwargs):
            if name == path:
                raise PermissionError(name)
            return real_open(name, *args, **kwargs)
        with mock.patch("builtins.open", side_effect=fake_open):
            found, skipped, _bad = self.collect()
        self.assertEqual(([item.url for item in found], skipped), ([], 1))
        with mock.patch("builtins.open", side_effect=fake_open):
            os.unlink(self.cache_path())
            self.assertEqual(self.collect(), (found, skipped, _bad))

    def test_c12_bad_cache_ignored_and_rewritten(self):
        self.session(self.dir_a, self.publish(URL1))
        os.makedirs(self.state, exist_ok=True)
        for content in ("not json", json.dumps({"v": 1, "tool": "0.0.0", "files": {}}),
                        json.dumps({"v": 99, "tool": artifacts.__version__, "files": {}}),
                        json.dumps({"v": 1, "tool": artifacts.__version__, "files": {"x": 1}})):
            with open(self.cache_path(), "w") as handle:
                handle.write(content)
            self.assertEqual(self.urls(self.collect()), [URL1])
            with open(self.cache_path()) as handle:
                data = json.load(handle)
            self.assertEqual((data["v"], data["tool"], len(data["files"])),
                             (artifacts.SCAN_CACHE_VERSION, artifacts.__version__, 1))

    def test_c12b_bad_entry_rescanned(self):
        # 两条发布：不带时区的时间要与另一条带时区的一起排序才会出错
        path = self.session(self.dir_a, self.publish(URL1), self.publish(URL2, when="2026-10-02T00:00:00.000Z"))
        expected = self.collect()
        with open(self.cache_path()) as handle:
            good = json.load(handle)
        empty = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"

        def naive(entry):
            entry["publishes"][0][5] = "2026-10-01T00:00:00"

        def negative_end(entry):
            entry.update(end=-5, head=empty, tail=empty)
        for spoil in (lambda entry: entry.update(publishes=[["bad"]]), naive, negative_end):
            data = json.loads(json.dumps(good))
            spoil(data["files"][path])
            with open(self.cache_path(), "w") as handle:
                json.dump(data, handle)
            self.assertEqual(self.collect(), expected)

    def test_c12c_deeply_nested_cache(self):
        self.session(self.dir_a, self.publish(URL1))
        os.makedirs(self.state, exist_ok=True)
        with open(self.cache_path(), "w") as handle:
            handle.write("[" * 100000 + "]" * 100000)
        self.assertEqual(self.urls(self.collect()), [URL1])

    def test_c13_cache_write_failure(self):
        self.session(self.dir_a, self.publish(URL1))
        with mock.patch.object(artifacts.fsutil, "atomic_write", side_effect=OSError("read-only")):
            self.assertEqual(self.urls(self.collect()), [URL1])
        self.assertFalse(os.path.exists(self.cache_path()))

    def test_c14_deleted_session_dropped(self):
        path = self.session(self.dir_a, self.publish(URL1))
        self.collect()
        os.unlink(path)
        self.assertEqual(self.urls(self.collect()), [])
        with open(self.cache_path()) as handle:
            self.assertEqual(json.load(handle)["files"], {})

    @unittest.skipIf(sys.platform == "win32", "Windows 没有这套权限位")
    def test_c15_cache_mode(self):
        self.session(self.dir_a, self.publish(URL1))
        self.collect()
        self.assertEqual(os.stat(self.cache_path()).st_mode & 0o777, 0o600)

    def test_c16_cli_output_same_with_cache(self):
        self.session(self.dir_a, self.publish(URL1), self.publish(URL2, when="2026-10-02T00:00:00.000Z"))
        first = self.ok("artifacts", "--json", "--limit", "0").out
        self.assertTrue(os.path.exists(self.cache_path()))
        self.assertEqual(self.ok("artifacts", "--json", "--limit", "0").out, first)
