# SUBMISSION.md — 最新文献发现与追踪（challenge-1e85736f）

作品：`lit-incremental-tracker` Skill（本目录）。引擎 littrack 1.0.0，Python 3.9+ 纯标准库，无网络依赖。

## 好任务：解决什么真实问题，为什么值得做

科研订阅的痛点不是"搜不到"，而是"新得不干净"：数据库入库滞后、预印本转正式版、同文多源收录、刚被索引的旧文献、撤稿与更正混在同一批结果里。把它们都当新发现推送，重复让人懒得看、误报直接消耗信任。本题要求交付一条**可按时执行、可回放的增量追踪链路**，而不是一次检索改名。这正是科研信息流工具（订阅提醒、领域周报）长期做不好的核心环节，做对了能直接降低研究者的核对成本。

## 好作品：怎么用，关键流程、输入输出与适用条件

**分工设计**：确定性引擎管"身份/增量/抑制/证据"，Agent 管"语义相关性判定与结果组装"，各自留依据。

- `SKILL.md`：Agent 五步执行流程（读实际输入 → 写订阅配置 → 跑引擎 → 语义判定与 result.json 组装 → 自查），含异常处理表与输出契约（覆盖案例 output_contract 全部字段 + case_id；无契约时的缺省结构也已定义）。
- `scripts/littrack.py`：单文件引擎，子命令 run / ingest / selftest。核心机制：
  1. **多来源摄取**：自动识别 Crossref / Europe PMC JSON、arXiv Atom、通用记录，逐条保留 source_file + JSON 指针；
  2. **稳定去重键**：规范化 DOI > arXiv 编号（去版本）> 标题 NFKC 归一+年+一作弱键；union-find 身份合并，跨来源大小写/标点差异不误报；
  3. **版本链合并**：从 Crossref relation 的 arXiv DOI 交叉链接预印本与正式版，`preprint_to_published` 判为版本推进而非新发现；
  4. **增量判定**：相对上一快照输出 new / late_indexed（延迟入库补抓）/ version_update / retraction / correction / metadata_update / duplicate / out_of_window / date_missing，每条带 rule_id + 中文 reason；
  5. **时间窗纪律**：UTC 半开区间、起止取自案例不漂移、水位单调推进、跨窗补抓防漏检；
  6. **提醒幂等**：同身份同窗合并、可配置抑制、确定性 alert_id + 投递登记，重跑零二次推送；
  7. **可回放**：每次运行保存执行前状态快照 state_before.json + 全量 evidence.jsonl，任何人可复算任一次增量。
- `templates/subscription.example.json`：订阅配置模板（窗口、来源、抑制规则、prior_state）。
- `examples/README.md` + `examples/demo/`：最小调用示例——合成数据（明确标注 EXAMPLE，非正式案例）、两连续窗 + 幂等重跑的**实际运行输出**。
- `METHOD.md`：去重键定义、判定规则表、回放五步法、能力边界与维护信息。

**适用条件**：案内提供本地来源快照与（可选）组织方增量导入状态；不联网、不全文阅读、不写综述、不把提醒当科学结论、不补造文献。空结果/缺失/冲突/权限异常均如实分桶说明。

## 好效果：有无对比，效果如何

**本地合成演示对照**（examples/demo，数据为示例、运行真实可复核；正式增益由平台三案例对照测定，此处不预claim平台分数）：

| 指标（同一批快照） | 朴素罗列（无身份/无状态） | 本 Skill 引擎（实际运行值） |
|-|-|-|
| W1 推送条数 | 4 条全推（含 1 条跨源重复、1 条 9 月旧文冒充新发现） | 3 条：2 真新增 + 1 late_indexed 降级；跨源重复被合并 |
| W2 推送条数 | 4 条全推（含重复旧条目、预印本转正式版被再计新） | 3 条：1 真新增 + 1 version_update + 1 retraction 高优先；重复抑制 |
| W2 重跑推送 | 再推 4 条（二次噪声） | **0 条**（idempotent_rerun=true，投递登记命中） |
| 判定可回放性 | 无依据 | 每条 rule_id+reason+来源指针；state_before.json 可整窗复算 |

内置 selftest 十项不变量全部 PASS（去重合并、延迟入库、版本链、撤稿、幂等），随包可一键复跑：`python3 scripts/littrack.py selftest`。

**创新点相对现有订阅服务**：现有提醒服务多以"标题/关键词命中即推送"为界；本作品把 (a) 跨来源身份归一与版本链合并、(b) 延迟入库与新发现的显式区分、(c) 撤稿状态翻转检测、(d) 确定性 alert_id 幂等投递、(e) 执行前状态快照级的整窗复算，做成可被 Agent 调用的开放规则集，每条判定可审计——这是黑箱订阅服务不提供的。

**诚实声明**：本包不含任何正式案例答案或预制输出；examples 全部为合成示例并明确标注；未联网检索；未虚构平台评测分数。弱键合并的误合并/漏合并边界、日期精度降级、来源覆盖受限于案内快照等限制见 METHOD.md 与 SKILL.md。