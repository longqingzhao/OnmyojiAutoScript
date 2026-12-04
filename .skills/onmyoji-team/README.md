# onmyoji-team — 阴阳师阵容策略 skill（推荐器 + 战斗自学习）

第三个项目级 skill（依赖 `onmyoji-nav`、`onmyoji-state`）。按账号资源（式神/御魂）
为每个场景生成推荐阵容，并用战斗日志自学习持续纠偏。

## 文件结构

```
.skills/onmyoji-team/
├── SKILL.md                    # AI 入口：数据流、命令速查、自学习协议
├── README.md                   # 本文件
├── data/
│   ├── scenario_profiles.json  # 8 个场景档案（角色位/御魂/难度/速度，tunable）
│   ├── shikigami_roles.json    # 71 条式神角色知识（builtin + learned 可扩展）
│   └── effectiveness.json      # 战绩：scenario × lineup_hash → wins/losses/EMA
└── scripts/
    ├── team_db.py              # 推荐器 CLI（recommend/scenarios/roles/learn/report）
    ├── damage_est.py           # 相对伤害预估引擎（0-100 分 + 置信度）
    ├── battle_learner.py       # 日志解析 + 手动记录 + 报表
    └── efflib.py               # 战绩存取（原子写，EMA α=0.3）
```

## 快速开始

```bash
python3 .skills/onmyoji-team/scripts/team_db.py recommend orochi
python3 .skills/onmyoji-team/scripts/battle_learner.py parse --today
python3 .skills/onmyoji-team/scripts/team_db.py recommend orochi   # 战败后会给出替换建议
```

## 性能

纯 JSON 运算，无 OCR / 无 adb。`recommend` 实测 1.5~3ms（预算 <100ms）。
数据写入全部 `*.tmp + os.replace` 原子写（与 onmyoji-state 同模式）。

## 验证记录（2026-12-04，全部离线）

1. `recommend orochi / sougenbi / fallen_sun` 各输出 5 个角色位推荐（含御魂建议与伤害分）。
2. `battle_learner.py parse log/2026-12-04_oas1.txt` 学到 3 条：
   orochi=LOSE(33.3s)、sougenbi=WIN(193s)、fallen_sun=LOSE(184.9s)。
3. 学后 `recommend orochi` 进入 conservative mode，自动替换 2 个角色位（输出 diff 确认变化）。
4. 缺口提示：模拟无 fire/heal 候选时输出「缺 XX 位，建议用 YY 替代或练 ZZ」。
5. 全部脚本 `ast.parse` 通过。
