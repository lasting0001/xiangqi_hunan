"""运行日志：GUI 报"引擎未在预期时间内响应"时，靠它定位卡在哪一步。

日志落点（按顺序尝试，第一个写得进去的为准）：
  1. 环境变量 `HUNAN_LOG`
       `HUNAN_LOG=D:\\some\\dir`      → 该目录下 HunanSampler.log
       `HUNAN_LOG=D:\\x\\my.log`      → 指定文件
       `HUNAN_LOG=off`               → 关闭
  2. exe 同级的 `HunanSampler.log`（GUI 用户最容易找到）
  3. `%TEMP%\\HunanSampler.log`

每次运行追加一段 session 头（版本、argv、cwd、冻结状态、路径解析结果），
之后每条输入命令、每条输出、每个初始化阶段都带毫秒时间戳，>2MB 自动轮转。
"""
import os
import sys
import tempfile
import threading
import time
from datetime import datetime
from pathlib import Path

_T0 = time.perf_counter()
_MAX_BYTES = 2 * 1024 * 1024

_lock = threading.Lock()
_fh = None
_path = None
_failed = False


def elapsed_ms():
    return (time.perf_counter() - _T0) * 1000.0


def _candidates():
    spec = (os.environ.get("HUNAN_LOG") or "").strip()
    low = spec.lower()
    if low in ("off", "0", "false", "no", "none"):
        return []
    cands = []
    if spec and low not in ("on", "1", "true", "yes"):
        p = Path(spec)
        if p.suffix.lower() in (".log", ".txt"):
            cands.append(p)
        else:
            cands.append(p / "HunanSampler.log")
    else:
        try:
            from .paths import app_dir
            cands.append(app_dir() / "HunanSampler.log")
        except Exception:                              # noqa: BLE001
            pass
        try:
            cands.append(Path(tempfile.gettempdir()) / "HunanSampler.log")
        except Exception:                              # noqa: BLE001
            pass
    return cands


def _open():
    global _fh, _path, _failed
    if _fh is not None or _failed:
        return _fh
    for cand in _candidates():
        try:
            cand.parent.mkdir(parents=True, exist_ok=True)
            if cand.exists() and cand.stat().st_size > _MAX_BYTES:
                try:
                    cand.replace(cand.with_name(cand.name + ".1"))
                except OSError:
                    pass
            _fh = open(cand, "a", encoding="utf-8", errors="replace", newline="\n")
            _path = cand
            return _fh
        except OSError:
            continue
    _failed = True
    return None


def path():
    _open()
    return _path


def write(msg):
    fh = _open()
    if fh is None:
        return
    stamp = f"[{datetime.now().strftime('%H:%M:%S.%f')[:-3]} +{elapsed_ms():8.0f}ms]"
    try:
        with _lock:
            fh.write(f"{stamp} {msg}\n")
            fh.flush()
    except (OSError, ValueError):
        pass


def session_header(argv=None):
    """写会话分隔头，方便在长日志里按次切分。"""
    try:
        from . import paths
        frozen = paths.is_frozen()
        app = paths.app_dir()
        data = paths.data_dir()
        eng = paths.engine_exe()
    except Exception:                                  # noqa: BLE001
        frozen, app, data, eng = None, None, None, None
    write("=" * 72)
    write(f"session pid={os.getpid()} argv={argv!r}")
    write(f"cwd={os.getcwd()}")
    write(f"frozen={frozen} app_dir={app}")
    write(f"exe={sys.executable} python={sys.version.split()[0]}")
    write(f"data={data}")
    write(f"engine={eng}")
    write(f"env XIANGQI_DATA_DIR={os.environ.get('XIANGQI_DATA_DIR')} "
          f"XIANGQI_ENGINE_EXE={os.environ.get('XIANGQI_ENGINE_EXE')} "
          f"HUNAN_LOG={os.environ.get('HUNAN_LOG')}")
