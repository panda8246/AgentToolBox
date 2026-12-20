"""Goal 2.0: one active plan and a compact, human-readable reconciliation record."""
from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import re
import stat
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .model import (
    END_MARKER, LOCK_FILE, SLUG_RE, START_MARKER, STATE_FILE, FileTransaction,
    GoalFrameworkError, ProjectLock, read_text,
)

EMPTY = "# 当前工作\n\n暂无活跃工作。\n"
LABELS = {"todo": "待实施", "change": "待调整", "recheck": "待复核", "done": "已验证"}
ACTIONS = {"add": "新增", "keep": "保留", "change": "调整", "recheck": "重新验证", "drop": "取消"}
ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*")


def require(ok, message: str) -> None:
    if not ok:
        raise GoalFrameworkError(message)


def line(value, name: str) -> str:
    require(isinstance(value, str) and value.strip() and len(value.splitlines()) == 1
            and "\n" not in value and "\r" not in value and "\0" not in value,
            f"{name} 必须是非空单行文本。")
    return value.strip()


def document(text: str) -> str:
    """Same normalization as the transaction writer and read_text on all platforms."""
    return text.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n").rstrip() + "\n"


def fingerprint(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def safe(root: Path, relative: str) -> Path:
    path = root
    for name in Path(relative).parts:
        path /= name
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        require(not stat.S_ISLNK(info.st_mode)
                and not getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
                f"拒绝链接或重解析点：{path}")
    require(path.resolve().is_relative_to(root), "路径越出项目。")
    return path


def slug(value) -> str:
    require(isinstance(value, str) and SLUG_RE.fullmatch(value), "slug 必须为小写英文、数字及连字符。")
    require(not re.fullmatch(r"con|prn|aux|nul|com[0-9]|lpt[0-9]", value), "slug 为保留设备名。")
    return value


@dataclass
class Item:
    id: str
    text: str
    status: str = "todo"
    evidence: str = ""


@dataclass
class Work:
    slug: str = ""
    revision: int = 0
    goal: str = ""
    items: list[Item] = field(default_factory=list)
    note: str = ""
    next: str = ""
    retired: list[str] = field(default_factory=list)

    @property
    def plan_path(self) -> str:
        return f"plans/{self.slug}.md"

    def render(self, plan: str) -> str:
        if not self.revision:
            return EMPTY
        lines = [
            "# 当前工作", "", f"目标：{self.goal}",
            f"方案：[v{self.revision}]({self.plan_path})",
            f"<!-- plan-sha256: {fingerprint(plan)} -->",
            "", "## 验收与差距", "",
        ]
        for item in self.items:
            check = "x" if item.status == "done" else " "
            lines.append(f"- [{check}] {item.id} · {LABELS[item.status]} · {item.text}")
            if item.evidence:
                lines.append(f"  - 证据：{item.evidence}")
        if self.retired:
            lines += ["", "## 本版取消", "", *("- " + text for text in self.retired)]
        lines += ["", "## 工作断点", "", self.note, "", "## 下一步", "", self.next]
        return "\n".join(lines) + "\n"


def parse_work(text: str) -> Work:
    if text == EMPTY:
        return Work()
    header = re.match(r"# 当前工作\n\n目标：(.+)\n方案：\[v([1-9][0-9]{0,8})\]\(plans/([^/]+)\.md\)\n", text)
    require(header, "WORK.md 头部无效，请检查当前工作记录。")
    work = Work(slug(header[3]), int(header[2]), header[1])
    states = {v: k for k, v in LABELS.items()}
    seen = set()
    section, _, _ = text.partition("\n## 工作断点\n")
    for entry in section.splitlines():
        if entry.startswith(("- [ ] ", "- [x] ")):
            parts = entry[6:].split(" · ", 2)
            require(len(parts) == 3 and ID.fullmatch(parts[0]) and parts[0] not in seen
                    and parts[1] in states, "WORK.md 验收项无效或重复。")
            seen.add(parts[0])
            work.items.append(Item(parts[0], line(parts[2], "要求"), states[parts[1]]))
        elif entry.startswith("  - 证据："):
            require(work.items and work.items[-1].status == "done", "证据只能属于已验证项。")
            work.items[-1].evidence = line(entry.removeprefix("  - 证据："), "证据")
        elif entry.startswith("- "):
            work.retired.append(entry[2:])
    require(work.items and all(i.status != "done" or i.evidence for i in work.items),
            "WORK.md 缺少验收项或验证证据。")
    tail = re.search(r"\n## 工作断点\n\n(.+)\n\n## 下一步\n\n(.+)\n\Z", text)
    require(tail, "WORK.md 缺少断点或下一步。")
    work.note, work.next = tail.groups()
    return work


def load_work(root: Path) -> tuple[Work, str, str]:
    project = read_text(safe(root, ".goal/PROJECT.md"))
    text = read_text(safe(root, ".goal/WORK.md"))
    work = parse_work(text)
    plan = read_text(safe(root, ".goal/" + work.plan_path)) if work.revision else ""
    require(work.render(plan) == text, "WORK.md 或方案已被外部修改。请核对并恢复上次同步版本，再重新规划。")
    base = fingerprint(json.dumps([project, text], ensure_ascii=False))
    return work, plan, base


def reconcile(old: Work, draft: dict) -> tuple[Work, str, list[str]]:
    name = slug(draft.get("slug"))
    require(not old.slug or old.slug == name, "请先完成当前工作，不能用另一个 slug 覆盖。")
    plan = draft.get("plan")
    require(isinstance(plan, str) and document(plan).strip() and "\0" not in plan, "缺少完整方案正文 plan。")
    work = Work(name, old.revision + 1, line(draft.get("goal"), "goal"),
                note=line(draft.get("note"), "note"), next=line(draft.get("next"), "next"))
    previous = {item.id: item for item in old.items}
    seen = set()
    changes = []
    require(isinstance(draft.get("items"), list), "items 必须是列表。")
    for spec in draft["items"]:
        require(isinstance(spec, dict), "验收项必须是对象。")
        key = line(spec.get("id"), "id")
        require(ID.fullmatch(key) and key not in seen, f"id 无效或重复：{key}")
        seen.add(key)
        action = line(spec.get("action"), "action")
        prior = previous.pop(key, None)
        require(action in ACTIONS and (action == "add") == (prior is None),
                f"{key} 的操作无效，新增用 add，原有项须说明去向。")
        require(set(spec) <= {"id", "action", "text"}, f"{key} 含未支持字段。请用 record 登记证据。")
        if action == "drop":
            require("text" not in spec, f"{key} 取消时只提供 id 和 action。")
            work.retired.append(f"{key} · {prior.text}")
            changes.append(f"取消 {key} · {prior.text}")
            continue
        if action in ("keep", "recheck") and "text" not in spec:
            text = prior.text
        else:
            text = line(spec.get("text"), f"{key}.text")
        if prior:
            require((text != prior.text) == (action == "change"),
                    f"{key} 文本变化必须用 change，原文重验请用 recheck。")
        if action == "keep":
            item = prior
        else:
            item = Item(key, text, "todo" if action == "add" else action)
        before = f"{prior.text} → " if action == "change" else ""
        changes.append(f"{ACTIONS[action]} {key} · {before}{text}（{LABELS[item.status]}）")
        work.items.append(item)
    require(not previous, "旧验收项未说明去向：" + ", ".join(previous))
    require(work.items, "至少保留一个验收项。")
    return work, document(plan), changes


def add_commands(subparsers) -> None:
    resume = subparsers.add_parser("resume", help="查看当前方案版本、差距与下一步")
    resume.add_argument("--json", action="store_true")
    replan = subparsers.add_parser("replan", help="预览新方案与工作差距，--apply 同步已确认的设计")
    replan.add_argument("draft", help="UTF-8 JSON 草案，相对项目根目录；- 从标准输入读取")
    replan.add_argument("--apply", action="store_true")
    record = subparsers.add_parser("record", help="更新断点或登记单项验证结果")
    record.add_argument("id", nargs="?")
    record.add_argument("--base", required=True)
    record.add_argument("--note")
    record.add_argument("--next")
    group = record.add_mutually_exclusive_group()
    group.add_argument("--evidence")
    group.add_argument("--reopen", action="store_true", help="证据失效，恢复为待复核")
    finish = subparsers.add_parser("finish", help="完成并归档已验证的工作")
    finish.add_argument("--base", required=True)
    finish.add_argument("--result", required=True)


def archive(root: Path, tx: FileTransaction, work: Work, plan: str, result: str = "") -> None:
    folder = f".goal/archive/{work.slug}/v{work.revision}"
    path = safe(root, folder)
    require(not path.exists() or (path.is_dir() and not any(path.iterdir())),
            f"归档目录已存在：{folder}")
    tx.write(safe(root, folder + "/PLAN.md"), plan)
    snapshot = work.render(plan).replace(f"\n方案：[v{work.revision}]({work.plan_path})",
                                         f"\n方案：[v{work.revision}](PLAN.md)", 1)
    if result:
        snapshot += f"\n## 交付结果\n\n{result}\n"
    tx.write(safe(root, folder + "/WORK.md"), snapshot)


def record(work: Work, args: argparse.Namespace) -> None:
    require(args.id or args.note or args.next, "请指定断点、下一步或验收项。")
    require(bool(args.id) == (args.evidence is not None or args.reopen),
            "验收 id 必须与 --evidence 或 --reopen 一起使用。")
    if args.id:
        item = next((i for i in work.items if i.id == args.id), None)
        require(item, f"未知验收项：{args.id}")
        if args.reopen:
            item.status, item.evidence = "recheck", ""
        else:
            item.status, item.evidence = "done", line(args.evidence, "evidence")
    if args.note is not None:
        work.note = line(args.note, "note")
    if args.next is not None:
        work.next = line(args.next, "next")


def read_draft(root: Path, name: str) -> dict:
    try:
        data = json.loads(sys.stdin.read() if name == "-" else read_text(root / name))
    except json.JSONDecodeError as exc:
        raise GoalFrameworkError(f"草案不是有效的 JSON：{exc}") from exc
    require(isinstance(data, dict), "草案必须是 JSON 对象。")
    require(set(data) <= {"base", "slug", "goal", "plan", "plan_file", "items", "note", "next"},
            "草案含未支持的字段。")
    if "plan_file" in data:
        require("plan" not in data, "plan 和 plan_file 只能选一个。")
        data["plan"] = read_text(root / line(data["plan_file"], "plan_file"))
    return data


def run(root: Path, args: argparse.Namespace) -> int:
    work, plan, base = load_work(root)
    if args.command == "doctor":
        rules = read_text(safe(root, "AGENTS.md"))
        require(rules.count(START_MARKER) == rules.count(END_MARKER) == 1
                and rules.index(START_MARKER) < rules.index(END_MARKER), "AGENTS.md 受管标记异常。")
        print("Goal Framework 检查通过。")
        return 0
    if args.command in ("status", "resume"):
        if getattr(args, "json", False):
            print(json.dumps(dict(asdict(work), base=base), ensure_ascii=False))
        else:
            print(work.render(plan), end="")
            print(f"\nbase: {base}")
        return 0

    tx = FileTransaction()
    if args.command == "replan":
        draft = read_draft(root, args.draft)
        require(draft.get("base") == base, "草案已过期或缺少 base，请重新 resume。")
        updated, new_plan, changes = reconcile(work, draft)
        target = safe(root, ".goal/" + updated.plan_path)
        if not work.revision:
            require(not target.exists() and not safe(root, f".goal/archive/{updated.slug}").exists(),
                    "方案或历史已存在，请使用未占用的 slug。")
        print(f"v{work.revision} → v{updated.revision} · {updated.goal}")
        print("\n".join(changes))
        print(f"当前：{updated.note}\n下一步：{updated.next}")
        diff = difflib.unified_diff(plan.splitlines(), new_plan.splitlines(),
                                    fromfile="旧方案", tofile="新方案", lineterm="")
        print("\n".join(diff))
        if not args.apply:
            print("仅预览，尚未写入。")
            return 0
        if work.revision:
            archive(root, tx, work, plan)
        tx.write(target, new_plan)
        work, plan = updated, new_plan
    elif args.command in ("record", "finish"):
        require(work.revision, "暂无活跃工作，请先 replan。")
        require(args.base == base, "工作记录已变化，请重新 resume。")
        if args.command == "record":
            record(work, args)
        elif args.command == "finish":
            pending = [i.id for i in work.items if i.status != "done"]
            require(not pending, "尚未验证：" + ", ".join(pending))
            archive(root, tx, work, plan, line(args.result, "result"))
            tx.delete(safe(root, ".goal/" + work.plan_path))
            work, plan = Work(), ""
    else:
        raise GoalFrameworkError("2.0 工作区请使用 resume、replan、record 和 finish。")
    text = work.render(plan)
    require(parse_work(text) == work, "工作记录含有歧义，请调整输入。")
    tx.write(safe(root, ".goal/WORK.md"), text)
    tx.commit()
    print("已归档。" if not work.revision else f"已同步 {work.slug} v{work.revision}。")
    return 0


def dispatch(root: Path, args: argparse.Namespace) -> int | None:
    """Return None for a legacy project so its original dispatcher stays intact."""
    state = root / STATE_FILE
    if state.is_file():
        try:
            data = json.loads(read_text(state))
        except json.JSONDecodeError as exc:
            raise GoalFrameworkError(f"项目清单无效：{exc}") from exc
        require(isinstance(data, dict), "项目清单必须是 JSON 对象。")
        layout = data.get("layout", "legacy")
        require(layout in ("legacy", "v2"), "项目布局未知。")
        if layout == "v2":
            require(re.fullmatch(r"\d+\.\d+\.\d+", str(data.get("version"))), "项目版本无效。")
            if args.command in ("resume", "status", "doctor") or (
                    args.command == "replan" and not args.apply):
                require(not (root / LOCK_FILE).exists(), "检测到项目锁，请稍后重试。")
                return run(root, args)
            with ProjectLock(root):
                return run(root, args)
    if args.command in ("resume", "replan", "record", "finish"):
        raise GoalFrameworkError("需要 2.0 工作区。旧布局沿用 status、new、checkpoint 和 complete。")
    return None
