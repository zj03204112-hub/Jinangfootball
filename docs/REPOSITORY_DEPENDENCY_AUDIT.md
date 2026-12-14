# 仓库路径依赖审计（第一轮）

审计日期：2026-12-14  
审计分支：chore/repository-structure-index-2026-12-14  
范围：检查该分支 19 个 GitHub Actions workflow 的入口脚本、触发路径和数据提交目标。尚未完成全仓库 Python import/动态路径扫描。

## 结论

1. 暂不移动 data_pipeline/、scripts/、model_validation/ 中的脚本。多个 workflow 直接以固定路径执行脚本，push 触发器也绑定这些路径。
2. 暂不移动 data/ 或根目录 football_model_database.sqlite。workflow 对数据库存在直接读写，既有只读审计也有会提交数据库的更新任务。
3. 自动化任务必须分级：赔率归档、赛季采集、球员数据更新、历史清理等会写入并提交数据；football-db-audit.yml 是 contents: read 的审计任务。
4. probe_result.txt 被 .github/workflows/probe.yml 生成并提交，不能直接删除或改名。
5. V5.2/V5.3 候选验证 workflow 绑定 model_validation/ 与 tests/ 下的明确路径。候选实验与 V5.1 冻结基线必须隔离。
6. 本轮没有移动、删除或修改任何生产数据、数据库、模型代码；也没有执行任何 workflow。数据库内容审计仍未完成。

## 关键入口依赖（从 workflow 文本提取）

| Workflow | 执行入口/关键依赖 | 风险 |
|---|---|---|
| api-football-update.yml | scripts/fetch_api_football.py；写入 data/api_football | 脚本和输出目录不可直接改名 |
| collect-season-match-detail.yml | data_pipeline/fetch_season_results_lineups_xg.py；写入 data/season_match_detail | 触发路径和数据目录固定 |
| enrich-premier-league-understat.yml | data_pipeline/enrich_premier_league_understat.py；写入 season_match_detail 与 season_match_detail_cache | 缓存目录固定 |
| football-data-update-v3.yml | scripts/migrate_player_schema.py、data_pipeline/collect_fotmob_player_data.py、build_lineup_projection.py、compare_models.py 等；直接更新根目录 SQLite | 高风险写入任务 |
| football-data-update.yml | scripts/fetch_current_season.py；写入 data/auto_results | 脚本和输出目录固定 |
| football-db-audit.yml | audit_existing_sqlite_readonly.py、audit_existing_sqlite_relations.py、audit_draw_odds_movement.py、first_round_draw_goal_tail_experiment.py | 只读权限；可作为数据库审计入口 |
| odds-archive.yml | archive_odds.py、collect_sgodds_markets.py、collect_titan_movement.py、collect_asian_movement.py、build_match_detail.py、build_match_page.py、build_odds_page.py | 高频生产采集和提交 |
| prediction-traceability.yml | audit_prediction_traceability.py、prediction_snapshot_writer.py、test_prediction_snapshot_writer.py | 会提交审计报告；不要混入只读工作流 |
| probe.yml | 生成并提交 probe_result.txt | 文件仍被自动化引用 |
| prune-football-history.yml | prune_football_history.py；直接修改 football_model_database.sqlite | 高风险破坏性操作，必须单独审批 |
| v4-decision-layer-calibration.yml | data_pipeline/v4_decision_layer_calibration.py | 入口路径固定 |
| v5-2-candidate-engine-tests.yml | model_validation/v5_2_*、tests/test_v5_2*.py | 候选模型路径固定 |
| v5-2-market-lambda.yml | model_validation/v5_2_market_lambda.py、tests/test_v5_2_market_lambda.py | 候选模型路径固定 |
| v5-3-market-close-backtest.yml | model_validation/backtest_v5_3_market_close.py、ablation_v5_3_tail.py、fixtures/v5_3_unl_20261114_15.csv | 绑定实验分支和样本路径 |

## 目前不应做的操作

- 不把 data_pipeline 脚本批量移动到 collectors/predictions/backtests 等子目录。
- 不移动或重命名根目录 SQLite 数据库。
- 不清理 probe_result.txt、缓存或“看似重复”的历史文件。
- 不更改 V5.1、历史预测快照、原始盘口数据或复盘记录。
- 不把候选实验 workflow 接入正式预测流程。

## 下一阶段

1. 对 135 个 data_pipeline 文件逐个检查用途、输入、输出、数据库副作用和被谁调用。
2. 扫描 Python import、相对路径、shell 命令、README、workflow 的完整路径引用，生成旧路径→新路径映射。
3. 对重复/孤立文件只生成候选清单，不自动删除。
4. 先做文档和脚本说明整理；只有依赖检查完成后，才分批迁移脚本。
5. SQLite 单独执行只读审计，并保留数据库文件哈希；不通过整理分支修改数据库。
