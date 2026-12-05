# 2026-12-03 庭院皮肤改版热修复 v2：
# 该账号庭院皮肤会轮换（秋景/夜樱/金蓝绘忆...），探索灯笼位置与外观各不相同，
# 固定模板不可行。方案：
#   1) 两套已知皮肤模板（秋景 / 夜樱）；
#   2) OCR 关键字「探」兜底，点击识别到的文本位置；
#   3) 运行时用 page_main.connect 同 key 覆盖 page_main->page_exploration 边动作
#      （调度器进程已缓存 assets/default_pages 模块，重定义类属性无效，必须运行时替换）。
from module.logger import logger
from module.atom.ocr import RuleOcr
from module.atom.image import RuleImage

HOTFIX_APPLIED = False


def _ocr_mem_fix(text):
    """ocr_mem.correct() 容错包装：关键字匹配前先过自学习纠错；失败返回原文。"""
    try:
        import importlib.util
        p = (__import__('pathlib').Path(__file__).resolve().parents[2]
             / '.skills' / 'onmyoji-nav' / 'scripts' / 'ocr_mem.py')
        mod = globals().get('_OCR_MEM_MOD')
        if mod is None:
            spec = importlib.util.spec_from_file_location('ocr_mem', str(p))
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            globals()['_OCR_MEM_MOD'] = mod
        return mod.correct(text, 'scene')
    except Exception:
        return text

OCR_EXPLORE = RuleOcr(roi=(0, 58, 1050, 340), area=(0, 58, 1050, 340), mode="Full",
                      method="Default", keyword="探", name="hotfix_explore_ocr")
# 部分皮肤竖排「探索」只检出「索」字
OCR_EXPLORE_SUO = RuleOcr(roi=(0, 58, 1050, 340), area=(0, 58, 1050, 340), mode="Full",
                          method="Default", keyword="索", name="hotfix_explore_ocr_suo")

# 第三套模板：金蓝绘忆皮肤 探索红牌 ~(722,210)
IMG_GOLD = RuleImage(roi_front=(722, 210, 40, 85), roi_back=(100, 58, 800, 380),
                     threshold=0.75, method="Template matching",
                     file="./tasks/GameUi/page/page_main_goto_exploration_gold.png")

# 第四套模板：雪月夜皮肤 探索玉兔灯笼 ~(437,128)

# 召唤入口字牌（各皮肤均有竖排「召唤」二字）
OCR_SUMMON = RuleOcr(roi=(0, 58, 1050, 500), area=(0, 58, 1050, 500), mode="Full",
                     method="Default", keyword="召唤", name="hotfix_summon_ocr")

IMG_SNOW = RuleImage(roi_front=(437, 128, 60, 97), roi_back=(100, 58, 800, 380),
                     threshold=0.75, method="Template matching",
                     file="./tasks/GameUi/page/page_main_goto_exploration_snow.png")


def _ocr_band_scan(task) -> bool:
    """分块 3x 放大 OCR 找「探」字灯笼（PPOCR 限边 960 会压小整图漏检竖排小字）。"""
    try:
        import cv2
        img = task.device.image
        if img is None:
            return False
        model = OCR_EXPLORE.model
        for x0 in (0, 300, 600, 750):
            band = img[58:398, x0:x0 + 350]
            big = cv2.resize(band, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
            for b in model.detect_and_ocr(big):
                if b.score >= OCR_EXPLORE.score and ('探' in _ocr_mem_fix(b.ocr_text)
                                                     or '索' in _ocr_mem_fix(b.ocr_text)):
                    bx0, by0 = b.box[0]
                    bx1, by1 = b.box[2]
                    x = x0 + (bx0 + bx1) / 6
                    y = (by0 + by1) / 6 + 58
                    logger.info(f'hotfix band OCR found 探索 at ({x:.0f},{y:.0f})')
                    task.device.click(x=x, y=y, control_name='hotfix_explore_band')
                    return True
    except Exception as e:
        logger.warning(f'hotfix band scan error: {e}')
    return False


def _ocr_band_scan_generic(task, rule, chars) -> bool:
    """分块 3x 放大 OCR 找指定关键字字牌并点击。"""
    try:
        import cv2
        img = task.device.image
        if img is None:
            return False
        model = rule.model
        for x0 in (0, 300, 600, 750):
            band = img[58:558, x0:x0 + 350]
            big = cv2.resize(band, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
            for b in model.detect_and_ocr(big):
                fixed = _ocr_mem_fix(b.ocr_text)
                if b.score >= rule.score and any(ch in fixed for ch in chars):
                    bx0, by0 = b.box[0]
                    bx1, by1 = b.box[2]
                    x = x0 + (bx0 + bx1) / 6
                    y = (by0 + by1) / 6 + 58
                    logger.info(f'hotfix band OCR found {chars} at ({x:.0f},{y:.0f})')
                    task.device.click(x=x, y=y, control_name='hotfix_band_click')
                    return True
    except Exception as e:
        logger.warning(f'hotfix band scan error: {e}')
    return False


def _summon_action(task) -> bool:
    clicked = False
    try:
        from tasks.GameUi.assets import GameUiAssets
        if task.appear_then_click(GameUiAssets.I_MAIN_GOTO_SUMMON):
            clicked = True
    except Exception as e:
        logger.warning(f'hotfix summon template click error: {e}')
    if not clicked:
        try:
            OCR_SUMMON.score = 0.35
        except Exception:
            pass
        clicked = _ocr_band_scan_generic(task, OCR_SUMMON, ('召', '唤'))
    return clicked


def _explore_action(task) -> bool:
    clicked = False
    try:
        from tasks.GameUi.assets import GameUiAssets
        for rule in (GameUiAssets.I_MAIN_GOTO_EXPLORATION,
                     GameUiAssets.I_MAIN_GOTO_EXPLORATION_REGRESS,
                     GameUiAssets.I_MAIN_GOTO_EXPLORATION_REGRESS2,
                     IMG_GOLD,
                     IMG_SNOW):
            if task.appear_then_click(rule):
                clicked = True
    except Exception as e:
        logger.warning(f'hotfix template click error: {e}')
    if not clicked:
        try:
            if task.ocr_appear_click(OCR_EXPLORE) or task.ocr_appear_click(OCR_EXPLORE_SUO):
                clicked = True
        except Exception as e:
            logger.warning(f'hotfix ocr click error: {e}')
    if not clicked:
        clicked = _ocr_band_scan(task)
    return clicked


def _nav_edges(frm, to):
    """从 .skills/onmyoji-nav 读取 nav_graph.json + nav_learned.json 的候选动作（按 confidence 降序）。

    文件缺失/损坏返回 []，不影响原流程。
    """
    try:
        import json
        from pathlib import Path
        skill = Path(__file__).resolve().parents[2] / '.skills' / 'onmyoji-nav'
        edges = []
        for name in ('nav_graph.json', 'nav_learned.json'):
            try:
                data = json.loads((skill / name).read_text(encoding='utf-8'))
                for e in data.get('edges', []):
                    if e.get('from') == frm and e.get('to') == to:
                        edges.append(e)
            except Exception:
                pass
        edges.sort(key=lambda e: e.get('confidence', 0), reverse=True)
        return [a for e in edges for a in e.get('actions', [])]
    except Exception as e:
        logger.warning(f'nav edges load error: {e}')
        return []


_NAV_RULE_CACHE = {}


def _nav_fast_route(frm, to):
    """从 nav_routes.json 找匹配的 fast_path 整段路线（按 ok_streak 降序取最优）。

    文件缺失/损坏/无匹配返回 None，不影响原流程。
    """
    try:
        import json
        from pathlib import Path
        skill = Path(__file__).resolve().parents[2] / '.skills' / 'onmyoji-nav'
        data = json.loads((skill / 'nav_routes.json').read_text(encoding='utf-8'))
        routes = [r for r in data.get('routes', [])
                  if r.get('from') == frm and r.get('to') == to and r.get('fast_path')]
        if not routes:
            return None
        routes.sort(key=lambda r: (r.get('ok_streak', 0), -r.get('avg_exec_time_ms', 0)),
                    reverse=True)
        return routes[0]
    except Exception as e:
        logger.warning(f'nav fast route load error: {e}')
        return None


def _exec_route_step(task, step) -> None:
    """执行路线单步。只支持 tap（与 nav_routes.json 现有步骤一致），其余类型报错走失败分支。"""
    import time
    s_type = step.get('type')
    if s_type == 'tap':
        x, y = step.get('xy', [0, 0])
        task.device.click(x=x, y=y, control_name='nav_route_tap')
    elif s_type == 'coords':
        x, y = step.get('xy', [0, 0])
        task.device.click(x=x, y=y, control_name='nav_route_coords')
    elif s_type == 'swipe':
        fx, fy = step.get('from_xy', [0, 0])
        tx, ty = step.get('to_xy', [0, 0])
        task.device.swipe(fx, fy, tx, ty, duration=step.get('duration_ms', 500) / 1000)
    else:
        raise ValueError(f'unsupported route step type: {s_type}')
    wait = step.get('wait', 0) or 0
    if wait > 0:
        time.sleep(wait)


def _nav_route_replay(frm, to, task):
    """整段快速路径重放：逐步 tap+等待，全部成功 → (route_id, True)；
    任一步异常/超类型 → (route_id, False)；无可用路线 → None（回退逐边逻辑）。"""
    import time
    route = _nav_fast_route(frm, to)
    if route is None:
        return None
    route_id = route.get('id', '')
    t0 = time.monotonic()
    try:
        for step in route.get('steps', []):
            _exec_route_step(task, step)
    except Exception as e:
        logger.warning(f'nav route replay fail ({route_id}): {e}')
        return (route_id, False)
    exec_ms = int((time.monotonic() - t0) * 1000)
    logger.info(f'nav route replay ok ({route_id}), {exec_ms}ms')
    return (route_id, True)


def _nav_rule_image(act):
    key = (act.get('file'), tuple(act.get('roi', []) or []), tuple(act.get('roi_front', []) or []), act.get('threshold'))
    rule = _NAV_RULE_CACHE.get(key)
    if rule is None:
        rule = RuleImage(roi_front=tuple(act.get('roi_front', (0, 0, 1280, 720))),
                         roi_back=tuple(act.get('roi', (0, 0, 1280, 720))),
                         threshold=act.get('threshold', 0.8), method='Template matching',
                         file=act.get('file'))
        _NAV_RULE_CACHE[key] = rule
    return rule


def _exec_nav_action(task, act) -> bool:
    a_type = act.get('type')
    if a_type == 'template':
        return bool(task.appear_then_click(_nav_rule_image(act)))
    if a_type == 'ocr':
        keyword = act.get('keyword') or ''
        roi = act.get('roi') or [0, 58, 1050, 500]
        rule = RuleOcr(roi=tuple(roi), area=tuple(roi), mode='Full', method='Default',
                       keyword=keyword, name=f'nav_ocr_{keyword}')
        rule.score = 0.4
        return bool(task.ocr_appear_click(rule))
    if a_type == 'coords':
        x, y = act.get('xy', [0, 0])
        task.device.click(x=x, y=y, control_name='nav_coords_click')
        return True
    if a_type == 'swipe':
        fx, fy = act.get('from_xy', [0, 0])
        tx, ty = act.get('to_xy', [0, 0])
        task.device.swipe(fx, fy, tx, ty, duration=act.get('duration_ms', 500) / 1000)
        return True
    return False


def _nav_db(*args):
    """容错回写 nav_learned.json；nav_db.py 缺失/失败均静默。"""
    try:
        import subprocess
        from pathlib import Path
        script = Path(__file__).resolve().parents[2] / '.skills' / 'onmyoji-nav' / 'scripts' / 'nav_db.py'
        if script.exists():
            subprocess.run(['python3', str(script), *args], timeout=10,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass


def _nav_edge_action(frm, to, fallback):
    """导航边动作：优先 fast_path 整段重放，再逐边 nav 知识库候选，全 miss 后回退原硬编码 action。"""
    def _run(task) -> bool:
        # 1) fast_path 整段重放（2026-12-05）：任一步失败 → route-fail 并回退逐边逻辑
        replay = _nav_route_replay(frm, to, task)
        if replay is not None:
            route_id, ok = replay
            if ok:
                import time as _t
                _nav_db('route-ok', route_id)
                return True
            _nav_db('route-fail', route_id)
            logger.info(f'nav route replay failed ({route_id}), fallback to per-edge actions')
        # 2) 逐边候选（原逻辑，向后兼容）
        actions = _nav_edges(frm, to)
        for act in actions:
            try:
                if _exec_nav_action(task, act):
                    _nav_db('record', frm, to, '--type', act.get('type'), '--keyword', act.get('keyword') or '',
                            '--file', act.get('file') or '', *(('--roi', ','.join(map(str, act['roi']))) if act.get('roi') else ()),
                            *(('--xy', ','.join(map(str, act['xy']))) if act.get('xy') else ()))
                    return True
            except Exception as e:
                logger.warning(f'nav edge action error ({act.get("type")}): {e}')
        if actions:
            _nav_db('verify', f'{frm}->{to}', '--fail')
        return fallback(task)
    return _run


def apply_gameui_hotfix() -> None:
    global HOTFIX_APPLIED
    if HOTFIX_APPLIED:
        return
    try:
        from tasks.GameUi.assets import GameUiAssets
        e = GameUiAssets.I_MAIN_GOTO_EXPLORATION
        e.roi_front = [232, 100, 56, 92]
        e.roi_back = [100, 58, 800, 380]
        e.threshold = 0.75
        e.file = './tasks/GameUi/page/page_main_goto_exploration.png'
        e.refresh()

        r = GameUiAssets.I_MAIN_GOTO_EXPLORATION_REGRESS
        r.roi_front = [652, 105, 56, 85]
        r.roi_back = [100, 58, 800, 380]
        r.threshold = 0.7
        r.file = './tasks/GameUi/page/page_main_goto_exploration_night.png'
        r.refresh()

        # 运行时替换 page_main -> page_exploration 边动作（nav 知识库优先，模板+OCR 兜底）
        from tasks.GameUi.default_pages import page_main, page_exploration
        page_main.connect(page_exploration, _nav_edge_action('page_main', 'page_exploration', _explore_action),
                          key="page_main->page_exploration")

        # 召唤入口边覆盖：nav 知识库优先，模板 + OCR「召唤」兜底（皮肤轮换通用）
        from tasks.GameUi.default_pages import page_summon
        page_main.connect(page_summon, _nav_edge_action('page_main', 'page_summon', _summon_action),
                          key="page_main->page_summon")


        HOTFIX_APPLIED = True
        logger.info('GameUi exploration-entrance hotfix v2 applied')
    except Exception as e:
        logger.warning(f'GameUi hotfix failed: {e}')
