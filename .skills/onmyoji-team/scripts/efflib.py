#!/usr/bin/env python3
"""efflib.py — effectiveness.json 读写与 EMA 评分（team_db / battle_learner 共用）。

数据形态：data/effectiveness.json
  { "<scenario>": { "<lineup_hash>": {
       "lineup": [式神名...], "wins": int, "losses": int,
       "sum_duration": float, "battles": int, "ema_score": 0-1,
       "last_seen": iso } } }
EMA：win=1 / loss=0，alpha=0.3（可调）。原子写（tmp + os.replace）。
"""
import hashlib
import json
import os
import time

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EFF_PATH = os.path.join(SKILL_DIR, 'data', 'effectiveness.json')
EMA_ALPHA = 0.3


def load_eff():
    try:
        with open(EFF_PATH, encoding='utf-8') as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save_eff(data):
    tmp = EFF_PATH + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, EFF_PATH)


def lineup_hash(lineup):
    names = sorted(str(n).strip() for n in lineup if str(n).strip())
    return hashlib.md5(','.join(names).encode('utf-8')).hexdigest()[:10]


def record_battle(scenario, lineup, win, duration=None):
    data = load_eff()
    h = lineup_hash(lineup)
    scen = data.setdefault(scenario, {})
    ent = scen.setdefault(h, {"lineup": list(lineup), "wins": 0, "losses": 0,
                              "sum_duration": 0.0, "battles": 0,
                              "ema_score": 0.5, "last_seen": None})
    if win:
        ent['wins'] += 1
    else:
        ent['losses'] += 1
    ent['battles'] = ent['wins'] + ent['losses']
    if duration is not None:
        ent['sum_duration'] = round(ent['sum_duration'] + duration, 1)
    ent['ema_score'] = round(ent['ema_score'] * (1 - EMA_ALPHA) + (1.0 if win else 0.0) * EMA_ALPHA, 3)
    ent['last_seen'] = time.strftime('%Y-%m-%dT%H:%M:%S')
    save_eff(data)
    return {"scenario": scenario, "hash": h, "entry": ent}


def scenario_stats(scenario=None):
    """各场景胜率统计。scenario=None 时返回全部。"""
    data = load_eff()
    out = {}
    for scen, lineups in data.items():
        if scenario and scen != scenario:
            continue
        w = sum(e['wins'] for e in lineups.values())
        l = sum(e['losses'] for e in lineups.values())
        best = max(lineups.values(), key=lambda e: e['ema_score']) if lineups else None
        out[scen] = {"battles": w + l, "wins": w, "losses": l,
                     "win_rate": round(w / (w + l), 3) if w + l else None,
                     "best_lineup": best['lineup'] if best else None,
                     "best_ema": best['ema_score'] if best else None}
    return out


def scenario_health(scenario):
    """场景整体是否需要换阵容：胜率<0.5 且样本≥1 → 'needs_change'。"""
    st = scenario_stats(scenario).get(scenario)
    if not st or st['battles'] == 0:
        return "no_data", None
    if st['win_rate'] < 0.5:
        return "needs_change", st
    return "healthy", st
