# onmyoji-state — 阴阳师账号状态档案 Skill

项目级「账号记了什么」技能包：式神/御魂/资源/阵容/庭院皮肤，随游戏进行增量自更新。
**硬性预算：每个识别/查询/更新动作 ≤800ms**；慢操作（全量扫描）走后台 collector。

## 与 onmyoji-nav 的协作

```
onmyoji-nav ：怎么去      —— 截图 → 识别页面 → 查导航边 → 点击 → 验证
onmyoji-state：到了记什么  —— 到达界面后读/写账号状态，或触发后台 collector 全量盘点
```

典型组合任务：
1. nav 打开「式神录」→ state `collectors.py full_scan`（后台）→ `state_db.py import-scan` 增量合并；
2. nav 回到庭院（任意皮肤下）→ state `quick_resources --field gold`（<800ms 单块 OCR）把金币写回 resources.json；
3. 任务收尾 hook：先 `quick_resources --field <资源>`，再 `state_learn.py` 生成变化摘要到 `state/CHANGELOG.md`。

## 文件结构

| 文件 | 作用 |
|---|---|
| `SKILL.md` | skill 主文件（数据模型 / 800ms 预算 / 触发方式 / AI 示例） |
| `state/shikigami.json` | 式神：star/level/skins/skills |
| `state/souls.json` | 御魂：按位置/类型索引，主副属性与等级 |
| `state/resources.json` | 金币/勾玉/体力/蓝票等 |
| `state/lineups.json` | 阵容槽位 → 式神名列表 |
| `state/meta.json` | 庭院皮肤 / last_full_scan / 版本号 |
| `state/history.jsonl` | 写入审计（append-only） |
| `state/CHANGELOG.md` | 自学习变化时间线 |
| `scripts/state_db.py` | CLI：get / set / diff / commit / import-scan / history（全部快动作） |
| `scripts/collectors.py` | 慢操作框架：full_scan / quick_resources（单字段 <800ms） |
| `scripts/state_learn.py` | 变化摘要生成器 → CHANGELOG.md |

## 800ms 实测（2026-12-04，i5 宿主机，仓库本机 python3 + oas conda OCR 模型）

| 动作 | 实测 | 预算 |
|---|---|---|
| `state_db.py get` | 0.1–0.2 ms | ✓ |
| `state_db.py set`（含原子写+审计） | 8.2 ms（write 7.9 ms） | ✓ |
| `state_db.py diff`（38 式神全量展平对比） | 0.8 ms | ✓ |
| `state_db.py import-scan`（diff 38 条） | 0.5–0.6 ms | ✓ |
| `state_db.py commit`（5 份 JSON 校验） | 0.4–0.5 ms | ✓ |
| `quick_resources --field gold/jade/stamina`（截图干跑 courtyard_720.png，分块 3x OCR） | 537.0 / 453.6 / 446.5 ms | ✓ |
| `quick_resources --field all`（三块连扫） | 1300.3 ms | ✗ 慢路径，后台用 |

注意：整条资源栏（0-80px 全宽）一次 OCR 实测 ~2517.8 ms——必须分块；OCR 模型冷启动数秒，
常驻进程应复用 TextSystem（计时从帧就绪后开始）。

## 安装

无需安装：仓库根 `python3`（快动作零依赖）；
OCR 需项目 conda 环境（`/home/node/.dsh/.conda/envs/oas/bin/python3`，含 ppocronnx/onnxruntime）。
