# This Python file uses the following encoding: utf-8
"""
式神技能等级补扫 (Shikigami Skill/Stats Scanner) — dev_tools/skill_scanner.py

导航（真机实测 2026-12-05, 720p）:
    庭院 -> 式神录 (1140,650)
    式神录 点卡片 -> 选中（右侧预览）
    点 详情按钮 (1231,355) -> 式神详情
    点 情报菜单 (1210,160) -> 式神情报页：
        Lv.40/40、属性（攻击/生命/防御/速度/暴击/暴伤/命中/抵抗）、
        底部技能图标带等级角标（如 2/4/2）
    返回 x2 -> 式神录

只扫 6 星卡（紫色爪印计数），输出合并进 state/shikigami.json：
    {name: {star, level, skills: [lv1,lv2,...], stats: {...}, updated_at}}

用法:
    python dev_tools/skill_scanner.py --out .skills/onmyoji-state/state/shikigami.json
"""
import argparse
import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
sys.path.insert(0, str(Path(__file__).parent))  # 复用 account_scanner 网格解析

import cv2
import numpy as np

from module.logger import logger
from dev_tools.soul_scanner import (
    adb, tap, swipe, screenshot, ocr, ocr_text, dismiss_popups,
    is_courtyard, is_records, is_detail, go_top,
)
from dev_tools.account_scanner import (
    parse_shikigami_frame, page_signature, COL_XS, COL_W,
    SWIPE_FROM, SWIPE_TO, GRID_Y0, GRID_Y1,
)

REPO = Path(__file__).parent.parent
OUT_DEFAULT = REPO / '.skills/onmyoji-state/state/shikigami.json'
DBG_DIR = Path('/tmp/skillscan')

NAV_RECORDS = (1140, 650)
NAV_DETAIL = (1231, 355)
NAV_INFO = (1210, 160)
BACK = (48, 36)

NAME_REGION = (20, 80, 120, 430)
LV_REGION = (760, 95, 870, 150)
SKILL_STRIP = (715, 505, 1135, 615)
STATS_REGION = (715, 150, 1135, 510)
INFO_MARK = (760, 60, 1060, 95)      # 「式神情报」标题

TAG_WORDS = ['伤害', '增伤', '治疗', '减伤', '拉条', '解控', '控制', '辅助',
             '召唤', '单体', '群体', '庇护', '供火', '先手', '后手', '展示',
             '喜欢中', '摄影', '档案', '攻略', '新', 'SP', 'SR', 'SSR']
RE_CJK_RUN = re.compile(r'[一-鿿]{2,}')
RE_STAT = re.compile(r'(攻击|生命|防御|速度|暴击伤害|暴击|效果命中|效果抵抗)[^0-9%]*([0-9]+%?)')


def parse_info(img):
    """解析式神情报页 -> dict 或 None。"""
    # 名字（竖排 banner，去标签，取最长 CJK 串）
    raw = ocr_text(img, NAME_REGION, scale=3)
    for tag in TAG_WORDS:
        raw = raw.replace(tag, '')
    cands = [c for c in RE_CJK_RUN.findall(raw)]
    name = max(cands, key=len) if cands else None
    # 等级
    lv = ocr_text(img, LV_REGION, scale=3)
    m = re.search(r'(\d+)', lv)
    level = None
    if m:
        n = int(m.group(1))
        while n > 40 and n >= 100:      # '140' -> 40
            n = int(str(n)[1:])
        level = n if n <= 40 else None
    # 技能等级角标（白字细笔画，'1' 常漏识：按 x 间隙推断补 1）
    boxes = sorted([b for b in ocr(img, *SKILL_STRIP, scale=4)
                    if re.fullmatch(r'[0-9]{1,2}', b['text'])],
                   key=lambda b: b['x0'])
    skills = []
    for b in boxes:
        for ch in b['text'][:4]:
            skills.append(int(ch))
    if 2 <= len(skills) <= 3:
        xs = [b['x0'] for b in boxes]
        diffs = [xs[i + 1] - xs[i] for i in range(len(xs) - 1)]
        if len(diffs) >= 2:
            mx, mn = max(diffs), min(diffs)
            if mx > 1.7 * mn:
                gi = diffs.index(mx)
                skills = skills[:gi + 1] + [1] + skills[gi + 1:]
        elif len(diffs) == 1 and diffs[0] > 150:
            skills = [skills[0], 1, skills[1]]
    # 属性
    stats_txt = ocr_text(img, STATS_REGION, scale=2)
    stats = {}
    for m in RE_STAT.finditer(stats_txt):
        stats[m.group(1)] = int(m.group(2).rstrip('%')) if '%' not in m.group(2) \
            else m.group(2)
    if level is None or (not skills and not stats):
        return None
    if name is None:
        name = '未知'
    return {'name': name, 'level': level, 'skills': skills, 'stats': stats}


def scan(out_path, max_cards=0, deadline_ts=0, save_every=10, star_min=6):
    DBG_DIR.mkdir(parents=True, exist_ok=True)
    # 恢复已有结果（copies 结构）
    state = {}
    if Path(out_path).exists():
        try:
            state = json.load(open(out_path, encoding='utf-8'))
        except Exception:
            state = {}
    state = {k: v for k, v in state.items()
             if isinstance(v, dict) and 'copies' in v}
    logger.info(f'resume: {len(state)} shikigami from existing file')

    # 导航到式神录
    for _ in range(3):
        go_top()
        tap(*NAV_RECORDS, wait=4)
        img = screenshot()
        dismiss_popups(img)
        if is_records(screenshot()):
            break
    else:
        raise RuntimeError('cannot enter shikigami records')
    # 式神总数
    total_in_game = None
    for _ in range(3):
        img = screenshot()
        m = re.search(r'(\d{2,5})', ocr_text(img, (40, 78, 280, 130), scale=3))
        if m:
            total_in_game = int(m.group(1))
            break
    logger.info(f'total_in_game = {total_in_game}')

    seen_pages = set()
    seen_names = {k for k in state}
    stable = 0
    processed = 0
    saved = 0
    empty_streak = 0
    page_no = 0

    def save(final=False):
        state['updated_at'] = datetime.now().isoformat()
        if total_in_game:
            state['total_in_game'] = total_in_game
        p = Path(out_path)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = str(p) + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(state, f, ensure_ascii=False, indent=1)
        os.replace(tmp, str(p))
        if final:
            logger.info(f'FINAL save: {len(seen_names)} shikigami -> {p}')

    while 1:
        if deadline_ts and time.time() > deadline_ts:
            logger.warning('deadline reached, save partial')
            break
        if max_cards and processed >= max_cards:
            break
        img = screenshot()
        if not is_records(img):
            logger.warning('lost records, re-navigating')
            go_top()
            tap(*NAV_RECORDS, wait=4)
            continue
        sig = page_signature(img)
        if sig in seen_pages:
            stable += 1
            if stable >= 3:
                logger.info('records bottom reached')
                break
            page_no += 1
            swipe(SWIPE_FROM, SWIPE_TO, wait=1.0)
            continue
        stable = 0
        seen_pages.add(sig)
        page_no += 1
        frames = parse_shikigami_frame(img, None)
        page_done = 0
        for fr in frames:
            top = fr['row_y'] - 148
            for card in fr['cards']:
                if card['star'] < star_min:
                    continue
                cx = COL_XS[card['col']] + COL_W // 2
                cy = int(top + 60)
                if cy < GRID_Y0 or cy > GRID_Y1 - 30:
                    continue
                tap(cx, cy, wait=0.5)
                tap(*NAV_DETAIL, wait=1.6)
                tap(*NAV_INFO, wait=1.0)
                pimg = screenshot()
                r = parse_info(pimg)
                if r is None:
                    # 重试一次
                    tap(*NAV_INFO, wait=1.0)
                    pimg = screenshot()
                    r = parse_info(pimg)
                if r is None:
                    cv2.imwrite(str(DBG_DIR / f'err_{int(time.time())}.png'), pimg)
                else:
                    name = r['name']
                    entry = state.setdefault(name, {'copies': [], 'copies_count': 0,
                                                    'updated_at': datetime.now().isoformat()})
                    copy = {'star': card['star'], 'level': r['level'],
                            'max_level': card['max_level'], 'skills': r['skills'],
                            'stats': r['stats']}
                    dup = next((c for c in entry['copies']
                                if c['star'] == copy['star'] and c['level'] == copy['level']), None)
                    if dup is None:
                        entry['copies'].append(copy)
                    else:
                        dup['count'] = dup.get('count', 1) + 1
                    entry['copies_count'] = len(entry['copies'])
                    entry['updated_at'] = datetime.now().isoformat()
                    if name not in seen_names:
                        seen_names.add(name)
                        saved += 1
                    processed += 1
                    page_done += 1
                    if saved % save_every == 0 and saved:
                        save()
                        logger.info(f'progress: {len(seen_names)} shikigami')
                # 返回式神录（返回级数自适应：情报->详情->式神录，或情报->式神录）
                tap(*BACK, wait=1.0)
                if not is_records(screenshot()):
                    tap(*BACK, wait=1.0)
                if not is_records(screenshot()):
                    tap(*BACK, wait=1.0)
                if not is_records(screenshot()):
                    go_top()
                    tap(*NAV_RECORDS, wait=4)
        logger.info(f'page {page_no}: 6star processed={page_done}, total={len(seen_names)}')
        page_no += 1
        swipe(SWIPE_FROM, SWIPE_TO, wait=1.0)
    save(final=True)
    # 兼容 team_db/damage_est：顶层 star/level/skills 取练度最高 copy
    for name, e in list(state.items()):
        if not isinstance(e, dict) or 'copies' not in e:
            continue
        best = max(e['copies'], key=lambda c: (c['star'], c['level'] or 0))
        e['star'] = best['star']
        e['level'] = best['level']
        e['max_level'] = best.get('max_level', False)
        e['skills'] = best.get('skills') or []
        e['stats'] = best.get('stats') or {}
    save(final=True)
    # meta.json
    meta_p = Path(out_path).parent / 'meta.json'
    try:
        meta = {}
        if meta_p.exists():
            meta = json.load(open(meta_p, encoding='utf-8'))
        if total_in_game:
            meta['total_shikigami_in_game'] = total_in_game
        meta['shikigami_scanned_unique'] = len(seen_names)
        meta['shikigami_copies_total'] = sum(
            e.get('copies_count', 0) for e in state.values()
            if isinstance(e, dict) and 'copies' in e)
        meta['updated_at'] = datetime.now().isoformat()
        meta['meta_source'] = 'skill_scanner'
        tmp = str(meta_p) + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(meta, f, ensure_ascii=False, indent=1)
        os.replace(tmp, str(meta_p))
    except Exception as e:
        logger.warning(f'meta.json write failed: {e}')
    return state


def main():
    ap = argparse.ArgumentParser(description='OAS shikigami skill/stats scanner')
    ap.add_argument('--out', default=str(OUT_DEFAULT))
    ap.add_argument('--max-cards', type=int, default=0)
    ap.add_argument('--deadline', default='')
    args = ap.parse_args()
    deadline_ts = datetime.fromisoformat(args.deadline).timestamp() if args.deadline else 0
    state = scan(args.out, args.max_cards, deadline_ts)
    n = len([k for k in state if isinstance(state[k], dict)])
    print(f'scanned total {n} shikigami')


if __name__ == '__main__':
    main()
