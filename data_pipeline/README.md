# 数据流水线脚本目录

本目录包含数据采集、清洗、数据库构建、预测、回测、赛后复盘、审计及页面构建程序。本阶段只建立逻辑分类，不移动脚本。

## 逻辑分类
| 类别 | 典型脚本/前缀 |
|---|---|
| 赔率/盘口采集 | `collect_*odds*`, `collect_*movement*`, `archive_odds.py`, `titan_odds.py` |
| 比赛/球员采集 | `collect_*`, `fetch_season_results_lineups_xg.py` |
| 数据库维护 | `build_football_db.py`, `import_*`, `update_datasets_incremental.py`, `prune_football_history.py` |
| 预测 | `predict_*`, `daily_card.py`, `tonight_report.py` |
| 回测/评估 | `backtest_*`, `eval_*`, `compare_models.py`, `market_lambda_chronological_backtest.py` |
| 复盘/分析 | `review_*`, `analyze_*`, `scan_market_bias.py` |
| 审计/追溯 | `audit_*`, `prediction_snapshot_writer.py`, `prediction_traceability_contract.md` |
| 页面构建 | `build_match_page.py`, `build_odds_page.py`, `build_match_detail.py` |

## 执行规则
- 移动脚本前必须扫描 workflow、Python import、相对路径和命令行引用。
- 数据库审计优先使用只读连接；生产数据库不得由整理任务写入。
- 预测快照追加写入，不覆盖历史。
- 脚本重构后运行对应 tests 和 workflow；未验证前不合并 main。

## 整理原则
- 按功能分类，不按文件名猜测用途；脚本用途以代码和调用关系为准。
- 共享工具、兼容入口和历史脚本先标记，不直接删除。
- 大型重构采用小批次迁移，每批保留迁移前后路径映射。