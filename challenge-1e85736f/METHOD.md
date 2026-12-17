# METHOD.md — 方法、规则定义与回放说明

引擎版本：littrack 1.0.0（`scripts/littrack.py`，Python 3.9+ 纯标准库，无网络、无随机性）。

## 1. 问题选择

本作品聚焦题面六个方向中的**增量查询 + 去重 + 版本记录**为主轴，同时覆盖时间窗、提醒抑制与失败处理：把"一次主题检索"改造成"可复算的增量追踪链路"。核心命题：每个时间窗内，相对上一次快照，哪些身份是真正的新发现、哪些只是版本推进/延迟入库/重复/撤稿更正，且每条判定可回放。

## 2. 归一化与去重键（稳定、可解释）

| 键型 | 定义 | 归一化规则 |
|-|-|-|
| `doi`（强） | `doi:<norm_doi>` | 小写、去 `https://doi.org/`、`doi:` 前缀与尾部句点 |
| `arxiv`（强） | `arxiv:<id>` | 去版本号 `vN`（版本单独记录）；支持新旧编号；从 DOI（10.48550）、URL、Crossref relation 交叉提取 |
| `weak`（弱） | `weak:sha1_12(title_key\|year\|first_author_last)` | 标题 NFKC → casefold → 去标点 → 压空白；年份取出版年；一作取姓 |

身份合并：批内 union-find，强键相同直接合并；弱键须标题+年+一作三要素齐备且相等才合并。跨窗身份匹配（prior_lookup）依次按 identity_id → DOI → arXiv → 弱键。身份 ID 优先 `id:doi:<首个正式DOI>`，其次 `id:arxiv:<id>`。

**已知边界**：弱键可能误合并同名同年的不同论文、或漏合并改题的修订版；引擎在每条判定的 `dedup_keys`/`reason` 中暴露所用键型，供人工复核。多来源标题大小写/标点差异经归一后不再触发"元数据变化"误报（用 title_keys 比较而非原始标题）。

## 3. 时间窗与增量判定规则表

窗口 `[start, end)`，UTC，起止取自案例/订阅配置，引擎不做漂移；水位 watermark 单调推进（取历史最大 end）。事件日期 = 入库日期（优先）或出版日期。

| rule_id | 事件 | 条件 |
|-|-|-|
| R-RETRACT-NEW / R-RETRACT-STATE-CHANGE | retraction | 显式撤稿标记（Crossref update-to/relation、Europe PMC pubType、标题 "Retracted:"/"Retraction:" 前缀）首现，或撤稿状态相对上一快照翻转 |
| R-CORRECT-NEW | correction | 更正/勘误显式标记首现 |
| R-NEW-IN-WINDOW | new | 身份首见且事件日期落在窗口内 |
| R-LATE-INDEX | late_indexed | 出版日期 < 窗起点，但入库日期落在本窗（延迟入库旧文献，补抓入账、降级提醒） |
| R-BACKFILL | late_indexed | 事件日期早于窗起点且此前未收录（跨窗补抓，防整段漏检） |
| R-WINDOW-FUTURE | out_of_window | 事件日期 ≥ 窗终点，留给下一窗 |
| R-DATE-MISSING | date_missing | 出版与入库日期均缺失：保留、标注不确定性，不判新旧、不丢弃 |
| R-PREPRINT-TO-PUBLISHED | version_update | 同一身份先有预印本、本窗出现正式 DOI（非 10.48550）——版本链推进，不计新发现 |
| R-ARXIV-VERSION-BUMP | version_update | arXiv 版本号增大 |
| R-META-CHANGE | metadata_update | title_keys/DOI/arXiv 集合变化（默认抑制提醒，保留记录） |
| R-DUP-KNOWN | duplicate | 身份与元数据均与上一快照一致 |

日期精度：支持日/月/年三级，缺月日按 01 补齐并在记录中保留 `pub_date_precision`，判定时可据此降级置信。

## 4. 提醒合并、抑制与幂等

- 同一身份同窗合并为一条提醒；默认抑制 `duplicate` / `metadata_update` / `out_of_window`（可配置）。
- 优先级：retraction=high；late_indexed/date_missing=low；其余 normal。
- `alert_id = sha1_12(identity|window_start|window_end|events)`：确定性幂等键。状态文件登记已投递 alert_id；重跑同窗同配置时命中登记 → `suppressed_already_delivered`，不产生二次推送，`run_report.json` 标 `idempotent_rerun=true`。

## 5. 失败处理与诚实性

- 来源文件缺失/不可解析：记入 `run_report.json.errors`，其余来源继续；不中断、不补造。
- 组织方导入状态缺失：冷启动并如实记录 `cold start`。
- 同 DOI 元数据冲突：归一化记录保留各来源原值与指针，交由 Agent 在结果 `uncertainty` 中列明，不擅自取舍。
- 引擎不联网：案例若含接口失败/限流状态，按案内文件如实转述，不模拟网络行为。

## 6. 回放步骤（任何人可独立复核）

1. 取某次运行的 `out_*/state_before.json`（执行前状态）与对应订阅配置；
2. `python3 scripts/littrack.py run --config <该配置> --state <state_before副本> --out <新目录>`；
3. 对比 `events.jsonl` / `alerts.json`：判定与提醒应逐条一致（引擎确定性）；
4. 每条判定沿 `provenance.source_file + pointer` 回到原始快照记录核对元数据；
5. `evidence.jsonl` 首行记录查询词、窗口、来源清单与引擎版本。

## 7. 与基础 Agent 的差异（能力边界）

裸 Agent 面对同批快照通常只能做一次性罗列：无稳定身份键（大小写/标点/DOI-arXiv 并存即重复）、无"上次看到哪里"的水位（重跑全量重复）、预印本转正式版会被再次当作新论文、延迟入库旧文献冒充新发现、无撤稿状态翻转检测、无提醒抑制与幂等投递、判定依据不可复算。本 Skill 将上述全部环节做成确定性引擎 + Agent 语义判定的分工：机器管身份/增量/抑制/证据，Agent 管相关性语义判断与结果组装，各留依据。

## 8. 维护信息

- 版本：1.0.0；变更见 SUBMISSION.md 与 git 历史。
- 依赖：仅 Python 标准库；无安装步骤。
- 文件清单：SKILL.md、METHOD.md、scripts/littrack.py、templates/subscription.example.json、examples/README.md、examples/demo/*（示例数据与实际运行输出）。