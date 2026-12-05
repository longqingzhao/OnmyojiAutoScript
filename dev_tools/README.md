### 这三个都是窗口的管理工具

塞进仓库并不是一个很好的选择，现已移出，已链接形式提供，请查阅文档[**模拟器支持**](https://www.onmyojiautoscript.cn/docs/user-manual/emulator-support)

- Spyxx (微软自家的)
- ViewWizard2(简易版本)
- ViewWizard3
## 设备互斥锁（2026-12-05）

`dev_tools/device_lock.py` 提供 `.device.lock`（仓库根，config/ 同级）文件锁（flock）。

**约定**：任何外部工具（扫描器/换阵容/评估等）操作设备前必须持锁；调度器本体是
主要使用者，不强制接锁。锁被占用时等待至多 timeout，超时打印"设备忙"并以 exit 3 退出。

```python
from device_lock import acquire_or_exit
with acquire_or_exit('my_tool', timeout=10):   # 在 dev_tools/ 内运行
    ...
```

已接入：`dev_tools/account_scanner.py`（--config 在线模式）、
`.skills/onmyoji-nav/scripts/lineup_switcher.py`。
