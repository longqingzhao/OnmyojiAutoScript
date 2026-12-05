# This Python file uses the following encoding: utf-8
"""
================================================================================
账号资源扫描器 (Account Resource Scanner) v2 — dev_tools/account_scanner.py
================================================================================

真机实测结论（2026-12-04, <设备序列号>, 显示 override 1280x720）：
- 输入坐标是 720p 逻辑坐标（wm size override 1280x720），截屏是 1080x2280 原始
  分辨率，Device(config).screenshot() 已裁剪缩放成 720p 视图（crop y836..1443）。
- 式神录是「4 列 x N 行卡片网格」（左侧 x 60..500），卡片上没有可 OCR 的横排名字；
  名字来自：点选卡片 -> 右侧预览面板的竖排名字横幅（默认皮肤=本体名，
  限定皮肤=皮肤名），OCR 区域约 (540,60)-(660,440)。
- 星级 = 卡片底部的紫色爪印数量（每卡最多 6 个，HSV 紫色连通域计数，非常可靠）。
- 等级 = 卡片左上角「满」角标（满级）；非满级卡片网格里没有等级数字，记 None。
- 翻页 = 网格区域竖向滑动 (260,580)->(260,120)，页面签名 = 网格区域像素 md5。
- 首帧会弹「式神音频扩展包下载」弹窗，需点取消 (487,511)。

用法
----
    python dev_tools/account_scanner.py --config oas1 --out account_report.json
"""
import argparse
import hashlib
import json
import re
from datetime import datetime
from pathlib import Path

import sys

sys.path.insert(0, str(Path(__file__).parent.parent))  # 仓库根，便于任意 cwd 运行

import cv2
import numpy as np

from module.logger import logger
from module.base.timer import Timer

# ---------------------------------------------------------------------------
# 常量（720p 视图坐标）
# ---------------------------------------------------------------------------
GRID_X0, GRID_X1 = 60, 500          # 网格横向范围
COL_W = (GRID_X1 - GRID_X0) // 4    # 110
COL_XS = [GRID_X0 + i * COL_W for i in range(4)]
GRID_Y0, GRID_Y1 = 105, 690         # 网格纵向范围（排除顶部「我的式神」栏）
CARD_PIP_OFFSET = 148               # 卡片顶部 y = 爪印行 y - 148（真机实测）
SWIPE_FROM = (260, 580)
SWIPE_TO = (260, 120)
BANNER_REGION = (540, 60, 660, 440)  # 右侧预览竖排名 x0,y0,x1,y1
HEADER_REGION = (0, 70, 330, 120)    # 「我的式神 xxxx」标题栏
DLG_CANCEL = (487, 511)              # 下载弹窗「取消」按钮
SCAN_TIMEOUT = 7200                  # 整个扫描硬超时（秒）
TAP_SETTLE = 0.45                    # 点选卡片后等待

# 竖排名 OCR 里的职业/界面词黑名单
TAG_BLACKLIST = {
    '伤害', '增伤', '治疗', '减伤', '拉条', '解控', '控制', '辅助', '输出',
    '召唤', '单体', '群体', '庇护', '供火', '先手', '后手', '式神录', '我的式神',
    '摄影', '档案', '攻略', '展示', '喜欢中', '育成', '确认', '取消', '下载',
    '扩展包', '是否下载', '预设', '等级', '升星', '升级', '转换',
}
RE_CJK = re.compile(r'^[\u4e00-\u9fff]{2,}$')

# 爪印紫色 HSV 范围（OpenCV H 0-179）
PIP_HSV_LO = (135, 100, 120)
PIP_HSV_HI = (170, 255, 255)

OCR_FIX_MAP = {
    'CoV': '', 'COV': '', 'cv': '', 'CV': '',
}


# ---------------------------------------------------------------------------
# OCR
# ---------------------------------------------------------------------------
def get_ocr_model():
    from module.ocr.ppocr import TextSystem
    return TextSystem()


def ocr_region(img, x0, y0, x1, y1, scale=3, ocr=None, min_score=0.5):
    """OCR 720p 视图的指定区域，返回 [{text, box(区域坐标), score}]。

    2026-12-05 加缓存层（ocr_mem.ocr_region_cached）：同帧同区域重复扫描零开销；
    文本结果统一过 ocr_mem.correct() 纠错。ocr_mem 缺失/失败不影响原流程。
    """
    if ocr is None:
        ocr = get_ocr_model()

    def _compute(img_, x0_, y0_, x1_, y1_, scale_, min_score_):
        reg = img_[y0_:y1_, x0_:x1_]
        big = cv2.resize(reg, None, fx=scale_, fy=scale_, interpolation=cv2.INTER_CUBIC)
        out = []
        for b in ocr.detect_and_ocr(big):
            if getattr(b, 'score', 0) < min_score_:
                continue
            text = re.sub(r'\s+', '', b.ocr_text or '')
            for bad, good in OCR_FIX_MAP.items():
                text = text.replace(bad, good)
            text = ocr_mem_correct(text)
            if not text:
                continue
            bx0, by0 = b.box[0]
            bx1, by1 = b.box[2]
            out.append({'text': text,
                        'box': (x0_ + bx0 / scale_, y0_ + by0 / scale_,
                                x0_ + bx1 / scale_, y0_ + by1 / scale_),
                        'score': float(b.score)})
        return out

    _om = _load_ocr_mem()
    if _om is not None:
        return _om.ocr_region_cached(img, x0, y0, x1, y1, scale=scale,
                                     min_score=min_score, compute=_compute)
    return _compute(img, x0, y0, x1, y1, scale, min_score)


def _load_ocr_mem():
    """加载 ocr_mem 模块（进程内单例）；缺失/失败返回 None，不影响原流程。"""
    mod = globals().get('_OCR_MEM_MOD', False)
    if mod is not False:
        return mod
    try:
        import importlib.util as _ilu
        _spec = _ilu.spec_from_file_location(
            'ocr_mem', str(Path(__file__).resolve().parents[1]
                            / '.skills' / 'onmyoji-nav' / 'scripts' / 'ocr_mem.py'))
        mod = _ilu.module_from_spec(_spec)
        _spec.loader.exec_module(mod)
    except Exception as e:
        logger.warning(f'ocr_mem load failed, correction disabled: {e}')
        mod = None
    globals()['_OCR_MEM_MOD'] = mod
    return mod


def ocr_mem_correct(text):
    """ocr_mem.correct() 容错包装；失败返回原文。"""
    om = _load_ocr_mem()
    if om is None:
        return text
    try:
        return om.correct(text)
    except Exception:
        return text


def banner_name(img, ocr=None):
    """从右侧预览横幅提取式神名（竖排 CJK，最长者胜）。"""
    cands = []
    for b in ocr_region(img, *BANNER_REGION, ocr=ocr, min_score=0.55):
        t = b['text']
        if t in TAG_BLACKLIST or not RE_CJK.match(t):
            continue
        if any(t == tag for tag in TAG_BLACKLIST):
            continue
        cands.append((len(t), b['score'], t))
    if not cands:
        return None
    cands.sort(reverse=True)
    return cands[0][2]


# ---------------------------------------------------------------------------
# 网格解析：爪印(星级) + 满级角标
# ---------------------------------------------------------------------------
def pip_rows(img):
    """
    检测网格里的紫色爪印行。
    返回 [(row_y, [col0_stars, col1_stars, col2_stars, col3_stars]), ...]
    row_y 为爪印行中心 y；每列星星数。行按 y 升序。
    """
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, np.array(PIP_HSV_LO, dtype=np.uint8),
                       np.array(PIP_HSV_HI, dtype=np.uint8))
    mask = mask[GRID_Y0:GRID_Y1, GRID_X0:GRID_X1]
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    n, lab, stats, cent = cv2.connectedComponentsWithStats(mask)
    blobs = [(cent[i][0] + GRID_X0, cent[i][1] + GRID_Y0)
             for i in range(1, n) if 30 <= stats[i, 4] <= 400]
    # 按 y 聚成行（10px 粒度，合并相邻簇）
    rows = {}
    for x, y in blobs:
        key = int(round((y - GRID_Y0) / 12.0))
        rows.setdefault(key, []).append((x, y))
    # 合并相邻 key
    merged = []
    for key in sorted(rows):
        if merged and key - merged[-1][0] <= 1:
            merged[-1][1].extend(rows[key])
            merged[-1][0] = key
        else:
            merged.append([key, list(rows[key])])
    out = []
    for _, pts in merged:
        if len(pts) < 6:      # 至少 1 张卡的爪印
            continue
        ys = [p[1] for p in pts]
        row_y = sum(ys) / len(ys)
        counts = [0, 0, 0, 0]
        for x, _ in pts:
            col = min(3, max(0, int((x - GRID_X0) // COL_W)))
            counts[col] += 1
        out.append((row_y, counts))
    return out


def man_badges(img, rows, ocr=None):
    """
    检测每张卡片左上角的「满」角标（金色 满 字 + 紫色菱形底衬）。
    用紫色像素占比判定（实测有角标 38-53 px，无/被遮挡 ~0）。
    rows: pip_rows() 输出。返回 {(row_idx, col): True}
    """
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    mask = cv2.inRange(hsv, np.array(PIP_HSV_LO, dtype=np.uint8),
                       np.array(PIP_HSV_HI, dtype=np.uint8))
    result = {}
    for ri, (row_y, _) in enumerate(rows):
        top = int(row_y - CARD_PIP_OFFSET)
        if top < 118:               # 顶部行被「我的式神」标题栏遮挡
            continue
        for ci, cx in enumerate(COL_XS):
            area = int(mask[top + 2:top + 30, cx + 2:cx + 42].sum() / 255)
            if area >= 22:
                result[(ri, ci)] = True
    return result


def parse_shikigami_frame(img, ocr=None):
    """解析一帧：[{row_y, cards: [{col, star, max_level}]}]（不含名字，名字需点选）。"""
    rows = pip_rows(img)
    mans = man_badges(img, rows, ocr)
    frames = []
    for ri, (row_y, counts) in enumerate(rows):
        cards = []
        for ci, star in enumerate(counts):
            if star <= 0:
                continue
            cards.append({'col': ci, 'star': min(star, 6),
                          'max_level': bool(mans.get((ri, ci)))})
        if cards:
            frames.append({'row_y': row_y, 'cards': cards})
    return frames


def page_signature(img):
    reg = img[GRID_Y0:GRID_Y1, GRID_X0:GRID_X1]
    return hashlib.md5(reg.tobytes()).hexdigest()


def header_ok(img, ocr=None):
    """检查式神录标题栏是否在（用于断线/重启恢复）。"""
    for b in ocr_region(img, *HEADER_REGION, ocr=ocr, min_score=0.4):
        if '式神' in b['text']:
            return True
    return False


def dismiss_dialog(img, ocr=None, device=None):
    """关闭「式神音频扩展包下载」等弹窗。"""
    texts = [b['text'] for b in ocr_region(img, 300, 130, 980, 580,
                                          ocr=ocr, min_score=0.4)]
    joined = ''.join(texts)
    if any(k in joined for k in ('是否下载', '扩展包', '下载所有')):
        logger.info('Download dialog detected, clicking cancel')
        if device is not None:
            device.click(*DLG_CANCEL, control_name='ScannerDismissDialog')
        return True
    return False


# ---------------------------------------------------------------------------
# 在线扫描
# ---------------------------------------------------------------------------
def scan_online(config_name: str, out_path: str) -> dict:
    from module.device.device import Device
    from tasks.GameUi.game_ui import GameUi
    from tasks.GameUi.page import page_main, page_shikigami_records

    class ScannerTask(GameUi):
        pass

    logger.info(f'Init device for config {config_name}')
    device = Device(config=config_name)
    task = ScannerTask(device.config, device)
    ocr = get_ocr_model()

    report = {'shikigami': [], 'souls': [], 'scanned_at': datetime.now().isoformat()}
    seen_names = {}      # name -> record（同名保留星高/满级优先）
    seen_art = set()     # 卡片画布哈希（重复卡直接跳过点选）
    seen_pages = set()
    stable = 0
    empty_streak = 0     # 连续解析不到卡片的页面数（弹窗/异常界面恢复用）
    page_no = 0          # swipe 控件名序号（避免 OAS 连点保护）
    total_timer = Timer(SCAN_TIMEOUT).start()
    recover_cooldown = 0  # 避免恢复导航风暴

    def ensure_in_records():
        # 游戏可能在重启/加载中：循环等待最多 6 分钟直到能导航
        for attempt in range(36):
            task.screenshot()
            img = task.device.image
            if dismiss_dialog(img, ocr, device):
                task.screenshot()
                img = task.device.image
            if header_ok(img, ocr):
                return True
            logger.info(f'Not in shikigami records, navigating (attempt {attempt})')
            try:
                task.goto_page(page_main)
                task.goto_page(page_shikigami_records)
            except Exception as e:
                logger.warning(f'goto_page failed: {e}, retry in 10s')
                task.device.sleep(10)
                continue
            task.screenshot()
            dismiss_dialog(task.device.image, ocr, device)
            if header_ok(task.device.image, ocr):
                return True
            task.device.sleep(5)
        return False

    try:
        ensure_in_records()
        while 1:
            if total_timer.reached():
                logger.warning('Scan timeout, save partial result')
                break
            task.screenshot()
            img = task.device.image

            # 界面丢失（调度器 Restart 等）-> 恢复导航
            if not header_ok(img, ocr):
                if recover_cooldown <= 0:
                    ensure_in_records()
                    recover_cooldown = 5
                else:
                    recover_cooldown -= 1
                continue

            sig = page_signature(img)
            if sig in seen_pages:
                stable += 1
                if stable >= 3:
                    logger.info(f'No new pages (stable x{stable}), scan done')
                    break
                page_no += 1
                _swipe(task, page_no)
                continue
            stable = 0
            seen_pages.add(sig)

            frames = parse_shikigami_frame(img, ocr)
            if not frames:
                empty_streak += 1
                logger.warning(f'Empty frame x{empty_streak}, trying recovery')
                if empty_streak >= 2:
                    task.screenshot()
                    if dismiss_dialog(task.device.image, ocr, device):
                        empty_streak = 0
                        continue
                if empty_streak >= 4:
                    # 可能误点开了别的界面：返回一次再重新导航
                    device.click(48, 36, control_name=f'ScanBack_{page_no}')
                    task.device.sleep(1)
                    ensure_in_records()
                    empty_streak = 0
                    continue
                page_no += 1
                _swipe(task, page_no)
                continue
            empty_streak = 0
            page_no += 1
            n_new = 0
            n_skip = 0
            n_fail = 0
            for fr in frames:
                top = fr['row_y'] - CARD_PIP_OFFSET
                for card in fr['cards']:
                    cx = COL_XS[card['col']] + COL_W // 2
                    cy = int(top + 60)
                    if cy < GRID_Y0 or cy > GRID_Y1 - 30:
                        continue
                    # 画布哈希去重：重复卡外观逐像素一致，跳过点选
                    art_top = max(GRID_Y0, int(top))
                    art = img[art_top:art_top + min(112, GRID_Y1 - art_top),
                              COL_XS[card['col']]:COL_XS[card['col']] + COL_W]
                    art_key = hashlib.md5(art.tobytes()).hexdigest()
                    if art_key in seen_art:
                        n_skip += 1
                        continue
                    seen_art.add(art_key)
                    device.click(int(cx), cy,
                                 control_name=f'ScanCard_{int(fr["row_y"])}_{card["col"]}')
                    task.screenshot()
                    name = banner_name(task.device.image, ocr)
                    if name:
                        rec = {'name': name, 'star': card['star'],
                               'level': 40 if card['max_level'] else None}
                        old = seen_names.get(name)
                        if old is None or (rec['star'], bool(rec['level'])) > \
                                (old['star'], bool(old['level'])):
                            if old is None:
                                n_new += 1
                            seen_names[name] = rec
                    else:
                        n_fail += 1
                        logger.info(f'Name miss: card ({int(cx)},{cy}) '
                                    f'star={card["star"]} max={card["max_level"]}')
            logger.info(f'Page {len(seen_pages)}: rows={len(frames)} '
                        f'new={n_new} skip={n_skip} fail={n_fail} '
                        f'total={len(seen_names)} '
                        f'elapsed={total_timer.current()}')

            if len(seen_pages) % 40 == 0:
                _save_snapshot(report, seen_names, out_path)

            _swipe(task, page_no)
    except Exception as e:
        logger.error(f'Scan aborted: {e}')
        logger.exception(e)
    finally:
        report['shikigami'] = sorted(seen_names.values(),
                                     key=lambda s: (-s['star'], -(s['level'] or 0)))
        _save(report, out_path)
        # 收尾：返回庭院，避免残留式神录页面卡死后续任务导航
        try:
            task.goto_page(page_main)
            logger.info('Scan cleanup: back to page_main')
        except Exception as e:
            logger.warning(f'Scan cleanup goto page_main failed: {e}')
    return report


def _swipe(task, seq):
    task.device.swipe(p1=SWIPE_FROM, p2=SWIPE_TO, duration=(0.3, 0.5),
                      control_name=f'ScannerSwipe_{seq}')
    task.device.sleep(0.8)


def _save_snapshot(report, seen_names, out_path):
    report['shikigami'] = sorted(seen_names.values(),
                                 key=lambda s: (-s['star'], -(s['level'] or 0)))
    _save(report, out_path + '.partial.json')
    logger.info('Snapshot saved')


def _save(report: dict, out_path: str):
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, 'w', encoding='utf-8') as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    logger.info(f'Report saved to {out_path}')


# ---------------------------------------------------------------------------
# CLI（保留离线干跑：分析 720p 截图的爪印/角标解析）
# ---------------------------------------------------------------------------
def scan_dry_run(image_paths: list, out_path: str) -> dict:
    ocr = get_ocr_model()
    report = {'shikigami': [], 'souls': [], 'scanned_at': datetime.now().isoformat(),
              'dry_run': True, 'frames': {}}
    for p in image_paths:
        img = cv2.imread(p)
        if img is None:
            logger.warning(f'Cannot read image: {p}')
            continue
        if img.shape[0] > 1000:  # 原始截屏 -> 720p 视图
            img = cv2.resize(img[836:836 + 608, :], (1280, 720),
                             interpolation=cv2.INTER_CUBIC)
        frames = parse_shikigami_frame(img, ocr)
        cards = []
        for fr in frames:
            for c in fr['cards']:
                cards.append({'star': c['star'], 'max_level': c['max_level'],
                              'row_y': round(fr['row_y'], 1)})
        logger.info(f'{p}: {cards}')
        report['frames'][p] = cards
    _save(report, out_path)
    return report


def main():
    parser = argparse.ArgumentParser(description='OAS account resource scanner')
    parser.add_argument('--config', default=None, help='OAS config name, e.g. oas1')
    parser.add_argument('--out', default='account_report.json', help='output JSON path')
    parser.add_argument('--dry-run', action='store_true', help='offline mode')
    parser.add_argument('--image', action='append', default=[], help='image path')
    args = parser.parse_args()

    if args.dry_run:
        images = args.image or ['/home/node/courtyard_720.png']
        scan_dry_run(images, args.out)
    elif args.config:
        # 设备互斥约定：外部工具操作设备前必须持 .device.lock（2026-12-05）
        from device_lock import acquire_or_exit
        with acquire_or_exit('account_scanner', timeout=10):
            scan_online(args.config, args.out)
    else:
        parser.error('need --config (online) or --dry-run (offline)')


if __name__ == '__main__':
    main()
