# Tipsme Probe 导入包增强

- 日期：2026-12-16
- 生产模型：V5.1 未修改
- 采集策略：仍为手动单次请求，不增加轮询或定时任务。

## 本次改动

1. 自动选择下一场赛程时，复用该次 fixture-list 响应中已经取得的主队、客队、联赛和开赛时间，不额外请求单场详情。
2. `tipsme_probe.py` 新增可选 `--match-meta` 参数，将已核实的比赛元数据写入每条原始采集记录。
3. GitHub Actions 在采集后生成 `tipsme_bundle.json`，包含原始 records 与 matches 元数据，能直接导入 Odds Radar V4 页面。
4. Artifact 同时保留原始 JSONL、导入 bundle，以及可用时的 match metadata JSON；原始响应不被标准化结果替代。

## 两次真实采集验证步骤

1. 手动运行 workflow，`target_branch` 选择 `feature/odds-radar-v4-independent`，`match_id` 留空，自动选出一场未开赛比赛。
2. 下载 artifact，记录输出中的 Tipsme match ID 和第一条 `fetched_at_utc`。
3. 在同一比赛仍未开赛时，再手动运行 workflow；这次将第一轮的同一个 match ID 填入 `match_id`。
4. 下载第二个 artifact。将两次的 `tipsme_bundle.json` 或 JSONL 一起导入页面。页面会按 match ID 合并比赛元数据，按独立采集时间保留快照。
5. 核对同一 bookmakerId、market、selection 是否存在两个不同 `fetched_at_utc`，再检查异动事件。

## 额度与证据限制

- 自动选择只使用一次 fixture-list 请求；赔率采集仍是一轮一次 odds 请求。
- 第二轮指定 match ID，不再请求 fixture-list。
- 两轮合计通常为两次一般赔率请求，另加第一轮的一次 fixture-list 请求。
- 不能把同一响应内的开盘与最新字段当作两个采集时间。
- 这次只改进采集数据的元数据与导入封装；尚未触发新 API 请求，因此没有新增真实盘口样本。
- 小时级采集仍关闭。
