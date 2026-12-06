"""运行时路径解析：源码运行与 PyInstaller 冻结后都能定位 data/ 与引擎二进制。

查找优先级（先命中先用）：
  1. 环境变量
       XIANGQI_DATA_DIR     data 目录（需含 params.json）
       XIANGQI_ENGINE_DIR   引擎目录（需含 *.exe）
       XIANGQI_ENGINE_EXE   引擎可执行文件全路径
  2. exe 同级目录 —— 打包后想换引擎 / 换先验表，直接改这里，不必重新打包
       <exe>/data/、<exe>/引擎/Duffish3/、<exe>/engine/
  3. 打包内置资源（PyInstaller 解包目录 _MEIPASS）
       _MEIPASS/data/、_MEIPASS/engine/
  4. 源码仓库布局（本文件的上两级目录）

约定：打包时引擎与 nnue 一律落到内置的 ASCII 目录 `engine/`，
避免 _MEIPASS 里的中文路径在不同代码页下出问题。
"""
import os
import sys
from pathlib import Path

ENGINE_EXE_NAME = "Duffish3_bmi2.exe"
ENGINE_DIR_NAMES = ("引擎/Duffish3", "引擎", "engine")


def is_frozen():
    return bool(getattr(sys, "frozen", False))


def app_dir():
    """打包后 = exe 所在目录；源码运行 = 仓库根目录。"""
    if is_frozen():
        try:
            return Path(sys.executable).resolve().parent
        except OSError:
            return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


def bundle_dir():
    """PyInstaller 解包目录；源码运行等同 app_dir()。"""
    if is_frozen():
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            return Path(meipass)
    return Path(__file__).resolve().parent.parent


def _iter_candidates(base, names):
    for n in names:
        try:
            yield base / n
        except (OSError, ValueError):
            continue


def _has_params(p):
    try:
        return p.is_dir() and (p / "params.json").exists()
    except OSError:
        return False


def _has_exe(p):
    try:
        if not p.is_dir():
            return False
        for f in p.iterdir():
            if f.suffix.lower() == ".exe":
                return True
    except OSError:
        return False
    return False


def data_dir():
    """data/：含 params.json 的目录；都没有时退回 exe 同级（便于报错提示）。"""
    env = os.environ.get("XIANGQI_DATA_DIR")
    if env and _has_params(Path(env)):
        return Path(env)
    for base in (app_dir(), bundle_dir()):
        for cand in _iter_candidates(base, ("data",)):
            if _has_params(cand):
                return cand
    return app_dir() / "data"


def engine_dir():
    """引擎目录；找不到返回 None。"""
    env = os.environ.get("XIANGQI_ENGINE_DIR")
    if env and _has_exe(Path(env)):
        return Path(env)
    for base in (app_dir(), bundle_dir()):
        for cand in _iter_candidates(base, ENGINE_DIR_NAMES):
            if _has_exe(cand):
                return cand
    return None


def engine_exe():
    """引擎可执行文件；找不到返回 None。"""
    env = os.environ.get("XIANGQI_ENGINE_EXE")
    if env and Path(env).exists():
        return Path(env)
    d = engine_dir()
    if d is None:
        return None
    preferred = d / ENGINE_EXE_NAME
    if preferred.exists():
        return preferred
    alt = d / "Duffish3.exe"
    if alt.exists():
        return alt
    try:
        exes = sorted(d.glob("*.exe"))
    except OSError:
        exes = []
    return exes[0] if exes else None
