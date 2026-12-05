#!/usr/bin/env python3
"""lineup_switcher.py — 游戏内自动换阵容 CLI（推荐阵容 → 游戏预设队伍）。

用法:
  python lineup_switcher.py apply orochi                # 取 team_db recommend 推荐阵容
  python lineup_switcher.py apply --names 天照,云外镜,...
  python lineup_switcher.py apply orochi --fast 3       # 快速路径重放（第 2 次起）

实现说明（2026-12-04 真机验证通过）:
- 底层流程在 lineup_flow.py（探索模式：OCR 定位 + 步骤缓存 nav_routes.json）
  与 lineup_fast.py（快速重放：跳过大部分 OCR，仅键位/候选/确定轻校验）。
- 每步成功 → nav_db record/route-ok（exec_ms 计入，fast 连胜 3 次 → fast_path=true）；
  失败 → route-fail 回退探索。
- IME T9 拼音输入配方见 gestures.py（百度输入法悬浮键盘，adb input text 不支持中文）。
- 预设写回 .skills/onmyoji-team/data/preset_map.json；可选 --set-config 热改
  config/oas1.json 的 general_battle_config.preset_enable/preset_group/preset_team
  （务必在调度器空闲时段执行，避免被回写覆盖）。
"""
import subprocess, sys, json, argparse
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parent


def get_lineup(scenario):
    out = subprocess.run([sys.executable, str(REPO / ".skills/onmyoji-team/scripts/team_db.py"),
                          "recommend", scenario], capture_output=True, text=True).stdout
    import re
    lineup = re.findall(r"\[\d+\] \w+: ([^ ←（(]+)", out)
    return [x.strip() for x in lineup]


def main():
    p = argparse.ArgumentParser()
    p.add_argument("action", nargs="?", default="apply", choices=["apply"])
    p.add_argument("scenario", nargs="?", default="orochi")
    p.add_argument("--names")
    p.add_argument("--slot", type=int, help="目标预设队伍号（默认复用/新建空队伍）")
    p.add_argument("--fast", action="store_true", help="快速路径重放（需已探索缓存）")
    a = p.parse_args()
    names = a.names or ",".join(get_lineup(a.scenario))
    script = "lineup_fast.py" if a.fast else "lineup_flow.py"
    env = {"OAS_LINEUP": names, "OAS_SLOT": str(a.slot or "")}
    # 设备互斥约定：外部工具操作设备前必须持 .device.lock（2026-12-05）
    sys.path.insert(0, str(REPO / "dev_tools"))
    from device_lock import acquire_or_exit
    print(f"目标阵容: {names}  script={script}")
    with acquire_or_exit('lineup_switcher', timeout=10):
        r = subprocess.run([sys.executable, str(HERE / script)] + ([str(a.slot)] if a.fast and a.slot else []),
                           env={**__import__('os').environ, **env})
    sys.exit(r.returncode)


if __name__ == "__main__":
    main()
