"""Goal 2.0 workspace invariants, exercised through the installed CLI contract."""

from __future__ import annotations

import contextlib
import importlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
core = importlib.import_module("goal_framework")


class WorkspaceTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "project"
        self.goal = self.root / ".goal"
        self.goal.mkdir(parents=True)
        self.plan = self.goal / "plans/tracker.md"
        self.work = self.goal / "WORK.md"
        self.archive = self.goal / "archive/tracker"
        (self.root / ".goal-framework.json").write_text(
            '{"version":"2.0.0","layout":"v2"}', encoding="utf-8"
        )
        (self.root / "AGENTS.md").write_text(
            f"{core.model.START_MARKER}\n# Goal Framework\n{core.model.END_MARKER}\n",
            encoding="utf-8",
        )
        (self.goal / "PROJECT.md").write_text("# 离线计时\n", encoding="utf-8")
        self.work.write_text("# 当前工作\n\n暂无活跃工作。\n", encoding="utf-8")

    def cli(self, *args: str, reject: bool = False) -> str:
        output, error = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(error):
            code = core.main(["--project", str(self.root), *args])
        self.assertEqual(reject, code != 0, (args, output.getvalue(), error.getvalue()))
        return output.getvalue()

    def resume(self) -> dict:
        return json.loads(self.cli("resume", "--json"))

    def snapshot(self) -> dict[Path, bytes]:
        return {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}

    def draft(self, *items: dict, slug: str = "tracker") -> str:
        current = self.resume()
        draft = {
            "base": current["base"],
            "slug": slug,
            "goal": "本地跟踪工时",
            "plan": f"# 方案 V{current['revision'] + 1}\n\n离线运行。\n",
            "items": items,
            "note": "已核对当前实现",
            "next": "运行计时测试",
        }
        path = self.root.parent / "draft.json"
        path.write_text(json.dumps(draft, ensure_ascii=False), encoding="utf-8")
        return str(path)

    def start(self, *ids: str) -> None:
        draft = self.draft(*({"id": i, "text": f"验收 {i}", "action": "add"} for i in ids))
        self.cli("replan", draft, "--apply")

    def verify(self, item: str) -> None:
        self.cli("record", item, "--base", self.resume()["base"], "--evidence", f"pass-{item}")

    def test_preview_and_resume_do_not_write(self) -> None:
        initial = self.snapshot()
        draft = self.draft({"id": "db", "text": "SQLite 存储", "action": "add"})
        first = self.cli("replan", draft)
        self.assertTrue(first.strip())
        self.assertEqual(first, self.cli("replan", draft))
        self.assertEqual(0, self.resume()["revision"])
        self.assertEqual(initial, self.snapshot())

    def test_replan_preserves_only_valid_evidence_then_archives(self) -> None:
        self.start("db", "timer", "history", "csv")
        for key in ("db", "timer", "history"):
            self.verify(key)
        old_plan = self.plan.read_text(encoding="utf-8")
        old_work = self.work.read_text(encoding="utf-8").replace(
            "](plans/tracker.md)", "](PLAN.md)", 1
        )
        draft = self.draft(
            {"id": "history", "action": "recheck", "text": "验收 history"},
            {"id": "csv", "action": "drop"},
            {"id": "timer", "action": "change", "text": "多任务计时"},
            {"id": "excel", "action": "add", "text": "Excel 导出"},
            {"id": "db", "action": "keep", "text": "验收 db"},
        )
        self.cli("replan", draft, "--apply")
        state = self.resume()
        self.assertEqual(2, state["revision"])
        self.assertIn("V2", self.plan.read_text(encoding="utf-8"))
        for filename, expected in (("PLAN.md", old_plan), ("WORK.md", old_work)):
            actual = (self.archive / "v1" / filename).read_text(encoding="utf-8")
            self.assertEqual(expected, actual)
        items = {i["id"]: i for i in state["items"]}
        self.assertEqual(
            {"db": "done", "timer": "change", "history": "recheck", "excel": "todo"},
            {key: item["status"] for key, item in items.items()},
        )
        self.assertEqual("pass-db", items["db"]["evidence"])
        for key in ("timer", "history", "excel"):
            self.assertFalse(items[key]["evidence"])

        before = self.snapshot()
        self.cli("finish", "--base", state["base"], "--result", "未通过", reject=True)
        self.assertEqual(before, self.snapshot())
        for key in ("timer", "history", "excel"):
            self.verify(key)
        self.cli("finish", "--base", self.resume()["base"], "--result", "验证完成")
        self.assertTrue((self.archive / "v2/PLAN.md").is_file())
        archived = (self.archive / "v2/WORK.md").read_text(encoding="utf-8")
        self.assertIn("pass-db", archived)
        self.assertIn("](PLAN.md)", archived)
        self.assertIn("验证完成", archived)
        self.assertEqual(0, self.resume()["revision"])
        self.assertEqual([], self.resume()["items"])
        self.cli("doctor", "--strict")

    def test_unchanged_text_is_inherited_and_bom_is_normalized(self) -> None:
        self.start("timer", "db")
        self.verify("timer")
        self.verify("db")
        draft = Path(self.draft({"id": "db", "action": "keep"}, {"id": "timer", "action": "recheck"}))
        data = json.loads(draft.read_text(encoding="utf-8"))
        data["plan"] = "\ufeff# 方案 V2\r\n"
        draft.write_text(json.dumps(data), encoding="utf-8")
        self.cli("replan", str(draft), "--apply")
        db, timer = self.resume()["items"]
        self.assertEqual(("验收 db", "pass-db"), (db["text"], db["evidence"]))
        self.assertEqual(("验收 timer", "recheck", ""), (timer["text"], timer["status"], timer["evidence"]))
        self.assertEqual("# 方案 V2\n", self.plan.read_text(encoding="utf-8"))

    def test_rejects_ambiguous_item_transitions_without_writing(self) -> None:
        self.start("timer")
        keep = {"id": "timer", "text": "验收 timer", "action": "keep"}
        before = self.snapshot()
        for items in (
            [{"id": "other", "text": "新增要求", "action": "add"}],
            [keep, {"id": "unknown", "action": "drop"}],
            [keep, keep],
            [dict(keep, text="偷偷修改验收要求")],
            [dict(keep, evidence="未经验证")],
            [dict(keep, action="add")],
            [dict(keep, action="change")],
            [dict(keep, action="drop"), {"id": "new", "action": "add", "text": "新增"}],
        ):
            with self.subTest(items=items):
                self.cli("replan", self.draft(*items), "--apply", reject=True)
                self.assertEqual(before, self.snapshot())

    def test_intervening_note_invalidates_pending_draft_and_record(self) -> None:
        self.start("timer")
        token = self.resume()["base"]
        draft = self.draft({"id": "timer", "text": "支持并行", "action": "change"})
        self.cli("record", "--base", token, "--note", "已定位计时丢失", "--next", "复现")
        self.assertEqual("已定位计时丢失", self.resume()["note"])
        before = self.snapshot()
        self.cli("replan", draft, "--apply", reject=True)
        for key, base in (("timer", token), ("unknown", self.resume()["base"])):
            self.cli("record", key, "--base", base, "--evidence", "旧证据", reject=True)
        self.assertEqual(before, self.snapshot())

    def test_markdown_bullets_in_notes_are_not_parsed_as_items(self) -> None:
        self.start("timer")
        self.cli(
            "record", "--base", self.resume()["base"],
            "--note=- 已排除时区换算", "--next=- [ ] 对照本地记录",
        )
        state = self.resume()
        self.assertEqual("- 已排除时区换算", state["note"])
        self.assertEqual("- [ ] 对照本地记录", state["next"])
        self.assertEqual(["timer"], [item["id"] for item in state["items"]])

    def test_reopen_invalidates_one_item_and_blocks_completion(self) -> None:
        self.start("timer", "db")
        self.verify("timer")
        self.verify("db")
        self.cli("record", "timer", "--base", self.resume()["base"], "--reopen")
        state = self.resume()
        items = {item["id"]: item for item in state["items"]}
        self.assertEqual("recheck", items["timer"]["status"])
        self.assertFalse(items["timer"]["evidence"])
        self.assertEqual("pass-db", items["db"]["evidence"])
        self.cli("finish", "--base", state["base"], "--result", "完成", reject=True)

    def test_legacy_commands_cannot_write_to_an_active_workspace(self) -> None:
        self.start("timer")
        before = self.snapshot()
        self.cli("checkpoint", "tracker", "--done", "旧命令", reject=True)
        self.assertEqual(before, self.snapshot())

    def test_existing_archive_cannot_be_replaced(self) -> None:
        self.start("timer")
        self.verify("timer")
        snapshot = self.archive / "v1/PLAN.md"
        snapshot.parent.mkdir(parents=True)
        snapshot.write_text("# 用户的方案", encoding="utf-8")
        before = self.snapshot()
        self.cli("finish", "--base", self.resume()["base"], "--result", "完成", reject=True)
        self.assertEqual(before, self.snapshot())

    def test_plan_drift_cannot_be_silently_overwritten(self) -> None:
        self.start("timer")
        draft = self.draft({"id": "timer", "action": "change", "text": "并行计时"})
        self.plan.write_text("# 尚未合并的用户修改\n", encoding="utf-8")
        before = self.snapshot()
        self.cli("doctor", "--strict", reject=True)
        self.cli("replan", draft, "--apply", reject=True)
        self.assertEqual(before, self.snapshot())

    def test_replan_failure_restores_plan_work_and_history(self) -> None:
        self.start("timer")
        draft = self.draft({"id": "timer", "action": "change", "text": "并行计时"})
        before = self.snapshot()
        write = core.model.atomic_write

        def fail_after_write(path: Path, content: str) -> None:
            write(path, content)
            if path == self.work:
                raise OSError("模拟写入失败")

        with mock.patch.object(core.model, "atomic_write", side_effect=fail_after_write) as stub:
            self.cli("replan", draft, "--apply", reject=True)
        self.assertIn(self.work, [call.args[0] for call in stub.call_args_list])
        self.assertEqual(before, self.snapshot())
        self.cli("replan", draft, "--apply")
        self.assertEqual(2, self.resume()["revision"])

    def test_lock_rejects_writer_and_preserves_owner(self) -> None:
        draft = self.draft({"id": "db", "action": "add", "text": "存储"})
        (self.root / core.model.LOCK_FILE).write_text("other writer", encoding="utf-8")
        before = self.snapshot()
        self.cli("replan", draft, "--apply", reject=True)
        self.assertEqual(before, self.snapshot())

    def test_unsafe_slug_does_not_escape_plan_directory(self) -> None:
        before = self.snapshot()
        for slug in ("../other", "nested/plan", r"..\outside", "con"):
            with self.subTest(slug=slug):
                draft = self.draft({"id": "db", "action": "add", "text": "存储"}, slug=slug)
                self.cli("replan", draft, "--apply", reject=True)
                self.assertEqual(before, self.snapshot())

    def test_linked_plan_directory_cannot_write_outside_workspace(self) -> None:
        external = self.root.parent / "external"
        external.mkdir()
        try:
            if sys.platform == "win32":
                # Directory junctions do not require the Windows symlink privilege.
                from _winapi import CreateJunction

                CreateJunction(str(external), str(self.plan.parent))
            else:
                self.plan.parent.symlink_to(external, target_is_directory=True)
        except (ImportError, NotImplementedError, OSError) as exc:
            self.skipTest(f"无法创建目录链接：{exc}")
        draft = self.draft({"id": "db", "action": "add", "text": "存储"})
        original = self.work.read_bytes()
        self.cli("replan", draft, "--apply", reject=True)
        self.assertEqual(original, self.work.read_bytes())
        self.assertEqual([], list(external.iterdir()))


if __name__ == "__main__":
    unittest.main()
