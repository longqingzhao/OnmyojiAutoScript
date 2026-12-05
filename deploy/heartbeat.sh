#!/usr/bin/env bash
# deploy/heartbeat.sh — OAS 调度器心跳自愈（2026-12-05）
#
# 逻辑：
#   1) log/当天日期_oas1.txt 的 mtime 超过 STALE_SEC 秒无更新：
#        - 进程存在 → kill 后按标准命令重启
#        - 进程不存在 → 直接重启
#   2) 日志有更新（心跳正常）→ 不动
#   3) 每次输出一行状态到 /tmp/oas-heartbeat.log
#
# 安装方式（二选一）：
#
# A. crontab（宿主有 cron 时）：
#    */5 * * * * /home/node/OnmyojiAutoScript/deploy/heartbeat.sh >/dev/null 2>&1
#
# B. dsh 容器内（crontab 可能不可用）用 nohup 循环：
#    nohup bash -c 'while true; do /home/node/OnmyojiAutoScript/deploy/heartbeat.sh; sleep 300; done' \
#      >/dev/null 2>&1 &
#    echo $! > /tmp/oas-heartbeat.pid   # 记下看护进程 pid，便于日后 kill
#
set -u

REPO="/home/node/OnmyojiAutoScript"
PY="/home/node/.dsh/.conda/envs/oas/bin/python"          # oas conda env（含 cv2/zerorpc 等依赖）
LOGDIR="$REPO/log"
HB_LOG="/tmp/oas-heartbeat.log"
STALE_SEC=600          # 10 分钟无日志更新视为僵死
CFG="oas1"             # script.py 内硬编码的 config 名

# 标准重启命令（PATH/环境写死，避免 nohup 环境缺 PATH）
export PATH="/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:$REPO/bin"
export PYTHONUNBUFFERED=1
export ANDROID_ADB_SERVER_ADDRESS="${ANDROID_ADB_SERVER_ADDRESS:-172.18.0.1}"
export ANDROID_ADB_SERVER_PORT="${ANDROID_ADB_SERVER_PORT:-5037}"

today=$(date +%Y-%m-%d)
log_file="$LOGDIR/${today}_${CFG}.txt"
ts="$(date '+%F %T')"

# 找调度器进程：跑 repo 里的 script.py 的 python 进程
PAT="(^|/)python[0-9.]* .*${REPO}/script\.py|(^|/)python[0-9.]* script\.py"
pids="$(pgrep -f "$PAT" 2>/dev/null || true)"

if [ -f "$log_file" ]; then
    mtime=$(stat -c %Y "$log_file" 2>/dev/null || echo 0)
    now=$(date +%s)
    age=$(( now - mtime ))
else
    age=999999
fi

if [ "$age" -le "$STALE_SEC" ]; then
    echo "$ts OK log_age=${age}s pids=[${pids:-none}]" >> "$HB_LOG"
    exit 0
fi

# 日志僵死或缺失 → 需要重启
if [ -n "$pids" ]; then
    echo "$ts STALE log_age=${age}s killing pids=[$pids]" >> "$HB_LOG"
    kill $pids 2>/dev/null
    sleep 5
    # 仍存活则强杀（同样的精确匹配，避免误伤无关进程）
    pids2="$(pgrep -f "$PAT" 2>/dev/null || true)"
    [ -n "$pids2" ] && kill -9 $pids2 2>/dev/null
    sleep 2
else
    echo "$ts DEAD no process, log_age=${age}s" >> "$HB_LOG"
fi

cd "$REPO" || exit 1
nohup "$PY" script.py >> "$LOGDIR/${today}_heartbeat.txt" 2>&1 &
echo "$ts RESTARTED pid=$!" >> "$HB_LOG"
exit 0
