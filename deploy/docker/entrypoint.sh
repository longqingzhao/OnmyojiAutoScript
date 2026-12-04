#!/usr/bin/env bash
# OAS 容器入口：先准备 adb server 并连上 Android 设备，再启动 web 服务。
#
# 环境变量：
#   OAS_ADB_SERIAL  设备 serial，如 127.0.0.1:5555（redroid / 模拟器 / 真机都行）
#   OAS_WEB_HOST    web 服务监听地址，默认 0.0.0.0
#   OAS_WEB_PORT    web 服务端口，默认取 config/deploy.yaml 的 WebuiPort（22267）
set -euo pipefail

# 镜像 WORKDIR 是 /app/OnmyojiAutoScript，仓库代码以 volume 挂到这里
if [ -d /app/OnmyojiAutoScript ]; then
    cd /app/OnmyojiAutoScript
fi

if ! command -v adb >/dev/null 2>&1; then
    echo "[entrypoint] adb not found, skip adb server setup"
else
    adb start-server >/dev/null 2>&1 || true
    if [ -n "${OAS_ADB_SERIAL:-}" ]; then
        echo "[entrypoint] connecting adb device: ${OAS_ADB_SERIAL}"
        for _ in $(seq 1 30); do
            adb connect "${OAS_ADB_SERIAL}" >/dev/null 2>&1 || true
            if adb devices | awk '{print $1}' | grep -qx "${OAS_ADB_SERIAL}"; then
                break
            fi
            sleep 2
        done
        adb devices
    fi
fi

exec python server.py \
    --host "${OAS_WEB_HOST:-0.0.0.0}" \
    --port "${OAS_WEB_PORT:-22267}"
