# Skill: onmyoji-nav — 阴阳师真机界面交互（点击/滚动/导航）

> AI 读本文即可在本项目与真机阴阳师交互。配套数据：`nav_graph.json`（已验证导航知识）、
> `nav_learned.json`（自学习候选）、`scripts/nav_db.py`（查询/记录 CLI）。
> 全程坐标空间 = **720p (1280x720)**，与 `input tap` 一致。

## 1. 环境准备

- **adb**（dsh 容器内 client-only，禁止起 server、禁止 kill-server）：
  ```bash
  export ANDROID_ADB_SERVER_ADDRESS=172.18.0.1
  export ANDROID_ADB_SERVER_PORT=5037
  /opt/android-sdk/platform-tools/adb devices
  ```
- **截图换算公式**（关键！）：
  ```bash
  adb exec-out screencap -p > raw.png          # 1080x2280 竖屏画布
  # 游戏内容只占中段：裁剪后缩放
  python3 -c "import cv2; cv2.imwrite('720p.png', cv2.resize(cv2.imread('raw.png')[836:836+608,:], (1280,720)))"
  ```
  即 `img[836:836+608,:] → resize (1280,720)`。此后一切坐标/ROI 都在 720p 空间；
  真机已 `wm size 1280x720`，`input tap X Y` 直接用 720p 坐标。
- **截图必须转 RGB**：项目模板（RuleImage）是 RGB 三通道，opencv 默认 BGR。
  做 `cv2.matchTemplate` 前必须 `cv2.cvtColor(img, cv2.COLOR_BGR2RGB)`，否则全部假阴性。
- Python：仓库根目录直接 `python3`，依赖 cv2 已就绪（离线任务无需安装）。

## 2. 核心工作流（每次交互循环）

```
1. 截图 → 按上式转 720p RGB
2. 识别当前页面：遍历 nav_graph.json["pages"][*]["check"] 模板（在 check.roi 区域内 matchTemplate，
   ≥ threshold 即命中；都不中 → 先关弹窗（见 §3）再重试）
3. 查导航边：python3 .skills/onmyoji-nav/scripts/nav_db.py query <from_page> <to_page>
   返回按 confidence 降序的动作列表，逐个尝试：
   - {"type":"template"}: roi(=roi_back) 区域内搜 roi_front 模板，命中则点击命中点中心
   - {"type":"ocr"}: 在 roi 区域 OCR 找 keyword，点击文本框中心（小字需分块 3x 放大，见 §5）
   - {"type":"coords"}: 直接 tap xy（最后手段，皮肤轮换下易失效）
   - {"type":"swipe"}: from_xy → to_xy 翻页
4. 执行动作（adb input tap X Y）
5. 验证：重新截图，确认 to_page 的 check 模板命中（或关键文本变化）。
   成功 → `nav_db.py verify <edge_id> --ok`（learned 边）；失败 → `--fail`
6. 新发现的成功路径 → `nav_db.py record ...` 记入 nav_learned.json
```

跨页导航：图不连通时经由枢纽页（page_main / page_exploration / page_town）中转，
如 `query page_main page_exploration` + `query page_exploration page_realm_raid`。

## 3. 常用命令速查

```bash
ADB="/opt/android-sdk/platform-tools/adb"
$ADB shell input tap 940 150                  # 点击（720p 坐标）
$ADB shell input swipe 1100 500 200 500 500   # 滑动/翻页（duration ms）
$ADB shell input keyevent 4                   # 返回键（兜底退出界面）

# 等待加载：截图循环 0.5s 间隔，直到目标 check 模板命中或 10s 超时
# 关弹窗（按序尝试，命中即点）：
#   商店红叉  roi [953,91,215,121] 模板 additional_ad_close_red.png
#   通用红返回 ui_ui_back_red.png / 圆圈返回 ui_ui_back_circle.png / 黄返回 ui_ui_back_yellow.png
#   确认弹窗  I_UI_CONFIRM / I_UI_CANCEL_SAMLL（GlobalGame）
# 导航知识库：
python3 .skills/onmyoji-nav/scripts/nav_db.py query page_main page_exploration
python3 .skills/onmyoji-nav/scripts/nav_db.py record page_main page_summon --type ocr --keyword 召唤 --roi 0,58,1050,500
python3 .skills/onmyoji-nav/scripts/nav_db.py verify <edge_id> --ok    # 或 --fail
python3 .skills/onmyoji-nav/scripts/nav_db.py dump
python3 .skills/onmyoji-nav/scripts/self_learn.py --dry-run
```

## 4. 已知界面清单与入口

见 `nav_graph.json`：`pages` 33 个页面（每个带 check 模板与 ROI），`edges` 44 条导航边
（庭院 13 个入口、探索 12 个子区、町中 6 个子区、寮/突破互转、通用关弹窗边等）。
低 confidence + `source=unverified` 的边（邮箱/庭院事务/式神录翻页滑动）表示尚未验证，
优先用 OCR 探索后 `record`。

## 5. 踩坑手册（务必逐条遵守）

1. **庭院皮肤每登录随机轮换（≥5 种）**：秋景/夜樱/金蓝绘忆/雪月夜/回归皮肤——探索、町中、图鉴等
   入口外观和位置各不相同。必须用多模板候选组合（click_any 语义：命中哪个点哪个）+ OCR 关键字兜底，
   禁止单一固定坐标。
2. **RGB 假阴性**：模板与截图必须同色彩空间（RGB）。BGR/RGB 不匹配时 threshold 0.8 的模板
   匹配得 ~0.5，看起来像"页面不对"，实为假阴性。
3. **OCR 整图小字漏检**：PPOCR 限边 960 会压缩整图小字。竖排小字牌（如「探索」「召唤」）必须
   **分块 3x 放大扫描**：按 x=0/300/600/750 切 350px 宽条带，`resize fx=3,fy=3 INTER_CUBIC` 后 OCR，
   坐标除以 3 映射回原图再点击（参考 hotfix_assets.py `_ocr_band_scan_generic`）。
4. **竖排字拆字**：竖排「探索」有时只检出「索」，OCR 关键字要准备双关键字（探/索）。
5. **夜晚视角**：默认庭院标志 I_CHECK_MAIN（threshold 0.95）夜晚仅 ~0.59，会被误判 unknown。
   页面判定用组合 `I_CHECK_MAIN_ANY`（主标志 OR 回归标志 OR 底部组队图标——后者昼夜皮肤均稳定）。
6. **闭庭模式**：HUD 消失，坐标点击可能落空；先确认庭院标志命中再操作。
7. **弹窗干扰**：下载/USB 调试/MPay 广播弹窗随时出现；每次截图后先检测并关闭已知弹窗
   （§3 关弹窗序列）再执行导航动作。
8. **禁止同名 control_name 连点**：同一 control_name 在冷却期内连续点击会被去重丢弃。
   循环重试点击时换 control_name 或加间隔。
9. **觉醒/大蛇等页面有加载动画**：check 模板 ROI 选动画结束后的稳定区域（assets 注释已标），
   截图验证要留等待。
10. **六道之门入口轮换**：探索右下角入口位随当前活动轮换（月之海/香行域/…6 套模板候选）。
11. **点击后必须验证**：tap ≠ 导航成功；以 to_page check 模板命中（或文本变化）为准。

## 6. 自学习协议

### 6.1 record / verify（原有）

- **记录**：探索发现新入口/新皮肤模板后立即
  `nav_db.py record <from> <to> --type ocr --keyword X [--roi x,y,w,h | --xy x,y | --file template.png]`
  → 写入 nav_learned.json（confidence 0.4 起，hits/misses 计数）。
- **验证**：每次实际使用该边成功 `verify --ok`（hits+1，confidence+0.1）；失败 `verify --fail`
  （misses+1，confidence−0.2）。
- **毕业**：`hits>=3 且 misses==0 且 confidence>=0.7` → 该边升级合并进 nav_graph.json
  （`nav_db.py dump` 的 `graduation_candidates` 列出待毕业项）。
- **降级/删除**：learned 边连续 miss 2 次 confidence≤0.1 → nav_db 自动删除。
- **批量发现**：`scripts/self_learn.py` 扫当天 log/ 与 hotfix_assets.py 注释线索，幂等提取
  candidate 到 nav_learned.json，输出待毕业/待降级清单。日常可定期运行。
- nav_graph.json 是"可信层"，只收已验证知识；实验性内容一律先进 nav_learned.json。

### 6.2 越用越快：执行计时 + 快速路径（2026-12-04 新增）

- **计时统计**：record/verify/route-* 均接受 `--exec-ms`；每条边/路线保留最近 10 次
  `exec_times_ms`，汇总 `avg_exec_time_ms` / `min_exec_time_ms`。
- **query 排序**：同 from->to 多条候选按 `(fast_path, avg_exec_time_ms, confidence)` 排序——
  优先重放最快的已验证路径。
- **路线（route）缓存**：探索模式成功走通一次后，把完整步骤序列（type/坐标/等待/OCR 关键字）
  存入 `nav_routes.json`（`nav_db.py route-add <from> <to> --steps-file steps.json`）。
  连续 **3** 次重放成功 → `fast_path=true`，之后跳过逐帧 OCR 探测直接整段重放；
  任何一步失败 → `route-fail` 清除 fast_path、连胜清零，回退探索模式重新学习。
  当前连胜进度见 nav_routes.json 的 `ok_streak`（2026-12-04 换阵容 5 条成员路线已达 2）。
- **换阵容完整流程基准（真机 <设备序列号> 实测）**：
  - run1 探索模式：5 成员全部入队，总耗时 ~428s（含一次预设面板打开失败重试），
    单成员 72~91s（均值 ~82s：式神录进出 + IME 拼音 + 候选 OCR + 校验截图）。
  - run2 快速重放：总耗时 359s，单成员 56~75s（均值 ~65s，**-20%**）；
    其中省掉：预设按钮 OCR、过滤计数校验、换行后确认截图。
  - 提速上限受两个不可省的 OCR 轻校验限制（诚实边界）：百度 IME 悬浮窗位置会漂移 →
    键位与候选栏必须每次重定位（~3.2s/次）；庭院皮肤轮换 → page_main 判定需 OCR。
- **手势配方库** `scripts/gestures.py`：`ImeInput`（T9 拼音）、`LineupGestures`
  （search_shikigami / scroll_to_name（带屏位缓存）/ select_card / swap_soul·equip_soul_set 框架）。
  每个 gesture 记录 first/avg/min 耗时与 speedup_pct。
- **换阵容入口**：`scripts/lineup_switcher.py apply <scenario> [--names ...] [--fast]`；
  流程实现 `scripts/lineup_flow.py`（探索）/ `scripts/lineup_fast.py`（重放）。

### 6.3 换阵容/预设界面踩坑（2026-12-04 实测，720p 坐标）

1. 庭院 → 式神录入口 (1130,630)（OCR「式神录」更稳）；式神录左上返回箭头 (40,20)，
   **点 1 次只关一层**，回庭院需循环点+截图验证。
2. **严禁在庭院/式神录用 `keyevent 4`**：会弹「退出游戏」确认框（取消在 (447,540)）。
3. 「预设」按钮 (380,96)（OCR roi 300,70,180,50）；预设面板队伍行 OCR「队伍N」定位，
   槽位 y=行名 y+59；每队 6 槽，槽1=主角位不可选，成员槽 x=[648,734,820,899,981]。
4. **入队前必须先点队伍行选中**（否则点卡片无效）；面板状态跨会话保持（自动保存，无保存按钮）。
5. 网格卡片**没有名字文本** → OCR 找卡不可行；用搜索框过滤（「我的式神 N」计数验证过滤生效）。
6. 搜索框中文输入：`adb input text` 中文无效；可用方案 = 百度 IME 悬浮 T9 拼音键盘
   （候选条 ⌨ 图标 (830,600) 切换；键位动态 OCR 定位；悬浮窗位置会漂移，禁止盲点固定键位）。
   流程：搜索图标 → ⌨ → 逐键拼音 → OCR 候选栏点目标词 → **换行键 (1076,489) 关键盘**
   （collapse 箭头会误开常用语面板）→ OCR「确定」点击 → 过滤生效。
7. T9 数字编码有歧义（tianzhao=tiaoxian），候选栏必须精确匹配目标词再点。
8. 搜索关键字段无法主动清空（退格在失焦时无效）→ **每次成员操作后退出式神录回庭院复位**。
9. 空槽中心有亮色「+」，亮度判填充会假阳性 → 用槽位**角落环**采样（ring mean>80=已填充）。
10. 悬浮灯笼（探索/召唤等）位置每次登录轮换，不可作 page_main 依据；用底部固定栏
   （图鉴/式神录/商店）OCR。
11. 点 ☰（队伍行右侧 977,y）进入重命名/标记模式，网格 ✓ = 该卡已在本队（可作校验信号），
    误入后点空白处退出。

## 7. 运行时集成（已接入）

`tasks/GameUi/hotfix_assets.py` 的 `apply_gameui_hotfix()` 已改为：
nav 知识库（graph+learned，confidence 降序）优先 → 全 miss 回退原硬编码模板/OCR 动作 →
成功导航自动 `nav_db.py record` 回写 nav_learned.json。nav 文件缺失/损坏不影响原流程。

## 8. 设备互斥约定（2026-12-05）

scripts/lineup_switcher.py 入口已接入 `dev_tools/device_lock.py` 的 `.device.lock`
（flock）：其他外部工具（扫描器/评估）持锁期间调用会打印"设备忙"并 exit 3。
调度器本体不强制接锁（它是主要使用者）；**所有外部工具操作设备前必须 acquire**：
`from device_lock import acquire_or_exit; with acquire_or_exit('tool', timeout=10): ...`
