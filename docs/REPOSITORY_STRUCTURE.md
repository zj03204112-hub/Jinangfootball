# Repository Structure and File Index

审计日期：2026-12-14  
基准分支：`main`  
本文件所在分支：`chore/repository-structure-index-2026-12-14`

## 1. 本轮范围

本轮只建立目录地图，不移动或删除现有文件。main 分支约有 1,651 个文件，Git tree 未截断。为避免破坏 GitHub Actions、脚本中的硬编码路径、数据库引用及历史追溯，批量移动、重命名、删除必须在独立分支逐项验证。

## 2. 当前目录地图

| 路径 | 当前用途 | 文件数/说明 |
|---|---|---|
| `.github/workflows/` | GitHub Actions 自动采集、更新、审计、回测 | 19 个工作流 |
| `data/` | 结构化比赛数据、赛果、模型评估、赔率归档 | 主数据目录 |
| `data/auto_results/` | 各联赛当前赛季赛果 CSV | 7 个文件 |
| `data/season_match_detail/` | 联赛逐场详情、阵容、球员、事件、射门等 | 954 个文件 |
| `data/season_match_detail_cache/` | Understat 等来源缓存原始数据 | 381 个文件 |
| `data/odds_archive/` | 赔率开终盘、亚盘变盘、市场快照及运行日志 | 5 个文件 |
| `data_pipeline/` | 采集、清洗、建库、预测、回测、复盘、审计程序 | 135 个文件 |
| `database/` | SQL 数据库结构定义 | 1 个文件 |
| `model_validation/` | 模型规格、候选版本、实验代码与验证结果 | 59 个文件 |
| `reviews/` | 赛后复盘、盘口与预测审计 | 8 个文件 |
| `欧国联/` | 欧国联分日期预测、回测和复盘归档 | 19 个文件 |
| `GPT预测/` | GPT 生成的原始预测记录 | 2 个文件 |
| `复盘/` | 其他赛事复盘材料 | 1 个文件 |
| `docs/` | 项目规范、数据范围、输出协议、赔率展示页 | 13 个文件 |
| `scripts/` | 数据库校验、迁移和辅助脚本 | 6 个文件 |
| `tests/` | 候选模型单元测试 | 5 个文件 |
| `archive/` | 历史归档产物 | 1 个文件 |

## 3. 根目录文件

- `README.md`：项目入口说明。
- `football_model_database.sqlite`：约 63.3 MB 的 SQLite 数据库。暂不移动、不重建、不覆盖；先完成只读结构与关系审计。
- `probe_result.txt`：来源探测结果，需确认是否仍被工作流或脚本引用后再决定归档。

## 4. 关键数据边界

### 赔率与盘口
- `data/odds_archive/odds_open_close.csv`：欧赔/让球等开盘、终盘归档。
- `data/odds_archive/asian_movement.csv`：亚盘变化记录。
- `data/odds_archive/titan_movement.csv`：球探盘口变动数据。
- `data/odds_archive/sgodds_markets.csv`：多市场赔率数据。
- `docs/odds/`：赔率展示页面及其数据文件。

现有文件不等于已满足“每场至少10家公司、每家公司开盘—每次变盘—终盘”的新标准。新采集数据应另设独立数据表/目录，保留公司、来源、采集时间和原始记录，不覆盖旧归档。

### 模型与验证
- `model_validation/` 保存候选模型和实验产物。
- V5.1 是冻结基线；整理过程中不得修改模型规则、参数或历史预测快照。
- V5.2 等候选实验与正式生产版本必须继续隔离。

### 预测与复盘
- `GPT预测/`、`欧国联/`、`复盘/`、`reviews/` 中的历史文件属于审计记录，不应覆盖或删除。
- 原始预测、赛后结果和复盘结论应分开保存。

## 5. 建议的目标结构（尚未执行）

```text
.github/workflows/          自动化工作流（路径保持稳定）
data/
  results/                  联赛赛果
  match_details/            逐场阵容、球员、事件与技术统计
  source_cache/             原始来源缓存
  odds/
    snapshots/              各公司盘口时间序列
    opening_closing/         开盘/终盘归档
    raw/                     原始响应
  database/                 数据库文件（迁移前须检查所有引用）
data_pipeline/
  collectors/               数据采集
  transforms/               清洗、映射、标准化
  predictions/              预测生成与快照
  reviews/                  赛后复盘
  audits/                   数据与追溯审计
model_validation/
  specs/                    模型规格
  experiments/              候选实验
  reports/                  验证报告
reviews/                    不可覆盖的历史复盘
docs/                       项目规范与使用说明
tests/                      自动化测试
archive/                    只读历史归档
```

该结构是目标建议，不代表目录已创建或文件已移动。

## 6. 下一阶段整理顺序

1. 检查脚本、工作流、README 中的文件路径引用。
2. 检查根目录 SQLite 数据库：完整性、表结构、行数、关联关系；只读操作。
3. 生成全仓库文件清单：路径、大小、类型、用途、是否被代码引用。
4. 标记重复文件、过期临时文件、孤立文件；只给建议，不自动删除。
5. 先整理文档索引和说明文件。
6. 对可安全移动的文件分批迁移，每批运行相关测试和工作流。
7. 最后再处理大文件、缓存和历史归档；保持原始数据可追溯。

## 7. 保护规则

- 不删除或覆盖历史预测、赛果、复盘和原始赔率记录。
- 不修改 V5.1 正式模型及其历史快照。
- 不将候选模型实验并入正式生产流程。
- 不将缺失数据用估算值补齐。
- 不把不同公司的盘口合并成单一平均值。
- 未完成路径依赖检查前，不移动 SQLite、工作流引用文件或采集脚本。