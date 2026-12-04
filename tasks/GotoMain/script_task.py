# This Python file uses the following encoding: utf-8
# @author runhey
# github https://github.com/runhey

from tasks.GameUi.game_ui import GameUi
from tasks.GameUi.page import page_main
from module.exception import TaskEnd


class ScriptTask(GameUi):

    def run(self) -> None:
        # 2026-12-03 庭院皮肤改版：探索入口模板热修复（详见 tasks/GameUi/hotfix_assets.py）
        # 注意：tasks.GameUi.hotfix_assets 会被调度器进程缓存，必须每次以全新模块加载才能让改动生效
        import importlib.util as _ilu
        _spec = _ilu.spec_from_file_location('_hotfix_assets_fresh', 'tasks/GameUi/hotfix_assets.py')
        _mod = _ilu.module_from_spec(_spec)
        _spec.loader.exec_module(_mod)
        _mod.apply_gameui_hotfix()
        self.goto_page(page_main)
        raise TaskEnd('Goto main end')
