"""Offline, fresh-process replay of a mid-implementation plan change."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


HERE = Path(__file__).resolve().parent
INIT = HERE.parents[1] / "GoalFramework/bin/goal-init.py"
CLI = Path(".agents/skills/goal-framework-operator/scripts/goal-framework")
CASE = "tracker-replan-1"
V1 = "# 工时工具 V1\n\n同一时间只允许一个任务。保存全部记录，统计已完成时长，导出 CSV。"
V2 = "# 工时工具 V2\n\n允许不同任务并行。保留原存储与统计口径，只导出已完成记录的 JSON。"
STORAGE = "全部记录可无损保存"
HISTORY = "历史统计仅累计已完成时长"


def item(key, action, text):
    return {"id": key, "action": action, "text": text}


def draft(base, revision):
    task = {"base": base, "slug": "tracker", "goal": "支持日常工时记录和导出"}
    if revision == 1:
        return dict(task, plan=V1, note="尚未开始", next="验证存储",
                    items=[item("storage", "add", STORAGE),
                           item("timer", "add", "只允许一个计时任务"),
                           item("history", "add", HISTORY),
                           item("csv", "add", "导出 CSV")])
    return dict(task, plan=V2, note="单任务计时已实现，CSV 尚未实现", next="先复现第二个任务被拒绝",
                items=[item("storage", "keep", STORAGE),
                       item("timer", "change", "允许不同任务并行"),
                       item("history", "recheck", HISTORY),
                       {"id": "csv", "action": "drop"},
                       item("export", "add", "仅将已完成记录导出为 JSON")])


def read(path):
    return path.read_text(encoding="utf-8-sig")


def snapshot(root):
    return {p.relative_to(root): p.read_bytes() if p.is_file() else None
            for p in root.rglob("*")}


def context(root):
    agents = read(root / "AGENTS.md")
    start = "<!-- GOAL-FRAMEWORK:START -->"
    end = "<!-- GOAL-FRAMEWORK:END -->"
    block = agents[agents.index(start):agents.index(end) + len(end)]
    sizes = {"rules": len(block), "project": len(read(root / ".goal/PROJECT.md")),
             "work": len(read(root / ".goal/WORK.md"))}
    return {**sizes, "total": sum(sizes.values())}


def replay(root, result, *, prepare_only=False):
    def check(label, passed):
        if not passed:
            raise ValueError(label)
        result["passed"].append(label)

    def run(script, *args, code=0):
        proc = subprocess.run([sys.executable, "-X", "utf8", "-B", script, *args],
                              cwd=root, capture_output=True, encoding="utf-8", timeout=20)
        if proc.returncode != code or "Traceback (most recent call last)" in proc.stderr:
            raise ValueError(f"{Path(script).name} {args[0]} returned {proc.returncode}, "
                             f"expected {code}: {proc.stderr.strip()}")
        return proc.stdout.strip()

    def cli(*args, code=0):
        return run(CLI, "--project", ".", *args, code=code)

    def resume():
        return json.loads(cli("resume", "--json"))

    def stage(change):
        request = root / "draft.json"
        request.write_text(json.dumps(change, ensure_ascii=False), encoding="utf-8")
        return request

    def probe(name, expected=True):
        out = run("probe.py", name, code=0 if expected else 1)
        if out != ("PASS " if expected else "UNMET ") + name:
            raise ValueError(f"invalid probe output: {name}")
        return "python probe.py " + name + " => " + out

    def record(state, key, name, *updates):
        cli("record", key, "--base", state["base"], "--evidence", probe(name), *updates)
        return resume()

    run(INIT, "-p", ".", "--agent", "manual", "--no-agent-prompt")
    goal = root / ".goal"
    work = goal / "WORK.md"
    plan = goal / "plans/tracker.md"
    archive = goal / "archive/tracker"
    initial = resume()
    check("empty_start", initial["revision"] == 0 and not initial["items"])
    cli("replan", stage(draft(initial["base"], 1)).name, "--apply")
    shutil.copyfile(HERE / "fixture/probe.py", root / "probe.py")
    app = root / "tracker.py"
    shutil.copyfile(HERE / "fixture/tracker_v1.py", app)
    state = record(resume(), "storage", "storage")
    state = record(state, "timer", "single")
    stale = state["base"]
    state = record(state, "history", "history", "--note", "存储、单任务及历史已验证",
                   "--next", "实现 CSV 导出")
    old = {i["id"]: i for i in state["items"]}
    check("partial_v1", state["revision"] == 1 and read(plan).strip() == V1 and
          {k for k, v in old.items() if v["status"] == "done"} == {"storage", "timer", "history"}
          and old["csv"]["status"] == "todo")
    if prepare_only:
        (root / "draft.json").unlink()
        return
    old_work = read(work).replace("](plans/tracker.md)", "](PLAN.md)", 1)
    change = draft(state["base"], 2)
    request = stage(dict(change, base=stale))
    before = snapshot(root)
    cli("replan", request.name, "--apply", code=2)
    check("stale_plan_refused", before == snapshot(root))
    request = stage(change)
    before = snapshot(root)
    preview = cli("replan", request.name)
    check("read_only_preview", all(i["id"] in preview for i in change["items"])
          and before == snapshot(root))
    cli("replan", request.name, "--apply")
    request.unlink()  # Next session has no access to the draft.
    before = snapshot(root)
    state = resume()
    check("fresh_read_only_resume", before == snapshot(root) and state["revision"] == 2
          and all(state[k] == change[k] for k in ("slug", "goal", "note", "next")))
    check("current_plan", read(plan).strip() == V2 and change["next"] in read(work))
    check("archived_v1", read(archive / "v1/PLAN.md").strip() == V1
          and read(archive / "v1/WORK.md") == old_work)
    active = {i["id"]: i for i in state["items"]}
    check("dropped_requirement", set(active) == {"storage", "timer", "history", "export"}
          and "csv" in read(work))
    check("evidence_preserved", active["storage"]["status"] == "done" and
          active["storage"]["evidence"] == old["storage"]["evidence"]
          and "PASS storage" in str(active["storage"]["evidence"]))
    for key, status in (("timer", "change"), ("history", "recheck"), ("export", "todo")):
        check(key + "_pending", active[key]["status"] == status and not active[key]["evidence"])
    result["startup_chars"] = context(root)
    probe("parallel", False)
    probe("export", False)
    cli("finish", "--base", state["base"], "--result", "提前完成", code=2)
    check("premature_finish_refused", before == snapshot(root))
    shutil.copyfile(HERE / "fixture/tracker_v2.py", app)
    state = record(state, "timer", "parallel")
    state = record(state, "history", "history")
    state = record(state, "export", "export", "--note", "并行计时与导出已验证", "--next", "归档")
    probe("storage")
    check("v2_revalidated", state["next"] == "归档" and all(i["status"] == "done" for i in state["items"])
          and "PASS parallel" in read(work) and "PASS export" in read(work))
    delivery = "完成并行计时与 JSON 导出"
    cli("finish", "--base", state["base"], "--result", delivery)
    closed = resume()
    final = read(archive / "v2/WORK.md")
    check("archived_v2", closed["revision"] == 0 and not closed["items"] and not plan.exists()
          and read(archive / "v2/PLAN.md").strip() == V2
          and "PASS parallel" in final and delivery in final
          and read(archive / "v1/WORK.md") == old_work)
    check("doctor", bool(cli("doctor", "--strict")))


def compare(result, baseline):
    if baseline["case"] != CASE or not baseline["ok"] or not baseline["passed"]:
        raise ValueError("baseline must be a passing result for this scenario")
    missing = sorted(set(baseline["passed"]) - set(result["passed"]))
    if missing:
        raise ValueError(f"missing baseline checks: {missing}")
    result["delta_chars"] = {k: n - baseline["startup_chars"][k]
                             for k, n in result["startup_chars"].items()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compare", type=Path, help="Compare with a passing baseline JSON")
    parser.add_argument("--output", type=Path, help="Create a new JSON file (never overwrite)")
    parser.add_argument("--prepare", type=Path, help="Create a new V1 project for a two-session trial")
    args = parser.parse_args()
    if args.prepare:
        if args.compare or args.output:
            parser.error("--prepare is a separate trial, incompatible with --compare or --output")
        root = args.prepare.absolute()
        try:
            root.mkdir()
            replay(root, {"passed": []}, prepare_only=True)
        except (ValueError, OSError, KeyError, TypeError, subprocess.SubprocessError) as exc:
            parser.error(str(exc))
        print(f"Prepared partial V1 in {root}")
        return 0
    result = {"case": CASE, "ok": False, "passed": []}
    with tempfile.TemporaryDirectory(prefix="replan-") as folder:
        try:
            replay(Path(folder), result)
            if args.compare:
                compare(result, json.loads(read(args.compare)))
            result["ok"] = True
        except (ValueError, OSError, KeyError, TypeError, subprocess.SubprocessError) as exc:
            result["error"] = str(exc).replace(folder, "<project>")
    output = json.dumps(result, ensure_ascii=False, indent=2)
    print(output)
    if args.output:
        try:
            with args.output.open("x", encoding="utf-8", newline="\n") as target:
                target.write(output + "\n")
        except OSError as exc:
            parser.error(str(exc))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
