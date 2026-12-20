from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

FRAMEWORK_ROOT = Path(__file__).resolve().parents[1]
INIT_COMMAND = FRAMEWORK_ROOT / "bin" / "goal-init.py"
UPDATE_COMMAND = FRAMEWORK_ROOT / "bin" / "goal-update.py"
SOURCE_SKILL = FRAMEWORK_ROOT / "skills" / "goal-framework-operator"
INSTALLED_SKILL = Path(".agents") / "skills" / "goal-framework-operator"
FRAMEWORK_VERSION = (FRAMEWORK_ROOT / "VERSION").read_text(encoding="utf-8").strip()


def source_runtime_files() -> set[str]:
    files: set[str] = set()
    for path in SOURCE_SKILL.rglob("*"):
        if not path.is_file():
            continue
        relative = path.relative_to(SOURCE_SKILL)
        if (
            "tests" in relative.parts
            or "__pycache__" in relative.parts
            or path.suffix.lower() in {".pyc", ".pyo"}
            or path.name.endswith("$py.class")
        ):
            continue
        files.add(relative.as_posix())
    return files


class SkillInstallationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.project = Path(self.temporary.name)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def run_python(
        self, script: Path, *arguments: str
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(script), *arguments],
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )

    def initialize(self, *, legacy: bool = True) -> subprocess.CompletedProcess[str]:
        result = self.run_python(
            INIT_COMMAND,
            "--project-path",
            str(self.project),
            "--agent",
            "manual",
            "--skip-native-init",
            "--no-agent-prompt",
            *(["--legacy"] if legacy else []),
        )
        self.assertEqual(0, result.returncode, result.stderr + result.stdout)
        return result

    def state(self) -> dict:
        return json.loads((self.project / ".goal-framework.json").read_text("utf-8"))

    def test_default_v2_only_installs_short_entry_and_empty_work(self) -> None:
        self.initialize(legacy=False)
        self.assertEqual(self.state()["layout"], "v2")
        self.assertEqual(self.state()["version"], FRAMEWORK_VERSION)
        self.assertEqual(source_runtime_files(), self.installed_files())
        goal = self.project / ".goal"
        self.assertEqual({"PROJECT.md", "WORK.md"}, {p.name for p in goal.iterdir()})
        self.assertEqual(
            (goal / "WORK.md").read_bytes(),
            "# 当前工作\n\n暂无活跃工作。\n".encode(),
        )
        self.assertFalse((self.project / "docs").exists())
        self.assertFalse((self.project / "goals").exists())
        agents = (self.project / "AGENTS.md").read_text("utf-8")
        self.assertIn(".goal/PROJECT.md", agents)
        self.assertIn(".goal/WORK.md", agents)
        self.assertIn("replan", agents)
        self.assertNotIn("docs/CURRENT.md", agents)

    def test_v2_repeat_init_and_update_preserve_work_and_plans(self) -> None:
        self.initialize(legacy=False)
        goal = self.project / ".goal"
        (goal / "plans").mkdir()
        files = [goal / name for name in ("PROJECT.md", "WORK.md", "plans/demo.md")]
        for path in files:
            path.write_bytes(f"# {path.name}\r\n用户内容\r\n".encode())
        before = {p: p.read_bytes() for p in files}
        repeated = self.run_python(
            INIT_COMMAND, "-p", str(self.project), "--agent", "manual", "--force"
        )
        self.assertEqual(0, repeated.returncode, repeated.stderr)
        self.assertNotIn("init-prompt.md", repeated.stdout)
        changed = self.run_python(
            INIT_COMMAND, "-p", str(self.project), "--agent", "manual", "--legacy"
        )
        self.assertNotEqual(0, changed.returncode)
        state = self.state()
        state["version"] = "1.4.4"
        state_path = self.project / ".goal-framework.json"
        state_path.write_text(json.dumps(state), encoding="utf-8")
        dry = self.run_python(UPDATE_COMMAND, "-p", str(self.project), "--dry-run")
        self.assertEqual(0, dry.returncode, dry.stderr)
        self.assertEqual(state, self.state())
        result = self.run_python(UPDATE_COMMAND, "-p", str(self.project), "--yes")
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual("v2", self.state()["layout"])
        self.assertEqual(FRAMEWORK_VERSION, self.state()["version"])
        self.assertFalse((self.project / "goals").exists())
        self.assertFalse((self.project / "docs").exists())
        self.assertEqual(before, {p: p.read_bytes() for p in files})
        self.assertIn(".goal/WORK.md", (self.project / "AGENTS.md").read_text("utf-8"))

    def test_fresh_init_does_not_overwrite_preexisting_work(self) -> None:
        goal = self.project / ".goal"
        goal.mkdir()
        existing = goal / "WORK.md"
        existing.write_bytes(b"preexisting\n")
        self.initialize(legacy=False)
        self.assertEqual(existing.read_bytes(), b"preexisting\n")

    def test_init_rejects_linked_goal_directory_before_writing(self) -> None:
        with tempfile.TemporaryDirectory() as target:
            link = self.project / ".goal"
            try:
                link.symlink_to(target, target_is_directory=True)
            except OSError as exc:
                if sys.platform != "win32":
                    self.skipTest(f"无法创建目录链接：{exc}")
                # A junction works even without Windows symlink privileges.
                import _winapi

                try:
                    _winapi.CreateJunction(target, str(link))
                except PermissionError as junction_error:
                    self.skipTest(f"无法创建目录联接：{junction_error}")
            result = self.run_python(
                INIT_COMMAND, "-p", str(self.project), "--agent", "manual"
            )
            self.assertNotEqual(0, result.returncode)
            self.assertIn("拒绝写入链接路径", result.stderr)
            self.assertEqual([], list(Path(target).iterdir()))
            self.assertFalse((self.project / ".goal-framework.json").exists())

    def test_unmarked_layout_keeps_legacy_on_repeat_init(self) -> None:
        self.initialize()
        state = self.state()
        state.pop("layout")
        state["version"] = "1.4.4"
        (self.project / ".goal-framework.json").write_text(json.dumps(state), "utf-8")
        self.initialize(legacy=False)
        self.assertEqual("legacy", self.state()["layout"])
        self.assertFalse((self.project / ".goal").exists())
        self.assert_current_instructions_installed()

    def test_explicit_switch_from_unmarked_legacy_preserves_old_files(self) -> None:
        self.initialize()
        state = self.state()
        state.pop("layout")
        state["version"] = "1.4.4"
        (self.project / ".goal-framework.json").write_text(json.dumps(state), "utf-8")
        documents = (
            "docs/PROJECT.md",
            "docs/CURRENT.md",
            "docs/technical-plans/original.md",
            "goals/GOAL-TEMPLATE.md",
            "goals/active/partly-done.md",
            "goals/archive/previous.md",
        )
        before = {}
        for name in documents:
            path = self.project / name
            path.parent.mkdir(exist_ok=True)
            before[path] = f"\ufeff# 原始材料 {name}\r\n".encode()
            path.write_bytes(before[path])
        result = self.run_python(
            UPDATE_COMMAND, "-p", str(self.project), "--to-v2", "--yes"
        )
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertIn("未自动迁移活跃目标", result.stdout)
        self.assertIn("replan", result.stdout)
        self.assertEqual("v2", self.state()["layout"])
        self.assertEqual(before, {p: p.read_bytes() for p in before})
        self.assertEqual(
            (self.project / ".goal/PROJECT.md").read_bytes(),
            before[self.project / "docs/PROJECT.md"],
        )
        self.assertEqual(
            (self.project / ".goal/WORK.md").read_bytes(),
            "# 当前工作\n\n暂无活跃工作。\n".encode(),
        )
        self.assertIn(".goal/WORK.md", (self.project / "AGENTS.md").read_text("utf-8"))

    def test_same_version_switch_requires_confirmation_and_dry_run_is_read_only(self) -> None:
        self.initialize()
        command = [str(UPDATE_COMMAND), "-p", str(self.project), "--to-v2"]

        def snapshot() -> dict[Path, bytes]:
            return {p: p.read_bytes() for p in self.project.rglob("*") if p.is_file()}

        before = snapshot()
        dry = self.run_python(UPDATE_COMMAND, *command[1:], "--dry-run")
        self.assertEqual(0, dry.returncode, dry.stderr)
        self.assertIn("预览完成", dry.stdout)
        self.assertEqual(before, snapshot())
        cancelled = subprocess.run(
            [sys.executable, *command], input="0\n", encoding="utf-8", capture_output=True
        )
        self.assertEqual(0, cancelled.returncode, cancelled.stderr)
        self.assertIn("已取消", cancelled.stdout)
        self.assertEqual(before, snapshot())
        self.assertFalse((self.project / ".goal").exists())
        result = self.run_python(UPDATE_COMMAND, *command[1:], "--yes")
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertEqual("v2", self.state()["layout"])

    def test_layout_switch_refuses_collision_before_other_changes(self) -> None:
        self.initialize()
        directory = self.project / ".goal"
        directory.mkdir()
        for name in ("PROJECT.md", "WORK.md"):
            with self.subTest(name=name):
                conflict = directory / name
                conflict.write_bytes(b"existing content")
                result = self.run_python(
                    UPDATE_COMMAND, "-p", str(self.project), "--to-v2", "--yes"
                )
                self.assertNotEqual(0, result.returncode)
                self.assertIn("拒绝覆盖", result.stderr)
                self.assertEqual("legacy", self.state()["layout"])
                self.assertEqual([conflict], list(directory.iterdir()))
                self.assertEqual(b"existing content", conflict.read_bytes())
                conflict.unlink()

    def installed_files(self) -> set[str]:
        root = self.project / INSTALLED_SKILL
        return {
            path.relative_to(root).as_posix()
            for path in root.rglob("*")
            if path.is_file()
        }

    def test_init_installs_only_runtime_skill_files_and_records_them(self) -> None:
        result = self.initialize()
        self.assertIn("安装项目 skill", result.stdout)
        self.assertEqual(source_runtime_files(), self.installed_files())
        self.assertNotIn("tests/test_goal_framework.py", self.installed_files())
        self.assertFalse(
            any(path.endswith((".pyc", ".pyo")) for path in self.installed_files())
        )

        state = json.loads(
            (self.project / ".goal-framework.json").read_text(encoding="utf-8")
        )
        installed_state = state["skills"]["goal-framework-operator"]
        self.assertEqual(FRAMEWORK_VERSION, installed_state["version"])
        self.assertEqual(source_runtime_files(), set(installed_state["files"]))

        installed_command = (
            self.project / INSTALLED_SKILL / "scripts" / "goal-framework"
        )
        doctor = self.run_python(
            installed_command, "--project", str(self.project), "doctor", "--strict"
        )
        self.assertEqual(0, doctor.returncode, doctor.stderr + doctor.stdout)
        self.assertIn("检查通过", doctor.stdout)
        self.assertFalse((self.project / "docs" / "technical-plans").exists())
        agents = (self.project / "AGENTS.md").read_text(encoding="utf-8")
        self.assertIn("## 技术方案留档", agents)
        self.assertIn("docs/technical-plans/<name>.md", agents)
        self.assertIn("普通的方案讨论、评审或头脑风暴不代表用户授权写文件", agents)
        self.assert_current_instructions_installed()

        gitignore_rules = (self.project / ".gitignore").read_text(
            encoding="utf-8"
        ).splitlines()
        self.assertIn("__pycache__/", gitignore_rules)
        self.assertIn("*.pyc", gitignore_rules)
        self.assertIn("*.pyo", gitignore_rules)

    def test_init_merges_missing_bytecode_rules_into_existing_gitignore(self) -> None:
        gitignore_path = self.project / ".gitignore"
        gitignore_path.write_text("node_modules/\n*.pyc\n", encoding="utf-8")

        self.initialize()
        updated = gitignore_path.read_text(encoding="utf-8")
        self.assertIn("node_modules/\n", updated)
        self.assertEqual(1, updated.splitlines().count("*.pyc"))
        self.assertIn("__pycache__/", updated.splitlines())
        self.assertIn("*.pyo", updated.splitlines())

        self.initialize()
        self.assertEqual(updated, gitignore_path.read_text(encoding="utf-8"))

    def test_init_dry_run_does_not_create_project_files(self) -> None:
        result = self.run_python(
            INIT_COMMAND,
            "--project-path",
            str(self.project),
            "--agent",
            "manual",
            "--skip-native-init",
            "--no-agent-prompt",
            "--dry-run",
        )
        self.assertEqual(0, result.returncode, result.stderr + result.stdout)
        self.assertIn("安装项目 skill", result.stdout)
        self.assertEqual([], list(self.project.iterdir()))

    def test_latest_update_repairs_managed_files_and_preserves_custom_files(
        self,
    ) -> None:
        self.initialize()
        target = self.project / INSTALLED_SKILL
        managed = target / "SKILL.md"
        managed.write_text("modified\n", encoding="utf-8")
        custom = target / "notes.local.md"
        custom.write_text("keep me\n", encoding="utf-8")
        stale = target / "scripts" / "legacy.py"
        stale.write_text("old\n", encoding="utf-8")
        cache = target / "scripts" / "__pycache__" / "local.cpython-312.pyc"
        cache.parent.mkdir()
        cache.write_bytes(b"user cache")

        state_path = self.project / ".goal-framework.json"
        state = json.loads(state_path.read_text(encoding="utf-8"))
        state["skills"]["goal-framework-operator"]["files"].append("scripts/legacy.py")
        state["skills"]["goal-framework-operator"]["files"].append(
            "scripts/__pycache__/local.cpython-312.pyc"
        )
        state_path.write_text(
            json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

        result = self.run_python(
            UPDATE_COMMAND, "--project-path", str(self.project), "--yes"
        )
        self.assertEqual(0, result.returncode, result.stderr + result.stdout)
        self.assertIn("项目已是最新版本", result.stdout)
        self.assertEqual((SOURCE_SKILL / "SKILL.md").read_bytes(), managed.read_bytes())
        self.assertEqual("keep me\n", custom.read_text(encoding="utf-8"))
        self.assertFalse(stale.exists())
        self.assertEqual(b"user cache", cache.read_bytes())

        state = json.loads(state_path.read_text(encoding="utf-8"))
        files = set(state["skills"]["goal-framework-operator"]["files"])
        self.assertEqual(source_runtime_files(), files)
        self.assertFalse(any(path.endswith((".pyc", ".pyo")) for path in files))

    def test_update_adds_bytecode_rules_for_existing_project(self) -> None:
        self.initialize()
        gitignore_path = self.project / ".gitignore"
        gitignore_path.unlink()

        state_path = self.project / ".goal-framework.json"
        state = json.loads(state_path.read_text(encoding="utf-8"))
        state["version"] = "1.4.1"
        state_path.write_text(
            json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

        result = self.run_python(
            UPDATE_COMMAND, "--project-path", str(self.project), "--yes"
        )
        self.assertEqual(0, result.returncode, result.stderr + result.stdout)
        self.assertIn(f"1.4.1 → {FRAMEWORK_VERSION}", result.stdout)
        self.assertIn("1.4.2", result.stdout)
        self.assertIn("1.4.3", result.stdout)
        self.assertIn("__pycache__/", gitignore_path.read_text(encoding="utf-8"))

    def test_repository_gitignore_covers_python_bytecode(self) -> None:
        rules = (
            (FRAMEWORK_ROOT.parent / ".gitignore")
            .read_text(encoding="utf-8")
            .splitlines()
        )
        self.assertIn("__pycache__/", rules)
        self.assertIn("*.pyc", rules)
        self.assertIn("*.pyo", rules)

    def test_update_from_1_2_installs_skill_without_touching_project_state_docs(
        self,
    ) -> None:
        self.initialize()
        target = self.project / INSTALLED_SKILL
        for path in sorted(target.rglob("*"), reverse=True):
            if path.is_file():
                path.unlink()
            elif path.is_dir():
                path.rmdir()
        target.rmdir()

        state_path = self.project / ".goal-framework.json"
        state = json.loads(state_path.read_text(encoding="utf-8"))
        state["version"] = "1.2.0"
        state.pop("skills")
        state_path.write_text(
            json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        current_path = self.project / "docs" / "CURRENT.md"
        current = (
            current_path.read_text(encoding="utf-8") + "\n<!-- keep-project-state -->\n"
        )
        current_path.write_text(current, encoding="utf-8")
        plan_path = self.project / "docs" / "technical-plans" / "preserved.md"
        plan_path.parent.mkdir(parents=True)
        plan_path.write_text("user-owned technical plan\n", encoding="utf-8")
        active_path = self.project / "goals" / "active" / "2026-01-01-existing.md"
        active_path.write_text("user-owned goal\n", encoding="utf-8")

        result = self.run_python(
            UPDATE_COMMAND, "--project-path", str(self.project), "--yes"
        )
        self.assertEqual(0, result.returncode, result.stderr + result.stdout)
        self.assertIn(f"1.2.0 → {FRAMEWORK_VERSION}", result.stdout)
        self.assertEqual(source_runtime_files(), self.installed_files())
        self.assertIn("keep-project-state", current_path.read_text(encoding="utf-8"))
        self.assertEqual(
            "user-owned technical plan\n", plan_path.read_text(encoding="utf-8")
        )
        self.assertEqual("user-owned goal\n", active_path.read_text(encoding="utf-8"))
        state = json.loads(state_path.read_text(encoding="utf-8"))
        self.assertEqual(FRAMEWORK_VERSION, state["version"])

    def assert_current_instructions_installed(self) -> None:
        agents = (self.project / "AGENTS.md").read_text(encoding="utf-8")
        managed = agents.split("<!-- GOAL-FRAMEWORK:START -->", 1)[1].split(
            "<!-- GOAL-FRAMEWORK:END -->", 1
        )[0].strip()
        self.assertEqual(
            (FRAMEWORK_ROOT / "templates" / "goal-framework-agents-section.md")
            .read_text(encoding="utf-8").strip(),
            managed,
        )
        self.assertEqual(
            (SOURCE_SKILL / "SKILL.md").read_bytes(),
            (self.project / INSTALLED_SKILL / "SKILL.md").read_bytes(),
        )
        self.assertEqual(
            (FRAMEWORK_ROOT / "templates" / "goals" / "GOAL-TEMPLATE.md").read_bytes(),
            (self.project / "goals" / "GOAL-TEMPLATE.md").read_bytes(),
        )

    def test_update_from_1_4_3_installs_current_rules_without_touching_user_content(
        self,
    ) -> None:
        self.initialize()
        state_path = self.project / ".goal-framework.json"
        state = json.loads(state_path.read_text(encoding="utf-8"))
        state["version"] = "1.4.3"
        state.pop("layout")
        state["skills"]["goal-framework-operator"]["version"] = "1.4.3"
        state_path.write_text(
            json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )

        agents_path = self.project / "AGENTS.md"
        agents_path.write_text(
            """# 项目 Agent 说明

<!-- GOAL-FRAMEWORK:START -->
# Goal Framework 1.4.3 rules

- 技术方案仅在用户明确要求留档时创建。
<!-- GOAL-FRAMEWORK:END -->

## 自定义规则
保留这条项目规则。
""",
            encoding="utf-8",
        )
        plan_path = self.project / "docs" / "technical-plans" / "preserved.md"
        plan_path.parent.mkdir(parents=True)
        plan_path.write_text("keep this plan unchanged\n", encoding="utf-8")
        current_path = self.project / "docs" / "CURRENT.md"
        current_before = current_path.read_bytes()
        preserved = {current_path: current_before}
        project_path = self.project / "docs" / "PROJECT.md"
        preserved[project_path] = project_path.read_bytes()
        preserved[plan_path] = plan_path.read_bytes()
        for relative in (
            "goals/active/2026-09-01-existing.md",
            "goals/archive/2026-09-02-archived.md",
            ".agents/skills/goal-framework-operator/notes.local.md",
        ):
            path = self.project / relative
            path.write_text("用户内容保持不变\n", encoding="utf-8")
            preserved[path] = path.read_bytes()
        (self.project / INSTALLED_SKILL / "SKILL.md").write_text(
            "old skill instructions\n", encoding="utf-8"
        )

        result = self.run_python(
            UPDATE_COMMAND, "--project-path", str(self.project), "--yes"
        )
        self.assertEqual(0, result.returncode, result.stderr + result.stdout)
        self.assertIn(f"1.4.3 → {FRAMEWORK_VERSION}", result.stdout)
        self.assert_current_instructions_installed()
        for path, content in preserved.items():
            with self.subTest(path=path):
                self.assertEqual(content, path.read_bytes())

        agents = agents_path.read_text(encoding="utf-8")
        self.assertTrue(agents.startswith("# 项目 Agent 说明\n"))
        self.assertIn("## 自定义规则\n保留这条项目规则。", agents)
        self.assertIn("## 技术方案留档", agents)
        self.assertIn("docs/technical-plans/<name>.md", agents)
        self.assertIn("运行 `goal-framework doctor`", agents)
        installed_skill = (
            self.project / INSTALLED_SKILL / "SKILL.md"
        ).read_text(encoding="utf-8")
        self.assertIn("references/legacy.md", installed_skill)
        legacy = self.project / INSTALLED_SKILL / "references" / "legacy.md"
        self.assertIn("## Technical plan persistence", legacy.read_text("utf-8"))
        self.assertEqual("legacy", self.state()["layout"])
        self.assertFalse((self.project / ".goal").exists())
        self.assertEqual(
            "keep this plan unchanged\n", plan_path.read_text(encoding="utf-8")
        )
        self.assertEqual(current_before, current_path.read_bytes())
        state = json.loads(state_path.read_text(encoding="utf-8"))
        self.assertEqual(FRAMEWORK_VERSION, state["version"])
        self.assertEqual(
            FRAMEWORK_VERSION, state["skills"]["goal-framework-operator"]["version"]
        )


if __name__ == "__main__":
    unittest.main()
