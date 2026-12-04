#!/usr/bin/env python3
"""onmyoji-state 状态档案 CLI（快动作，全部动作 ≤800ms）。

用法:
  python3 state_db.py get <file> <key>              # key 用 . 分隔路径
  python3 state_db.py set <file> <key> <value>      # 原子写 + 时间戳 + 历史，打印耗时
  python3 state_db.py diff <a.json> <b.json>        # 两份状态差异
  python3 state_db.py commit                        # 校验全部 state JSON 可解析
  python3 state_db.py import-scan <report.json>     # 合并 account_scanner 产出（增量 diff）
  python3 state_db.py history [n]                   # 最近 n 条写入审计

设计：所有写 = tmp + os.replace（原子）；每条 set 打印端到端耗时（800ms 预算证据）。
"""
import json
import os
import sys
import time

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATE_DIR = os.path.join(SKILL_DIR, 'state')
HISTORY = os.path.join(STATE_DIR, 'history.jsonl')
FILES = ('shikigami', 'souls', 'resources', 'lineups', 'meta')


def now_iso():
    return time.strftime('%Y-%m-%dT%H:%M:%S')


def path_of(name):
    if name in FILES:
        return os.path.join(STATE_DIR, name + '.json')
    return os.path.abspath(name)


def load(path, default=None):
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except FileNotFoundError:
        if default is not None:
            return default
        raise


def atomic_write(path, data):
    t0 = time.perf_counter()
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    return (time.perf_counter() - t0) * 1000


def get_node(data, key):
    cur = data
    for part in key.split('.'):
        if isinstance(cur, dict):
            if part not in cur:
                raise KeyError(part)
            cur = cur[part]
        elif isinstance(cur, list):
            cur = cur[int(part)]
        else:
            raise KeyError(part)
    return cur


def set_node(data, key, value):
    parts = key.split('.')
    cur = data
    for p in parts[:-1]:
        nxt = cur[int(p)] if isinstance(cur, list) else cur.setdefault(p, {})
        cur = nxt
    last = parts[-1]
    old = cur.get(last) if isinstance(cur, dict) else None
    if isinstance(cur, list):
        cur[int(last)] = value
    else:
        cur[last] = value
    return old


def coerce(text):
    try:
        return json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return text


def append_history(entry):
    with open(HISTORY, 'a', encoding='utf-8') as f:
        f.write(json.dumps(entry, ensure_ascii=False) + '\n')


def cmd_get(name, key):
    t0 = time.perf_counter()
    data = load(path_of(name))
    val = get_node(data, key)
    ms = (time.perf_counter() - t0) * 1000
    print('[get %.1fms <=800ms]' % ms)
    print(json.dumps(val, ensure_ascii=False, indent=2) if isinstance(val, (dict, list)) else val)


def cmd_set(name, key, raw):
    t0 = time.perf_counter()
    p = path_of(name)
    data = load(p, {})
    val = coerce(raw)
    if name in ('resources', 'meta') and '.' not in key:
        if name == 'resources' and not isinstance(val, (int, float)):
            sys.exit('resources.%s 仅接受数值' % key)
    old = set_node(data, key, val)
    if isinstance(data, dict) and 'updated_at' in data:
        data['updated_at'] = now_iso()
    ms = (time.perf_counter() - t0) * 1000
    append_history({'ts': now_iso(), 'file': os.path.basename(p), 'op': 'set',
                    'key': key, 'old': old, 'new': val, 'ms': round(ms, 1)})
    wms = atomic_write(p, data)
    total = (time.perf_counter() - t0) * 1000
    print('[set %.1fms (write %.1fms) <=800ms] %s: %r -> %r  @%s'
          % (total, wms, key, old, val, data.get('updated_at') if isinstance(data, dict) else ''))


def flatten(obj, prefix=''):
    out = {}
    if isinstance(obj, dict):
        for k, v in obj.items():
            out.update(flatten(v, prefix + '.' + str(k) if prefix else str(k)))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            out.update(flatten(v, '%s.%d' % (prefix, i)))
    else:
        out[prefix] = obj
    return out


def cmd_diff(pa, pb):
    t0 = time.perf_counter()
    fa, fb = flatten(load(path_of(pa))), flatten(load(path_of(pb)))
    added = {k: v for k, v in fb.items() if k not in fa}
    removed = {k: v for k, v in fa.items() if k not in fb}
    changed = {k: (fa[k], fb[k]) for k in fb.keys() & fa.keys() if fa[k] != fb[k]
               and not k.endswith('updated_at')}
    ms = (time.perf_counter() - t0) * 1000
    print('[diff %.1fms <=800ms] +new=%d -removed=%d ~changed=%d' % (ms, len(added), len(removed), len(changed)))
    for k, v in sorted(added.items()):
        print('  + %s = %r' % (k, v))
    for k, v in sorted(removed.items()):
        print('  - %s (was %r)' % (k, v))
    for k, (o, n) in sorted(changed.items()):
        print('  ~ %s: %r -> %r' % (k, o, n))


def cmd_commit():
    t0 = time.perf_counter()
    ok = True
    for n in FILES:
        p = os.path.join(STATE_DIR, n + '.json')
        try:
            json.load(open(p, encoding='utf-8'))
            print('  ok   %s' % n)
        except Exception as e:
            ok = False
            print('  FAIL %s: %s' % (n, e))
    ms = (time.perf_counter() - t0) * 1000
    print('[commit %.1fms <=800ms] %s' % (ms, 'ALL VALID' if ok else 'INVALID'))


def cmd_import_scan(report_path):
    t0 = time.perf_counter()
    report = load(path_of(report_path))
    added, changed = [], []
    sh = load(os.path.join(STATE_DIR, 'shikigami.json'), {})
    for s in report.get('shikigami', []):
        name = s.get('name')
        if not name:
            continue
        entry = {'star': s.get('star'), 'level': s.get('level'),
                 'skins': sh.get(name, {}).get('skins', ['默认']),
                 'skills': sh.get(name, {}).get('skills', {}),
                 'updated_at': now_iso()}
        # 扫描未读到的字段（None）不覆盖已有值
        if entry['level'] is None and name in sh:
            entry['level'] = sh[name].get('level')
        if entry['star'] is None and name in sh:
            entry['star'] = sh[name].get('star')
        if name not in sh:
            added.append(name)
        elif sh[name].get('star') != entry['star'] or sh[name].get('level') != entry['level']:
            changed.append('%s: %s->%s star %s->%s' % (
                name, sh[name].get('level'), entry['level'],
                sh[name].get('star'), entry['star']))
        sh[name] = entry
    souls = load(os.path.join(STATE_DIR, 'souls.json'), {})
    n_souls_new = 0
    for so in report.get('souls', []):
        key = str(so.get('pos', so.get('position', 0)))
        souls.setdefault(key, {}).setdefault(str(so.get('type', '未知')), []).append(so)
        n_souls_new += 1
    souls['updated_at'] = now_iso()
    sh['updated_at'] = now_iso()
    ms = (time.perf_counter() - t0) * 1000
    print('[import-scan diff %.1fms <=800ms] 式神 +新增=%d ~变化=%d；御魂 +%d 条'
          % (ms, len(added), len(changed), n_souls_new))
    for n in added:
        print('  + 式神 %s' % n)
    for c in changed:
        print('  ~ %s' % c)
    if os.environ.get('STATE_APPLY') == '1':
        atomic_write(os.path.join(STATE_DIR, 'shikigami.json'), sh)
        atomic_write(os.path.join(STATE_DIR, 'souls.json'), souls)
        append_history({'ts': now_iso(), 'file': 'shikigami.json+souls.json', 'op': 'import-scan',
                        'key': report_path, 'old': None,
                        'new': {'added': added, 'changed': changed}, 'ms': round(ms, 1)})
        print('applied (STATE_APPLY=1)')
    else:
        print('dry-run（默认只报告；加 STATE_APPLY=1 才落盘）')


def cmd_history(n=20):
    rows = load_lines()
    for r in rows[-int(n):]:
        print(json.dumps(r, ensure_ascii=False))


def load_lines():
    if not os.path.exists(HISTORY):
        return []
    with open(HISTORY, encoding='utf-8') as f:
        return [json.loads(l) for l in f if l.strip()]


def main():
    a = sys.argv[1:]
    if not a:
        sys.exit(__doc__)
    cmd = a[0]
    if cmd == 'get':
        cmd_get(a[1], a[2])
    elif cmd == 'set':
        cmd_set(a[1], a[2], a[3])
    elif cmd == 'diff':
        cmd_diff(a[1], a[2])
    elif cmd == 'commit':
        cmd_commit()
    elif cmd == 'import-scan':
        cmd_import_scan(a[1])
    elif cmd == 'history':
        cmd_history(a[1] if len(a) > 1 else 20)
    else:
        sys.exit(__doc__)


if __name__ == '__main__':
    main()
