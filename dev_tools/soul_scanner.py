# This Python file uses the following encoding: utf-8
"""
御魂库深度扫描器 (Soul Library Deep Scanner) — dev_tools/soul_scanner.py

导航（真机实测 2026-12-05, 720p 逻辑坐标）:
    庭院 -> 式神录 (1140,650)
    式神录 -> 式神详情 (1231,355)   # OAS SoulsTidy C_ST_DETAIL
    详情 -> 御魂页签 (1205,266)     # OAS SoulsTidy I_ST_SOULS
    御魂页签 -> 御魂库 picker (815,100)  # 点壹号槽
    picker 类型页签 -> 位置页签 (230,125)
    位置子页签 壹..陆: x = [125,218,295,380,462,545], y=183
    点任意御魂卡 -> 右侧详情弹窗（位置/套装/等级/星级/主属性/副属性 全可 OCR）

结构: 6 个位置子页签，每页签一个 4 列 x N 行滚动网格。
去重键 = (位置,套装,等级,星级,主属性,副属性集合)；连续两页 0 新增 = 该位置到底。

用法:
    python dev_tools/soul_scanner.py --out .skills/onmyoji-state/state/souls.json
    python dev_tools/soul_scanner.py --positions 1 --max-souls 20   # 试扫
"""
import argparse
import faulthandler
import hashlib
import json
import os
import re
import subprocess
import time
from datetime import datetime
from pathlib import Path

import sys
sys.path.insert(0, str(Path(__file__).parent.parent))

import cv2
import numpy as np

from module.logger import logger

REPO = Path(__file__).parent.parent
OUT_DEFAULT = REPO / '.skills/onmyoji-state/state/souls.json'
DBG_DIR = Path('/tmp/soulscan')

SERIAL = 'VBJ0218C03000479'
ADB = '/opt/android-sdk/platform-tools/adb'
ENV = dict(os.environ, ANDROID_ADB_SERVER_ADDRESS='172.18.0.1',
           ANDROID_ADB_SERVER_PORT='5037')

# ---- 坐标（720p） ----
NAV_RECORDS = (1140, 650)
NAV_DETAIL = (1231, 355)
NAV_SOUL_TAB = (1205, 266)
NAV_SLOT1 = (815, 100)
NAV_POS_TAB = (230, 125)
POS_TAB_XS = [125, 218, 295, 380, 462, 545]
POS_TAB_Y = 183

COL_XS = [163, 292, 420, 547]
ROW_YS = [270, 405, 530, 648]
GRID_SWIPE = ((350, 640), (350, 235))
SORT_BTN = (530, 125)      # 排序下拉
SORT_STAR = (385, 293)     # 排序菜单里的「星级」
BACK = (48, 36)
TITLE_REGION = (60, 15, 260, 70)      # 「御魂」标题

# ---- 弹窗解析区域（720p） ----
POP_POS = (628, 108, 772, 146)        # 壹号位
POP_SET = (733, 163, 845, 208)        # 套装名
POP_LEVEL = (855, 182, 932, 222)      # +15
POP_STAR = (736, 198, 832, 224)       # 红色星点
POP_MAIN = (630, 242, 936, 276)       # 主属性行
POP_SUBS = (630, 276, 936, 412)       # 副属性块（到「件套属性」为止）

CN_POS = {'壹': 1, '贰': 2, '叁': 3, '参': 3, '肆': 4, '伍': 5, '陆': 6}
ATTR_NAMES = ['攻击加成', '生命加成', '防御加成', '暴击伤害', '效果命中', '效果抵抗',
              '攻击', '生命', '防御', '速度', '暴击']
RE_SUB = re.compile(r'^([^\d+%-]+?)\s*([+-][0-9]+%?)')
RE_ROLL = re.compile(r'[①②③④⑤⑥⑦⑧⑨]|(?:^|\s)([1-9])(?=\s*$)')
OCR_FIX = {'攻擎': '攻击', '生台': '生命', '逮度': '速度', '效里': '效果',
           '暴甴': '暴击', '防御加戌': '防御加成'}

# 红色星点 HSV（OpenCV H 0-179）
STAR_LO1 = np.array([0, 110, 110]); STAR_HI1 = np.array([8, 255, 255])
STAR_LO2 = np.array([168, 110, 110]); STAR_HI2 = np.array([179, 255, 255])


def adb(*args, timeout=15):
    return subprocess.run([ADB, '-s', SERIAL] + list(args), env=ENV,
                          capture_output=True, timeout=timeout)


def tap(x, y, wait=0.55):
    adb('shell', 'input', 'tap', str(int(x)), str(int(y)))
    time.sleep(wait)


def swipe(p1, p2, ms=300, wait=0.9):
    adb('shell', 'input', 'swipe', str(p1[0]), str(p1[1]), str(p2[0]), str(p2[1]), str(ms))
    time.sleep(wait)


def screenshot(view=True):
    """返回 720p 视图 ndarray。"""
    p = subprocess.run([ADB, '-s', SERIAL, 'exec-out', 'screencap', '-p'],
                       env=ENV, capture_output=True, timeout=20)
    arr = cv2.imdecode(np.frombuffer(p.stdout, np.uint8), cv2.IMREAD_COLOR)
    if arr is None:
        raise RuntimeError('screencap failed')
    if arr.shape[0] > 1000:
        arr = cv2.resize(arr[836:836 + 608, :], (1280, 720),
                         interpolation=cv2.INTER_CUBIC)
    return arr


# ---------------------------------------------------------------------------
# OCR（独立 worker 进程 + 超时守护：ppocr 在个别输入上会死循环烧 CPU）
# ---------------------------------------------------------------------------
import multiprocessing

def _ocr_worker(conn):
    import cv2 as _cv2
    sys.path.insert(0, str(Path(__file__).parent.parent))
    from module.ocr.ppocr import TextSystem
    ocr_sys = TextSystem()
    while True:
        msg = conn.recv()
        if msg is None:
            break
        jpg, x0, y0, x1, y1, scale = msg
        try:
            img = _cv2.imdecode(np.frombuffer(jpg, np.uint8), _cv2.IMREAD_COLOR)
            reg = img[y0:y1, x0:x1]
            big = _cv2.resize(reg, None, fx=scale, fy=scale,
                              interpolation=_cv2.INTER_CUBIC)
            out = []
            for b in ocr_sys.detect_and_ocr(big):
                t = re.sub(r'\s+', '', b.ocr_text or '')
                if not t:
                    continue
                bx0, by0 = b.box[0]
                bx1, by1 = b.box[2]
                out.append({'text': t, 'score': float(getattr(b, 'score', 0.5)),
                            'y0': y0 + by0 / scale, 'y1': y0 + by1 / scale,
                            'x0': x0 + bx0 / scale})
            conn.send(('ok', out))
        except Exception as e:
            conn.send(('err', str(e)))


class OcrWorker:
    def __init__(self, timeout=25):
        self.timeout = timeout
        self._start()

    def _start(self):
        self.parent, child = multiprocessing.Pipe()
        self.proc = multiprocessing.Process(target=_ocr_worker, args=(child,),
                                            daemon=True)
        self.proc.start()

    def ocr(self, img, x0, y0, x1, y1, scale=3):
        ok, data = False, None
        jpg = cv2.imencode('.jpg', img, [cv2.IMWRITE_JPEG_QUALITY, 95])[1].tobytes()
        self.parent.send((jpg, int(x0), int(y0), int(x1), int(y1), scale))
        if self.parent.poll(self.timeout):
            ok, data = self.parent.recv()
        else:
            logger.warning('ocr timeout, restarting worker')
            self.proc.terminate()
            self.proc.join(5)
            self._start()
            return []
        if not ok:
            logger.warning(f'ocr error: {data}')
            return []
        return data


_WORKER = None


def worker():
    global _WORKER
    if _WORKER is None:
        _WORKER = OcrWorker()
    return _WORKER


def ocr(img, x0, y0, x1, y1, scale=3):
    return worker().ocr(img, x0, y0, x1, y1, scale)


def ocr_text(img, region, scale=3, min_score=0.4):
    res = ocr(img, *region, scale=scale)
    res = [r for r in res if r['score'] >= min_score]
    txt = ''.join(r['text'] for r in res)
    for bad, good in OCR_FIX.items():
        txt = txt.replace(bad, good)
    return txt


def count_stars(img):
    reg = img[POP_STAR[1]:POP_STAR[3], POP_STAR[0]:POP_STAR[2]]
    hsv = cv2.cvtColor(reg, cv2.COLOR_BGR2HSV)
    m = cv2.inRange(hsv, STAR_LO1, STAR_HI1) | cv2.inRange(hsv, STAR_LO2, STAR_HI2)
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
    n, _, stats, _ = cv2.connectedComponentsWithStats(m)
    return sum(1 for i in range(1, n) if 6 <= stats[i, 4] <= 90)


def count_pips(img, x0, y0, x1, y1):
    """区域内的红色星点数（卡片星级预筛）。"""
    reg = img[y0:y1, x0:x1]
    hsv = cv2.cvtColor(reg, cv2.COLOR_BGR2HSV)
    m = cv2.inRange(hsv, STAR_LO1, STAR_HI1) | cv2.inRange(hsv, STAR_LO2, STAR_HI2)
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((2, 2), np.uint8))
    n, _, stats, _ = cv2.connectedComponentsWithStats(m)
    return sum(1 for i in range(1, n) if 8 <= stats[i, 4] <= 120)


def red_area(img, x0, y0, x1, y1):
    reg = img[y0:y1, x0:x1]
    hsv = cv2.cvtColor(reg, cv2.COLOR_BGR2HSV)
    m = cv2.inRange(hsv, STAR_LO1, STAR_HI1) | cv2.inRange(hsv, STAR_LO2, STAR_HI2)
    return int(m.sum() / 255)


def _best_attr(name_part):
    best = None
    for cand in ATTR_NAMES:
        if name_part.startswith(cand[:2]) or cand.startswith(name_part[:2]):
            if best is None or len(cand) > len(best):
                best = cand
    if best is None and name_part:
        for cand in ATTR_NAMES:
            if name_part[0] == cand[0]:
                best = cand
                break
    return best


def parse_popup(img, cell_id=''):
    """解析右侧御魂详情弹窗 -> dict 或 None。（整块 OCR + 行状态机）"""
    boxes = ocr(img, 618, 88, 948, 600, scale=2)
    if not boxes:
        return None
    boxes.sort(key=lambda b: (b['y0'], b['x0']))
    # 聚行（y 重叠合并）
    rows = []
    for b in boxes:
        if rows and min(b['y1'], rows[-1]['y1']) - max(b['y0'], rows[-1]['y0']) > 6:
            rows[-1]['texts'].append(b)
            rows[-1]['y0'] = min(rows[-1]['y0'], b['y0'])
            rows[-1]['y1'] = max(rows[-1]['y1'], b['y1'])
        else:
            rows.append({'y0': b['y0'], 'y1': b['y1'], 'texts': [b]})
    lines = []
    for r in rows:
        r['texts'].sort(key=lambda b: b['x0'])
        lines.append(''.join(t['text'] for t in r['texts']))
    lines = [re.sub(r'\s+', '', l) for l in lines if l.strip()]

    pos = None
    for l in lines:
        m = re.search(r'([壹贰叁参肆伍陆])号位', l)
        if m:
            pos = CN_POS[m.group(1)]
            break
    if pos is None:
        return None
    set_name, level, star = None, None, None
    attrs = []          # (name, value, rolls)
    for l in lines:
        m = re.search(r'([壹贰叁参肆伍陆])号位', l)
        if m:
            pos = CN_POS[m.group(1)]
            break
    if pos is None:
        return None
    set_name, level, star = None, None, None
    attrs = []          # (name, value, rolls)
    # --- box 级属性行解析：按行分组 box，名字 box 与数值 box 顺序配对 ---
    for l in lines:
        if '件套' in l:
            break
        if '号位' in l:
            continue
        if set_name is None:
            # 钟灵999999+15 / 钟灵999999 / 钟灵+15 等组合
            m = re.match(r'([一-鿿]{2,4})(?:9{3,6})?(?:\+?(\d{1,2}))?$', l)
            if m:
                set_name = m.group(1)
                if m.group(2) is not None:
                    level = int(m.group(2))
                ms = re.search(r'(9{3,6})', l)
                if ms:
                    star = len(ms.group(1))
                continue
            m = re.match(r'([一-鿿]{2,4})(9{3,6})\+?(\d{1,2})$', l)
            if m:
                set_name, star, level = m.group(1), len(m.group(2)), int(m.group(3))
                continue
        if set_name is not None and level is None:
            m = re.fullmatch(r'\+?(\d{1,2})', l)
            if m:
                level = int(m.group(1))
                continue
        if set_name is not None and star is None and re.fullmatch(r'9{3,6}', l):
            star = len(l)
            continue
        # 属性行：名字+数值
        m = RE_SUB.match(l)
        if m:
            name = m.group(1)
            best = None
            for cand in ATTR_NAMES:
                if name.startswith(cand) and (best is None or len(cand) > len(best)):
                    best = cand
            if best:
                val = m.group(2)
                if val in ('+', '+%', '-%', '+'):
                    m3 = re.search(re.escape(name) + r'\+?(\d+(?:%?))', l)
                    val = '+' + (m3.group(1) if m3 else '')
                rolls = None
                if '%' in val:
                    m2 = re.search(r'%(\d)$', l)
                    if m2:
                        rolls = int(m2.group(1))
                        val = val.rstrip('%123456789') + '%'
                elif len(val) - 1 >= 3:
                    if best == '速度' and int(val[1:]) > 30:
                        rolls = int(val[-1])
                        val = '+' + val[1:-1]
                attrs.append((best, val, rolls))
                continue
        pairs = split_attr_pairs(l)
        if len(pairs) >= 2:
            for nm, vv in pairs:
                # 平面数值不带 %：去掉「加成」后缀（生命加成+101 -> 生命+101）
                if '%' not in vv and nm.endswith('加成'):
                    nm = nm[:-2]
                attrs.append((nm, vv, None))
            continue
        if attrs and re.fullmatch(r'\d', l) and attrs[-1][2] is None:
            attrs[-1] = (attrs[-1][0], attrs[-1][1], int(l))
    if not attrs or set_name is None:
        return None
    main_name, main_val, _ = attrs[0]
    subs = [{'name': n, 'value': v, 'rolls': r} for n, v, r in attrs[1:]]
    return {'pos': pos, 'set': canon_set(set_name), 'level': level, 'star': star,
            'main': {'name': main_name, 'value': main_val}, 'subs': subs}



def split_attr_pairs(line):
    """拆列合并行：'生攻+101+102' -> [(生命,+101),(攻击,+102)]（尽力而为）。"""
    vals = list(re.finditer(r'[+-]\d+%?', line))
    if not vals:
        return []
    # 名字段 = 各数值段之间的 CJK 段
    names = []
    pos = 0
    for m in vals:
        names.append(line[pos:m.start()])
        pos = m.end()
    tail = line[pos:]
    # 首段可能含首名字；逐段贪心切 ATTR_NAMES
    def split_names(seg):
        out = []
        i = 0
        while i < len(seg):
            hit = None
            for cand in sorted(ATTR_NAMES, key=len, reverse=True):
                # 允许段内字符乱序/缺字的近似：前缀 2 字匹配或单字匹配
                if seg[i:i+len(cand)] == cand:
                    hit = cand; i += len(cand); break
            if hit is None:
                # 单字近似匹配（'生'->生命, '速'->速度）
                one = None
                for cand in ATTR_NAMES:
                    if seg[i] == cand[0]:
                        one = cand; break
                if one:
                    out.append(one); i += 1; continue
                i += 1; continue
            out.append(hit)
        return out
    pairs = []
    seq = []
    if vals[0].start() > 0:
        seq.extend(split_names(names[0]))
    else:
        seq.extend(split_names(names[0])) if names[0] else None
    vi = 0
    for nm in seq:
        if vi < len(vals):
            pairs.append((nm, vals[vi].group(0)))
            vi += 1
    return pairs

def parse_attr_line(raw, rolls_txt=None):
    """'攻击加成+55%' / '生命+204' -> {'name','value','unit','rolls'}"""
    if not raw:
        return None
    t = raw
    for bad, good in OCR_FIX.items():
        t = t.replace(bad, good)
    t = re.sub(r'[①②③④⑤⑥⑦⑧⑨]', '', t)
    m = RE_SUB.match(t)
    if not m:
        return None
    name = m.group(1)
    best = None
    for cand in ATTR_NAMES:
        if name.startswith(cand) and (best is None or len(cand) > len(best)):
            best = cand
    if best is None:
        return None
    value = m.group(2)
    rolls = None
    if rolls_txt:
        rm = re.search(r'[①②③④⑤⑥⑦⑧⑨]', rolls_txt)
        if rm:
            rolls = '①②③④⑤⑥⑦⑧⑨'.index(rm.group(0)) + 1
    return {'name': best, 'value': value, 'rolls': rolls}


# 套装名规范（OCR 常见误读 -> 标准名）
SET_CANON = ['隐念', '贝吹坊', '兵主部', '狂骨', '阴摩罗', '心眼', '鸣屋', '狩',
             '轮入道', '蝠翼', '应声虫', '海月火玉', '镇墓兽', '迷魂灯', '枯骨',
             '破势', '针女', '荒骷髅', '招财猫', '火灵', '蚌精', '树妖', '幽谷响',
             '雪幽魂', '魅妖', '地藏', '被服', '涅槃之火', '镜姬', '日时已逝',
             '反魂香', '飞缘魔', '三昧', '遁甲天书', '逢魔之魂', '薙魂',
             '返魂香', '珍珠', '胧车', '夕岚', '雉魂']
SET_FIX = {'雪出魂': '雪幽魂', '涅桑之火': '涅槃之火', '三味': '三昧',
           '地藏像': '地藏', '招财描': '招财猫', '火昊': '火灵', '针女女': '针女'}


def canon_set(name):
    if not name:
        return name
    if name in SET_FIX:
        return SET_FIX[name]
    if name in SET_CANON:
        return name
    for c in SET_CANON:
        # 单字容错（长度相等或仅差一字）
        if len(c) == len(name) and sum(a != b for a, b in zip(c, name)) <= 1:
            return c
    if len(name) >= 3:
        for c in SET_CANON:
            if c in name or name in c:
                return c
    return name


def soul_key(r):
    subs = tuple(sorted((s['name'], s['value']) for s in r['subs']))
    return (r['pos'], r['set'], r['level'], r['star'], 
            (r['main'] or {}).get('name'), (r['main'] or {}).get('value'), subs)


# ---------------------------------------------------------------------------
# 导航
# ---------------------------------------------------------------------------
def in_souls_picker(img):
    txt = ocr_text(img, TITLE_REGION)
    return '御魂' in txt


def ocr_has(img, region, kw):
    return kw in ocr_text(img, region)


def is_courtyard(img):
    # 底栏任一关键词即认为庭院（OCR 受动画影响不稳定，多词容错）
    txt = ocr_text(img, (60, 630, 1250, 700))
    return any(k in txt for k in ('式神录', '纳物库', '图鉴', '花合战', '阴阳寮'))


def is_records(img):
    if ocr_has(img, (40, 78, 280, 130), '式神'):
        return True
    return ocr_has(img, (60, 15, 280, 70), '式神录')


def is_detail(img):
    # 右侧竖排菜单 情报/御魂/外观/羁绊
    return ocr_has(img, (1150, 80, 1280, 570), '御魂') or \
           ocr_has(img, (620, 660, 1140, 718), '卸载')


def dismiss_popups(img):
    """音频下载弹窗 / 通用确认弹窗，处理了返回 True。"""
    txt = ocr_text(img, (300, 130, 980, 590))
    if '是否下载' in txt or '扩展包' in txt:
        tap(487, 511, wait=1.0)
        return True
    return False


def step(tap_xy, check, wait=1.2, tries=3):
    """tap 后用 check(screenshot) 验证，失败重试。"""
    for i in range(tries):
        tap(*tap_xy, wait=wait)
        img = screenshot()
        dismiss_popups(img)
        img = screenshot()
        if check(img):
            return True
        logger.warning(f'step {tap_xy} check fail (try {i + 1})')
    return False


def go_top():
    """连按返回直到回到庭院（识别底栏「式神录」）；误开回归福利则关掉。"""
    for _ in range(8):
        img = screenshot()
        if is_courtyard(img):
            return True
        if '回归' in ocr_text(img, (80, 18, 300, 62)):
            tap(40, 32, wait=1.2)
            continue
        tap(*BACK, wait=1.0)
    return is_courtyard(screenshot())


def navigate_to_picker(max_try=3):
    """从任意界面导航到 御魂库 位置页签。"""
    for attempt in range(max_try):
        go_top()
        if not step(NAV_RECORDS, is_records, wait=4):
            continue
        if not step(NAV_DETAIL, is_detail, wait=2):
            continue
        if not step(NAV_SOUL_TAB, lambda im: is_detail(im), wait=1.5):
            continue
        if not step(NAV_SLOT1, in_souls_picker, wait=1.5):
            continue
        tap(*NAV_POS_TAB, wait=1.0)
        if in_souls_picker(screenshot()):
            return True
        logger.warning(f'navigate attempt {attempt} failed')
    return False


# ---------------------------------------------------------------------------
# 扫描
# ---------------------------------------------------------------------------
def scan(out_path, positions=(1, 2, 3, 4, 5, 6), max_souls=0,
         deadline_ts=0, save_every=10):
    # 每 240s 自动向 stderr dump 所有线程 traceback（诊断卡死）
    faulthandler.dump_traceback_later(240, repeat=True, file=sys.stderr)
    DBG_DIR.mkdir(parents=True, exist_ok=True)
    seen, order = {}, []
    if Path(out_path).exists():
        try:
            old = json.load(open(out_path, encoding='utf-8'))
            for pos, sets in old.items():
                if str(pos) not in '123456' or not isinstance(sets, dict):
                    continue
                for sname, items in sets.items():
                    for r in items:
                        if isinstance(r, dict) and r.get('pos') and r.get('set'):
                            seen[soul_key(r)] = r
                            order.append(soul_key(r))
            if order:
                logger.info(f'resume: {len(order)} souls from existing file')
        except Exception as e:
            logger.warning(f'resume load failed: {e}')
            seen, order = {}, []
    run_seen = set()          # 本次运行内已见 key（bottom 判定用）
    if not navigate_to_picker():
        raise RuntimeError('cannot navigate to soul picker')
    seen_pages = set()
    fail_streak = 0
    scanned = 0
    a6_ref = 0
    low_streak = 0
    n_skip_low = 0

    def save(final=False):
        data = {}
        for k in order:
            r = seen[k]
            data.setdefault(str(r['pos']), {}).setdefault(r['set'], []).append(r)
        data['updated_at'] = datetime.now().isoformat()
        data['meta'] = {'source': 'soul_scanner', 'total': len(order),
                        'count_is_first_sighting': True,
                        'scanned_at': data['updated_at']}
        p = Path(out_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = str(p) + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, str(p))
        if final:
            logger.info(f'FINAL save: {len(order)} souls -> {p}')

    for pos_idx, pos_no in enumerate(positions, 1):
        tap(POS_TAB_XS[pos_no - 1], POS_TAB_Y, wait=1.2)
        zero_streak = 0
        # 设「星级」排序（6 星排前）；方向不对则再点一次翻转（最多试 3 次）
        a6_ref = 0
        low_streak = 0
        for _ in range(3):
            tap(*SORT_BTN, wait=0.8)
            tap(*SORT_STAR, wait=1.0)
            tap(COL_XS[0], ROW_YS[0], wait=0.8)
            r0 = parse_popup(screenshot())
            if r0 is None or r0['star'] == 6:
                break
        else:
            logger.warning(f'pos {pos_no}: star sort not descending? scan anyway')
        empty_pages = 0
        page_no = 0
        seen_pages = set()
        while True:
            if deadline_ts and time.time() > deadline_ts:
                logger.warning('deadline reached, stop')
                save(final=True)
                return seen, order
            if max_souls and len(order) >= max_souls:
                save(final=True)
                return seen, order
            img = screenshot()
            if not in_souls_picker(img):
                logger.warning('lost picker, re-navigating')
                if not navigate_to_picker():
                    save(final=True)
                    return seen, order
                tap(POS_TAB_XS[pos_no - 1], POS_TAB_Y, wait=1.2)
                continue
            sig = hashlib.md5(img[200:700, 90:610].tobytes()).hexdigest()
            n_new = 0
            if sig in seen_pages:
                empty_pages += 1
            else:
                seen_pages.add(sig)
                empty_pages = 0
                page_no += 1
                stop_cells = False
                stop_position = False
                non6_streak = 0
                for ri, cy in enumerate(ROW_YS):
                    if stop_cells or stop_position:
                        break
                    for ci, cx in enumerate(COL_XS):
                        tap(cx, cy, wait=0.5)
                        pimg = screenshot()
                        r = parse_popup(pimg, f'p{pos_no}-{page_no}-{ri}{ci}')
                        if r is None:
                            # 选中卡二次点击会关闭弹窗：再点一次重开
                            tap(cx, cy, wait=0.5)
                            pimg = screenshot()
                            r = parse_popup(pimg, f'p{pos_no}-{page_no}-{ri}{ci}')
                        if r is None:
                            fail_streak += 1
                            cv2.imwrite(str(DBG_DIR / f'err_{int(time.time())}.png'), pimg)
                            if fail_streak >= 6:
                                logger.warning('6 parse fails, re-navigating')
                                fail_streak = 0
                                if not navigate_to_picker():
                                    save(final=True)
                                    return seen, order
                                tap(POS_TAB_XS[pos_no - 1], POS_TAB_Y, wait=1.2)
                                seen_pages.clear()
                                zero_streak = 0
                                stop_cells = True
                                break
                            continue
                        fail_streak = 0
                        k = soul_key(r)
                        if k not in run_seen:
                            run_seen.add(k)
                            n_new += 1
                        if r['star'] is not None and r['star'] < 6:
                            non6_streak += 1
                            if non6_streak >= 2:
                                # 星级降序排序下，连续两张确认非 6 星 = 该位置扫完
                                stop_position = True
                                break
                            continue
                        non6_streak = 0
                        if k not in seen:
                            seen[k] = r
                            r['count'] = 1
                            order.append(k)
                            n_new += 1
                            scanned += 1
                            if scanned % save_every == 0:
                                save()
                                logger.info(f'progress: {len(order)} souls saved '
                                            f'(pos {pos_no} page {page_no})')
                        else:
                            seen[k]['count'] = seen[k].get('count', 1) + 1
                if stop_position:
                    logger.info(f'pos {pos_no}: non-6star card met, done')
                    break
                if sig in seen_pages or n_new == 0:
                    zero_streak += 1
                    if zero_streak >= 2:
                        logger.info(f'pos {pos_no}: bottom reached '
                                    f'(zero new x{zero_streak})')
                        break
                else:
                    zero_streak = 0
                if n_new == 0 and sig in seen_pages and page_no > 1:
                    empty_pages += 1
            swipe(*GRID_SWIPE, wait=0.9)
        logger.info(f'pos {pos_no} done, total {len(order)}')
    save(final=True)
    return seen, order


def main():
    ap = argparse.ArgumentParser(description='OAS soul library deep scanner')
    ap.add_argument('--out', default=str(OUT_DEFAULT))
    ap.add_argument('--positions', default='1,2,3,4,5,6')
    ap.add_argument('--max-souls', type=int, default=0)
    ap.add_argument('--deadline', default='', help='ISO8601 本地时间硬截止')
    args = ap.parse_args()
    positions = tuple(int(x) for x in args.positions.split(',') if x.strip())
    deadline_ts = 0
    if args.deadline:
        deadline_ts = datetime.fromisoformat(args.deadline).timestamp()
    seen, order = scan(args.out, positions, args.max_souls, deadline_ts)
    # 统计
    by_set = {}
    for k in order:
        r = seen[k]
        by_set[r['set']] = by_set.get(r['set'], 0) + 1
    stats = {'total': len(order),
             'by_pos': {str(p): sum(1 for k in order if seen[k]['pos'] == p)
                        for p in positions},
             'by_set': dict(sorted(by_set.items(), key=lambda x: -x[1]))}
    Path(args.out).with_suffix('.stats.json').write_text(
        json.dumps(stats, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(stats, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
