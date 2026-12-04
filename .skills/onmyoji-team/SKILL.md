# Skill: onmyoji-team — 阵容策略（场景→角色位→御魂→伤害预估→推荐→战斗自学习）

> AI 读本文即可为本账号推荐各场景阵容。数据：`data/scenario_profiles.json`（场景档案）、
> `data/shikigami_roles.json`（式神角色知识）、`data/effectiveness.json`（战斗战绩自学习）。
> CLI：`scripts/team_db.py`（推荐器）、`scripts/damage_est.py`（伤害预估）、
> `scripts/battle_learner.py`（日志学习）、`scripts/efflib.py`（战绩存取）。
> 纯 JSON 运算，recommend 实测 **2~3ms**（预算 <100ms）。全程离线，不碰 adb。

## 1. 数据流与自学习循环

```
onmyoji-state (state/shikigami.json 38式神 + account_report.json 67式神)
        │
        ▼
shikigami_roles.json ──► damage_est.py（base=star²·level/40 归一 × 角色位权重
        │                        × 御魂套装加成 15~30% × 场景克制 → 0-100 相对分）
        ▼
scenario_profiles.json（场景→角色位/御魂/难度/速度）
        │   贪婪填充 + 伤害分排序
        ▼
team_db.py recommend <scenario> ──► 推荐阵容（含缺口提示「缺 XX 位，用 YY 替代」）
        ▲                                │
        │ 战胜率<50% 自动替换低分位         ▼ 实际出战（state/lineups.json 关联）
effectiveness.json ◄── battle_learner.py parse log/当日_oas1.txt
        （scenario × lineup_hash → wins/losses/avg_duration/EMA(α=0.3)）
```

## 2. 与另两个 skill 的依赖

- **onmyoji-state**：候选池与御魂/阵容来源（`state/shikigami.json`、`state/souls.json`、
  `state/lineups.json`）；缺失名用 `account_report.json` 并池（state 优先）。
  其 800ms 快/慢动作约定同样适用；本 skill 全部命令是纯 JSON，无需 OCR。
- **onmyoji-nav**：负责"怎么去界面"。本 skill 产出阵容后，写回
  `state_db.py set lineups <场景键> '["名",...]'`，再由 nav 驱动换队。
  若后续做战斗内自动换队脚本，须遵守 nav SKILL.md §5（RGB、分块 OCR、连点去重等）。

## 3. 常用命令速查

```bash
cd /home/node/OnmyojiAutoScript
T=.skills/onmyoji-team/scripts

# 推荐（场景 id：orochi悲鸣 / sougenbi业原火 / fallen_sun日轮 / realm_raid / exploration / dokan / duel / secret）
python3 $T/team_db.py recommend orochi
python3 $T/team_db.py scenarios          # 列场景
python3 $T/team_db.py roles 天照          # 查角色标签
python3 $T/team_db.py learn 三尾狐 control "实测带控制"   # 补充未知式神（source=learned, conf 0.5）
python3 $T/team_db.py report             # 各场景胜率统计

# 伤害预估（相对估算！非绝对数值）
python3 $T/damage_est.py 天照

# 战斗自学习
python3 $T/battle_learner.py parse log/2026-12-04_oas1.txt
python3 $T/battle_learner.py parse --today
python3 $T/battle_learner.py record orochi --win --duration 60 --lineup "食发鬼,天照,辉夜姬,座敷童子,云外镜"
python3 $T/battle_learner.py report orochi
```

## 4. 角色位标签

`aoe_output`(群输出) `single_output`(单体) `pull_bar`(拉条) `fire`(打火机)
`heal`(治疗) `shield`(护盾) `cleanse`(驱散) `control`(控制) `support_buff`(辅助增伤)
未知式神默认 `unknown`，用 `learn` 补充；learned 条目 confidence 0.5 起步，
与 nav 的 record→verify→毕业 模式同构（本 skill 暂以 learn 直接落盘，毕业机制预留给实战验证后提升 confidence）。

## 5. 自学习协议

1. 调度器跑完战斗后：`battle_learner.py parse --today`
   （日志模式：`Start battle process`→`Get reward`=胜 / `False battle`=败，
   任务上下文取 `Scheduler: Start task \`X\``，映射 Orochi→orochi 等）。
2. 阵容关联 `state/lineups.json`（御魂副本-业原火 等键），按 scenario × lineup_hash 记
   wins/losses/耗时/EMA。
3. `recommend` 时若该场景 win_rate<0.5 → **conservative mode**：自动把伤害分最低的
   1~2 个已填角色位换成次优候选（标记 `←学习替换`），并附战术建议。
4. 数值全是 tunable（`scenario_profiles.json` 标注；伤害公式权重在
   `damage_est.py TEAM_TUNABLE`），EMA α=0.3 在 `efflib.py`。

## 6. 诚实边界

- 伤害分是**同一账号内的相对排序**，不是绝对伤害；没有御魂副属性/技能等级面板，置信度
  上限 0.9。
- `souls.json` 目前只有主属性位置记录（攻击/暴击/速度等），无套装名 → 套装加成走保守
  默认 8%，`soul_set_hit=false`；full_scan 扫到套装名后自动精确命中 15~30% 加成。
- parse 幂等性：同一日志重复 parse 会重复计数（EMA 会漂移），解析新日志前确认没解析过。
- 禁止操作真机 adb（调度器运行中）；本 skill 无任何设备操作。
