# 在 Linux 上用 Docker 跑 OAS（OAS 服务 + Android 容器）

## 结论先说

**可以跑，而且不需要 Windows。** OAS 真正依赖 Windows 的只有三块：

| 模块 | 文件 | Linux 下的情况 |
| --- | --- | --- |
| 模拟器自动启停（注册表/窗口） | `deploy/emulator.py`、`module/device/platform2/platform_windows.py` | 不参与，`PlatformBase.emulator_start()` 是空实现 |
| 窗口句柄截图/控制（`window_background`、`window_message`） | `module/device/handle.py`、`module/device/method/windows_impl.py` | 不参与，截图/控制只能走 ADB 系方案 |
| 旧版 PySide6 界面 | `gui.py` | 不参与，用 `server.py` + OASX/HTTP API |

设备层本身只要求：**ADB 可达 + 分辨率 1280x720**。所以下面这套是成立的：

```
┌────────────────────────── 宿主机（Linux） ──────────────────────────┐
│                                                                     │
│   ┌────────────────────┐   adb tcp:5555    ┌────────────────────┐   │
│   │  oas-android       │◄──────────────────►│  oas-env           │   │
│   │  redroid Android12 │                    │  server.py + adb   │   │
│   │  (游戏 + 账号)      │                    │  :22267            │   │
│   └────────────────────┘                    └────────────────────┘   │
│          │ /data 持久化                            ▲                  │
│          └────────────────────────────────────────┘                  │
│                                                   OASX / 浏览器       │
└─────────────────────────────────────────────────────────────────────┘
```

选 **redroid**（Android 12 容器）而不是 Android 模拟器，原因：
工程文档推荐的 MuMu 12 就是 Android 12 这一代，redroid 用同一代系统，且**不需要 KVM**（容器化 Android，跑在宿主内核上），对云主机更友好。

---

## 一、前置条件（本机已核对）

- 内核支持 **binderfs**（redroid 必需）：
  ```bash
  cat /proc/filesystems | grep binder   # 应有 nodev binder
  ```
  本机（kernel 7.0.0-43-generic）已支持，privileged 容器里 `mount -t binder` 实测可用。
- **不需要 `/dev/kvm`**（redroid 不是模拟器）。若走 `budtmo/docker-android` 那类真模拟器方案才需要。
- 资源建议：≥ 8 核 / 16 GB 内存 / 50 GB 磁盘（游戏本体 + 数据卷约 10 GB）。
- 可选 GPU：`/dev/dri` 直通 + `androidboot.redroid_gpu_mode=host`，否则走 SwiftShader 软件渲染。

## 二、本机实测结论（都已验证过，不是推测）

| 项目 | 结果 |
| --- | --- |
| redroid 12 启动 | ✅ `Up`，`sys.boot_completed=1` |
| `adb connect 127.0.0.1:5555` | ✅ device |
| 显示 | ✅ `wm size` = 1280x720，density 240 |
| 截图 | ✅ `screencap -p` 输出 1280x720 PNG（194 KB） |
| CPU ABI | `x86_64, arm64-v8a, x86, armeabi-v7a, armeabi`，系统带 `libndk_translation.so`（ARM 翻译层） |
| OAS 在 Linux 下 import | ✅ `module.device.device` / `script` / `module.server.app` 全部 OK（python 3.10 + `libgl1` 等） |
| OAS `server.py` 启动 + API | 见下方“验证记录” |

**踩过的坑（已在仓库里修好）**：
1. 根目录 `requirements.txt` 含 `pywin32==306`，Linux 上装不上 → 必须用 `deploy/docker/requirements.txt`。
2. 这份 docker 依赖原先漏了 `frida` / `oas-checkin-biggod`，`uvicorn`/`websockets` 也是旧版本 → 已用 `deploy/docker/requirements_generator.py` 按当前 `requirements.txt` 重新生成。
3. `opencv-python` 会被 `ppocr-onnx` 带进来，Debian slim 缺 `libGL.so.1` → 镜像里卸载它、换 `opencv-python-headless`，并补 `libgl1 libglib2.0-0 libsm6 libxext6`。
4. 容器里没人起 adb server → 新增 `deploy/docker/entrypoint.sh`：先 `adb start-server` + `adb connect`，再起 `server.py`。

## 三、快速开始

```bash
cd deploy/linux

# 1) 起安卓容器（Android 12，1280x720，adb 5555）
docker compose up -d android

# 2) 等开机 + 固定分辨率 + 截图自检（可选：顺手装游戏 APK）
./setup-device.sh
./setup-device.sh /path/to/onmyoji.apk    # 首次装包

# 3) 首次手动登录游戏（必须！容器里没有登录态）
#    先装 scrcpy 看画面：scrcpy -s 127.0.0.1:5555
#    或把 redroid 的 5555 映射到别的机器，用 scrcpy/OASX 远程看

# 4) 起 OAS 服务
docker compose up -d oas
docker logs -f oas-env      # 看到 [Port] 22267 即可

# 5) 用 OASX 或浏览器访问 http://<宿主机IP>:22267
#    配置里填：serial=127.0.0.1:5555 → 启用任务 → 启动
```

第一次启动 OAS 时，它会自动跑一遍截图方案 benchmark，并把选中的 `screenshot_method` 写回 `config/oas1.json`。

## 四、OAS 配置要点（配错一定跑不起来）

| 配置项 | 建议值 | 原因 |
| --- | --- | --- |
| `script.device.serial` | `127.0.0.1:5555` | 代码里 `127.0.0.1:*` / `emulator-*` 走模拟器分支；`auto` 只在只有 1 台设备时可用 |
| `script.device.screenshot_method` | `ADB`（先跑通）→ 再试 `DroidCast` / `scrcpy` | `window_background` 是 Windows 专用，Linux 下为 `None` |
| `script.device.control_method` | `minitouch`（u2 会装 atx-agent）；不行就 `ADB` | `window_message` 是 Windows 专用 |
| 分辨率 | **必须 1280x720** | `module/device/screenshot.py` 的 `check_screen_size()` 不符会直接 `RequestHumanTakeover` |
| `script.device.handle` | 留空 | 窗口句柄方式在 Linux 下不存在 |

## 五、已知限制与风险（务必看）

1. **首次登录必须手动**：容器里没有网易账号体系，装完 APK 要自己登录（扫码/账号），登录态靠 `/data` 卷持久化。OAS 的 `Restart` 任务只能处理“登录页 → 游戏内”这一段。
2. **ARM 翻译**：redroid 的 x86_64 镜像通过 `libndk_translation.so` 跑 arm64 应用，性能会打折；如果能拿到带 `x86_64` native 库的安装包会快很多。
3. **性能**：默认 SwiftShader 软件渲染，1280x720 下的帧率有限；OAS 默认 0.3s/帧截图，可能跟不上。优先接 `/dev/dri`。
4. **风控**：容器/云机特征明显，账号有被检测的风险，自行评估。
5. **Linux 没有自动启停**：容器要先于 OAS 起好，`RestartEmulator` 那套配置在 Linux 无效。
6. **adb server 冲突**：OAS 用 host 网络时，容器内 adb server 和宿主机共用 5037；宿主机上已有 adb server 的话注意别互相 kill。
7. **构建/部署规范**：按仓库要求，OAS 镜像必须由 GitHub Actions 构建并推送到 ACR，部署只从 ACR 拉取；`deploy/linux/docker-compose.yaml` 里的 `build:` 仅用于本地开发验证。

## 六、改动文件清单

- `deploy/docker/Dockerfile`：apt 补 `libgl1 libglib2.0-0 libsm6 libxext6`；改用 `entrypoint.sh`。
- `deploy/docker/entrypoint.sh`（新增）：adb server + connect + 起服务。
- `deploy/docker/requirements.txt`：按当前根 `requirements.txt` 重新生成（去 `pywin32`、opencv 换 headless、补 `frida`/`oas-checkin-biggod`、`uvicorn 0.38.0`、`websockets 13.1`）。
- `deploy/linux/docker-compose.yaml`（新增）：redroid + OAS。
- `deploy/linux/setup-device.sh`（新增）：开机等待、1280x720、截图自检、装 APK。

## 七、备选方案

- **budtmo/docker-android**：真 Android 模拟器（需要 `/dev/kvm`），镜像大、启动慢，但兼容性最好。
- **宿主机/另一台机器跑模拟器**：OAS 容器只 `adb connect <ip>:5555`，需要把模拟器 adb 端口对外开放。
- **真机（USB/WiFi adb）**：最稳、风控风险最低，只是需要一台闲置安卓设备。

## 八、验证记录

```text
$ adb connect 127.0.0.1:5555 && adb devices
127.0.0.1:5555  device

$ adb -s 127.0.0.1:5555 shell getprop sys.boot_completed
1

$ adb -s 127.0.0.1:5555 shell wm size
Physical size: 1280x720

$ adb -s 127.0.0.1:5555 exec-out screencap -p > shot.png   # 1280x720, 194573 bytes

$ python -c "import module.device.device; import script; import module.server.app"
device import OK / script import OK / server import OK

$ python server.py --port 22267
[Host] 0.0.0.0 / [Port] 22267
OAS web service startup done
GET /test        200 "success"
GET /config_list 200 ["oas1"]
GET /script_menu 200 {..任务菜单..}

$ python -c "Device(cfg).screenshot()"   # serial=127.0.0.1:5555
DETECT DEVICE   -> 127.0.0.1:5555
DETECT PACKAGE  -> No onmyoji package found   # 没装游戏，符合预期
```

最后一条说明：**设备层已经在 Linux 容器里跑通到「检测游戏包」这一步**，剩下的只有「装 APK + 登录」这一次性人工操作。

## 九、镜像构建规范（重要）

本仓库要求：**构建/打包/部署必须走 CI**。因此：

1. 镜像由 `.github/workflows/docker-publish.yml` 在 GitHub Actions 中构建并推送到 ACR；
2. 部署机器只 `docker pull` ACR 镜像，`deploy/linux/docker-compose.yaml` 里用 `OAS_IMAGE` 指定 ACR 地址即可：
   ```bash
   OAS_IMAGE=registry.cn-hangzhou.aliyuncs.com/<ns>/oas:latest docker compose up -d oas
   ```
3. 该文件里的 `build:` 段只用于本地开发/验证，不要拿它当部署产物。
