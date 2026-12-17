---
name: lit-incremental-tracker
description: 最新文献发现与追踪 Skill。基于案例内提供的真实来源快照（Crossref / Europe PMC / arXiv / 出版社响应）与组织方本地增量导入状态，执行"订阅配置—时间窗检索—快照比对—增量清单—规则提醒"的完整闭环。提供跨来源去重、预印本与正式版版本链合并、撤稿/更正识别、延迟入库补抓、提醒合并抑制与幂等重跑，并为每条判定保留可回放证据。适用于 source-bound 文献追踪案例；不做联网实时抓取，不把提醒当科学结论，不补造文献。
---

# lit-incremental-tracker：文献增量追踪 Skill

## 用途与适用条件

- **用途**：在一个固定主题订阅上，按给定时间窗找出"相对上一次快照真正新增/变化"的文献，产出可复核的增量清单与提醒，并压住重复与误报。
- **适用**：案例提供了本地来源数据（Crossref / Europe PMC JSON 响应、arXiv Atom、出版社元数据、引文图、组织方增量导入状态等）与科研问题描述。所有事实必须来自案内实际文件。
- **不适用**：需要联网实时检索、全文阅读、自动写综述的场景。本 Skill 不联网、不猜测文件内容、不依据领域标签补造数据。

## 运行环境

- Python 3.9+，仅标准库（无第三方依赖）。核心引擎：`scripts/littrack.py`（相对本 Skill 目录）。
- 评测运行时约定：输入在 `/input/case.json` 与 `/input/task.md`（材料按案内指引提供）；工作区 `/app/work`；最终产物写 `/app/output/`，其中必须含 `result.json`（覆盖案例 `output_contract` 全部字段并带 `case_id`）。

## Agent 执行流程（严格按序）

### 第 1 步：读实际输入，确定检索范围
1. 完整读取 `/input/case.json` 与 `/input/task.md`；列出案内实际提供的材料文件并逐一查看结构（不要凭文件名假设内容）。
2. 从中提取：科研问题/主题、来源快照文件位置、**上一次快照或增量导入状态**（水位）、时间窗定义（起止与时区）、`output_contract` 字段清单、任何输入约束。
3. 若案内给了多个连续窗口或多批导入状态，按时间顺序逐窗处理；若只给一个窗口，把"组织方导入状态"当作上一快照。缺失的信息记入 `uncertainty`，不要虚构。

### 第 2 步：写订阅配置
按 `templates/subscription.example.json` 的字段写 `/app/work/subscription.json`：
- `subscription_id`、`topic`、`query_terms`（来自科研问题，含同义词/缩写）；
- `window.start` / `window.end`：ISO8601 UTC，半开区间 `[start, end)`，起止直接取自案例，不要自行漂移；
- `sources`：逐个列出实际存在的快照文件（`path` + `kind`，kind 可取 crossref/europepmc/arxiv/generic，拿不准就写 auto 让引擎自动识别）；
- `prior_state`：组织方提供的上次快照/导入状态文件路径（若有）；没有则首窗冷启动，在结果中注明。

### 第 3 步：运行确定性引擎
```bash
python3 <skill_dir>/scripts/littrack.py run \
  --config /app/work/subscription.json \
  --state /app/work/state.json \
  --out /app/work/track_out
```
多窗口时按序重复：每窗改 `window`，复用同一 `--state`（引擎自动推进水位）。引擎输出（均在 `--out` 下）：
- `normalized.jsonl`：全部候选的归一化记录（含 `dedup_key`、`identity_id`、来源文件与记录指针）；
- `events.jsonl`：每条记录相对上一快照的判定（`new` / `late_indexed` / `version_update`（含 `preprint_to_published`）/ `retraction` / `correction` / `metadata_update` / `duplicate` / `out_of_window` / `date_missing`），每条带 `rule_id` 与人类可读 `reason`；
- `alerts.json`：按身份合并、按规则抑制后的提醒（含 `alert_id`，投递去重）；
- `evidence.jsonl`：查询、窗口、每条判定的依据与来源定位；
- `state.json`（`--state` 路径）：新快照水位、身份表、已投递提醒登记；
- `run_report.json`：计数、窗口、幂等重跑标记、异常清单。

引擎行为要点（复核时对照）：
- 去重键优先级：规范化 DOI > arXiv 编号（去版本号）> 标题归一 + 年份 + 第一作者姓；强键相同即合并身份，弱键须三要素同时命中；
- 预印本↔正式版通过 DOI/arXiv 交叉引用或弱键合并为同一身份的版本链，`preprint_to_published` 不再算"新发现"；
- 出版日期早于窗口起点、但本窗才入库 → `late_indexed`（补抓入账、降级提醒），不当作新研究；
- 撤稿/更正依据显式标记（Crossref `update-to`/relation、Europe PMC pubType、标题前缀 "Retracted:"/"Retraction:"/"Correction:"/"Erratum:"）识别，绝不臆断；
- 日期缺失 → `date_missing` 桶，保留并标注不确定性，不静默丢弃；
- 重跑同窗同状态：`alert_id` 已登记则不重复投递，`run_report.json` 标 `idempotent_rerun: true`。

### 第 4 步：Agent 做相关性判定与主结果组装
引擎只做确定性的身份/增量/词面预筛（`lexical_relevance` 是词面重合分，不是语义结论）。Agent 必须：
1. 对 `events.jsonl` 中非 `duplicate` 的每条，结合科研问题给出**语义相关性判断与一句话依据**（引用标题/摘要中的具体证据），不相关的写明排除理由；
2. 汇总为 `/app/output/result.json`：**逐一覆盖案例 `output_contract` 的全部字段**，外加 `case_id`。若案例未给 contract，用以下缺省结构并在 `status.notes` 说明：
```json
{
  "case_id": "...",
  "subscription": {"topic": "...", "window": {"start": "...", "end": "...", "tz": "UTC"}},
  "new_items": [{"identity_id": "...", "title": "...", "doi": null, "arxiv_id": null,
                  "event": "new", "relevance": {"judgment": "relevant", "reason": "..."},
                  "provenance": {"source_file": "...", "pointer": "..."}, "metadata": {}}],
  "updates": [], "retractions_corrections": [], "late_indexed": [],
  "excluded": [{"identity_id": "...", "reason": "..."}],
  "alerts": [], "evidence_path": "evidence.jsonl",
  "status": {"completed": [], "not_completed": [], "notes": ""},
  "uncertainty": [], "change_records": []
}
```
3. 把 `track_out/` 的 `events.jsonl`、`evidence.jsonl`、`alerts.json`、`run_report.json`、最终 `state.json` 复制到 `/app/output/`（可放 `evidence/` 子目录），使他人可独立回放；
4. `status` 如实区分：已完成 / 未完成 / 无法判断；空窗口就写空结果并说明"本窗无新增"，**绝不补造文献**；来源冲突（如同一 DOI 元数据不一致）在 `uncertainty` 列出双方取值与来源。

### 第 5 步：自查（提交前必做）
- `result.json` 覆盖 contract 全部字段、含 `case_id`；
- 每条 `new_items` 能在 `normalized.jsonl` 找到对应记录、在 `evidence.jsonl` 找到判定依据；
- 抽 1 条重跑验证：再次执行第 3 步命令，确认 `idempotent_rerun: true` 且 `alerts.json` 无新增投递；
- 时间窗与案例一致、无漂移；`late_indexed` 与 `new` 未混淆；预印本转正式版未重复计新。

## 异常处理

| 情况 | 处置 |
|-|-|
| 快照文件缺失/不可解析 | 记入 `run_report.json.errors` 与结果 `status.not_completed`，其余来源继续 |
| 空窗口 | 输出空 `new_items` + 明确"本窗无新增"说明，水位照常推进 |
| 日期缺失/仅年份 | `date_missing` 或按精度降级判定，`uncertainty` 标注日期精度 |
| 同 DOI 元数据冲突 | 保留双方值与来源指针，列入 `uncertainty`，不擅自取舍 |
| 限流/超时（如案内模拟） | 引擎纯本地无网络；若案例要求处理来源接口失败，按案中状态文件如实记录失败与重试结果 |
| 重跑 | 状态与投递登记保证幂等，不产生二次推送 |

## 最小调用示例

见 `examples/README.md`（含示例输入、命令与真实运行输出节选，**全部标注为示例**，不是正式案例结果）。方法细节、去重键规则与回放步骤见 `METHOD.md`。

## 限制（如实声明）

- 不联网；覆盖范围完全取决于案内提供的来源快照。
- 词面相关性只是预筛，语义判断由 Agent 完成并留依据。
- 弱键（标题+年+一作）合并存在小概率误合并/漏合并，引擎在 `reason` 中暴露所用键型供人工复核。
- 提醒内容仅为文献线索，不构成科学结论。