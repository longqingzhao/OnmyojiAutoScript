#!/usr/bin/env python3
"""onmyoji-state 自学习更新器：对比上次 state，把变化摘要写 state/CHANGELOG.md（时间线式）。

用法: python3 state_learn.py            # 读取 history.jsonl 最近记录，生成/追加 CHANGELOG
"""
import json
import os
import time
from collections import Counter

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATE_DIR = os.path.join(SKILL_DIR, 'state')
HISTORY = os.path.join(STATE_DIR, 'history.jsonl')
CHANGELOG = os.path.join(STATE_DIR, 'CHANGELOG.md')


def summarize(entries):
    lines = []
    counts = Counter()
    for e in entries:
        op = e.get('op')
        key = e.get('key', '')
        if op == 'set':
            if key.startswith('shikigami'):
                name = key.split('.')[0]
                if '.star' in key:
                    lines.append('- 升星：%s → %s星' % (name, e['new']))
                    counts['升星'] += 1
                elif '.skills' in key:
                    lines.append('- 技能升级：%s.%s → Lv.%s' % (name, key.split('.')[-1], e['new']))
                    counts['技能'] += 1
                elif '.level' in key:
                    lines.append('- 升级：%s → Lv.%s' % (name, e['new']))
                    counts['升级'] += 1
                else:
                    lines.append('- 式神更新：%s' % key)
                    counts['式神'] += 1
            elif key.startswith('resources'):
                delta = (e['new'] - e['old']) if isinstance(e.get('old'), (int, float)) \
                    and isinstance(e.get('new'), (int, float)) else '?'
                sign = '+' if isinstance(delta, (int, float)) and delta >= 0 else ''
                lines.append('- 资源变动：%s %s → %s（%s%s）'
                             % (key.split('.')[-1], e.get('old'), e['new'], sign, delta))
                counts['资源'] += 1
            else:
                lines.append('- 更新：%s = %s' % (key, e['new']))
                counts['其他'] += 1
        elif op == 'import-scan':
            new = e.get('new', {})
            for n in new.get('added', []):
                lines.append('- 新式神入库：%s' % n)
                counts['新式神'] += 1
            for c in new.get('changed', []):
                lines.append('- 扫描发现变化：%s' % c)
                counts['扫描变化'] += 1
    return lines, counts


def main():
    entries = []
    if os.path.exists(HISTORY):
        with open(HISTORY, encoding='utf-8') as f:
            entries = [json.loads(l) for l in f if l.strip()]
    lines, counts = summarize(entries)
    header = '## %s（%d 条动作：%s）\n' % (
        time.strftime('%Y-%m-%d %H:%M'),
        len(lines), ' '.join('%s x%d' % kv for kv in counts.items()) or '无')
    body = header + ('\n'.join('- ' + l for l in lines) if lines else '- 无变化') + '\n'
    existing = ''
    if os.path.exists(CHANGELOG):
        with open(CHANGELOG, encoding='utf-8') as f:
            existing = f.read()
    else:
        existing = '# 账号状态变化时间线\n\n'
    tmp = CHANGELOG + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        f.write(existing + '\n' + body if existing.strip() != '# 账号状态变化时间线' else existing + body)
    os.replace(tmp, CHANGELOG)
    print(body)
    print('[state_learn] -> %s' % CHANGELOG)


if __name__ == '__main__':
    main()
