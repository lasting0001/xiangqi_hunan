"""父进程守护：打包后运行时，父进程一死就自行退出。

背景：PyInstaller 单文件/目录版都是"引导进程 + 真身进程"两段。
GUI 用 TerminateProcess 强杀时只会杀掉引导进程，真身进程还挂着不动的 stdin
管道，于是它和它拉起的 Duffish3 一起变成孤儿。这里顺手做个看门狗：
父进程没了就 os._exit，Job 对象会连带收掉 Duffish3。

只在 frozen（已打包）时启用，源码模式不动，避免误伤调试场景。
"""
import ctypes
import ctypes.wintypes as wt
import os
import sys
import threading

_SYNCHRONIZE = 0x00100000
_WAIT_OBJECT_0 = 0x0
_WAIT_TIMEOUT = 0x102


def _open_wait_handle(pid):
    try:
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.argtypes = [ctypes.c_uint32, wt.BOOL, ctypes.c_uint32]
        k32.OpenProcess.restype = wt.HANDLE
        k32.WaitForSingleObject.argtypes = [wt.HANDLE, ctypes.c_uint32]
        k32.WaitForSingleObject.restype = ctypes.c_uint32
    except OSError:
        return None, None
    h = k32.OpenProcess(_SYNCHRONIZE, False, pid)
    return (k32, h) if h else (None, None)


def start(interval_ms=500):
    """启动看门狗；不适用或父进程本来就已退出时返回 False。"""
    if not getattr(sys, "frozen", False) or not sys.platform.startswith("win"):
        return False
    ppid = os.getppid()
    if ppid <= 0:
        return False
    k32, handle = _open_wait_handle(ppid)
    if not handle:
        return False
    # 父进程在启动瞬间就已经没了（被 launcher 丢下）：不启用，免得把自己杀了
    if k32.WaitForSingleObject(handle, 0) != _WAIT_TIMEOUT:
        return False

    def _watch():
        while True:
            rc = k32.WaitForSingleObject(handle, interval_ms)
            if rc == _WAIT_OBJECT_0:
                # 父进程已死：立刻退出，子进程由 Job 对象连带清理
                os._exit(0)
            if rc not in (_WAIT_TIMEOUT,):
                return

    threading.Thread(target=_watch, name="parent-watchdog", daemon=True).start()
    return True
