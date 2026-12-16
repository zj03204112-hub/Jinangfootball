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
- index.html：独立监测面板，可导入标准化 JSON，也可直接导入 Tipsme 原始 JSONL。
- schema.json：标准化数据格式。
- README.md：项目说明与实施边界。

## JSON 导入格式
顶层包含 matches、snapshots、events 三个数组。示例见 schema.json。前端目前不直连供应商 API，不代表已经部署实时采集或 GitHub Pages。\n\n### 直接导入 Tipsme 原始 JSONL\n\n在页面点击“导入数据文件”，可选择 GitHub Actions artifact 中的 `tipsme_raw.jsonl`。页面会识别 `source=tipsme` 的原始记录，并转换通用赔率接口实际返回的欧指（`matchResult`）、亚洲让球（`asianHandicap`）和大小球（`overUnder`）。\n\n- `最小值` / `最大值` 聚合行会被排除，不计为博彩公司。\n- 保留供应商原始公司显示名与 `bookmakerId`，不根据脱敏名称猜测 Pinnacle、Bet365 等身份；目标公司覆盖数只统计已明确匹配的标准公司名称。\n- 该接口响应不包含真实主客队名称与联赛信息时，页面显示“主队名称待补 / 客队名称待补”，不会编造赛程信息。可在标准化 JSON 的 `matches` 中补充已核实的比赛元数据。\n- 开盘与最新来自供应商字段；异动列表标记为“开盘至最新差异”，不是声称掌握了中间每次变盘的准确时间。\n- 正确比分和半全场不会从此通用接口虚构出来；没有数据时保持空白。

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


## 多批次快照合并（前端）
- “追加导入文件”支持一次选择多个 JSON / JSONL 文件，将同一场比赛的快照追加到当前浏览器数据集，不覆盖已有快照。
- 数据暂存在当前浏览器的 localStorage；清空浏览器站点数据或更换浏览器/设备不会自动同步。
- “导出合并数据”可导出完整标准化 JSON，作为后续备份或迁移文件。
- Tipsme 赛程列表和单场详情是不同 API 请求。若原始赔率记录没有比赛元数据，页面不会凭 matchId 猜测主客队、联赛或开赛时间；应导入包含已核验 matches[] 元数据的 bundle / 标准化 JSON。
- Tipsme 文档说明赛程列表可提供 match ID、球队、联赛和 kickoffUtc；单场详情端点为 /v1/football/matches/{matchId}。两类请求均计入相应 API 配额，需按额度预算选择是否额外请求。


## 相邻快照异动分析（前端）
- 页面按“比赛 + 公司 ID（缺失时用原始公司名）+ 市场”分组，按采集更新时间排序，只比较同一家公司相邻的两次快照。
- 欧指分别比较主胜、平局、客胜；亚洲让球比较主队/客队水位，并将让球盘位变化单独列出；大小球分别比较大球/小球水位。
- 默认变化阈值为 3%，可在页面调整为 2% 或 5%。阈值仅用于筛选显示，不代表投注价值或真实概率变化。
- 同一比赛、市场、选项在 10 分钟时间桶内至少有两家公司出现变化时，提示升水/降水共振、方向分歧或多数方向背离。该提示只是报价方向统计，不代表资金流、庄家意图或胜率。
- 只有同一公司至少两条不同时间的导入快照，才会生成“相邻快照变化”。仅有开盘与最新字段的单条记录仍只是开盘至最新差异，不会伪装成盘中逐笔历史。
- 正确比分和半全场只有在标准化快照包含可比较的 odds 字段时才参与计算；当前 Tipsme 通用接口样本未提供这两类市场。
- 多次导入同一时间点的重复记录可能重复参与序列分析；采集端仍需实现基于比赛、公司、市场、时间戳和报价内容的幂等去重。当前前端不自动去重原始快照，以免误删真实同时间报价记录。


## 导入幂等去重
- 导入时按比赛 ID、博彩公司 ID（缺失时使用原始公司名）、市场、选项、采集时间、来源、开盘值和最新值生成快照身份键。
- 相同身份键的重复快照只保留一份；同一公司同一盘口在不同采集时间的记录会保留，继续用于相邻快照变化分析。
- 原始事件按比赛、公司、市场、选项、事件时间、事件类型、变化和值去重。
- 页面提示本批新增和跳过的快照数量。此规则用于识别重复导入，不会把不同时间的报价合并成一条。
- 去重仅在当前浏览器导入/本地数据层执行；GitHub Actions artifact、原始 JSONL 和供应商数据不会被修改。

## 页面脚本与本机恢复检查
- 页面加载时会尝试从当前浏览器 localStorage 恢复此前导入的 matches、snapshots 和 events；恢复失败时提示重新导入备份。
- 清空操作会移除该页面使用的 `oddsRadarV4Data` 本机缓存。
- 页面更新后已对完整内嵌 JavaScript 执行语法编译检查；这属于静态语法检查，不等于真实浏览器端到端测试。
- 原始 Tipsme 单场 JSONL 目前只有一次请求响应，不能作为相邻快照异动的真实验证集。