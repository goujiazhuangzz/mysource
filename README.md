# mysource

开源作品仓库。当前收录：**Agentic Science Playground「最新文献发现与追踪」挑战赛（challenge-1e85736f）参赛作品**。

## 作品：lit-incremental-tracker

一个可被 Agent 加载执行的**文献增量追踪 Skill**：把"一次主题检索"改造成可复算的追踪闭环——订阅配置 → 按时间窗检索本地来源快照 → 与上一次快照比对 → 产出新增清单 → 按规则提醒。

核心能力：

- **跨来源去重**：规范化 DOI > arXiv 编号（去版本）> 标题归一+年份+一作弱键，union-find 身份合并，大小写/标点/多源收录不再产生重复；
- **版本链合并**：预印本转正式版判为版本推进，不重复计新；
- **增量判定**：new / late_indexed（延迟入库补抓）/ version_update / retraction / correction / duplicate 等，每条带规则号与可读依据；
- **时间窗纪律**：UTC 半开区间、水位单调推进、跨窗补抓防漏检；
- **提醒幂等**：同身份同窗合并、可配置抑制、确定性 alert_id + 投递登记，重跑零二次推送；
- **全程可回放**：每次运行保存执行前状态快照与全量证据链，任何人可独立复算任一次增量。

引擎为单文件 Python（3.9+，纯标准库，无网络依赖），内置 selftest 十项不变量自测。

## 目录

| 路径 | 内容 |
|-|-|
| [`challenge-1e85736f/`](challenge-1e85736f/) | 参赛作品完整提交目录 |
| [`challenge-1e85736f/SKILL.md`](challenge-1e85736f/SKILL.md) | Skill 本体（Agent 执行流程、异常处理、输出契约） |
| [`challenge-1e85736f/scripts/littrack.py`](challenge-1e85736f/scripts/littrack.py) | 确定性追踪引擎 |
| [`challenge-1e85736f/METHOD.md`](challenge-1e85736f/METHOD.md) | 方法、去重键定义、判定规则表、回放步骤 |
| [`challenge-1e85736f/examples/`](challenge-1e85736f/examples/) | 最小调用示例（合成数据，含实际运行输出） |
| [`challenge-1e85736f/SUBMISSION.md`](challenge-1e85736f/SUBMISSION.md) | 作品说明（好任务/好作品/好效果） |

## 快速开始

```bash
cd challenge-1e85736f/examples/demo
python3 ../../scripts/littrack.py run --config subscription_w1.json --state state.json --out out_w1
python3 ../../scripts/littrack.py run --config subscription_w2.json --state state.json --out out_w2
python3 ../../scripts/littrack.py selftest   # 内置不变量自测
```

示例数据均为合成演示（明确标注 EXAMPLE），不代表正式评测案例结果。

## 开源许可

本项目基于 **Apache License 2.0** 开源，详见 [LICENSE](LICENSE)。

Copyright 2026 goujiazhuangzz. 欢迎复用订阅模板、去重键规则与引擎代码；二次分发请保留许可与版权声明。