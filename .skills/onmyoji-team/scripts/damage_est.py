#!/usr/bin/env python3
"""damage_est.py — 无面板数据时的相对伤害预估（0-100 分 + 置信度）。

【诚实声明】这是「相对估算」不是绝对数值：
没有攻击/暴击/爆伤面板时，用 star/level、角色位、御魂套装、场景克制做代理评分。
用途只有一个：在同一账号内对候选式神做排序与缺口判断，勿当作实战伤害数字。

代理公式（全部 tunable，可在 TEAM_TUNABLE 里调）：
    base  = star^2 * level / 40          # 6星40级 = 36，归一到 1.0
    score = 100 * base * role_w * (1 + soul_bonus) * scenario_coeff
    conf  = 基础0.35，有 skills 数据 +0.1，御魂套装已记录 +0.15，role 匹配 primary +0.1
"""
import json
import os
import sys

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(SKILL_DIR, 'data')
STATE_DIR = os.path.join(os.path.dirname(SKILL_DIR), 'onmyoji-state', 'state')

TEAM_TUNABLE = {
    "norm_star": 6, "norm_level": 40,   # 归一基准：6星40级 base=36
    "role_weight": {                    # 角色位对伤害分的权重
        "aoe_output": 1.00, "single_output": 0.95,
        "control": 0.55, "cleanse": 0.50,
        "pull_bar": 0.45, "fire": 0.40, "heal": 0.50, "shield": 0.50,
        "support_buff": 0.55, "unknown": 0.30, "any": 0.40,
    },
    # 御魂套装加成表：+15%~30%（按场景需求套装配上即为命中）
    "soul_bonus": {
        "破势": 0.30, "心眼": 0.25, "针女": 0.25, "荒骷髅": 0.20,
        "招财猫": 0.18, "火灵": 0.15, "蚌精": 0.15, "树妖": 0.15,
        "幽谷响": 0.18, "雪幽魂": 0.18, "魅妖": 0.18,
    },
    "default_soul_bonus": 0.08,   # 未记录该套装时给保守加成
    # 场景克制系数：输出位在低难场景打出更高相对分
    "scenario_coeff": {"aoe_output": {"easy_bonus": 0.10},
                       "single_output": {"boss_bonus": 0.10}},
}

SOUL_SETS = ("破势", "心眼", "针女", "荒骷髅", "招财猫", "火灵", "蚌精",
             "树妖", "幽谷响", "雪幽魂", "魅妖")


def load_json(path, default=None):
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def owned_soul_sets():
    """state/souls.json 里已记录的套装名（按主属性类型聚合，粗粒度）。"""
    souls = load_json(os.path.join(STATE_DIR, 'souls.json'), {}) or {}
    found = set()
    for pos, d in souls.items():
        if not isinstance(d, dict):
            continue
        for t, items in d.items():
            if isinstance(items, list) and items:
                found.add(t)
    return found


def base_score(star, level):
    star = star or 0
    level = level or 0
    raw = (star ** 2) * level / 40.0
    norm = TEAM_TUNABLE["norm_star"] ** 2 * TEAM_TUNABLE["norm_level"] / 40.0
    return min(1.0, raw / norm)


def estimate(name, entry, role, scenario=None, owned_sets=None):
    """entry: state 式神条目 {star, level, skills}; role: 该式神被分配的角色位。
    返回 {name, role, score(0-100), confidence(0-1), detail}"""
    t = TEAM_TUNABLE
    star = entry.get('star') or 0
    level = entry.get('level') or 0
    b = base_score(star, level)
    rw = t["role_weight"].get(role, 0.40)

    sets = owned_sets if owned_sets is not None else owned_soul_sets()
    rec_soul = (role and role in ("aoe_output", "single_output")) and "破势" or \
               (role == "pull_bar" and "招财猫") or "火灵"
    if isinstance(sets, set) and rec_soul in sets:
        bonus = t["soul_bonus"].get(rec_soul, t["default_soul_bonus"])
        soul_hit = True
    else:
        bonus = t["default_soul_bonus"]
        soul_hit = False

    coeff = 1.0
    if scenario:
        diff = scenario.get('difficulty', 0.6)
        if role in ("aoe_output", "single_output"):
            coeff += (1.0 - diff) * 0.2          # 低难场景输出相对收益高
        elif role in ("heal", "shield", "cleanse"):
            coeff += (diff - 0.5) * 0.15          # 高难场景生存位收益高

    score = round(min(100.0, 100 * b * rw * (1 + bonus) * coeff), 1)

    conf = 0.35
    if entry.get('skills'):
        conf += 0.10
    if soul_hit:
        conf += 0.15
    if star and level:
        conf += 0.15
    conf = round(min(0.9, conf), 2)

    return {
        "name": name, "role": role, "score": score, "confidence": conf,
        "detail": {"star": star, "level": level, "base": round(b, 3),
                   "role_weight": rw, "soul_bonus": round(bonus, 2),
                   "soul_set_hit": soul_hit, "scenario_coeff": round(coeff, 3)},
    }


def main():
    import argparse
    roles = load_json(os.path.join(DATA, 'shikigami_roles.json'), {}) or {}
    shiki = load_json(os.path.join(STATE_DIR, 'shikigami.json'), {}) or {}
    ap = argparse.ArgumentParser()
    ap.add_argument('name')
    ap.add_argument('--role', default=None, help='覆盖角色位（默认取 primary）')
    args = ap.parse_args()
    entry = shiki.get(args.name, {})
    r = args.role or (roles.get(args.name, {}).get('roles', {}).get('primary', 'unknown'))
    print(json.dumps(estimate(args.name, entry, r), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
