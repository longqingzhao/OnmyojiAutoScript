# Skill: onmyoji-state — 阴阳师账号状态档案（增量自更新）

> AI 读本文即可查询/写入账号状态（式神/御魂/资源/阵容/庭院皮肤）。
> 数据在 `state/*.json`，CLI：`scripts/state_db.py`（快）与 `scripts/collectors.py`（慢）。
> **硬性预算：本 skill 的每个识别/查询/更新动作 ≤ 800ms。**
> 与 `onmyoji-nav` 分工：nav 负责"怎么去界面"，state 负责"到了之后记什么"。

## 1. 数据模型（state/*.json）

| 文件 | 结构 | 示例 |
|---|---|---|
| `shikigami.json` | `{名字: {star, level, skins, skills:{skill1:lv}, updated_at}}` | `{"玉藻前":{"star":6,"level":40,"skins":["默认"],"skills":{"skill1":5},"updated_at":...}}` |
| `souls.json` | `{位置号: {类型名: [条目]}}`，条目含 `{pos,type,star,level,main:{attr,val},sub:[{attr,val}]}` | `{"2":{"攻击加成":[{...}]}}` |
| `resources.json` | `{gold, jade, stamina, blue_ticket, ap, ... , updated_at}` | `{"gold":15010000,"jade":2254,"stamina":31000,...}` |
| `lineups.json` | `{槽位名: [式神名,...]}` | `{"地域鬼王":["玉藻前","烬天玉藻前",...]}` |
| `meta.json` | `{courtyard_skin, last_full_scan, version, notes}` | — |
| `history.jsonl` | 每次写一行 `{ts,file,op,key,old,new,ms}`（append-only 审计） | — |

所有 JSON 均为**原子写**（写 `*.tmp` 后 `os.replace`），并发安全。

## 2. 800ms 预算策略（核心设计）

**快动作（必须 ≤800ms，禁止放大图区域 / 禁止全量扫描）**：
- `state_db.py get <file> <key>` / `set <file> <key> <value>` / `diff` / `commit` / `import-scan`——
  纯本地 JSON 读写，实测 <20ms；`set` 会打印耗时作为预算证据。
- `collectors.py quick_resources --field gold`——截一帧后只裁剪顶部资源栏**单个分块**
  （约 170x50 px，3x 放大，参考 hotfix_assets.py 分块技巧），实测 ~350-430ms。
  多字段连扫（--field all，~1100ms）**超过 800ms，属慢路径**，勿在交互回合内同步调用。

**慢操作（collector，后台异步，几十秒~几分钟）**：
- `full_scan`：调 `dev_tools/account_scanner.py` 全量扫式神录/御魂 → `account_report.json`。
- `quick_resources --field all`：全资源栏分块 OCR。
- 产出后由 `import-scan` / `state_learn.py` 与旧 state **diff，只合并变化项**（增量提交）。

规则：AI 交互回合里只做快动作；慢 collector 用后台任务跑
（`nohup python3 .skills/onmyoji-state/scripts/collectors.py full_scan ... &`），
跑完后再 import-scan 合并。

## 3. 更新触发方式

1. **手动**：AI 到达界面截图后直接 `set`（如点开式神详情看到升星 → `set shikigami 玉藻前.star 6`）。
2. **任务结束 hook**：任务脚本收尾时调用 `collectors.py quick_resources --field gold`（单块 <800ms）
   把资源变化写回；大型任务（如御魂副本连刷结束）后台跑 `full_scan`。
3. **定时**：每天一次 `full_scan` + `state_learn.py`（详见 automation/定时任务，prompt 里写完整命令）。

## 4. 常用命令速查

```bash
cd /home/node/OnmyojiAutoScript
S=.skills/onmyoji-state/scripts

# 查（快）
python3 $S/state_db.py get resources gold
python3 $S/state_db.py get shikigami 玉藻前
python3 $S/state_db.py get souls 2

# 写（快，含时间戳+原子写+历史，打印耗时）
python3 $S/state_db.py set resources gold 15200000
python3 $S/state_db.py set shikigami 玉藻前.star 6
python3 $S/state_db.py set meta courtyard_skin 金蓝绘忆

# diff 两份状态 / 合并扫描报告（快）
python3 $S/state_db.py diff state/shikigami.json <other.json>
python3 $S/state_db.py import-scan account_report.json          # diff 出新增/变化条目并合并
python3 $S/state_db.py history                                   # 查看写入审计

# 慢 collector（后台）
python3 $S/collectors.py full_scan --config oas1 &               # 全量扫描
python3 $S/collectors.py quick_resources --field gold            # 单字段资源 OCR（<800ms）
python3 $S/collectors.py quick_resources --field all             # 全栏（慢，~1.1s，异步用）
python3 $S/state_learn.py                                        # 变化摘要 → state/CHANGELOG.md
```

## 5. AI 使用示例

```
用户：「我现在金币够不够升级这个御魂？」
AI：  python3 $S/state_db.py get resources gold        （<20ms，直接答）

用户：「帮我把玉藻前的技能升级记一下，刚才升到了 5 级」
AI：  python3 $S/state_db.py set shikigami 玉藻前.skills.skill1 5

用户：「盘点一下我的账号」
AI：  nohup python3 $S/collectors.py full_scan &        （后台，几分钟）
      完成后 → python3 $S/state_db.py import-scan account_report.json
              python3 $S/state_learn.py
      向用户汇报 CHANGELOG.md 里的变化摘要
```

## 6. 约定与踩坑

1. 字段名以游戏内为准（如 `stamina` 存数值 31000，显示层自行转「3.1万」）。
2. `set` 路径用 `.` 分隔（`玉藻前.star`）；不存在的父键自动创建。
3. 数值型字段写非法值会被拒（resources 下仅接受 int/float）。
4. OCR 资源栏分块 ROI（720p，实测 courtyard_720.png）：
   `gold=(495,10,665,60)  jade=(695,10,840,60)  stamina=(875,10,1015,60)`；
   必须分块 3x 放大——整条栏一次 OCR 实测 ~2.5s，超预算。
5. OCR 模型冷启动（首次加载 det/rec onnx）~数秒：常驻进程复用模型，勿每条 OCR 新起进程。
6. `import-scan` 只增改不删：账号里卖掉的式神/御魂由 `full_scan` 的 diff 报告标记
   `removed`，人工确认后再手动删（防误扫漏检丢数据）。
