#!/usr/bin/env python3
"""onmyoji-state 慢操作 collector 框架。

- full_scan       : 调 dev_tools/account_scanner.py 全量扫式神/御魂（几十秒~分钟级，
                    后台跑，产出 account_report.json 后由 state_db.py import-scan 增量合并）
- quick_resources : 单帧截资源栏，分块裁剪小图 3x OCR（hotfix_assets.py 技巧）。
                    单字段路径目标 <800ms，实测耗时写进输出 JSON。

用法:
  python3 collectors.py quick_resources --field gold        # 快（<800ms）
  python3 collectors.py quick_resources --field all         # 慢路径（全栏 ~1.1s）
  python3 collectors.py quick_resources --image /path/720p.png   # 无真机时用历史截图干跑
  python3 collectors.py full_scan [--config oas1] [--out account_report.json]
"""
import argparse
import json
import os
import subprocess
import sys
import time

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(os.path.dirname(SKILL_DIR))  # 仓库根（.skills 的上级）
STATE_DIR = os.path.join(SKILL_DIR, 'state')
# 720p 顶部资源栏分块 ROI（实测 courtyard_720.png，勿用整条栏一次 OCR——~2.5s 超预算）
RESOURCE_CHUNKS = {
    'gold':    (495, 10, 665, 60),
    'jade':    (695, 10, 840, 60),
    'stamina': (875, 10, 1015, 60),
}
OCR_SCALE = 3
UNIT万 = 10000

sys.path.insert(0, ROOT)
import cv2  # noqa: E402
from module.ocr.ppocr import TextSystem  # noqa: E402


def parse_cn_number(text):
    """'1501万' -> 15010000；'2254' -> 2254；'3.1万' -> 31000。"""
    text = text.strip().replace(',', '')
    if text.endswith('万'):
        return int(float(text[:-1]) * UNIT万)
    try:
        return int(float(text))
    except ValueError:
        return None


def grab_frame(image=None):
    """拿一帧 720p RGB 图。image=历史截图干跑；否则 adb 截屏。"""
    import cv2
    if image:
        return cv2.imread(image)
    import numpy as np
    adb = '/opt/android-sdk/platform-tools/adb'
    env = dict(os.environ, ANDROID_ADB_SERVER_ADDRESS='172.18.0.1',
               ANDROID_ADB_SERVER_PORT='5037')
    raw = subprocess.run([adb, 'exec-out', 'screencap', '-p'],
                         capture_output=True, env=env, check=True).stdout
    from numpy import frombuffer
    img = cv2.imdecode(frombuffer(raw, np.uint8), cv2.IMREAD_COLOR)
    return cv2.resize(img[836:836 + 608, :], (1280, 720))


def quick_resources(field='gold', image=None):
    """快动作：单字段资源 OCR，目标 <800ms（含截图/读图 + 分块 3x OCR）。"""
    ocr = TextSystem()  # 冷启动数秒；常驻进程应复用（计时从帧就绪后开始）
    t0 = time.perf_counter()
    img = grab_frame(image)
    t_frame = (time.perf_counter() - t0) * 1000
    fields = list(RESOURCE_CHUNKS) if field == 'all' else [field]
    out, chunk_ms, total = {}, [], 0.0
    for f in fields:
        x0, y0, x1, y1 = RESOURCE_CHUNKS[f]
        tc = time.perf_counter()
        reg = img[y0:y1, x0:x1]
        big = cv2.resize(reg, None, fx=OCR_SCALE, fy=OCR_SCALE,
                         interpolation=cv2.INTER_CUBIC)
        boxes = ocr.detect_and_ocr(big)
        texts = [b.ocr_text for b in boxes if getattr(b, 'score', 0) >= 0.5]
        ms = (time.perf_counter() - tc) * 1000
        chunk_ms.append(round(ms, 1))
        total += ms
        val = None
        for t in texts:
            val = parse_cn_number(t)
            if val is not None:
                break
        out[f] = {'raw': texts, 'value': val, 'ocr_ms': round(ms, 1)}
    total_ms = (time.perf_counter() - t0) * 1000
    result = {
        'fields': out,
        'timing_ms': {'frame': round(t_frame, 1), 'ocr_chunks': chunk_ms,
                      'total': round(total_ms, 1)},
        'budget_800ms': total_ms <= 800,
        'source': image or 'adb screencap',
        'ts': time.strftime('%Y-%m-%dT%H:%M:%S'),
        'note': 'all=慢路径(~1.1s)属 collector；单字段才是快动作',
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if field != 'all':
        os.makedirs(STATE_DIR, exist_ok=True)
        res_path = os.path.join(STATE_DIR, 'resources.json')
        try:
            with open(res_path, encoding='utf-8') as f:
                res = json.load(f)
        except FileNotFoundError:
            res = {}
        if out.get(field, {}).get('value') is not None:
            res[field] = out[field]['value']
            res['updated_at'] = result['ts']
            tmp = res_path + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump(res, f, ensure_ascii=False, indent=2)
            os.replace(tmp, res_path)
            print('[written %s=%s]' % (field, res[field]))
    return result


def full_scan(config='oas1', out='account_report.json'):
    """慢操作：后台全量扫描（阻塞式调用，请放 nohup/& 后台跑）。"""
    t0 = time.perf_counter()
    cmd = [sys.executable, os.path.join(ROOT, 'dev_tools', 'account_scanner.py'),
           '--config', config, '--out', out]
    print('[full_scan SLOW op] running:', ' '.join(cmd), flush=True)
    r = subprocess.run(cmd, cwd=ROOT)
    ms = (time.perf_counter() - t0) * 1000
    print('[full_scan done %.1fs] rc=%d -> %s' % (ms / 1000, r.returncode, out))
    print('next: python3 %s import-scan %s  (增量 diff 合并)'
          % (os.path.join(SKILL_DIR, 'scripts', 'state_db.py'), out))
    return r.returncode


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest='cmd', required=True)
    q = sub.add_parser('quick_resources')
    q.add_argument('--field', default='gold', choices=list(RESOURCE_CHUNKS) + ['all'])
    q.add_argument('--image', default=None, help='历史截图干跑（无真机）')
    f = sub.add_parser('full_scan')
    f.add_argument('--config', default='oas1')
    f.add_argument('--out', default='account_report.json')
    args = ap.parse_args()
    if args.cmd == 'quick_resources':
        quick_resources(args.field, args.image)
    else:
        full_scan(args.config, args.out)


if __name__ == '__main__':
    main()
