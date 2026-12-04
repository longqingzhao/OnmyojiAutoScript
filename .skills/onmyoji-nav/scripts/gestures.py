#!/usr/bin/env python3
"""gestures.py — onmyoji-nav 手势/输入配方库（lineup_switcher 与后续任务复用）。

设计原则（配合 nav_db 自学习提速协议）：
- 每个 gesture 首次执行 = 探索模式（OCR 扫描/试探），成功后由调用方把步骤缓存进
  nav_routes.json；连续 3 次重放成功 → fast_path=true，之后直接重放（快），
  任何一步失败 → fast_path 清除回退探索。
- 每个 gesture 记录首次耗时与后续耗时，便于输出提速幅度。

实测结论（2026-12-04，真机 <设备序列号>，百度输入法悬浮键盘）：
- `adb shell input text` 不支持中文（静默失败）。
- 可行方案：游戏搜索框聚焦后，百度 IME 悬浮 T9 拼音键盘（⌨ 图标切换），
  按键位 GUI 点击输入拼音数字序列，OCR 候选栏找到目标词点击上屏。
  键位（悬浮窗内 720p 坐标）：2=ABC(859,448)... 见 T9_DIGITS。
- 式神录网格卡片上没有名字文本（OCR 不可行），列表定位靠：搜索过滤（首选）
  或 点卡片→右侧竖排名条 OCR 识别（慢速兜底，见 scroll_to_name）。
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import time
from pathlib import Path

import cv2
import numpy as np

REPO = Path(__file__).resolve().parents[3]
SKILL_DIR = Path(__file__).resolve().parent.parent

ADB = os.environ.get("ADB_BIN", "/opt/android-sdk/platform-tools/adb")
SERIAL = os.environ.get("OAS_ADB_SERIAL", "<设备序列号>")

# 悬浮 T9 键盘键位（720p），digit -> (x, y)：见下方 T9_KEYS（权威定义）

IME_KEYBOARD_ICON = (830, 600)   # 候选条上的 ⌨ 图标（切到 T9 键盘）
IME_CONFIRM = (733, 73)          # 游戏「确定」按钮（搜索框聚焦时在顶部弹条）
IME_CANCEL = (1013, 73)

# 拼音 -> 数字串（T9 编码，仅用到候选过滤；实际逐键点击）
_T9_MAP = {
    "a": "2", "b": "2", "c": "2",
    "d": "3", "e": "3", "f": "3",
    "g": "4", "h": "4", "i": "4",
    "j": "5", "k": "5", "l": "5",
    "m": "6", "n": "6", "o": "6",
    "p": "7", "q": "7", "r": "7", "s": "7",
    "t": "8", "u": "8", "v": "8",
    "w": "9", "x": "9", "y": "9", "z": "9",
}

# 悬浮键盘按键区域（720p），按键中心坐标在探索模式动态定位，
# 以下为 2026-12-04 实测基准（皮肤无关，属 IME UI）：
T9_KEYS = {
    "2": (820, 275), "3": (896, 275),
    "4": (782, 360), "5": (859, 360), "6": (937, 360),
    "7": (782, 448), "8": (859, 448), "9": (937, 448),
    "backspace": (1076, 275),
}
T9_CAND_ROI = (650, 80, 480, 160)  # 悬浮键盘候选/输入区 ROI（随悬浮窗漂移，键位定位后可平移）


def pinyin_to_t9(pinyin: str) -> str:
    return "".join(_T9_MAP[ch] for ch in pinyin.lower() if ch.isalpha())


class Gesture:
    """带自学习计时的手势基类：first_run_ms / last_run_ms 供基准报告。"""

    name = "gesture"

    def __init__(self, dev):
        self.dev = dev
        self.stats = {}  # key -> {"first_ms":…, "runs":n, "total_ms":…, "min_ms":…}

    def _time(self, key, fn, *a, **kw):
        t0 = time.time()
        result = fn(*a, **kw)
        ms = (time.time() - t0) * 1000
        st = self.stats.setdefault(key, {"first_ms": ms, "runs": 0, "total_ms": 0.0, "min_ms": ms})
        st["runs"] += 1
        st["total_ms"] += ms
        st["min_ms"] = min(st["min_ms"], ms)
        return result

    def report(self):
        out = {}
        for k, st in self.stats.items():
            avg = st["total_ms"] / st["runs"] if st["runs"] else 0
            out[k] = {"first_ms": round(st["first_ms"]),
                      "avg_ms": round(avg),
                      "min_ms": round(st["min_ms"]),
                      "speedup_pct": round((1 - avg / st["first_ms"]) * 100) if st["runs"] > 1 and st["first_ms"] else 0}
        return out


class Device:
    """adb 截图/点击封装，一切坐标 720p。"""

    def __init__(self, serial=SERIAL):
        self.serial = serial
        self.env = dict(os.environ,
                        ANDROID_ADB_SERVER_ADDRESS=os.environ.get("ANDROID_ADB_SERVER_ADDRESS", "172.18.0.1"),
                        ANDROID_ADB_SERVER_PORT=os.environ.get("ANDROID_ADB_SERVER_PORT", "5037"))

    def _adb(self, *args, timeout=15):
        cmd = [ADB, "-s", self.serial] + list(args)
        return subprocess.run(cmd, env=self.env, capture_output=True, timeout=timeout)

    def tap(self, xy, wait=1.0):
        x, y = xy
        self._adb("shell", "input", "tap", str(int(x)), str(int(y)))
        time.sleep(wait)

    def swipe(self, x1, y1, x2, y2, dur=500, wait=1.0):
        self._adb("shell", "input", "swipe", str(x1), str(y1), str(x2), str(y2), str(dur))
        time.sleep(wait)

    def screenshot(self):
        """返回 720p RGB ndarray（screencap → crop → resize）。"""
        p = self._adb("exec-out", "screencap", "-p", timeout=20)
        buf = np.frombuffer(p.stdout, dtype=np.uint8)
        raw = cv2.imdecode(buf, cv2.IMREAD_COLOR)  # BGR, 1080x2280
        crop = raw[836:836 + 608, :]
        rgb = cv2.cvtColor(cv2.resize(crop, (1280, 720)), cv2.COLOR_BGR2RGB)
        return rgb

    def back(self):
        """返回键——注意：庭院/式神录里可能弹「退出游戏」确认框，慎用。"""
        self._adb("shell", "input", "keyevent", "4")
        time.sleep(1.2)


_ocr_model = None


def get_ocr():
    global _ocr_model
    if _ocr_model is None:
        import sys
        sys.path.insert(0, str(REPO))
        from module.ocr.ppocr import TextSystem
        _ocr_model = TextSystem()
    return _ocr_model


def ocr_boxes(img, roi=None, zoom=3.0):
    """OCR img（RGB 720p）。roi=(x,y,w,h) 可选；zoom 为分块放大倍率。
    返回 [{"text","score","cx","cy","x","y","w","h"}]（720p 坐标）。"""
    model = get_ocr()
    x0 = y0 = 0
    sub = img
    if roi:
        x, y, w, h = roi
        x0, y0 = x, y
        sub = img[y:y + h, x:x + w]
    if zoom and zoom != 1.0:
        sub = cv2.resize(sub, None, fx=zoom, fy=zoom, interpolation=cv2.INTER_CUBIC)
    out = []
    for b in model.detect_and_ocr(sub):
        bx, by, bw, bh = b.box[0][0], b.box[0][1], b.box[2][0] - b.box[0][0], b.box[2][1] - b.box[0][1]
        out.append({
            "text": b.ocr_text, "score": float(b.score),
            "x": x0 + bx / zoom, "y": y0 + by / zoom,
            "w": bw / zoom, "h": bh / zoom,
            "cx": x0 + (bx + bw / 2) / zoom, "cy": y0 + (by + bh / 2) / zoom,
        })
    return out


def find_text(img, keywords, roi=None, zoom=3.0, min_score=0.5):
    """在截图里找 keywords 任一子串命中的文本框，返回最佳或 None。"""
    hits = []
    for b in ocr_boxes(img, roi=roi, zoom=zoom):
        if b["score"] < min_score:
            continue
        if any(kw in b["text"] for kw in keywords):
            hits.append(b)
    hits.sort(key=lambda b: -b["score"])
    return hits[0] if hits else None


class ImeInput:
    """百度 IME 悬浮 T9 拼音输入。悬浮窗位置可漂移 → 键位每次 OCR 动态定位。

    局限（诚实边界）：
    - 依赖百度输入法悬浮条布局；换 IME/换分辨率需重新探索键位。
    - 候选词必须完整出现在候选栏才能点选；生僻名可能需要翻候选页（暂不支持）。
    - 曾出现一次输入后游戏掉线重启（原因未定位，使用时建议先确认庭院稳定）。
    """

    KEY_LABELS = {"2": "ABC", "3": "DEF", "4": "GHI", "5": "JKL",
                  "6": "MNO", "7": "PQRS", "8": "TUV", "9": "WXYZ"}
    KEY_ROI = (650, 230, 470, 280)   # 悬浮键盘按键区（探索 ROI）

    def __init__(self, dev, gesture: Gesture | None = None):
        self.dev = dev
        self.g = gesture or Gesture(dev)
        self._keys = None  # 动态定位缓存 {"2":(x,y),...}

    def locate_keys(self, img=None):
        """OCR 键盘区找 ABC/DEF/... 键中心。悬浮窗漂移时每次重定位。"""
        def _do():
            img_ = img if img is not None else self.dev.screenshot()
            keys = {}
            for digit, label in self.KEY_LABELS.items():
                for b in ocr_boxes(img_, roi=self.KEY_ROI, zoom=2.0):
                    if b["score"] < 0.4:
                        continue
                    t = b["text"].strip()
                    if t == label or (len(t) >= 3 and t.startswith(label)):
                        keys[digit] = (round(b["cx"]), round(b["cy"]))
                        break
            if len(keys) >= 6:
                self._keys = keys
                return keys
            return None
        return self.g._time("ime_locate_keys", _do)

    def open_t9(self):
        """搜索框已聚焦后，把悬浮条切到 T9 键盘，并动态定位键位。"""
        self.dev.tap(IME_KEYBOARD_ICON, wait=1.5)
        keys = self.locate_keys()
        if not keys:
            keys = self.locate_keys(self.dev.screenshot())
        if keys:
            log_keys = {k: v for k, v in sorted(keys.items())}
        else:
            keys = dict(T9_KEYS)
            log_keys = "fallback static"
        print(f"[ime] keys: {log_keys}", flush=True)
        return keys

    def type_pinyin(self, pinyin, candidate: str, max_attempts=2):
        """逐键输入拼音，OCR 候选栏找 candidate 并点击。返回是否成功。"""
        def _do():
            if not self._keys:
                self.open_t9()
            keys = self._keys or T9_KEYS
            for d in pinyin_to_t9(pinyin):
                self.dev.tap(keys[d], wait=0.5)
            time.sleep(1.0)
            for _ in range(max_attempts):
                img = self.dev.screenshot()
                hit = find_text(img, [candidate], roi=T9_CAND_ROI, zoom=2.0, min_score=0.4)
                if hit:
                    self.dev.tap((hit["cx"], hit["cy"]), wait=0.8)
                    return True
            return False
        return self.g._time(f"ime_type_{pinyin}", _do)

    def confirm_search(self):
        self.dev.tap(IME_CONFIRM, wait=2.0)

    def cancel(self):
        self.dev.tap(IME_CANCEL, wait=1.0)


class LineupGestures(Gesture):
    """换阵容场景手势（含缓存提速）。"""

    SCREEN_CACHE = SKILL_DIR / "data" / "screen_cache.json"

    def __init__(self, dev):
        super().__init__(dev)
        self.dev = dev
        self.ime = ImeInput(dev, self)
        self.cache = self._load_cache()

    def _load_cache(self):
        try:
            return json.load(open(self.SCREEN_CACHE, encoding="utf-8"))
        except Exception:
            return {}

    def save_cache(self):
        self.SCREEN_CACHE.parent.mkdir(parents=True, exist_ok=True)
        self.SCREEN_CACHE.write_text(json.dumps(self.cache, ensure_ascii=False, indent=2), encoding="utf-8")

    # ---- 搜索定位（首选路线：搜索过滤 → 网格唯一卡）----
    def search_shikigami(self, pinyin, name):
        """在式神录里用 IME 拼音搜索定位 name。返回过滤后截图（调用方自行找卡）。"""
        def _do():
            self.dev.tap((295, 96), wait=2.0)          # 搜索图标（有「搜索」字样，坐标 fallback）
            self.ime.open_t9()
            ok = self.ime.type_pinyin(pinyin, name)
            if not ok:
                self.ime.cancel()
                return None
            self.ime.confirm_search()
            return self.dev.screenshot()
        return self._time(f"search_{name}", _do)

    # ---- 滚动定位（兜底路线）----
    def scroll_to_name(self, name, max_pages=40):
        """滚动+逐卡识别（点击卡片→右侧竖排名条 OCR）。记录"第几屏"缓存。
        注意：网格卡片无名字文本，只能逐卡点选识别，速度慢（~2.5s/卡），
        仅当搜索路线不可用时使用。"""
        screen = self.cache.get("name_screen", {}).get(name)
        start = screen or 0
        for page in range(start, max_pages):
            for _ in range(page):
                self.dev.swipe(1100, 400, 200, 400, 400, wait=0.8)
            found = self._identify_page(name)
            if found:
                self.cache.setdefault("name_screen", {})[name] = page
                self.save_cache()
                return page
            if screen is None and page > 2 and not found:
                break
            for _ in range(page):  # 回到顶部
                self.dev.swipe(200, 400, 1100, 400, 100, wait=0.3)
        return None

    def _identify_page(self, name):
        """当前屏逐卡点击识别右侧竖排名条。返回是否命中 name。"""
        cols = [117, 221, 325, 430]
        rows = [240, 430, 600]
        for y in rows:
            for x in cols:
                self.dev.tap((x, y), wait=1.2)
                img = self.dev.screenshot()
                hit = find_text(img, [name[:2], name], roi=(540, 60, 200, 400), zoom=2.0, min_score=0.5)
                if hit:
                    return True
        return False

    # ---- 卡片点选 ----
    def select_card(self, img_before, threshold=0.92):
        """搜索过滤后网格里的目标卡：与 search 前网格 diff 找"唯一出现/高亮"卡过重，
        这里用简化策略：过滤后点击第一张卡（推荐配合唯一候选）。返回点击坐标。"""
        # 网格第一卡中心（4 列网格实测位置）
        xy = (117, 240)
        self.dev.tap(xy, wait=1.2)
        return xy

    # ---- 换御魂（框架占位，待探索）----
    def swap_soul(self, slot, soul_name):
        """TODO: 换御魂界面导航。探索路径：式神详情 → 御魂 → 选择槽位 → 御魂列表筛选 → 佩戴。
        尚未探索，抛 NotImplementedError 防止误调用。"""
        raise NotImplementedError("swap_soul 尚未探索（框架占位）")

    def equip_soul_set(self, set_name):
        """TODO: 御魂套装一键佩戴。同上。"""
        raise NotImplementedError("equip_soul_set 尚未探索（框架占位）")


# ---- 路线（route）执行器：fast_path 重放 vs 探索 ----

def load_route(frm, to):
    path = SKILL_DIR / "nav_routes.json"
    try:
        routes = json.load(open(path, encoding="utf-8")).get("routes", [])
    except Exception:
        return None
    for r in routes:
        if r.get("from") == frm and r.get("to") == to:
            return r
    return None


def run_route(dev, frm, to, explore_fn, expect_check=None):
    """执行 frm->to：
    - route 存在且 fast_path → 盲重放（每步 tap/swipe/wait，跳过 OCR 探测）；
      任一步失败（expect_check 不命中）→ nav_db route-fail，回退 explore_fn 重新探索并重存路线。
    - 无 route / 非 fast_path → 直接探索模式。
    返回 (mode, exec_ms)。"""
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import nav_db

    t0 = time.time()
    route = load_route(frm, to)
    if route and route.get("fast_path"):
        ok = True
        for step in route["steps"]:
            stype = step.get("type")
            if stype == "tap":
                dev.tap(step["xy"], wait=step.get("wait", 1.0))
            elif stype == "swipe":
                x1, y1, x2, y2 = step["xy"]
                dev.swipe(x1, y1, x2, y2, step.get("dur", 500), wait=step.get("wait", 1.0))
            elif stype == "wait":
                time.sleep(step.get("sec", 1.0))
            if expect_check is not None and step.get("check") and not expect_check(dev.screenshot()):
                ok = False
                break
        ms = (time.time() - t0) * 1000
        if ok and (expect_check is None or expect_check(dev.screenshot())):
            nav_db.cmd_route_mark(route["id"], True, ms)
            return "fast_replay", ms
        nav_db.cmd_route_mark(route["id"], False)
        t0 = time.time()
    explore_fn()
    ms = (time.time() - t0) * 1000
    return "explore", ms
