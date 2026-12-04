#!/usr/bin/env python3
"""driver2.py — 换阵容端到端（配方 v2）。
用法: driver2.py <fast:0|1> <run_tag>
fast=1 时重放 nav_routes.json 缓存路线（仅最终状态校验），fast=0 探索并缓存。
"""
import json, sys, time, re
import numpy as np
import cv2
sys.path.insert(0, __import__('pathlib').Path(__file__).resolve().parent.as_posix())
from gestures import Device, LineupGestures, find_text, ocr_boxes, ImeInput, pinyin_to_t9

EVID = str(__import__('pathlib').Path(__file__).resolve().parents[1] / 'data' / 'evidence')
FAST = len(sys.argv) > 1 and sys.argv[1] == '1'
TAG = sys.argv[2] if len(sys.argv) > 2 else 'run2'
# 默认阵容可被环境变量 OAS_LINEUP 覆盖："名1,名2,..."（拼音查 PINYIN/DEFAULT_PINYIN in gestures）
import os as _os
_default = [("纺愿缘结神", "fangyuanyuanjieshen", "纺愿缘结神"),
            ("天照", "tianzhao", "天照"),
            ("孔雀明王", "kongquemingwang", "孔雀明王"),
            ("福悦座敷童子", "fuyuezuofutongzi", "福悦座敷"),
            ("云外镜", "yunwaijing", "云外镜")]
if _os.environ.get("OAS_LINEUP"):
    from gestures import PINYIN, DEFAULT_PINYIN
    def _py(n):
        if n in PINYIN: return PINYIN[n]
        for k, v in DEFAULT_PINYIN.items():
            if k in n: return v
        return (None, None)
    LINEUP = [(n, *_py(n)) for n in _os.environ["OAS_LINEUP"].split(",") if n.strip()]
else:
    LINEUP = _default
TEAM = 2
SLOT_XS = [648, 734, 820, 899, 981]
IMES = {
    "newline": [1076, 489], "collapse": [890, 30], "kb": [830, 600], "confirm": [733, 73], "cancel": [1013, 73],
    "search_icon": [295, 96], "preset_btn": [380, 96], "records_entry": [1130, 630],
    "back": [40, 20], "card1": [117, 240], "team2_header": [708, 315],
}
DEV = Device()
G = LineupGestures(DEV)
IME = ImeInput(DEV, G)
import nav_db

def log(m): print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True)

def shot(name):
    img = DEV.screenshot()
    cv2.imwrite(f'{EVID}/{TAG}_{name}.png', cv2.cvtColor(img, cv2.COLOR_RGB2BGR))
    return img

def at_main(img):
    return find_text(img, ["图鉴", "式神录", "商店"], roi=(60, 600, 1150, 100), zoom=2.0) is not None

def in_records(img):
    return find_text(img, ["我的式神"], roi=(20, 60, 300, 60), zoom=2.5) is not None

def count_of(img):
    for b in ocr_boxes(img, roi=(30, 70, 280, 55), zoom=2.5):
        m = re.search(r'(\d{1,4})', b['text'].replace(',', ''))
        if m: return int(m.group(1))
    return None

def row_filled(img, header_y):
    sy = int(header_y + 59)
    n = 0
    for x in SLOT_XS:
        patch = img[sy-24:sy+24, x-30:x+30]
        ring = np.concatenate([patch[:, :12].ravel(), patch[:, -12:].ravel()])
        if ring.mean() > 80:   # 角落环亮度：空槽(含选中高亮)<80，实卡>80
            n += 1
    return n

def header_y_of(img, team=TEAM):
    for b in ocr_boxes(img, roi=(515, 60, 520, 600), zoom=2.0):
        if re.search(rf'队伍\s*{team}', b['text']) and b['score'] > 0.3:
            return b['cy']
    return None

def exit_to_main(route_steps):
    """退出式神录（同时复位搜索框）。"""
    for i in range(4):
        img = shot('exit')
        if at_main(img):
            return True
        DEV.tap(IMES['back'], wait=2.0)
        route_steps.append({"type": "tap", "xy": IMES['back'], "wait": 2.0})
    return at_main(shot('exit'))

def find_team_header():
    img = shot('preset')
    hy = header_y_of(img)
    return hy

# ---------- 主流程 ----------
t_start = time.time()
results, routes = {}, {}

def run_member(name, py, word, route_key):
    steps = []
    t0 = time.time()
    # 1. 庭院 → 式神录
    if not FAST:
        img = shot('state')
        if not at_main(img) and not in_records(img):
            log('!! 不在庭院也不在式神录，中止')
            return False
        if not in_records(img):
            DEV.tap(IMES['records_entry'], wait=3.0)
        img = shot('records')
        if not in_records(img):
            DEV.tap(IMES['records_entry'], wait=3.0)
            img = shot('records')
        if not in_records(img):
            log('进式神录失败'); return False
        steps.append({"type": "tap", "xy": IMES['records_entry'], "wait": 3.0, "check": True})
    else:
        DEV.tap(IMES['records_entry'], wait=3.0)
        steps.append({"type": "tap", "xy": IMES['records_entry'], "wait": 3.0, "check": True})
        if not in_records(shot('records_fast')):
            log('fast: 进式神录失败'); return False
    # 2. 打开预设面板
    if not FAST:
        img = shot('records2')
        hit = find_text(img, ["预设"], roi=(300, 70, 180, 50), zoom=2.5)
        DEV.tap([round(hit['cx']), round(hit['cy'])] if hit else IMES['preset_btn'], wait=2.0)
    else:
        DEV.tap(IMES['preset_btn'], wait=2.0)
    steps.append({"type": "tap", "xy": IMES['preset_btn'], "wait": 2.0, "check": True})
    hy = find_team_header()
    if hy is None:
        log('预设面板未打开'); return False
    # 2.5 选中目标队伍行（不选中点卡不会入队！）
    if not FAST:
        DEV.tap([708, int(hy)], wait=1.5)
        steps.append({"type": "tap", "xy": [708, int(hy)], "wait": 1.5, "check": True, "select_team": True})
    else:
        for st in steps:
            if st.get('select_team'):
                DEV.tap(st['xy'], wait=1.5)
                break
    # 3. 搜索
    if not FAST:
        DEV.tap(IMES['search_icon'], wait=2.0)
        img = shot('imebar')
        # 悬浮候选条 → T9 键盘
        DEV.tap(IMES['kb'], wait=1.5)
        keys = IME.locate_keys()
        if not keys:
            keys = IME.locate_keys(DEV.screenshot())
        if not keys:
            log('T9 键盘定位失败'); return False
        steps.append({"type": "tap", "xy": IMES['search_icon'], "wait": 2.0, "check": True})
        steps.append({"type": "tap", "xy": IMES['kb'], "wait": 1.5, "check": True})
        steps.append({"type": "ime_keys", "keys": keys, "pinyin": py})
    else:
        route = json.load(open(__import__('pathlib').Path(__file__).resolve().parents[1].joinpath('nav_routes.json').as_posix()))['routes']
        cached = next((r for r in route if r['id'] == route_key), None)
        if not cached:
            log(f'fast: 无缓存路线 {route_key}'); return False
        steps = cached['steps']
    # 输入拼音（探索=OCR候选，fast=重放缓存键序+缓存候选坐标）
    digits = pinyin_to_t9(py)
    key_steps = [s for s in steps if s.get('type') == 'ime_keys']
    kmap = key_steps[0]['keys'] if key_steps else None
    cand_xy = None
    for s in steps:
        if s.get('type') == 'ime_candidate':
            cand_xy = s['xy']
    if not FAST:
        for d in digits:
            DEV.tap(kmap[d], wait=0.5)
            steps.append({"type": "tap", "xy": list(kmap[d]), "wait": 0.5})
        time.sleep(1.2)
        img = shot('candidates')
        hit = None
        for b in ocr_boxes(img, roi=(650, 80, 480, 160), zoom=2.0):
            t = b['text'].strip()
            if b['score'] > 0.5 and (t == word or t.startswith(word) or t.endswith(word)):
                hit = b
                break
        if not hit:
            log(f'{name}: 候选未找到「{word}」')
            exit_to_main(steps)
            return False
        cand_xy = [round(hit['cx']), round(hit['cy'])]
        steps.append({"type": "ime_candidate", "xy": cand_xy})
        DEV.tap(cand_xy, wait=1.2)
        steps.append({"type": "tap", "xy": cand_xy, "wait": 1.2})
        # 换行关闭键盘（实测可靠；collapse 箭头会误开常用语面板）
        DEV.tap([1076, 489], wait=1.5)
        steps.append({"type": "tap", "xy": [1076, 489], "wait": 1.5, "check": True})
        img = shot('kb_closed')
        img = shot('confirm')
        hit = find_text(img, ["确定"], roi=(560, 20, 400, 100), zoom=2.0)
        confirm_xy = [round(hit['cx']), round(hit['cy'])] if hit else IMES['confirm']
        DEV.tap(confirm_xy, wait=2.0)
        steps.append({"type": "tap", "xy": confirm_xy, "wait": 2.0, "check": True})
    else:
        for s in key_steps[0].get('digit_taps', []):
            DEV.tap(s['xy'], wait=s.get('wait', 0.5))
        for s in steps:
            if s.get('type') in ('ime_candidate', 'tap') and s is not key_steps[0]:
                if s.get('xy') and s is not steps[0]:
                    pass
        # 简化重放：按缓存顺序执行除 ime_keys 外的 tap
        for s in steps:
            if s['type'] == 'tap' and s is not steps[0] and not s.get('select_team'):
                DEV.tap(s['xy'], wait=s.get('wait', 1.0))
    # 4. 校验过滤 + 点卡
    img = shot('filtered')
    cnt = count_of(img)
    log(f'{name}: filter count={cnt}')
    if not FAST and cnt is not None and (cnt == 0 or cnt > 30):
        exit_to_main(steps)
        return False
    DEV.tap(IMES['card1'], wait=1.5)
    steps.append({"type": "tap", "xy": IMES['card1'], "wait": 1.5, "check": True})
    img = shot('added')
    hy2 = find_team_header()
    filled = row_filled(img, hy2) if hy2 else -1
    ok = filled >= 1
    log(f'{name}: filled={filled}')
    # 5. 退出复位（清搜索）
    exit_ok = exit_to_main(steps)
    ms = (time.time() - t0) * 1000
    results[name] = ok and exit_ok
    routes[route_key] = {"steps": steps, "exec_ms": ms, "ok": results[name]}
    # 写路线（探索成功才写；fast 用 route-ok/fail）
    if not FAST:
        tmp = f'{EVID}/steps_{TAG}_{name}.json'
        open(tmp, 'w').write(json.dumps(steps, ensure_ascii=False))
        nav_db.cmd_route_add(f"records::{name}", f"member::{name}", tmp, ms)
        if results[name]:
            nav_db.cmd_route_mark(f"route::records::{name}->{'member::' + name}::" + time.strftime('%Y%m%d'), True, ms)
    else:
        rid = f"route::records::{name}->member::{name}::" + time.strftime('%Y%m%d')
        nav_db.cmd_route_mark(rid, results[name], ms)
    return results[name]

for name, py, word in LINEUP:
    run_member(name, py, word, route_key=f"search_{name}")

total = time.time() - t_start
print(json.dumps({"fast": FAST, "results": results,
                  "total_s": round(total, 1),
                  "route_times": {k: round(v['exec_ms']) for k, v in routes.items()},
                  "gesture_stats": G.report()}, ensure_ascii=False, indent=2))
