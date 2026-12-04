#!/usr/bin/env python3
"""nav_db.py — onmyoji-nav 导航知识库 CLI（AI 与运行时共用）。

用法:
  python nav_db.py query <from> <to>            # 按 fast_path/avg_exec_time/confidence 排序返回候选动作
  python nav_db.py record <from> <to> --type ocr --keyword X [--roi x,y,w,h] [--xy x,y] [--file F] [--exec-ms N]
  python nav_db.py verify <edge_id> --ok [--exec-ms N]     # 成功一次: hits+1
  python nav_db.py verify <edge_id> --fail [--exec-ms N]   # 失败一次: misses+1（连续2次降级）
  python nav_db.py route-add <from> <to> --steps-file steps.json [--exec-ms N]   # 缓存完整路线
  python nav_db.py route-get <from> <to>
  python nav_db.py route-ok <route_id> [--exec-ms N]       # 连续3次成功 → fast_path=true
  python nav_db.py route-fail <route_id>                   # fast_path 清除，回退探索模式
  python nav_db.py dump

合并顺序: nav_graph.json（已验证知识）+ nav_learned.json（候选知识）。
record 总是写 nav_learned.json；verify 更新两边中命中的那条（learned 优先）。

自学习提速协议（2026-12-04 起）:
- 每条边/路线记录 exec_time_ms（保留最近 10 次，算 avg/min）。
- query 对同 from->to 多条候选按 (fast_path, avg_exec_time_ms, confidence) 排序——
  优先重放最快的已验证路径，实现"越用越快"。
- route: 完整步骤序列缓存（探索成功一次后 record），连续 3 次重放成功 → fast_path=true，
  之后跳过逐帧 OCR 探测直接整段重放；任何一步失败 → fast_path=false、连续成功计数清零，
  回退探索模式重新学习。
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import sys
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent.parent
GRAPH = SKILL_DIR / "nav_graph.json"
LEARNED = SKILL_DIR / "nav_learned.json"

TODAY = datetime.date.today().isoformat()


def _load(path: Path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default
    except Exception:
        return default


def _save(path: Path, data) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def load_all_edges():
    edges = []
    g = _load(GRAPH, {})
    edges += g.get("edges", [])
    l = _load(LEARNED, {})
    edges += l.get("edges", [])
    return edges


def _match(edges, frm, to):
    if not frm and not to:
        return edges
    out = []
    for e in edges:
        if frm and e.get("from") not in (frm, "*"):
            continue
        if to and e.get("to") != to:
            continue
        out.append(e)
    return out


ROUTES = SKILL_DIR / "nav_routes.json"

MAX_EXEC_SAMPLES = 10


def _record_exec(rec, exec_ms):
    """把一次执行耗时记入边/路线：exec_times_ms 最近 N 次 + avg/min 汇总。"""
    if exec_ms is None:
        return
    times = rec.setdefault("exec_times_ms", [])
    times.append(round(float(exec_ms)))
    del times[:-MAX_EXEC_SAMPLES]
    rec["avg_exec_time_ms"] = round(sum(times) / len(times), 1)
    rec["min_exec_time_ms"] = min(times)


def _exec_sort_key(e):
    return (
        -int(bool(e.get("fast_path"))),
        e.get("avg_exec_time_ms", 10**9),
        -e.get("confidence", 0),
        e.get("source") != "learned",
    )


def cmd_query(frm, to):
    edges = _match(load_all_edges(), frm, to)
    # 快速路线优先 → 执行耗时升序 → confidence 降序（同 target 多路径优先重放最快的）
    edges.sort(key=_exec_sort_key)
    print(json.dumps({"query": {"from": frm, "to": to}, "count": len(edges), "edges": edges},
                     ensure_ascii=False, indent=2))
    return 0


def cmd_record(frm, to, a_type, keyword, roi, xy, file, exec_ms):
    learned = _load(LEARNED, {"version": 1, "updated": TODAY, "edges": []})
    learned.setdefault("edges", [])
    action = {"type": a_type}
    if keyword:
        action["keyword"] = keyword
    if roi:
        action["roi"] = roi
    if xy:
        action["xy"] = xy
    if file:
        action["file"] = file
    for e in learned["edges"]:
        if e.get("from") == frm and e.get("to") == to:
            e.setdefault("actions", [])
            if action not in e["actions"]:
                e["actions"].append(action)
            e["hits"] = e.get("hits", 0) + 1
            e["last_verified"] = TODAY
            e["source"] = "learned"
            _record_exec(e, exec_ms)
            _save(LEARNED, learned)
            print(json.dumps({"updated": e["id"], "hits": e["hits"],
                              "avg_exec_time_ms": e.get("avg_exec_time_ms")}, ensure_ascii=False))
            return 0
    eid = f"learned::{frm}->{to}::{TODAY.replace('-', '')}"
    edge = {
        "id": eid, "from": frm, "to": to, "actions": [action],
        "confidence": 0.4, "source": "learned", "last_verified": TODAY,
        "hits": 1, "misses": 0,
    }
    _record_exec(edge, exec_ms)
    learned["edges"].append(edge)
    learned["updated"] = TODAY
    _save(LEARNED, learned)
    print(json.dumps({"created": eid, "confidence": 0.4, "hits": 1, "misses": 0}, ensure_ascii=False))
    return 0


def cmd_verify(edge_id, ok, exec_ms=None):
    for path in (LEARNED, GRAPH):
        data = _load(path, None)
        if not data:
            continue
        for e in data.get("edges", []):
            if e.get("id") == edge_id:
                e["hits"] = e.get("hits", 0) + (1 if ok else 0)
                e["misses"] = e.get("misses", 0) + (0 if ok else 1)
                if ok:
                    e["last_verified"] = TODAY
                    e.setdefault("confidence", 0.4)
                    e["confidence"] = min(0.95, round(e["confidence"] + 0.1, 2))
                else:
                    e["confidence"] = max(0.05, round(e.get("confidence", 0.4) - 0.2, 2))
                    if e.get("source") == "learned" and e["confidence"] <= 0.1:
                        data["edges"].remove(e)
                        _save(path, data)
                        print(json.dumps({"removed": edge_id, "reason": "confidence<=0.1 after miss"}, ensure_ascii=False))
                        return 0
                _record_exec(e, exec_ms)
                _save(path, data)
                print(json.dumps({"verified": edge_id, "ok": ok, "hits": e.get("hits"),
                                  "misses": e.get("misses"), "confidence": e["confidence"],
                                  "avg_exec_time_ms": e.get("avg_exec_time_ms"),
                                  "file": path.name}, ensure_ascii=False))
                return 0
    print(json.dumps({"error": f"edge not found: {edge_id}"}), file=sys.stderr)
    return 1


# ---- 路线（route）缓存：完整步骤序列，fast_path 重放机制 ----

FAST_PATH_STREAK = 3  # 连续成功 3 次 → fast_path=true


def cmd_route_add(frm, to, steps_file, exec_ms=None):
    steps = json.load(open(steps_file, encoding="utf-8"))
    routes = _load(ROUTES, {"version": 1, "updated": TODAY, "routes": []})
    routes.setdefault("routes", [])
    for r in routes["routes"]:
        if r.get("from") == frm and r.get("to") == to:
            r["steps"] = steps
            r["ok_streak"] = 0
            r["fast_path"] = False
            r["last_updated"] = TODAY
            _record_exec(r, exec_ms)
            routes["updated"] = TODAY
            _save(ROUTES, routes)
            print(json.dumps({"updated": r["id"], "steps": len(steps)}, ensure_ascii=False))
            return 0
    rid = f"route::{frm}->{to}::{TODAY.replace('-', '')}"
    route = {
        "id": rid, "from": frm, "to": to, "steps": steps,
        "fast_path": False, "ok_streak": 0, "created": TODAY, "last_updated": TODAY,
    }
    _record_exec(route, exec_ms)
    routes["routes"].append(route)
    routes["updated"] = TODAY
    _save(ROUTES, routes)
    print(json.dumps({"created": rid, "steps": len(steps), "fast_path": False}, ensure_ascii=False))
    return 0


def cmd_route_get(frm, to):
    routes = _load(ROUTES, {}).get("routes", [])
    for r in routes:
        if r.get("from") == frm and r.get("to") == to:
            print(json.dumps(r, ensure_ascii=False, indent=2))
            return 0
    print(json.dumps({"error": f"route not found: {frm}->{to}"}), file=sys.stderr)
    return 1


def cmd_route_mark(rid, ok, exec_ms=None):
    routes = _load(ROUTES, {"routes": []})
    for r in routes.get("routes", []):
        if r.get("id") == rid:
            if ok:
                r["ok_streak"] = r.get("ok_streak", 0) + 1
                if r["ok_streak"] >= FAST_PATH_STREAK and not r.get("fast_path"):
                    r["fast_path"] = True
                    r["fast_path_since"] = TODAY
            else:
                # 任何一步失败：fast_path 清除，回退探索模式重新学习
                r["fast_path"] = False
                r["ok_streak"] = 0
                r["last_fail"] = TODAY
            _record_exec(r, exec_ms)
            routes["updated"] = TODAY
            _save(ROUTES, routes)
            print(json.dumps({"route": rid, "ok": ok, "ok_streak": r.get("ok_streak"),
                              "fast_path": r.get("fast_path"),
                              "avg_exec_time_ms": r.get("avg_exec_time_ms")}, ensure_ascii=False))
            return 0
    print(json.dumps({"error": f"route not found: {rid}"}), file=sys.stderr)
    return 1


def cmd_dump():
    g = _load(GRAPH, {})
    l = _load(LEARNED, {})
    print(json.dumps({"graph_pages": len(g.get("pages", {})),
                      "graph_edges": len(g.get("edges", [])),
                      "learned_edges": len(l.get("edges", [])),
                      "graduation_candidates": [
                          e["id"] for e in l.get("edges", [])
                          if e.get("hits", 0) >= 3 and e.get("misses", 0) == 0 and e.get("confidence", 0) >= 0.7
                      ]}, ensure_ascii=False, indent=2))
    return 0


def _roi(s):
    return [int(x) for x in s.split(",")]


def _xy(s):
    return [int(x) for x in s.split(",")]


def main(argv=None):
    p = argparse.ArgumentParser(description="onmyoji-nav navigation knowledge base")
    sub = p.add_subparsers(dest="cmd", required=True)
    q = sub.add_parser("query"); q.add_argument("frm"); q.add_argument("to")
    r = sub.add_parser("record"); r.add_argument("frm"); r.add_argument("to")
    r.add_argument("--type", required=True, choices=["ocr", "template", "coords", "swipe"])
    r.add_argument("--keyword"); r.add_argument("--roi", type=_roi); r.add_argument("--xy", type=_xy)
    r.add_argument("--file")
    r.add_argument("--exec-ms", type=float, default=None)
    v = sub.add_parser("verify"); v.add_argument("edge_id")
    g = v.add_mutually_exclusive_group(required=True); g.add_argument("--ok", action="store_true"); g.add_argument("--fail", action="store_true")
    v.add_argument("--exec-ms", type=float, default=None)
    ra = sub.add_parser("route-add"); ra.add_argument("frm"); ra.add_argument("to"); ra.add_argument("--steps-file", required=True)
    ra.add_argument("--exec-ms", type=float, default=None)
    rg = sub.add_parser("route-get"); rg.add_argument("frm"); rg.add_argument("to")
    rm = sub.add_parser("route-ok"); rm.add_argument("route_id"); rm.add_argument("--exec-ms", type=float, default=None)
    rf = sub.add_parser("route-fail"); rf.add_argument("route_id")
    sub.add_parser("dump")
    args = p.parse_args(argv)
    if args.cmd == "query":
        return cmd_query(args.frm, args.to)
    if args.cmd == "record":
        return cmd_record(args.frm, args.to, args.type, args.keyword, args.roi, args.xy, args.file, args.exec_ms)
    if args.cmd == "verify":
        return cmd_verify(args.edge_id, args.ok, args.exec_ms)
    if args.cmd == "route-add":
        return cmd_route_add(args.frm, args.to, args.steps_file, args.exec_ms)
    if args.cmd == "route-get":
        return cmd_route_get(args.frm, args.to)
    if args.cmd == "route-ok":
        return cmd_route_mark(args.route_id, True, args.exec_ms)
    if args.cmd == "route-fail":
        return cmd_route_mark(args.route_id, False)
    if args.cmd == "dump":
        return cmd_dump()
    return 1


if __name__ == "__main__":
    sys.exit(main())
