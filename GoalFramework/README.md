# Goal Framework 2.0

让下一次会话知道当前采用哪一版设计、哪些成果已有证据、哪些地方还要改。每个项目一次维护一份活跃方案，普通小修可以直接处理。

## 从一次需求调整开始

假设计时工具已经完成单任务计时、存储和历史统计，CSV 导出还没做。你在 Plan 模式里和 agent 确认了新设计。

> 采用刚才的新版。不同任务可以同时计时，存储格式不变。取消 CSV，改成只导出已完成任务的 JSON。先同步方案和进度，暂时别写代码。

agent 对照旧方案、代码和测试，预览差异后同步。此时完整设计已是 V2，实际实现仍停在 V1。工作记录说明两者的差距。

| 验收项 | 交给下一次会话的状态 |
| --- | --- |
| 存储 | 已验证。保留仍有效的证据 |
| 计时 | 待调整。旧的单任务测试无法证明并行行为 |
| 历史统计 | 待复核。口径没变，需用重叠时间段再测 |
| CSV | 已取消。旧记录随 V1 保存 |
| JSON | 待实施。只导出已完成记录 |

换一个会话，说「继续当前工作」即可。agent 核实断点，按新版补齐实现和测试。未验证的要求会阻止归档。单纯讨论备选方案不会触发同步，用户明确采用后无需再确认一次写文件。

## 安装

在**目标项目根目录**运行，需 Python 3.10+。将示例中的路径换成 AgentToolBox 的实际位置。

```powershell
& 'E:\AgentToolBox\GoalFramework\bin\goal-init.ps1'
```

```sh
/path/to/GoalFramework/bin/goal-init
```

也可以只安装文件，稍后让 agent 根据项目填写总纲。

```sh
python /path/to/GoalFramework/bin/goal-init.py --agent manual --no-agent-prompt
```

安装会在 `AGENTS.md` 合并受管规则，安装项目内 [operator 技能](skills/goal-framework-operator/SKILL.md)，补齐 Python 缓存忽略规则，并在 `.goal-framework.json` 记录版本、布局和受管文件。需要跨机器接手时，把项目记录和实现一起纳入版本管理。

```text
.goal/
  PROJECT.md                 项目目的、长期约束、验证入口
  WORK.md                    当前目标、方案链接、验收差距、证据、断点和下一步
  plans/<slug>.md            当前完整方案，首次采用时生成
  archive/<slug>/v<N>/       换版和交付时保存 PLAN.md 与 WORK.md
```

接手只需先看总纲和当前工作，再按需查阅方案、代码和测试。记录最小失败例、已排除的路线和下一步，避免重走旧路。旧方案仅供追溯。新工作请用未占用的 slug。

## 维护和检查

通常由 agent 执行以下命令。在目标项目根目录运行。

```sh
python .agents/skills/goal-framework-operator/scripts/goal-framework resume --json
python .agents/skills/goal-framework-operator/scripts/goal-framework doctor --strict
```

- `replan draft.json` 预览，追加 `--apply` 后保存新方案和工作记录，保留旧版快照。使用[草案格式](skills/goal-framework-operator/SKILL.md#方案初建与迭代)，逐项交代旧要求的去向。同步本身不更改业务代码。
- `record` 记录验证依据、撤回失效证据或更新断点。`finish` 在全部验收通过后保存交付结果并清空当前工作。
- 每次写入都使用最近一次 `resume --json` 的 `base`。过期时重新核对差异。令牌覆盖总纲、工作记录和方案，业务代码仍需另行检查。
- 通过命令维护方案和工作记录。若检测到手工修改，先另存修改并从可靠副本恢复上次同步内容，再将修改合入新草案。`doctor` 只检查记录结构和方案一致性，验收是否合理、证据是否仍成立由 agent 核实。

## 升级已有项目

普通 `goal-update` 保留当前布局。1.x 项目继续使用 [旧布局和命令](LEGACY.md)。新项目也可使用 `goal-init.py --legacy`。只有显式指定 `--to-v2` 才会切换旧项目。

```sh
python /path/to/GoalFramework/bin/goal-update.py --to-v2 --dry-run
python /path/to/GoalFramework/bin/goal-update.py --to-v2
```

切换会复制已有的 `docs/PROJECT.md`，并建立空的工作记录。旧文档和目标留在原位。让 agent 对照 `docs/CURRENT.md`、活跃目标、旧方案与实际实现，选定当前工作再导入。旧勾选不会自动转为新版验证证据。更多信息见 [版本记录](CHANGELOG.md) 和 [迁移说明](MIGRATIONS.json)。

## 迭代验证

在 AgentToolBox 仓库根目录运行。前两组覆盖安装升级和命令行为，第三组用独立进程重放上面的场景。[基准说明](../AgentBenchmark/replan/README.md) 解释比较方法和指标边界。

```sh
python -m unittest discover -s GoalFramework/tests
python -m unittest discover -s GoalFramework/skills/goal-framework-operator/tests
python AgentBenchmark/replan/run.py --compare AgentBenchmark/replan/baseline.json
```
