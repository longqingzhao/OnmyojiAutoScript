# 2026-12-05 设备互斥锁：外部工具（扫描器/换阵容/评估）操作设备前必须持锁。
# 与 config/ 同级的 .device.lock 文件 + flock；调度器本体是主要使用者，不强制接锁，
# 约定见 dev_tools/README.md 与 .skills/onmyoji-nav/SKILL.md。
# 用法:
#   from dev_tools.device_lock import device_lock
#   with device_lock(timeout=5):
#       ... 操作设备 ...
# acquire 失败抛 DeviceBusyError（调用方可捕获后打印"设备忙"退出）。
from __future__ import annotations

import fcntl
import os
from contextlib import contextmanager
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
LOCK_FILE = REPO_ROOT / '.device.lock'


class DeviceBusyError(RuntimeError):
    """设备锁被其他进程持有（timeout 内未获取到）。"""


@contextmanager
def device_lock(timeout: float = 10.0, path: os.PathLike | str | None = None):
    """文件锁上下文管理器（flock，阻塞等待至多 timeout 秒）。

    :param timeout: 最多等待秒数；超时抛 DeviceBusyError
    :param path: 锁文件路径，缺省 <repo>/.device.lock
    """
    lock_path = Path(path) if path is not None else LOCK_FILE
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(lock_path), os.O_RDWR | os.O_CREAT, 0o644)
    acquired = False
    try:
        # 轮询非阻塞 flock，避免 SIGALRM 在多线程环境的不确定性
        import time
        deadline = time.monotonic() + max(0.0, timeout)
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                acquired = True
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise DeviceBusyError(
                        f'device busy: lock {lock_path} held by another process '
                        f'(waited {timeout}s)')
                time.sleep(0.2)
        os.ftruncate(fd, 0)
        os.write(fd, f'{os.getpid()}\n'.encode())
        yield fd
    finally:
        if acquired:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
        os.close(fd)


def acquire_or_exit(tool: str = 'tool', timeout: float = 10.0):
    """CLI 入口便捷函数：acquire 失败打印“设备忙”并退出（exit 3）。

    用法: with acquire_or_exit('account_scanner', timeout=5): ...
    注意 DeviceBusyError 在 __enter__ 时才抛出，这里用包装上下文捕获。
    """
    import sys

    @contextmanager
    def _locked():
        try:
            with device_lock(timeout=timeout):
                yield
        except DeviceBusyError as e:
            print(f'[device-lock] 设备忙: {e}', file=sys.stderr)
            raise SystemExit(3)

    return _locked()
