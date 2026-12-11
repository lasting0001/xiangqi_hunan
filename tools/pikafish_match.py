"""HunanSampler vs 天天象棋网页版同源 Pikafish(WASM) 配对赛.

单一变量切片：
  python tools/pikafish_match.py --setup
  python tools/pikafish_match.py smoke
  python tools/pikafish_match.py depth  --pairs 8
  python tools/pikafish_match.py temp   --pairs 8
  python tools/pikafish_match.py all    --pairs 8

固定项：Level=2, MultiPV=8, RepeatBan=0(对齐 computer rule), ThinkRandom=0/0,
        go depth N(无时间预算), 同一开局(startpos), 双色交换, Seed 可复现.
"""
import json
import math
import os
import queue
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from xq.board import Board  # noqa: E402

DATA = ROOT / "data"
ASSETS = DATA / "pikafish"
REPORT = DATA / "strength_report.json"
BASE = "https://image.qqchess.qq.com/QQChessWX/test/assets/res/aiEngine"
FILES = {
    "pikafishMiniWorker.js": BASE + "/pikafishMiniWorker.js",
    "pikafishMiniWasm.bin": BASE + "/pikafishMiniWasm.bin",
    "pikafishMiniNNUE.bin": BASE + "/pikafishMiniNNUE.bin",
}
# 天天象棋网页版 AIUtil.yqc + slider 映射（服务端配置可覆盖，drift 概率可 +1）
SLIDER_DEPTH = {1: 2, 2: 3, 3: 4, 4: 5, 5: 7, 6: 9, 7: 12, 8: 18, 9: 25}
DEPTH_SLIDER = {v: k for k, v in SLIDER_DEPTH.items()}
LADDER = [2, 3, 5, 7]
DEPTH_CELLS = [4, 6, 8, 10]
TEMP_CELLS = [25, 50, 100, 200, 400]


def setup():
    ASSETS.mkdir(parents=True, exist_ok=True)
    for name, url in FILES.items():
        dst = ASSETS / name
        if dst.exists() and dst.stat().st_size > 0:
            print(f"skip {name} ({dst.stat().st_size} bytes)")
            continue
        print(f"fetch {name} ...", flush=True)
        with urllib.request.urlopen(url, timeout=120) as r, open(dst, "wb") as f:
            f.write(r.read())
    src = ASSETS / "pikafishMiniNNUE.bin"
    dst = ASSETS / "pikafish.data"
    if not dst.exists():
        dst.write_bytes(src.read_bytes())
    print("assets:", ASSETS)


class Pipe:
    """行缓冲子进程 + 读取线程，避免 Windows 管道阻塞。"""

    def __init__(self, cmd, cwd=None):
        self.proc = subprocess.Popen(
            cmd, cwd=cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, text=True, bufsize=1,
            encoding="utf-8", errors="replace")
        self.q = queue.Queue()
        self.t = threading.Thread(target=self._reader, daemon=True)
        self.t.start()

    def _reader(self):
        for line in self.proc.stdout:
            self.q.put(line.rstrip("\n\r"))

    def send(self, line):
        self.proc.stdin.write(line + "\n")
        self.proc.stdin.flush()

    def read_until(self, pred, timeout=90):
        end = time.monotonic() + timeout
        while True:
            left = end - time.monotonic()
            if left <= 0:
                raise TimeoutError("no matching line")
            try:
                line = self.q.get(timeout=left)
            except queue.Empty:
                raise TimeoutError("no matching line")
            if pred(line):
                return line

    def close(self):
        try:
            self.proc.stdin.close()
        except Exception:
            pass
        try:
            self.proc.terminate()
            self.proc.wait(timeout=5)
        except Exception:
            pass


class Hunan:
    def __init__(self, exe, depth, temperature):
        self.p = Pipe([str(exe)])
        self.p.send("uci")
        self.p.read_until(lambda l: l.strip() in ("uciok", "ucciok"), 30)
        self.p.send("isready")
        self.p.read_until(lambda l: l.strip() == "readyok", 30)
        opts = {
            "Level": 2, "MultiPV": 8, "Depth": depth,
            "Temperature": temperature, "RepeatBan": 0,
            "ThinkRandomMin": 0, "ThinkRandMax": 0,
        }
        for k, v in opts.items():
            self.p.send(f"setoption name {k} value {v}")
        self.p.send("ucinewgame")

    def go(self, moves, seed, depth):
        self.p.send(f"setoption name Seed value {seed}")
        pos = "position startpos" + (" moves " + " ".join(moves) if moves else "")
        self.p.send(pos)
        self.p.send(f"go depth {depth}")
        line = self.p.read_until(lambda l: l.startswith("bestmove"), 90)
        return line.split()[1]

    def close(self):
        self.p.close()


class Pika:
    """原生 Pikafish（官方 release）UCI 引擎。

    天天象棋网页版用的是 Pikafish dev-20240226 WASM mini 版；其 `position`
    在 WASM 胶水下无法设置局面（已实测），故改用同族官方原生版做棋力标尺。
    版本更新更强，因此同深度结果应视为"档位上界"而非逐分对应。
    """

    def __init__(self, exe=None):
        exe = Path(exe) if exe else ASSETS / "native" / "Pikafish-Windows-x86-64-universal.exe"
        if not exe.exists():
            raise FileNotFoundError(f"missing Pikafish: {exe}; see README of this tool")
        self.p = Pipe([str(exe)], cwd=str(exe.parent))
        self.p.send("uci")
        self.p.read_until(lambda l: l.strip() == "uciok", 30)
        self.p.send("setoption name Threads value 1")
        self.p.send("setoption name Hash value 64")
        self.p.send("isready")
        self.p.read_until(lambda l: l.strip() == "readyok", 30)

    def go(self, moves, depth):
        pos = "position startpos" + (" moves " + " ".join(moves) if moves else "")
        self.p.send(pos)
        self.p.send(f"go depth {depth}")
        line = self.p.read_until(lambda l: l.startswith("bestmove"), 180)
        return line.split()[1]

    def new_game(self):
        self.p.send("ucinewgame")

    def close(self):
        self.p.close()


def play(hunan, pika, depth, temperature, pika_depth, seed, a_red, max_ply=90):
    b = Board.start()
    moves = []
    legal_cache = None
    for ply in range(max_ply):
        legal = b.gen_moves()
        if not legal:
            return ("0-1" if b.side == "r" else "1-0"), "checkmate" if b.in_check() else "stalemate", moves
        if b.is_repetition(3):
            return "1/2", "repetition", moves
        a_turn = (b.side == "r") == a_red
        try:
            mv = hunan.go(moves, seed + ply, depth) if a_turn else pika.go(moves, pika_depth)
        except Exception as e:
            return ("0-1" if a_turn else "1-0"), "error:" + str(e)[:80], moves
        if mv == "0000" or mv not in legal:
            return ("0-1" if a_turn else "1-0"), "illegal:" + str(mv), moves
        moves.append(mv)
        b.apply_uci(mv)
    return "1/2", "max_ply", moves


def score_of(results):
    w = sum(1 for r in results if r == 1.0)
    d = sum(1 for r in results if r == 0.5)
    l = sum(1 for r in results if r == 0.0)
    n = w + d + l
    s = (w + 0.5 * d) / n if n else 0.5
    sc = min(0.995, max(0.005, s))
    e = -400 * math.log10(1 / sc - 1)
    se = math.sqrt(max(0.0, sc * (1 - sc) / n)) * 400 / (math.log(10) * sc * (1 - sc)) if n else 0
    return {"n": n, "w": w, "d": d, "l": l, "score": round(s, 4), "elo": round(e, 1),
            "se_elo": round(1.96 * se, 1)}


def equivalent(rows):
    """按分数穿越 0.5 线性插值求等效 Pikafish 深度/档位。"""
    pts = [(r["pika_depth"], r["stat"]["score"]) for r in rows]
    if all(s > 0.5 for _, s in pts):
        return ">" + str(pts[-1][0])
    if all(s < 0.5 for _, s in pts):
        return "<" + str(pts[0][0])
    for (d1, s1), (d2, s2) in zip(pts, pts[1:]):
        if s1 >= 0.5 >= s2:
            t = (s1 - 0.5) / (s1 - s2) if s1 != s2 else 0
            return round(d1 + t * (d2 - d1), 2)
    return min(pts, key=lambda x: abs(x[1] - 0.5))[0]


def run_sweep(mode, pairs, exe, node, out, pika_exe=None):
    cells = DEPTH_CELLS if mode == "depth" else TEMP_CELLS
    report = {"mode": mode, "pairs_per_cell": pairs, "fixed": {}, "cells": []}
    if mode == "depth":
        report["fixed"] = {"Level": 2, "Temperature": 100, "MultiPV": 8,
                           "RepeatBan": 0, "time_control": "go depth", "colors": "swapped"}
    else:
        report["fixed"] = {"Level": 2, "Depth": 6, "MultiPV": 8,
                           "RepeatBan": 0, "time_control": "go depth", "colors": "swapped"}
    for cell in cells:
        d, t = (cell, 100) if mode == "depth" else (6, cell)
        rows = []
        for pd in LADDER:
            res, reasons = [], {}
            for g in range(pairs):
                seed = 10007 * (cell + 1) + 131 * pd + g
                for a_red in (True, False):
                    # 每盘新建引擎进程：长盘后 UCI 子进程可能僵死，
                    # 重建成本约 0.5s，远低于一盘棋的搜索耗时。
                    hunan, pika = Hunan(exe, d, t), Pika(pika_exe)
                    try:
                        pika.new_game()
                        r, why, moves = play(hunan, pika, d, t, pd, seed, a_red)
                    finally:
                        hunan.close()
                        pika.close()
                    v = 1.0 if (r == "1-0") == a_red else (0.5 if r == "1/2" else 0.0)
                    res.append(v)
                    reasons[why] = reasons.get(why, 0) + 1
            rows.append({"pika_depth": pd, "slider": DEPTH_SLIDER.get(pd),
                         "stat": score_of(res), "reasons": reasons})
            print(f"{mode}={cell:<4} pika d={pd:<3} slider={DEPTH_SLIDER.get(pd)} "
                  f"score={rows[-1]['stat']['score']:.3f} "
                  f"elo={rows[-1]['stat']['elo']:+.0f}±{rows[-1]['stat']['se_elo']:.0f} "
                  f"{reasons}", flush=True)
        eq = equivalent(rows)
        report["cells"].append({"value": cell, "equivalent_depth": eq,
                                "equivalent_slider": next((s for dd, s in SLIDER_DEPTH.items()
                                                           if isinstance(eq, (int, float))
                                                           and abs(dd - eq) < 1.5), None),
                                "rows": rows})
        out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def main():
    args = sys.argv[1:]
    if not args or args[0] == "--setup":
        setup()
        return 0
    mode = args[0]
    pairs = 2
    exe = ROOT / "dist" / "HunanSampler.exe"
    node = "node"
    out = REPORT
    if "--pairs" in args:
        pairs = int(args[args.index("--pairs") + 1])
    if "--exe" in args:
        exe = Path(args[args.index("--exe") + 1])
    if "--out" in args:
        out = Path(args[args.index("--out") + 1])
    if not ASSETS.exists():
        print("missing assets; run --setup first", file=sys.stderr)
        return 2
    pika_exe = args[args.index("--pika-exe") + 1] if "--pika-exe" in args else None
    if mode == "smoke":
        pairs = 1
        report = run_sweep("depth", pairs, exe, node, out, pika_exe)
    elif mode in ("depth", "temp", "all"):
        if mode == "all":
            r1 = run_sweep("depth", pairs, exe, node, out, pika_exe)
            r2 = run_sweep("temp", pairs, exe, node, Path(str(out).replace(".json", "_temp.json")), pika_exe)
            report = {"depth": r1, "temp": r2}
        else:
            report = run_sweep(mode, pairs, exe, node, out, pika_exe)
    else:
        print("unknown mode", mode, file=sys.stderr)
        return 2
    print("\n" + json.dumps(report, ensure_ascii=False, indent=2)[:4000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
