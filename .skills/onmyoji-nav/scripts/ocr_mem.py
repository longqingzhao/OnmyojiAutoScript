#!/usr/bin/env python3
"""ocr_mem.py — OCR 自学习记忆库（误字记忆 + 封闭集合模糊纠错 + 区域缓存统计）。

用法:
  python ocr_mem.py correct <text> [--context shikigami|soul_set|scene|any] [--detail]
  python ocr_mem.py learn <误字> <正字> [--source auto|manual]     # 手工/程序学习一条
  python ocr_mem.py stats                                          # 纠正统计 + Top10 误字 + 缓存命中率
  python ocr_mem.py test                                           # 离线自测（历史误字回归）

存储: <repo>/data/ocr_mem.json
  {"误字串": {"correct": "正字", "hits": n, "source": "auto|manual"}, ...}
  加一个 "_stats" 键存累计统计（corrections/ambiguous/cache）。

设计要点（2026-12-05）:
- correct() 先查记忆库（ocr_mem.json），再查兼容旧 OCR_FIX_MAP（dev_tools/account_scanner.py）。
- 然后对「已知封闭集合」做编辑距离模糊匹配（式神名 71 个 / 御魂套装名 / 场景名）——
  新误字第一次出现即自动纠正，无需人工先踩坑；多候选歧义时保留原样并记录 ambiguous。
- 模糊纠正命中后写入记忆库（source=auto, hits+1），下次零模糊开销（越用越快）。
- 原子写（tmp + os.replace），模式参考 nav_db.py。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import threading
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]      # .skills/onmyoji-nav/scripts -> repo root
MEM_PATH = REPO / "data" / "ocr_mem.json"

# ---------------------------------------------------------------------------
# 封闭集合（正确名来源）
# ---------------------------------------------------------------------------
def _load_shikigami_names():
    """71 个式神名（.skills/onmyoji-team/data/shikigami_roles.json）。"""
    try:
        p = REPO / ".skills" / "onmyoji-team" / "data" / "shikigami_roles.json"
        names = list(json.loads(p.read_text(encoding="utf-8")).keys())
        return [n for n in names if re.fullmatch(r"[\u4e00-\u9fff]{2,}", n)]
    except Exception:
        return []


def _load_soul_sets():
    """御魂套装规范名（dev_tools/soul_scanner.py SET_CANON）。"""
    try:
        sys.path.insert(0, str(REPO / "dev_tools"))
        from soul_scanner import SET_CANON  # noqa
        return list(SET_CANON)
    except Exception:
        return ["破势", "针女", "招财猫", "雪幽魂", "地藏", "心眼", "火灵", "薙魂",
                "镜姬", "被服", "涅槃之火", "返魂香", "三昧", "轮入道", "蝠翼", "树妖"]

SCENE_NAMES = [
    "庭院", "探索", "探索地图", "召唤", "式神录", "御魂", "觉醒", "结界突破",
    "斗技", "寮", "町", "秘闻", "业原火", "日轮之城", "永生之海", "六道之门",
    "真八岐大蛇", "八岐大蛇", "妖气封印", "契灵之境", "对弈社", "逢魔之时",
]

CONTEXT_SETS = {
    "shikigami": _load_shikigami_names(),
    "soul_set": _load_soul_sets(),
    "scene": SCENE_NAMES,
}


def known_set(context="any"):
    if context in CONTEXT_SETS:
        return CONTEXT_SETS[context]
    out = []
    for v in CONTEXT_SETS.values():
        out.extend(v)
    return out


# ---------------------------------------------------------------------------
# 旧 OCR_FIX_MAP 兼容（dev_tools/account_scanner.py + soul_scanner SET_FIX）
# ---------------------------------------------------------------------------
def legacy_fix_map():
    m = {}
    try:
        sys.path.insert(0, str(REPO / "dev_tools"))
        from account_scanner import OCR_FIX_MAP  # noqa
        m.update(OCR_FIX_MAP)
    except Exception:
        m.update({"CoV": "", "COV": "", "cv": "", "CV": ""})
    try:
        from soul_scanner import SET_FIX  # noqa
        m.update(SET_FIX)
    except Exception:
        pass
    return m


# ---------------------------------------------------------------------------
# 存取（原子写）
# ---------------------------------------------------------------------------
_LOCK = threading.Lock()
_MEM: dict | None = None     # 进程内缓存
_STATS = {
    "corrections_total": 0,        # 纠正总次数
    "corrections_auto": 0,         # 其中自动（模糊/新学）纠正次数
    "corrections_manual": 0,       # 其中记忆库 manual 条目命中次数
    "corrections_legacy": 0,       # 旧 OCR_FIX_MAP 兼容命中次数
    "ambiguous_total": 0,          # 歧义放弃纠正次数
    "cache_hits": 0,
    "cache_misses": 0,
    "ambiguous_counter": {},       # text -> 次数（仅高频保留）
    "corrections_by_wrong": {},    # 误字 -> 次数
}


def load_mem() -> dict:
    global _MEM
    if _MEM is not None:
        return _MEM
    try:
        _MEM = json.loads(MEM_PATH.read_text(encoding="utf-8"))
    except Exception:
        _MEM = {}
    return _MEM


def save_mem() -> None:
    if _MEM is None:
        return
    MEM_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp = MEM_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(_MEM, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(MEM_PATH)   # os.replace 语义，Path.replace 同为原子


def learn(wrong: str, correct_: str, source: str = "manual", bump: bool = False) -> None:
    with _LOCK:
        mem = load_mem()
        e = mem.get(wrong)
        if e is None:
            mem[wrong] = {"correct": correct_, "hits": 1, "source": source}
        else:
            e["correct"] = correct_
            if bump:
                e["hits"] = e.get("hits", 0) + 1
            if source == "manual":
                e["source"] = "manual"
        save_mem()


def init_from_legacy(force: bool = False) -> int:
    """把旧 OCR_FIX_MAP / SET_FIX 导入为 manual 条目（幂等）。"""
    n = 0
    for bad, good in legacy_fix_map().items():
        mem = load_mem()
        if force or bad not in mem:
            mem[bad] = {"correct": good, "hits": 0, "source": "manual"}
            n += 1
    # 历史踩坑误字（人工确认过的 manual 条目）
    for bad, good in {
        "孔准明王": "孔雀明王", "御忽般": "御馔津", "岐大蛇": "八岐大蛇",
        "夜汉彼岸花": "夜溟彼岸花", "速速度": "速度", "烟烟之匝": "烟烟罗",
    }.items():
        mem = load_mem()
        if force or bad not in mem:
            mem[bad] = {"correct": good, "hits": 0, "source": "manual"}
            n += 1
    save_mem()
    return n


# ---------------------------------------------------------------------------
# 编辑距离（小字符串直接 DP，带 ≤2 早退）
# ---------------------------------------------------------------------------
def edit_distance(a: str, b: str, cap: int = 2) -> int:
    if abs(len(a) - len(b)) > cap:
        return cap + 1
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        if min(cur) > cap:
            return cap + 1
        prev = cur
    return prev[-1]


RE_CJK = re.compile(r"^[\u4e00-\u9fff]{2,}$")


def _bump(key, delta=1):
    _STATS[key] = _STATS.get(key, 0) + delta


def _count_wrong(wrong: str):
    c = _STATS.setdefault("corrections_by_wrong", {})
    c[wrong] = c.get(wrong, 0) + 1


# ---------------------------------------------------------------------------
# 核心：correct(text, context)
# ---------------------------------------------------------------------------
def correct(text: str, context: str = "any", detail: bool = False):
    """OCR 结果纠错。返回 (corrected, info)；detail=False 时只返回 corrected 字符串。

    info: {"matched": "memory|legacy|fuzzy|exact|none|ambiguous",
           "candidates": [...], "wrong": 原文(仅纠正时与原文不同才给)}
    规则:
      1) 记忆库精确命中 -> 纠正（hits+1 由调用侧累计，此处内存计数）
      2) 旧 OCR_FIX_MAP 兼容
      3) 本身已是正确名 -> 原样
      4) 封闭集合编辑距离模糊匹配：唯一候选（≤阈值）即纠正并 learn(auto)；
         多候选 -> 保留原样记 ambiguous
      5) 非 CJK/过短/无集合 -> 原样
    """
    info = {"matched": "none", "candidates": []}
    if not text or not isinstance(text, str):
        return (text, info) if detail else text

    mem = load_mem()
    # 1) 误字记忆库
    e = mem.get(text)
    if isinstance(e, dict) and e.get("correct") is not None:
        with _LOCK:
            e["hits"] = e.get("hits", 0) + 1
        _bump("corrections_total"); _count_wrong(text)
        if e.get("source") == "manual":
            _bump("corrections_manual")
        else:
            _bump("corrections_auto")
        save_mem()
        info.update(matched="memory", candidates=[e["correct"]])
        return (e["correct"], info) if detail else e["correct"]

    # 2) 旧 OCR_FIX_MAP 兼容
    legacy = legacy_fix_map()
    if text in legacy:
        fixed = legacy[text]
        _bump("corrections_legacy")
        if fixed != text:
            _bump("corrections_total"); _count_wrong(text)
        info.update(matched="legacy", candidates=[fixed])
        return (fixed, info) if detail else fixed

    # 3) 封闭集合约束纠错
    if not RE_CJK.match(text):
        return (text, info) if detail else text
    pool = known_set(context)
    if text in pool:
        info["matched"] = "exact"
        return (text, info) if detail else text
    cap = 2 if len(text) >= 4 else 1     # 短词放宽到 2 会误纠，收紧为 1
    cands = []
    for name in pool:
        if abs(len(name) - len(text)) > cap:
            continue
        d = edit_distance(text, name, cap)
        if d <= cap:
            cands.append((d, -len(name), name))
    if not cands:
        return (text, info) if detail else text
    cands.sort()
    best_d = cands[0][0]
    best = [c[2] for c in cands if c[0] == best_d]
    if len(best) == 1:
        fixed = best[0]
        learn(text, fixed, source="auto", bump=True)
        with _LOCK:
            _bump("corrections_total"); _bump("corrections_auto"); _count_wrong(text)
        info.update(matched="fuzzy", candidates=[fixed])
        return (fixed, info) if detail else fixed
    # 歧义：保留原样
    with _LOCK:
        _bump("ambiguous_total")
        c = _STATS.setdefault("ambiguous_counter", {})
        c[text] = c.get(text, 0) + 1
        if len(c) > 200:
            keep = set(k for k, _ in Counter(c).most_common(100))
            _STATS["ambiguous_counter"] = {k: v for k, v in c.items() if k in keep}
    info.update(matched="ambiguous", candidates=best)
    return (text, info) if detail else text


# ---------------------------------------------------------------------------
# 区域 OCR 缓存（同帧同区域零开销）
# ---------------------------------------------------------------------------
_OCR_CACHE: dict = {}     # (img_md5, region, scale, min_score) -> result
_CACHE_TTL = 0            # 进程内不过期（同一帧哈希即同内容）


def ocr_region_cached(img, x0, y0, x1, y1, scale=3, min_score=0.5, compute=None):
    """按 (图像 md5, 区域, 放大倍数, 分数阈值) 缓存 OCR 结果。

    compute(img, x0, y0, x1, y1, scale, min_score) 为真实 OCR 闭包；
    同帧重复扫描（如翻页判定、重试、多关键字共用同区域）直接返回缓存。
    """
    try:
        import cv2
        reg = img[y0:y1, x0:x1]
        key = (hashlib.md5(reg.tobytes()).hexdigest(), (x0, y0, x1, y1), scale, min_score)
    except Exception:
        return compute(img, x0, y0, x1, y1, scale, min_score)
    hit = _OCR_CACHE.get(key)
    if hit is not None:
        with _LOCK:
            _bump("cache_hits")
        return hit
    with _LOCK:
        _bump("cache_misses")
    res = compute(img, x0, y0, x1, y1, scale, min_score)
    _OCR_CACHE[key] = res
    if len(_OCR_CACHE) > 256:
        _OCR_CACHE.pop(next(iter(_OCR_CACHE)))
    return res


def clear_cache():
    _OCR_CACHE.clear()


# ---------------------------------------------------------------------------
# 统计
# ---------------------------------------------------------------------------
def stats_text() -> str:
    t = _STATS["corrections_total"]
    auto = _STATS["corrections_auto"]
    pct = f"{auto / t * 100:.0f}%" if t else "n/a"
    ch = _STATS["cache_hits"]; cm = _STATS["cache_misses"]
    chr_ = f"{ch / (ch + cm) * 100:.0f}%" if (ch + cm) else "n/a"
    top = Counter(_STATS.get("corrections_by_wrong", {})).most_common(10)
    lines = [
        f"纠正总次数: {t}  (自动 {auto} / {pct}, 记忆库manual {_STATS['corrections_manual']}, "
        f"legacy {_STATS['corrections_legacy']})",
        f"歧义放弃: {_STATS['ambiguous_total']}",
        f"缓存: hits={ch} misses={cm} 命中率={chr_}",
        f"高频误字 Top10: {top}",
    ]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def main(argv=None):
    p = argparse.ArgumentParser(description="OAS OCR self-learning memory")
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("correct"); c.add_argument("text"); c.add_argument("--context", default="any"); c.add_argument("--detail", action="store_true")
    l = sub.add_parser("learn"); l.add_argument("wrong"); l.add_argument("good"); l.add_argument("--source", default="manual")
    sub.add_parser("init")       # 从 legacy map 导入 manual 条目
    sub.add_parser("stats")
    sub.add_parser("test")
    args = p.parse_args(argv)
    if args.cmd == "correct":
        r = correct(args.text, args.context, detail=True)
        print(json.dumps(r, ensure_ascii=False))
    elif args.cmd == "learn":
        learn(args.wrong, args.good, args.source)
        print(json.dumps({"learned": args.wrong, "correct": args.good}, ensure_ascii=False))
    elif args.cmd == "init":
        print(json.dumps({"imported": init_from_legacy()}, ensure_ascii=False))
    elif args.cmd == "stats":
        print(stats_text())
    elif args.cmd == "test":
        return cmd_test()
    return 0


def cmd_test() -> int:
    init_from_legacy()
    ok = True
    cases = [   # (context, 误字, 期望正字)
        ("shikigami", "孔准明王", "孔雀明王"),
        ("shikigami", "御忽般", "御馔津"),
        ("shikigami", "夜汉彼岸花", "夜溟彼岸花"),
        ("shikigami", "岐大蛇", "八岐大蛇"),
        ("shikigami", "八岐大蛇", "八岐大蛇"),     # 已正确不纠
        ("soul_set", "雪出魂", "雪幽魂"),
        ("soul_set", "涅桑之火", "涅槃之火"),
        ("soul_set", "招财描", "招财猫"),
        ("scene", "探素", "探索"),
    ]
    for ctx, wrong, want in cases:
        got, info = correct(wrong, ctx, detail=True)
        flag = "OK " if got == want else "FAIL"
        if got != want:
            ok = False
        print(f"[{flag}] {ctx}: {wrong!r} -> {got!r} (want {want!r}, matched={info['matched']})")
    for junk, ctx in [(" blah123", "any"), ("abc", "shikigami"), ("XYZ", "any")]:
        got, info = correct(junk, ctx, detail=True)
        flag = "OK " if got == junk else "FAIL"
        if got != junk:
            ok = False
        print(f"[{flag}] 防误纠: {junk!r} -> {got!r} (matched={info['matched']})")
    print("--- stats ---")
    print(stats_text())
    print("mem entries:", len(load_mem()))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
