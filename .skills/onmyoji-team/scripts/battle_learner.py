#!/usr/bin/env python3
"""battle_learner.py — 解析战斗日志 → 场景×阵容战绩自学习（effectiveness.json）。

用法:
  python3 battle_learner.py parse <log.txt>       # 解析日志（可多文件）
  python3 battle_learner.py parse --today        # 解析 log/当天_oas1.txt
  python3 battle_learner.py record <scenario> --win|--lose [--duration 秒] [--lineup "a,b,c"]
  python3 battle_learner.py report [scenario]    # 胜率统计

日志模式（已知事实）：
  "Scheduler: Start task `X`" → 当前任务上下文
  "Start battle process"      → 开战（记开始时间）
  "Get reward"                → 胜利
  "False battle"              → 战败
任务名→场景：Orochi→orochi(御魂悲鸣) / Sougenbi→sougenbi(业原火) / FallenSun→fallen_sun(日轮) 等。
阵容关联：state/lineups.json 的场景键（无则 default 空阵容，hash 用任务名）。
"""
import glob
import json
import os
import re
import sys
import time
from datetime import datetime

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(SKILL_DIR, 'scripts')
STATE_DIR = os.path.join(os.path.dirname(SKILL_DIR), 'onmyoji-state', 'state')
LOG_DIR = os.path.join(os.path.dirname(os.path.dirname(SKILL_DIR)), 'log')
sys.path.insert(0, SCRIPTS)
import efflib  # noqa: E402

TASK_TO_SCENARIO = {
    'orochi': 'orochi', 'sougenbi': 'sougenbi', 'fallensun': 'fallen_sun',
    'fallen_sun': 'fallen_sun', 'realmraid': 'realm_raid', 'realm_raid': 'realm_raid',
    'exploration': 'exploration', 'dokan': 'dokan', 'duel': 'duel', 'secret': 'secret',
}
# state/lineups.json 键 → 场景
LINEUP_KEY_MAP = {"sougenbi": ["御魂副本-业原火"], "orochi": ["御魂副本-业原火"],
                  "fallen_sun": ["御魂副本-业原火"]}

RE_TASK = re.compile(r'Scheduler: Start task `([^`]+)`')
RE_START = re.compile(r'Start battle process')
RE_WIN = re.compile(r'Get reward(?! timeout)')
RE_LOSE = re.compile(r'False battle')

TS = re.compile(r'^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{3})')


def ts_of(line):
    m = TS.match(line)
    if not m:
        return None
    return datetime.strptime(m.group(1), '%Y-%m-%d %H:%M:%S.%f')


def state_lineup_for(scenario, task_name):
    lineups = None
    try:
        with open(os.path.join(STATE_DIR, 'lineups.json'), encoding='utf-8') as f:
            lineups = json.load(f)
    except FileNotFoundError:
        pass
    for key in LINEUP_KEY_MAP.get(scenario, []):
        if lineups and key in lineups:
            return [n.strip() for n in lineups[key]], key
    if lineups:
        for k, v in lineups.items():
            if scenario.split('_')[0] in k:
                return [n.strip() for n in v], k
    return [], "default"


def parse_log(path):
    """解析一个日志文件，返回记录列表。"""
    records = []
    cur_task = None
    battle_start = None
    with open(path, encoding='utf-8', errors='replace') as f:
        for line in f:
            m = RE_TASK.search(line)
            if m:
                cur_task = m.group(1)
                continue
            if RE_START.search(line):
                battle_start = ts_of(line)
                continue
            win = bool(RE_WIN.search(line))
            lose = bool(RE_LOSE.search(line))
            if not (win or lose):
                continue
            # battle 结束时间戳 = 当前行时间
            end = ts_of(line)
            dur = None
            if battle_start and end:
                dur = round((end - battle_start).total_seconds(), 1)
            tn = (cur_task or '').lower().replace('_', '').replace('-', '')
            scenario = TASK_TO_SCENARIO.get((cur_task or '').lower()) or \
                TASK_TO_SCENARIO.get(tn) or f"unknown:{cur_task}"
            lineup, src = state_lineup_for(scenario, cur_task)
            records.append({"log": os.path.basename(path), "task": cur_task,
                            "scenario": scenario, "win": win,
                            "duration_s": dur, "lineup": lineup,
                            "lineup_src": src, "ts": end.strftime('%Y-%m-%dT%H:%M:%S') if end else None})
            battle_start = None
    return records


def apply_records(records, dry_run=False):
    applied = []
    for r in records:
        if not dry_run:
            res = efflib.record_battle(r['scenario'], r['lineup'], r['win'], r['duration_s'])
            r['lineup_hash'] = res['hash']
            r['ema_score'] = res['entry']['ema_score']
        applied.append(r)
    return applied


def main():
    args = sys.argv[1:]
    if not args:
        print(__doc__)
        return 1
    cmd = args[0]
    if cmd == 'parse':
        files = []
        rest = args[1:]
        if '--today' in rest:
            today = time.strftime('%Y-%m-%d')
            files += sorted(glob.glob(os.path.join(LOG_DIR, f'{today}_*.txt')))
            rest = [a for a in rest if a != '--today']
        files += [os.path.abspath(a) for a in rest]
        if not files:
            print('no log files')
            return 1
        all_recs = []
        for p in files:
            all_recs += parse_log(p)
        applied = apply_records(all_recs)
        print(f"parsed {len(applied)} battles from {len(files)} file(s)")
        for r in applied:
            print(f"  [{r['ts']}] {r['task']}→{r['scenario']}: "
                  f"{'WIN' if r['win'] else 'LOSE'} dur={r['duration_s']}s "
                  f"lineup={','.join(r['lineup']) or '(state无记录)'} "
                  f"hash={r.get('lineup_hash')} ema={r.get('ema_score')}")
    elif cmd == 'record':
        scenario = args[1]
        win = '--win' in args
        dur = None
        lineup = []
        for i, a in enumerate(args):
            if a == '--duration':
                dur = float(args[i + 1])
            if a == '--lineup':
                lineup = [x.strip() for x in args[i + 1].split(',')]
        res = efflib.record_battle(scenario, lineup, win, dur)
        print(json.dumps(res, ensure_ascii=False, indent=2))
    elif cmd == 'report':
        scen = args[1] if len(args) > 1 else None
        print(json.dumps(efflib.scenario_stats(scen), ensure_ascii=False, indent=2))
    else:
        print(f"未知命令: {cmd}")
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
