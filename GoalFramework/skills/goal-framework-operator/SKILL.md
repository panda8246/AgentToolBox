---
name: goal-framework-operator
description: Resume project work, capture evidence, or reconcile a confirmed Plan revision with partially implemented code in Goal Framework projects. Use for 继续当前工作、修改方案、核对进度、归档 or legacy goals/active operations. Separate from the native /goal runtime.
---

# Goal Framework Operator

Run `python .agents/skills/goal-framework-operator/scripts/goal-framework --project .` plus the command below. Inspect `.goal-framework.json` first. For missing layout or `legacy`, follow [references/legacy.md](references/legacy.md) only.

## 接手 v2

普通小修不强制建立目标。读 `.goal/PROJECT.md`，用 `resume --json` 获取当前工作和 base。先核实实际文件和上一条关键证据。按需读 `.goal/plans/<slug>.md` 的相关部分。不要按历史版本继续实施。没有活跃工作时先确认用户想做什么，不推测任务。

## 方案初建与迭代

- 普通讨论不写文件。用户明确采用方案或指示按新版执行，即授权同步本工作，不再要求单独确认写文件。若用户要求仅讨论或暂不落盘，以其要求为准。
- 重新规划时对照完整旧方案、当前代码与测试、用户新要求。列出能保留的成果、需要调整或复核的实现，以及新增和取消的内容。未核实的旧证据不要沿用。与用户约束冲突时先澄清。不要为让实现通过而删改验收要求。
- 由 agent 准备临时 JSON 草案。用 `replan <draft.json>` 预览，核对后对同一份已确认的草案调用 `replan <draft.json> --apply`。命令同步完整方案、差距和历史，不改业务代码。之后重新 resume，按差距推进。仅保存计划时到此结束。不要保留长期草案副本。
- 若 base 已过期，重新获取状态并重做差异分析，不要仅替换令牌。手改方案被检测到时，先保全外部修改，核对旧版后再合并。

```json
{
  "base": "resume 返回的 base",
  "slug": "tracker",
  "goal": "让多个任务可以并行计时",
  "plan": "# 工时记录\n\n允许不同任务同时运行。同名任务不能重复启动。",
  "items": [{"id":"timer","action":"add","text":"允许不同任务同时运行"}],
  "note": "当前只允许单任务。最小复现是启动 A 后再启动 B。",
  "next": "先验证第二次启动的返回值"
}
```

完整 Markdown 也可通过 `plan_file` 读入，与 `plan` 二选一。首版全为 add。新版沿用 slug，每个旧 id 恰好出现一次。note、next、验收文本和证据均为单行。

- 只需 id 和 action。keep 保留原文、状态与仍有效的证据。recheck 保留原文，清除证据。drop 取消该项。
- 还需 text。change 使用新验收文本，清除证据。add 新增验收项。

## 推进与交付

每次写入前使用最新 base。用 `record --base TOKEN --note "当前断点、最小失败输入、正常对照或已排除路线" --next "下一步"` 覆盖当前停点，不抄写聊天记录。仅在实测后 `record ID --base TOKEN --evidence "命令、结果或审查依据"`。必要时同次更新 note/next。依赖变化或回归时用 `record ID --base TOKEN --reopen` 撤销失效证据。

交付前对照当前方案和真实产物重新核验。全部满足后用 `finish --base TOKEN --result "交付结论"`。用 `doctor --strict` 检查结构。不要把结构检查当成功能验证。报告结果、未解决项及证据位置。
