"""把 Hunan Sampler 打包成 Windows exe（UCI / UCCI 双协议）。

用法（在项目根目录）：
    python tools/build_exe.py            # 单文件 + 目录版都打
    python tools/build_exe.py --onefile  # 只打单文件
    python tools/build_exe.py --onedir   # 只打目录版

产物：
    dist/HunanSampler.exe               单文件，约 20 MB，任何 GUI 直接选它
    dist/HunanSampler/HunanSampler.exe  目录版，启动更快，杀软更友好

打包内置（数据 + 第三方引擎 + NNUE），所以目标机器不需要装 Python，
也不需要单独放 引擎/ 和 data/。想换引擎或先验表时，放在 exe 同级目录即可覆盖。
"""
import argparse
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENTRY = ROOT / "hunan_engine.py"
APP_NAME = "HunanSampler"

# (源文件, 打包内目录)。打包内一律用 ASCII 目录名，避免 _MEIPASS 中文路径踩代码页。
DATA_FILES = [
    (ROOT / "data" / "book.pkl", "data"),
    (ROOT / "data" / "params.json", "data"),
    (ROOT / "引擎" / "Duffish3" / "Duffish3_bmi2.exe", "engine"),
    (ROOT / "引擎" / "Duffish3" / "xiangqi-agg20260512.nnue", "engine"),
]

EXCLUDES = ["tkinter", "unittest", "pydoc", "PIL", "numpy", "pandas",
            "matplotlib", "PyInstaller", "setuptools", "pip"]


def check_inputs():
    missing = [str(src) for src, _ in DATA_FILES if not src.exists()]
    if missing:
        print("缺少打包必需文件：")
        for m in missing:
            print("  -", m)
        print("\n引擎二进制与 NNUE 不入库，请先放到 引擎/Duffish3/ 下。")
        return False
    return True


def build(mode):
    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean", "--console",
        f"--{mode}",
        "--name", APP_NAME,
        "--workpath", str(ROOT / "build"),
        "--specpath", str(ROOT / "build"),
        "--distpath", str(ROOT / "dist"),
    ]
    for src, dest in DATA_FILES:
        cmd += ["--add-data", f"{src};{dest}"]
    for mod in EXCLUDES:
        cmd += ["--exclude-module", mod]
    cmd.append(str(ENTRY))

    print(f"\n=== 打包 {mode} ===")
    print(" ".join(cmd))
    r = subprocess.run(cmd, cwd=str(ROOT))
    if r.returncode != 0:
        raise SystemExit(f"PyInstaller 失败（{mode}），返回码 {r.returncode}")


def report(mode):
    if mode == "onefile":
        exe = ROOT / "dist" / f"{APP_NAME}.exe"
    else:
        exe = ROOT / "dist" / APP_NAME / f"{APP_NAME}.exe"
    if not exe.exists():
        raise SystemExit(f"产物不存在: {exe}")
    size = exe.stat().st_size / 1024 / 1024
    print(f"  ✔ {exe}  ({size:.1f} MB)")
    return exe


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--onefile", action="store_true")
    ap.add_argument("--onedir", action="store_true")
    args = ap.parse_args()

    if not check_inputs():
        raise SystemExit(1)

    modes = []
    if args.onefile:
        modes.append("onefile")
    if args.onedir:
        modes.append("onedir")
    if not modes:
        modes = ["onefile", "onedir"]

    for mode in modes:
        build(mode)
        report(mode)

    print("\n完成。测试：python tools/test_engine.py")


if __name__ == "__main__":
    main()
