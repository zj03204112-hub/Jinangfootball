# Odds Radar V4（独立盘口监测项目）

本目录是独立的多博彩公司赔率监测项目，不修改 V5.1 生产模型、历史预测快照或既有数据库。

## 目标覆盖
- 10 家目标公司：Pinnacle、Bet365、William Hill、SBOBET、澳门、皇冠、易胜博、Interwetten、188BET、1xBet。
- 五类市场：欧指 1X2、亚洲让球、总进球数、正确比分、半全场。
- 保存开盘、盘中每次变化、最新快照；记录来源和采集时间。
- 异动类型：单公司升降、市场共振、单家公司背离。
- 赛后校验：按公司、市场、联赛、时间窗口分别计算 Brier、Log Loss、校准曲线及可结算投注收益。

## 重要限制
公司名单是目标名单，不代表五类市场均有免费数据。每家公司每个市场必须独立核实覆盖率、时间粒度、历史可用性和授权/使用条款。没有数据就标记 unavailable，不允许跨公司补值或伪造赔率。不要绕过登录、付费墙、验证码或访问控制。

## 目录
- index.html：独立监测面板，可导入 JSON 快照文件。
- schema.json：标准化数据格式。
- README.md：项目说明与实施边界。

## JSON 导入格式
顶层包含 matches、snapshots、events 三个数组。示例见 schema.json。前端目前是数据展示原型，不代表已经连通实时采集或已部署 GitHub Pages。

## 后续实施顺序
1. 数据源覆盖与免费性审计。
2. 统一比赛 ID、公司 ID、市场与选项编码。
3. 采集适配器和小时级快照任务。
4. SQLite/JSONL 持久化、去重、断点续采。
5. 异动计算与前端曲线。
6. 赛果回填、概率去水与独立验证。


## Tipsme probe (one request per run)

A conservative read-only probe is available at `tipsme_probe.py`. It requires the `TIPSME_API_KEY` environment variable and a real Tipsme match ID. It writes the raw provider response and quota headers to JSONL.

Examples:

```bash
export TIPSME_API_KEY="your-key"
python tipsme_probe.py --match-id 115318
python tipsme_probe.py --match-id 115318 --hkjc
```

Each invocation makes one API request only. No scheduled polling or GitHub Actions workflow is enabled. Never commit API keys or raw secrets. Free-plan allowance is only 30 general requests/day plus 50 fixture-list requests/day; common odds are available on Free, but historical retention and match-level coverage are limited. The HKJC board includes correct score, but it is a single HKJC market board, not 10-bookmaker correct-score coverage. Half-time/full-time combined odds remain unverified.
