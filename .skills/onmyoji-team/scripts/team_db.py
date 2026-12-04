#!/usr/bin/env python3
"""team_db.py — 阵容推荐器（读 onmyoji-state + 角色知识 + 伤害预估 → 推荐阵容）。

用法:
  python3 team_db.py recommend <scenario>       # 推荐（orochi/sougenbi/fallen_sun/realm_raid/exploration/dokan/duel/secret）
  python3 team_db.py scenarios                  # 列出全部场景
  python3 team_db.py roles <式神名>              # 查角色标签
  python3 team_db.py learn <式神名> <primary> [备注]   # 补充未知式神角色（source=learned, conf 0.5）
  python3 team_db.py report                     # 各场景自学习胜率

性能预算：纯 JSON 运算，recommend 应 <100ms。
自学习联动：effectiveness.json 中该场景 win_rate<0.5 → 自动换上次低分位（conservative mode）。
"""
import json
import os
import sys
import time

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(SKILL_DIR, 'data')
SCRIPTS = os.path.join(SKILL_DIR, 'scripts')
STATE_DIR = os.path.join(os.path.dirname(SKILL_DIR), 'onmyoji-state', 'state')
sys.path.insert(0, SCRIPTS)

from damage_est import estimate, owned_soul_sets, load_json  # noqa: E402
import efflib  # noqa: E402

# 任务名 → 场景 id（与 config 任务名一致）
TASK_ALIASES = {"orochi": "orochi", "sougenbi": "sougenbi", "fallen_sun": "fallen_sun",
                "fallensun": "fallen_sun", "realm_raid": "realm_raid",
                "exploration": "exploration", "dokan": "dokan", "duel": "duel",
                "secret": "secret"}
# state/lineups.json 键 → 场景 id（当前实际阵容来源）
LINEUP_KEY_MAP = {"sougenbi": ["御魂副本-业原火"], "orochi": ["御魂副本-业原火"],
                  "fallen_sun": ["御魂副本-业原火"]}


def load_state_shikigami():
    """state 式神优先，account_report.json 里 state 缺失的式神并入候选池（state 为准）。"""
    shiki = load_json(os.path.join(STATE_DIR, 'shikigami.json'), {}) or {}
    rep_path = os.path.join(os.path.dirname(os.path.dirname(SKILL_DIR)), 'account_report.json')
    rep = load_json(rep_path) or {}
    for s in rep.get('shikigami', []):
        if s['name'] not in shiki:
            shiki[s['name']] = {"star": s.get('star'), "level": s.get('level'),
                                "skills": {}, "source": "account_report"}
    return shiki


def normalize_scenario(s):
    return TASK_ALIASES.get((s or '').strip().lower(), (s or '').strip().lower())


def resolve_role(name, roles):
    ent = roles.get(name)
    if not ent:
        return 'unknown', 0.3, 'unknown(默认)'
    r = ent.get('roles', {})
    conf = ent.get('confidence', 0.4)
    src = ent.get('source', 'builtin')
    return r.get('primary', 'unknown'), conf, src


def build_candidates(shiki, roles, owned_sets):
    """每个式神在各角色位的伤害分候选表。"""
    cands = []
    for name, entry in shiki.items():
        if not isinstance(entry, dict):
            continue  # state 里的 meta 键（updated_at/note 等）
        primary, conf, src = resolve_role(name, roles)
        secs = roles.get(name, {}).get('roles', {}).get('secondary', []) if roles.get(name) else []
        per_role = {}
        for role in set([primary] + secs):
            est = estimate(name, entry, role, owned_sets=owned_sets)
            # primary 位有小加成（专职优先）
            if role == primary:
                est['score'] = round(min(100, est['score'] * 1.08), 1)
            per_role[role] = est['score']
        est = estimate(name, entry, primary, owned_sets=owned_sets)
        cands.append({"name": name, "primary": primary, "secondary": secs,
                      "score": est['score'], "confidence": est['confidence'],
                      "per_role": per_role, "role_source": src})
    cands.sort(key=lambda c: -c['score'])
    return cands


def pick_for_slot(slot_role, cands, used):
    """贪婪：先 primary 匹配，再 secondary，再 unknown/any。返回 (cand, is_substitute)。"""
    for c in cands:
        if c['name'] in used:
            continue
        if slot_role in ('any',):
            return c, False
        if c['primary'] == slot_role:
            return c, False
    for c in cands:
        if c['name'] in used:
            continue
        if slot_role in c.get('secondary', []):
            return c, True
    return None, True


def recommend(scenario_raw, verbose=True):
    t0 = time.perf_counter()
    scenario = normalize_scenario(scenario_raw)
    profiles = load_json(os.path.join(DATA, 'scenario_profiles.json'), {}) or {}
    prof = profiles.get(scenario)
    if not prof:
        return {"error": f"未知场景: {scenario_raw}（可用: {', '.join(k for k in profiles if not k.startswith('_'))}）"}

    roles = load_json(os.path.join(DATA, 'shikigami_roles.json'), {}) or {}
    shiki = load_state_shikigami()
    owned = owned_soul_sets()
    cands = build_candidates(shiki, roles, owned)

    # 当前实际阵容（lineups.json）
    current = None
    lineups = load_json(os.path.join(STATE_DIR, 'lineups.json'), {}) or {}
    for key in LINEUP_KEY_MAP.get(scenario, []):
        if key in lineups:
            current = [n.strip() for n in lineups[key]]
            break

    # 自学习：场景胜率低 → conservative mode
    health, st = efflib.scenario_health(scenario)
    conservative = health == "needs_change"

    slots = []
    used = set()
    for slot in prof['slots']:
        role = slot['role']
        count = slot.get('count', 1)
        for i in range(count):
            cand, is_sub = pick_for_slot(role, cands, used)
            if cand:
                used.add(cand['name'])
                slots.append({"slot_role": role, "name": cand['name'],
                              "soul": slot.get('soul'), "note": slot.get('note'),
                              "damage_score": cand['score'],
                              "confidence": cand['confidence'],
                              "substitute": is_sub,
                              "primary_role": cand['primary']})
            else:
                # 缺口：优先推荐 secondary 含该位的候选，其次泛用高星
                sec_hits = [c['name'] for c in cands if c['name'] not in used
                            and slot_role in c.get('secondary', [])]
                alt = sec_hits or [c['name'] for c in cands if c['name'] not in used][:3]
                slots.append({"slot_role": role, "name": None, "gap": True,
                              "soul": slot.get('soul'),
                              "advice": f"缺 {role} 位：建议用 {', '.join(alt) or '任意高星式神'} 替代，"
                                        f"或练一个 {role} 式神（参考场景档案 {scenario}.slots）"})

    total = round(sum(s['damage_score'] for s in slots if s.get('damage_score')), 1)
    filled = len([s for s in slots if s.get('name')])
    result = {
        "scenario": scenario, "scenario_name": prof.get('name'),
        "difficulty": prof.get('difficulty'), "speed_req": prof.get('speed_req'),
        "slots": slots, "filled": filled, "total_slots": len(slots),
        "gaps": [s['slot_role'] for s in slots if s.get('gap')],
        "total_damage_estimate": total,
        "total_confidence": round(sum(s.get('confidence', 0) for s in slots if s.get('name')) / max(filled, 1), 2),
        "current_lineup_from_state": current,
        "current_lineup_hash": efflib.lineup_hash(current) if current else None,
        "effectiveness": {"health": health, "stats": st},
        "conservative_mode": conservative,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1),
    }
    if conservative:
        # 自学习生效：把伤害分最低的已填角色位换成次优候选
        swapped = []
        filled_slots = [s for s in slots if s.get('name')]
        filled_slots.sort(key=lambda s: s['damage_score'])
        for s in filled_slots[:2]:
            alt = None
            for c in cands:
                if c['name'] not in used and (c['primary'] == s['primary_role'] or s['slot_role'] == 'any'):
                    alt = c
                    break
            if alt and alt['score'] > 0:
                used.discard(s['name'])
                used.add(alt['name'])
                swapped.append(f"{s['slot_role']}: {s['name']}(分{s['damage_score']}) → {alt['name']}(分{alt['score']})")
                s['name'], s['damage_score'], s['confidence'] = alt['name'], alt['score'], alt['confidence']
                s['swapped_by_learning'] = True
        result["learning_swap"] = swapped or ["该场景历史胜率<0.5，但无可替换候选，建议先练式神或换御魂"]
        result["advice"] = (f"注意：{scenario} 场景历史战绩 {st['wins']}胜{st['losses']}负"
                            f"(胜率{st['win_rate']})，已自动替换低分角色位；"
                            f"也可考虑：提升御魂（当前已记录套装: {', '.join(sorted(owned)) or '无'}）、"
                            f"提高速度到 {prof.get('speed_req')}、或降低场景难度（如 fallen_sun 先打一层）。")
    return result


def render(res):
    if res.get('error'):
        return res['error']
    lines = [f"== 推荐阵容 · {res['scenario_name']} ({res['scenario']}) "
             f"难度{res['difficulty']} 速度要求{res['speed_req']} =="]
    for i, s in enumerate(res['slots'], 1):
        if s.get('gap'):
            lines.append(f"  [{i}] {s['slot_role']}: ⚠ 缺口 — {s['advice']}")
        else:
            tag = " (次优替代)" if s.get('substitute') else ""
            sw = " ←学习替换" if s.get('swapped_by_learning') else ""
            lines.append(f"  [{i}] {s['slot_role']}: {s['name']}{tag}{sw}  "
                         f"御魂:{s['soul']}  伤害分:{s['damage_score']} (置信度{s['confidence']})"
                         f"  — {s['note']}")
    lines.append(f"  总伤害预估: {res['total_damage_estimate']} / {res['total_slots']*100}  "
                 f"平均置信度: {res['total_confidence']}  （相对估算，非绝对数值）")
    if res['gaps']:
        lines.append(f"  ⚠ 缺角色位: {', '.join(res['gaps'])}")
    if res['current_lineup_from_state']:
        lines.append(f"  当前实际阵容(state/lineups): {' / '.join(res['current_lineup_from_state'])}"
                     f"  hash={res['current_lineup_hash']}")
    if res.get('conservative_mode'):
        lines.append("  ⚠ 自学习触发：该场景历史胜率<50%，已进入保守替换模式")
        for sw in res.get('learning_swap', []):
            lines.append(f"     · {sw}")
        lines.append(f"     · {res.get('advice','')}")
    lines.append(f"  (耗时 {res['elapsed_ms']}ms)")
    return '\n'.join(lines)


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 1
    cmd = sys.argv[1]
    if cmd == 'recommend':
        print(render(recommend(sys.argv[2])))
    elif cmd == 'scenarios':
        profiles = load_json(os.path.join(DATA, 'scenario_profiles.json'), {})
        for k, v in profiles.items():
            if k.startswith('_'):
                continue
            print(f"{k:12s} {v.get('name')}  难度={v.get('difficulty')} "
                  f"角色位={[s['role'] for s in v['slots']]}")
    elif cmd == 'roles':
        roles = load_json(os.path.join(DATA, 'shikigami_roles.json'), {})
        name = sys.argv[2]
        print(json.dumps(roles.get(name, {"roles": {"primary": "unknown"},
                                          "confidence": 0.3, "source": "unknown"}),
                         ensure_ascii=False, indent=2))
    elif cmd == 'learn':
        name, primary = sys.argv[2], sys.argv[3]
        note = sys.argv[4] if len(sys.argv) > 4 else ''
        path = os.path.join(DATA, 'shikigami_roles.json')
        roles = load_json(path, {}) or {}
        roles[name] = {"roles": {"primary": primary, "secondary": []},
                       "notes": note or "learn 补充", "confidence": 0.5,
                       "source": "learned"}
        tmp = path + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(roles, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
        print(f"learned: {name} -> {primary} (source=learned)")
    elif cmd == 'report':
        stats = efflib.scenario_stats()
        print(json.dumps(stats, ensure_ascii=False, indent=2))
    else:
        print(f"未知命令: {cmd}")
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
