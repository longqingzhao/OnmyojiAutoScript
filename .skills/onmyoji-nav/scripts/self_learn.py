#!/usr/bin/env python3
"""self_learn.py — 自学习更新器（幂等，可重复运行）。

数据来源：
  1) log/ 当天日志（log/YYYY-MM-DD_script.txt）：提取 hotfix / 导航成功的痕迹
     （如 "hotfix band OCR found X at (x,y)"、模板命中点击）；
  2) tasks/GameUi/hotfix_assets.py 中源码内嵌的坐标线索（roi_front 注释里的 ~(x,y)）。

产出：
  - 新发现的 边/坐标 写入 nav_learned.json（与已有 actions 去重 → 幂等）；
  - stdout 输出候选清单与待"毕业"清单（hits>=3 且 misses==0 → 可合并进 nav_graph.json）。

用法: python self_learn.py [--dry-run]
"""
from __future__ import annotations

import argparse
import datetime
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
SKILL_DIR = Path(__file__).resolve().parent.parent
LEARNED = SKILL_DIR / "nav_learned.json"
GRAPH = SKILL_DIR / "nav_graph.json"
LOG_DIR = REPO / "log"

TODAY = datetime.date.today().isoformat()

# log 行样式（与 hotfix_assets.py 的 logger.info 对齐）：
RE_OCR_FOUND = re.compile(r"hotfix band OCR found (.+?) at \((\d+(?:\.\d+)?),(\d+(?:\.\d+)?)\)")
RE_APPLIED = re.compile(r"GameUi .*hotfix.* applied")

# 源码注释中的坐标线索：如 "# 金蓝绘忆皮肤 探索红牌 ~(722,210)"
RE_HINT = re.compile(r"#.*[（(~]?\s*~?\((\d{2,4})\s*,\s*(\d{2,4})\)")


def _load(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _save(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def _known_actions():
    """已入库的 (from,to,action摘要) 集合，用于幂等去重。"""
    seen = set()
    for path in (GRAPH, LEARNED):
        for e in _load(path, {}).get("edges", []):
            key = (e.get("from"), e.get("to"))
            for a in e.get("actions", []):
                seen.add((key, json.dumps(a, sort_keys=True, ensure_ascii=False)))
            seen.add((key, "__exists__"))
    return seen


def collect_from_log():
    """从当天日志提取 OCR 命中坐标 → candidate。"""
    candidates = []
    log = LOG_DIR / f"{TODAY}_script.txt"
    if not log.exists():
        # 退而求其次取 log/ 下最新的 *_script.txt
        logs = sorted(LOG_DIR.glob("*_script.txt"))
        log = logs[-1] if logs else None
    if log is None:
        return candidates, "no log found"
    text = log.read_text(encoding="utf-8", errors="ignore")
    for m in RE_OCR_FOUND.finditer(text):
        kw, x, y = m.group(1).strip(), float(m.group(2)), float(m.group(3))
        candidates.append({
            "from": "page_main", "to": "page_dynamic",
            "action": {"type": "coords", "xy": [int(x), int(y)], "keyword": kw, "note": f"from log {log.name}"},
        })
    return candidates, f"log={log.name}"


def collect_from_source():
    """从 hotfix_assets.py 注释提取坐标线索 → candidate。"""
    hotfix = REPO / "tasks" / "GameUi" / "hotfix_assets.py"
    if not hotfix.exists():
        return []
    out = []
    for line in hotfix.read_text(encoding="utf-8").splitlines():
        m = RE_HINT.search(line)
        if m:
            out.append({"line": line.strip(), "xy": [int(m.group(1)), int(m.group(2))]})
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args(argv)

    known = _known_actions()
    candidates, log_info = collect_from_log()
    hints = collect_from_source()

    learned = _load(LEARNED, {"version": 1, "updated": TODAY, "edges": []})
    learned.setdefault("edges", [])
    added = []
    for c in candidates:
        sig = (("page_main", "page_dynamic"), json.dumps(c["action"], sort_keys=True, ensure_ascii=False))
        if sig in known:
            continue
        if args.dry_run:
            added.append({"would_add": c})
            continue
        edge = {
            "id": f"learned::page_main->page_dynamic::{TODAY.replace('-', '')}::{c['action']['xy'][0]}",
            "from": "page_main", "to": "page_dynamic",
            "actions": [c["action"]],
            "confidence": 0.4, "source": "learned", "last_verified": TODAY,
            "hits": 1, "misses": 0,
        }
        learned["edges"].append(edge)
        known.add(sig)
        added.append({"added": edge["id"]})
    if not args.dry_run and added:
        learned["updated"] = TODAY
        _save(LEARNED, learned)

    # 毕业/降级清单
    graduation = [e["id"] for e in learned.get("edges", [])
                  if e.get("hits", 0) >= 3 and e.get("misses", 0) == 0 and e.get("confidence", 0) >= 0.7]
    demote = [e["id"] for e in learned.get("edges", []) if e.get("misses", 0) >= 2]

    print(json.dumps({
        "run": TODAY, "dry_run": args.dry_run, "log_source": log_info,
        "source_hint_lines": len(hints),
        "new_candidates": len(added),
        "detail": added,
        "graduation_pending": graduation,
        "demotion_pending": demote,
        "learned_edges_total": len(learned.get("edges", [])),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
