# onmyoji-nav — 阴阳师真机交互 Skill

项目级「AI ↔ 真机游戏」交互技能包：点击 / 滚动 / 打开任意界面，数据驱动 + 自学习。

## 文件结构

| 文件 | 作用 |
|---|---|
| `SKILL.md` | skill 主文件，AI 读完即会用（环境/工作流/命令/踩坑/自学习协议） |
| `nav_graph.json` | 导航知识库（可信层）：33 页面 check + 44 条已验证边 |
| `nav_learned.json` | 自学习存储（候选层）：运行时新发现的边，含 hits/misses |
| `scripts/nav_db.py` | CLI：query / record / verify / dump（AI 与运行时共用） |
| `scripts/self_learn.py` | 自学习更新器：扫 log/ 与源码线索提取 candidate，幂等 |

## 安装

无需安装：目录位于仓库根 `.skills/onmyoji-nav/`，运行时通过
`tasks/GameUi/hotfix_assets.py` 自动读取（文件缺失自动回退原硬编码逻辑）。
无外部依赖（仅 python3 + json；OCR/模板依赖项目内 cv2/RuleImage 已有）。

## 如何让 AI 使用

1. 让 AI 读 `.skills/onmyoji-nav/SKILL.md`（一两千 token 即可掌握全部协议）；
2. AI 按 SKILL.md §2 工作流：截图→720p→识别页面→`nav_db.py query` 取边→执行→验证；
3. 探索到新路径时按 §6 协议 `record`，验证后 `verify`。

## 自学习循环（探索 → record → verify → 毕业）

```
探索新界面/新皮肤入口
  └─ nav_db.py record page_main page_xxx --type ocr --keyword 召唤 --roi 0,58,1050,500
       （写入 nav_learned.json, confidence=0.4, hits=1）
实际使用成功 → nav_db.py verify <edge_id> --ok    （hits+1, confidence+0.1）
使用失败     → nav_db.py verify <edge_id> --fail  （misses+1, confidence-0.2）
毕业条件     hits>=3 且 misses==0 且 confidence>=0.7
  └─ nav_db.py dump 查看 graduation_candidates → 人工/自动把该边合并进 nav_graph.json
降级条件     misses>=2 → confidence<=0.1 自动删除
定期批处理   scripts/self_learn.py [--dry-run]（从 log/ 提取 hotfix OCR 命中坐标等）
```

## 运行时集成

`tasks/GameUi/hotfix_assets.py`：`apply_gameui_hotfix()` 现优先加载 nav_graph+nav_learned
的边（confidence 降序逐个尝试），全 miss 回退原模板/OCR 兜底；成功导航自动 record。
nav 文件缺失/损坏零影响（容错包裹）。
