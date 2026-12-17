# 最小调用示例（EXAMPLE — 合成数据演示，非正式案例结果）

本目录演示完整调用流程。**所有数据均为合成示例**（DOI `10.1000/*` 为示例前缀，文献不存在），仅用于说明接口与流程，不冒充正式案例结果。`out_w1/`、`out_w2/`、`out_w2_rerun/` 与 `state.json` 是 2026-12-17 在本仓库提交版本上**实际运行产生的输出**，可原样复核。

## 场景

订阅主题：示例文献追踪。两个连续时间窗（UTC，半开区间）：

- W1 `[2026-11-01, 2026-11-08)`：Crossref 快照 2 条 + Europe PMC 快照 1 条（与 Crossref 第 1 条同 DOI、标题大小写/标点不同）+ arXiv Atom 1 条预印本。其中 1 条出版于 2026-09、本窗才被索引（延迟入库）。注：`arxiv_w1.txt` 内容为 arXiv Atom XML，因提交包仅收文本类资源而使用 `.txt` 后缀，配置中 `kind: "arxiv"` 指定按 Atom 解析，与扩展名无关。
- W2 `[2026-11-08, 2026-11-15)`：Crossref 快照 4 条 = 旧条目重复 + 预印本转正式版（relation 指向 arXiv DOI）+ 撤稿通知 + 1 条真正新论文。
- W2 重跑：验证幂等，不产生二次推送。

## 调用方式

```bash
cd examples/demo
python3 ../../scripts/littrack.py run --config subscription_w1.json --state state.json --out out_w1
python3 ../../scripts/littrack.py run --config subscription_w2.json --state state.json --out out_w2
python3 ../../scripts/littrack.py run --config subscription_w2.json --state state.json --out out_w2_rerun
# 内置不变量自测（同样使用合成示例数据）：
python3 ../../scripts/littrack.py selftest
```

## 实际运行输出（stdout 原样节选）

```json
{"event_counts": {"new": 2, "late_indexed": 1}, "alerts_delivered": 3, "idempotent_rerun": false, "errors": [{"source_file": "state.json", "error": "prior state file not found; cold start"}], "out": "out_w1"}
{"event_counts": {"duplicate": 1, "new": 1, "retraction": 1, "version_update": 1}, "alerts_delivered": 3, "idempotent_rerun": false, "errors": [], "out": "out_w2"}
{"event_counts": {"duplicate": 4}, "alerts_delivered": 0, "idempotent_rerun": true, "errors": [], "out": "out_w2_rerun"}
```

要点解读：

1. W1 摄取 4 条记录 → 跨来源去重合并为 3 个身份；`new=2`（真新增），`late_indexed=1`（9 月出版、11 月才入库的旧文献被正确降级，不冒充新发现）。
2. W2 中预印本 `arXiv:2411.00002` 与正式版 `10.1000/xyz` 通过 relation 中的 arXiv DOI 合并为同一身份，判为 `version_update`（preprint_to_published），**没有重复计新**；撤稿通知判为 `retraction`（高优先提醒）；旧条目判 `duplicate` 并抑制提醒。
3. W2 重跑：`idempotent_rerun=true`、`alerts_delivered=0`——同窗同配置重跑不产生二次推送。重跑时全部条目判 `duplicate` 是因为状态已含首跑结果；首跑的原始判定可用 `out_w2/state_before.json`（执行前状态快照）+ 同配置完整复算。

## 输出文件说明（每个 out_* 目录）

引擎运行时产出 `.jsonl`（逐行 JSON）；**本提交包内的存档副本已转为同内容的 `.json` 数组**（每行一个对象 → 数组一个元素，信息无损），以符合平台提交包的文本资源类型限制。对照关系：

| 存档文件（本包） | 运行时文件 | 内容 |
|-|-|-|
| `normalized.json` | `normalized.jsonl` | 归一化记录：dedup_key、identity_id、来源文件与 JSON 指针 |
| `events.json` | `events.jsonl` | 每身份判定：event、rule_id、reason、provenance、词面预筛分 |
| `evidence.json` | `evidence.jsonl` | 查询、逐条判定、提醒投递的全量证据链 |
| `alerts.json` | `alerts.json` | 合并/抑制后的提醒与投递状态（alert_id 幂等键） |
| `state_before.json` | `state_before.json` | 本次执行前状态快照（回放本次增量的起点） |
| `run_report.json` | `run_report.json` | 窗口、计数、错误、幂等标记 |

## 回放方法

取任一 `out_*/state_before.json` 作为 `--state`，用对应 `subscription_w*.json` 重跑 `run`，即可逐条复算该窗的全部判定（引擎确定性，无随机、无网络）。