#!/usr/bin/env python3
"""Update an initialized project to the current Goal Framework version."""

from __future__ import annotations

import argparse
from pathlib import Path

from goal_framework import (
    TEMPLATES,
    V2_FILES,
    checked_target,
    copy_template,
    ensure_python_bytecode_gitignore,
    framework_version,
    merge_agents_section,
    migrations,
    project_layout,
    read_state,
    status,
    sync_project_skills,
    version_key,
    write_state,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Update an initialized Goal Framework project."
    )
    parser.add_argument("--project-path", "-p", default=".")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--to-v2",
        action="store_true",
        help="从旧布局显式切换到 .goal，保留旧文档与目标",
    )
    parser.add_argument(
        "--yes", action="store_true", help="Apply updates without confirmation."
    )
    return parser.parse_args()


def releases_between(current: str, latest: str) -> list[dict]:
    return [
        release
        for release in migrations()
        if version_key(current) < version_key(release["version"]) <= version_key(latest)
    ]


def print_migration_plan(releases: list[dict], layout: str) -> None:
    print("\n将应用以下框架变更：")
    for release in releases:
        print(f"\n{release['version']}")
        for change in release["changes"]:
            print(f"  - {change}")
        for action in release.get("manualActions", []):
            print(f"  - 需要留意：{action}")
    template = "、goals/GOAL-TEMPLATE.md" if layout == "legacy" else ""
    print(
        f"\n更新后布局为 {layout}。自动更新：AGENTS.md 的受管区块{template}、"
        "项目级 skill、.gitignore 与 .goal-framework.json。"
    )
    print(
        "以下已有文件原样保留：.goal/*、docs/PROJECT.md、docs/CURRENT.md、docs/technical-plans/*、"
        "goals/active/*、goals/archive/*。"
    )


def layout_targets(project: Path) -> dict[Path, bytes]:
    """Validate before prompting and again before applying a layout switch."""
    if checked_target(project, ".goal-framework.lock").exists():
        raise ValueError("项目有正在执行的目标操作，请稍后再切换布局。")
    targets = [checked_target(project, path) for path in V2_FILES]
    for target in targets:
        if target.exists():
            raise ValueError(f"拒绝覆盖已有文件：{target}")
    source = checked_target(project, "docs/PROJECT.md")
    project_doc = source if source.is_file() else TEMPLATES / V2_FILES[0]
    work = (TEMPLATES / V2_FILES[1]).read_text(encoding="utf-8-sig").encode("utf-8")
    return {targets[0]: project_doc.read_bytes(), targets[1]: work}


def main() -> int:
    args = parse_args()
    project = Path(args.project_path).expanduser().resolve()
    if not project.is_dir():
        raise SystemExit(f"项目目录不存在：{project}")
    state = read_state(project)
    if not state:
        raise SystemExit("未发现 .goal-framework.json。请先运行 goal-init。")
    layout = project_layout(state)
    current = state.get("version")
    latest = framework_version()
    if not current:
        raise SystemExit(".goal-framework.json 缺少 version。")
    if version_key(current) > version_key(latest):
        raise SystemExit(f"项目版本 {current} 高于当前框架 {latest}，已停止。")
    if args.to_v2:
        if layout != "legacy":
            raise ValueError("项目已使用 v2 布局，无需切换。")
        layout_targets(project)
        layout = "v2"
        status(
            "将切换到 v2 布局。新建 .goal/WORK.md，如有 docs/PROJECT.md 则原样复制"
            "至 .goal/PROJECT.md，否则使用模板。所有旧文档与目标原地保留。"
        )
    if current == latest and not args.to_v2:
        status(f"项目已是最新版本 {latest}。")
        sync_project_skills(project, args.dry_run)
        ensure_python_bytecode_gitignore(project, args.dry_run)
        if not args.dry_run:
            write_state(project, layout)
        return 0

    releases = releases_between(current, latest)
    if current != latest:
        status(f"检测到框架升级：{current} → {latest}")
        print_migration_plan(releases, layout)
    if args.dry_run:
        sync_project_skills(project, dry_run=True)
        status("预览完成，未写入任何文件。")
        return 0
    if not args.yes:
        answer = input("输入 1 应用更新，其他任意输入取消：").strip()
        if answer != "1":
            status("已取消。")
            return 0

    sync_project_skills(project, dry_run=False)
    ensure_python_bytecode_gitignore(project, dry_run=False)
    created: list[Path] = []
    try:
        if args.to_v2:
            for target, data in layout_targets(project).items():
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open("xb") as handle:
                    created.append(target)
                    handle.write(data)
        if layout == "legacy":
            copy_template(project, "goals/GOAL-TEMPLATE.md", force=True, dry_run=False)
        merge_agents_section(project, dry_run=False, layout=layout)
        write_state(project, layout)
    except (OSError, ValueError):
        for target in created:
            target.unlink(missing_ok=True)
        raise
    if args.to_v2:
        status(
            "未自动迁移活跃目标。请让 Agent 对照 docs/CURRENT.md、goals/active/、"
            "旧技术方案和当前实现，经确认后用 replan 导入当前工作。"
        )
    status(f"已更新到 {latest}。请根据上方“需要留意”项目决定是否手动调整项目文档。")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError) as exc:
        raise SystemExit(str(exc))
