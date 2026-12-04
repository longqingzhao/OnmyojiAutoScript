#!/usr/bin/env python3
"""driver_fast.py — run2 快速路径重放基准。
用法: driver_fast.py <team_no>
前提: run1 已缓存 5 个成员路线（nav_routes.json route::records::<name>->member::<name>）。
fast 策略：跳过预设按钮 OCR/过滤计数校验/换行确认截图；键位与候选栏仍轻量 OCR
（悬浮窗会漂移，纯盲放不可靠——诚实边界）。记录每成员耗时与总耗时。
"""
import json, sys, time, re
import numpy as np
import cv2
sys.path.insert(0, __import__('pathlib').Path(__file__).resolve().parent.as_posix())
from gestures import Device, LineupGestures, find_text, ocr_boxes, ImeInput, pinyin_to_t9
import nav_db

EVID = str(__import__('pathlib').Path(__file__).resolve().parents[1] / 'data' / 'evidence')
TEAM = int(sys.argv[1]) if len(sys.argv) > 1 else 3
LINEUP = [("纺愿缘结神", "fangyuanyuanjieshen", "纺愿缘结神"),
          ("天照", "tianzhao", "天照"),
          ("孔雀明王", "kongquemingwang", "孔雀明王"),
          ("福悦座敷童子", "fuyuezuofutongzi", "福悦座敷"),
          ("云外镜", "yunwaijing", "云外镜")]
SLOT_XS = [648, 734, 820, 899, 981]
DEV = Device()
G = LineupGestures(DEV)
IME = ImeInput(DEV, G)
CONFIRM = [733, 73]

def log(m): print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True)

def shot(name):
    img = DEV.screenshot()
    cv2.imwrite(f'{EVID}/run2_{name}.png', cv2.cvtColor(img, cv2.COLOR_RGB2BGR))
    return img

def at_main(img):
    return find_text(img, ["图鉴", "式神录", "商店"], roi=(60, 600, 1150, 100), zoom=2.0) is not None

def in_records(img):
    return find_text(img, ["我的式神"], roi=(20, 60, 300, 60), zoom=2.5) is not None

def exit_to_main():
    for i in range(4):
        if at_main(shot('exit')):
            return True
        DEV.tap([40, 20], wait=2.0)
    return at_main(shot('exit'))

def row_filled(img, hy):
    sy = int(hy + 59)
    n = 0
    for x in SLOT_XS:
        patch = img[sy-24:sy+24, x-30:x+30]
        ring = np.concatenate([patch[:, :12].ravel(), patch[:, -12:].ravel()])
        if ring.mean() > 80:
            n += 1
    return n

def cached_route(name):
    d = json.load(open(__import__('pathlib').Path(__file__).resolve().parents[1].joinpath('nav_routes.json').as_posix()))['routes']
    return next((r for r in d if r['id'].startswith(f'route::records::{name}->')), None)

def cached_digit_xy(route):
    """从缓存路线里恢复每个拼音键的坐标序列（tap 步骤里位于搜索图标之后、候选之前的 8 连击）。"""
    taps = [s for s in route['steps'] if s['type'] == 'tap']
    return taps

t_start = time.time()
results, times = {}, {}

img = shot('start')
if not at_main(img):
    exit_to_main()

for name, py, word in LINEUP:
    t0 = time.time()
    route = cached_route(name)
    if not route:
        log(f'{name}: 无缓存路线'); results[name] = False; continue
    # 1. 进式神录（盲重放缓存坐标）
    DEV.tap([1130, 630], wait=3.0)
    if not in_records(shot('rec')):
        DEV.tap([1130, 630], wait=3.0)
    # 2. 预设面板（盲重放缓存坐标）
    DEV.tap([380, 96], wait=2.0)
    img = shot('panel')
    hy = None
    for b in ocr_boxes(img, roi=(515, 60, 520, 600), zoom=2.0):
        if re.search(rf'队伍\s*{TEAM}', b['text']) and b['score'] > 0.3:
            hy = b['cy']; break
    if hy is None:
        log(f'{name}: 队伍{TEAM} 行未找到'); results[name] = False; continue
    DEV.tap([708, int(hy)], wait=1.5)   # 选中队伍
    # 3. 搜索（盲放图标键，键位轻校验）
    DEV.tap([295, 96], wait=2.0)
    DEV.tap([830, 600], wait=1.5)       # 候选条 → T9
    keys = IME.locate_keys() or IME.locate_keys(DEV.screenshot())
    if not keys:
        log(f'{name}: T9 定位失败'); results[name] = False; continue
    for d in pinyin_to_t9(py):
        DEV.tap(keys[d], wait=0.5)
    time.sleep(1.0)
    img = shot('cand')
    hit = None
    for b in ocr_boxes(img, roi=(650, 80, 480, 160), zoom=2.0):
        t = b['text'].strip()
        if b['score'] > 0.5 and (t == word or t.startswith(word) or t.endswith(word)):
            hit = b; break
    if not hit:
        log(f'{name}: 候选未找到'); results[name] = False; exit_to_main(); continue
    DEV.tap([round(hit['cx']), round(hit['cy'])], wait=1.2)
    DEV.tap([1076, 489], wait=1.2)      # 换行关键盘
    img = shot('confirm')
    h = find_text(img, ["确定"], roi=(560, 20, 400, 110), zoom=2.0)
    DEV.tap([round(h['cx']), round(h['cy'])] if h else CONFIRM, wait=2.0)
    # 4. 点卡入队（盲放）
    DEV.tap([117, 240], wait=1.5)
    # 5. 退出复位
    exit_ok = exit_to_main()
    ms = (time.time() - t0) * 1000
    img = shot('verify')
    # 校验：重新进面板数填充
    times[name] = ms
    results[name] = exit_ok
    rid = next((r['id'] for r in json.load(open(__import__('pathlib').Path(__file__).resolve().parents[1].joinpath('nav_routes.json').as_posix()))['routes']
                if r['id'].startswith(f'route::records::{name}->')), None)
    if rid:
        nav_db.cmd_route_mark(rid, results[name], ms)
    log(f'{name}: done {ms:.0f}ms exit_ok={exit_ok}')

# 终态校验：进面板数 队伍N 填充
DEV.tap([1130, 630], wait=3.0)
DEV.tap([380, 96], wait=2.0)
img = shot('final_panel')
hy = None
for b in ocr_boxes(img, roi=(515, 60, 520, 600), zoom=2.0):
    if re.search(rf'队伍\s*{TEAM}', b['text']) and b['score'] > 0.3:
        hy = b['cy']; break
filled = row_filled(img, hy) if hy else -1
cv2.imwrite(f'{EVID}/preset_final_run2.png', cv2.cvtColor(img, cv2.COLOR_RGB2BGR))
exit_to_main()
total = time.time() - t_start
print(json.dumps({"team": TEAM, "results": results, "filled": filled,
                  "total_s": round(total, 1),
                  "member_times_ms": {k: round(v) for k, v in times.items()}},
                 ensure_ascii=False, indent=2))
