# -*- coding: utf-8 -*-
"""阵容评估器：读取 account_scanner.py 产出的 account_report.json，
结合各副本的阵容需求，给出锁队建议。

用法：
    python dev_tools/team_advisor.py --report account_report.json

说明：
- 数据来源是 OCR 扫描结果，字段缺失时按保守策略（低练度）评估。
- 需求阈值来自经验值，可在 DUNGEON_REQUIREMENTS 中调整。
- 输出：每个可单人副本的 [可刷/练度不足] 结论与建议阵容（按星级/等级排序的
  前 N 个式神），供人工在游戏内锁队参考；后续可扩展为自动配队。
"""
import argparse
import json
import os
import sys

# 副本需求：最少需要的高星（>=5星）式神数与平均等级建议
DUNGEON_REQUIREMENTS = {
    "orochi":    {"desc": "御魂悲鸣", "need_high_star": 4, "avg_level": 35,
                  "note": "悲鸣层需要 4 个 5 星以上、平均 35+ 级的输出/辅助"},
    "fallen_sun": {"desc": "日轮之陨叁层", "need_high_star": 3, "avg_level": 30,
                   "note": "叁层需要 3 个 5 星以上"},
    "sougenbi":  {"desc": "业原火", "need_high_star": 2, "avg_level": 30,
                  "note": "已实测可胜利"},
    "realm_raid": {"desc": "退治", "need_high_star": 3, "avg_level": 30,
                   "note": "默认阵容打不过，建议配输出队"},
    "exploration": {"desc": "探索带狗粮", "need_high_star": 1, "avg_level": 25,
                    "note": "一个强力输出带 3 个狗粮即可"},
}


def evaluate(report, requirements=None):
    reqs = requirements or DUNGEON_REQUIREMENTS
    shikigami = report.get("shikigami", [])
    if not shikigami:
        return {"error": "扫描结果为空，请先运行 account_scanner.py"}

    def level(s):
        return s.get("level") or 0

    def star(s):
        # star 可能是 int 或 OCR 字符串清洗后的 int
        try:
            return int(s.get("star") or 0)
        except (TypeError, ValueError):
            return 0

    ranked = sorted(shikigami, key=lambda s: (star(s), level(s)), reverse=True)
    high_star = [s for s in ranked if star(s) >= 5]
    top = ranked[:8]
    avg_top = sum(level(s) for s in top) / max(len(top), 1)

    summary = {
        "total_shikigami": len(shikigami),
        "high_star_count": len(high_star),
        "top_team": [{"name": s.get("name"), "star": star(s), "level": level(s)}
                     for s in top],
        "avg_top_level": round(avg_top, 1),
    }

    results = {}
    for key, req in reqs.items():
        enough_star = len(high_star) >= req["need_high_star"]
        enough_lv = avg_top >= req["avg_level"]
        ok = enough_star and enough_lv
        results[key] = {
            "desc": req["desc"],
            "verdict": "可刷" if ok else "练度不足",
            "missing": ([] if enough_star else
                        [f"5星式神不足：{len(high_star)}/{req['need_high_star']}"])
                        if not enough_star else [],
            "note": req["note"],
        }
    return {"summary": summary, "dungeons": results}


def main():
    ap = argparse.ArgumentParser(description="账号阵容评估器")
    ap.add_argument("--report", default="account_report.json",
                    help="account_scanner.py 产出的 JSON")
    args = ap.parse_args()
    if not os.path.exists(args.report):
        print(f"报告不存在：{args.report}（先运行 account_scanner.py）")
        sys.exit(1)
    with open(args.report, encoding="utf-8") as f:
        report = json.load(f)
    out = evaluate(report)
    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
