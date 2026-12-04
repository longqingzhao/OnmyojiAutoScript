#!/usr/bin/env bash
# 初始化 redroid 安卓容器：等开机 → 固定 1280x720/240dpi → 截图自检 → 可选安装 APK。
#
# 用法：
#   ./setup-device.sh                 # 只初始化/自检
#   ./setup-device.sh ./onmyoji.apk   # 初始化并安装游戏 APK
#
# 依赖：宿主机（或 OAS 容器内）的 adb。没有 adb 时可改为：
#   docker exec oas-env adb connect 127.0.0.1:5555 && docker exec oas-env ./deploy/linux/setup-device.sh
set -euo pipefail

SERIAL="${SERIAL:-127.0.0.1:5555}"
APK="${1:-}"

echo "[setup] adb connect ${SERIAL}"
adb start-server >/dev/null 2>&1 || true
adb connect "${SERIAL}" >/dev/null 2>&1 || true

echo -n "[setup] waiting for boot_completed"
for _ in $(seq 1 90); do
    ok="$(adb -s "${SERIAL}" shell getprop sys.boot_completed 2>/dev/null | tr -d '\r\n' || true)"
    if [ "${ok}" = "1" ]; then
        echo " ok"
        break
    fi
    echo -n "."
    sleep 2
done

if [ "$(adb -s "${SERIAL}" shell getprop sys.boot_completed 2>/dev/null | tr -d '\r\n' || true)" != "1" ]; then
    echo "[setup] ERROR: device did not finish booting" >&2
    exit 1
fi

# OAS 只认 1280x720（module/device/screenshot.py 的 check_screen_size）
echo "[setup] resolving 1280x720 / 240dpi"
adb -s "${SERIAL}" shell wm size 1280x720 >/dev/null
adb -s "${SERIAL}" shell wm density 240 >/dev/null
adb -s "${SERIAL}" shell settings put system accelerometer_rotation 0 >/dev/null 2>&1 || true
adb -s "${SERIAL}" shell input keyevent 82 >/dev/null 2>&1 || true   # 解锁/唤醒

if [ -n "${APK}" ]; then
    echo "[setup] installing ${APK}"
    adb -s "${SERIAL}" install -r "${APK}"
fi

echo "[setup] screenshot self-check"
TMP_PNG="$(mktemp /tmp/oas-screen-XXXXXX.png)"
adb -s "${SERIAL}" exec-out screencap -p > "${TMP_PNG}"
python3 - "${TMP_PNG}" <<'PY'
import struct, sys
data = open(sys.argv[1], 'rb').read()
w, h = struct.unpack('>II', data[16:24])
print(f"  screenshot: {w}x{h}, {len(data)} bytes")
if (w, h) != (1280, 720):
    print("  WARNING: 需要 1280x720，否则 OAS 会报 'Please set emulator resolution to 1280x720'")
    sys.exit(2)
PY

echo "[setup] done. serial=${SERIAL}"
adb -s "${SERIAL}" shell wm size
adb -s "${SERIAL}" shell wm density
