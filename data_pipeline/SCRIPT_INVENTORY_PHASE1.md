# data_pipeline 脚本盘点（第一阶段）

审计日期：2026-12-14  
分支：chore/repository-structure-index-2026-12-14  
目录 Python 文件：131 个（本轮清点）  
本轮深读：12 个关键脚本；其余脚本尚未逐个核实，分类不得视为完整结论。

## 一、已核实的脚本分组

| 逻辑类别 | 文件 | 已确认用途/风险 |
|---|---|---|
| 数据库构建/写入 | build_football_db.py | 从 football-data.co.uk 拉取赛果；写入根目录 SQLite；包含 INSERT 与 commit |
| 特征构建 | build_features.py | 从 matches 等表生成特征；数据库写入，不能当作纯分析脚本 |
| 高级特征 | build_advanced_features.py | 创建 advanced_team_features 并清空后重建；有 DELETE，属于可破坏性数据库写入 |
| 预测/市场分析 | predict_full.py | 读取市场/球队数据，调用 market_model.py、titan_odds.py；本轮未发现数据库写入 |
| 比分预测 | predict_scoreline.py | 请求 Sporttery 赛程/比分赔率接口；输出写到 model_validation/scoreline_predictions.json |
| 让球卡片 | predict_handicap_card.py | 请求 Sporttery 接口；输出写到 model_validation/handicap_card.json |
| 模型评估 | compare_models.py | 基于 SQLite 历史比赛计算模型对比，输出 data/model_comparison.json |
| 球员数据采集 | collect_player_data.py | 请求 SofaScore；向 SQLite 写入球员/事件映射数据 |
| 球员数据采集 | collect_fotmob_player_data.py | 请求 FotMob；写入 SQLite 球员比赛数据 |
| 增量比赛采集 | update_datasets_incremental.py | 采集逐场详情 CSV/JSON，随后调用 SQLite 导入程序；依赖固定目录 |
| CSV→SQLite 导入 | import_datasets_to_sqlite.py | 对 dsl_* 命名空间执行按联赛删除再重插；有事务写入，不能误判为只读 |
| 历史清理 | prune_football_history.py | 按滚动三年窗口删除部分比赛相关行；先备份并输出审计报告，但属于高风险破坏性操作 |

## 二、关键风险与需要处理的事项

1. **数据库写入脚本必须单独分区。** build_football_db.py、build_features.py、build_advanced_features.py、collect_player_data.py、collect_fotmob_player_data.py、import_datasets_to_sqlite.py 都直接触及 SQLite。
2. **高级特征重建有清表行为。** build_advanced_features.py 会执行 DELETE FROM advanced_team_features 后重建；执行前必须核对目标表、备份和行数。
3. **增量导入有删除再插入语义。** import_datasets_to_sqlite.py 的设计是按联赛删除 dsl_* 行后重载，虽然目标命名空间独立，仍需检查事务和输入覆盖范围。
4. **历史清理策略需要重新审阅。** prune_football_history.py 当前按三年滚动窗口清理，而此前用户曾要求审计并保留四年历史。该工作流会修改并提交 SQLite；本轮不执行、不触发、不更改它。应先确认保留期限，再决定是否停用或调整。
5. **预测程序也可能有文件副作用。** predict_scoreline.py 和 predict_handicap_card.py 将结果写入 model_validation/，不能简单按“预测脚本”移动而不更新输出路径。
6. **相对路径依赖明显。** 多个脚本直接使用 football_model_database.sqlite、data/、model_validation/ 路径。迁移必须先改为稳定的仓库根路径或集中配置，并兼容现有 workflow。
7. 本轮检查不代表完整安全审计：还未逐行审查所有 SQL、事务边界、外部 API、动态导入和所有调用方。

## 三、推荐目标分组（先做逻辑索引，不马上移动）

- collectors/：外部数据采集（SofaScore、FotMob、Sporttery、盘口源等）
- database/：数据库构建、导入、增量更新、迁移、清理
- features/：基础特征和高级特征构建
- predictions/：赛前预测、比分矩阵、让球卡片
- evaluation/：模型对比、回测、校准
- reviews/：赛后复盘、原因分析
- audits/：只读审计、数据质量检查、追溯检查
- market/：盘口去水、变盘、市场信号处理
- reports/：页面、卡片和报告生成
- shared/：加密、标准化、通用辅助模块

以上仅是分类索引建议。现有路径继续作为运行入口，直到依赖扫描、兼容层和测试通过。

## 四、下一步执行顺序

1. 继续盘点剩余脚本，重点是盘口采集、市场计算、回测和审计脚本。
2. 扫描脚本之间的 import、sys.path、subprocess 调用和文件路径引用。
3. 对所有数据库写入脚本标注：写入表、DELETE/UPDATE/INSERT、事务、备份和默认运行参数。
4. 生成脚本清单 CSV/Markdown，区分已深读、仅按文件名初分、未检查。
5. 先添加兼容入口和说明，再考虑实际移动；不自动删除、不修改生产模型、不合并 main。
