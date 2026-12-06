"""UCI / UCCI 双协议引擎外壳。

象棋 GUI（象棋巫师、兵河五四、Arena、弈天…）加载本文件启动的进程，
本进程内部再拉起 Duffish3 取分，用三层策略采样后回 bestmove。

启动：
    python -m xq.uci_engine
或双击 hunan_uci.bat

设计要点：
  * stdout 只允许协议行，任何调试信息走 stderr
  * 所有路径相对包目录解析，不依赖 GUI 的 cwd
  * 任何异常都要退化成一个合法 bestmove，绝不能让 GUI 等死
"""
import json
import math
import random
import sys
import threading
import time
from pathlib import Path

from .board import Board
from .uci import Engine, score_to_cp, ENGINE_CWD, ENGINE_EXE

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"

NAME = "Hunan Sampler"
AUTHOR = "xiangqi_hunan"

# Level -> 桶。3=最强(t1 全国个人赛)，1=最弱(t3 杯赛/快棋)
LEVEL_BUCKET = {3: "t1", 2: "t2", 1: "t3"}

OPTIONS = [
    ("Hash", "spin", 64, 1, 4096),
    ("Threads", "spin", 1, 1, 32),
    ("Depth", "spin", 6, 2, 16),
    ("MultiPV", "spin", 8, 2, 24),
    ("Level", "spin", 2, 1, 3),
    ("Temperature", "spin", 100, 10, 1000),
    ("BookWeight", "spin", -1, -1, 100),
    ("BookEnabled", "check", "true", None, None),
    ("BookFile", "string", "auto", None, None),
    ("Seed", "spin", 0, 0, 999999),
]


def out(line=""):
    sys.stdout.write(line + "\n")
    sys.stdout.flush()


def log(msg):
    sys.stderr.write(msg + "\n")
    sys.stderr.flush()


class Sampler:
    def __init__(self):
        self.params = {}
        self.book = {}
        self.opt = {n: d for n, _, d, _, _ in OPTIONS}
        self.opt["Hash"] = 64
        self.opt["Threads"] = 1
        self.opt["Depth"] = 6
        self.opt["MultiPV"] = 8
        self.opt["Level"] = 2
        self.opt["Temperature"] = 100
        self.opt["BookWeight"] = -1
        self.opt["BookEnabled"] = True
        self.opt["Seed"] = 0
        self.rng = random.Random()
        self.banned = []
        self.board = Board.start()
        self.eng = None
        self._search_thread = None
        self._stop_flag = False
        self._pending = None
        self._load_params()
        self._load_book("auto")
        self._start_engine()

    # ---------- 资源 ----------
    def _load_params(self):
        p = DATA / "params.json"
        if not p.exists():
            log(f"[hunan] 缺少 {p}，请先跑 python -m xq.fit")
            return
        self.params = json.loads(p.read_text(encoding="utf-8"))

    def _load_book(self, path):
        self.book = {}
        if not self.opt.get("BookEnabled", True):
            return
        if path in (None, "", "auto"):
            path = DATA / "book.pkl"
        else:
            path = Path(path)
        if not Path(path).exists():
            log(f"[hunan] 棋谱先验文件不存在: {path}，先验层关闭")
            return
        import pickle
        with open(path, "rb") as f:
            self.book = pickle.load(f)["book"]
        log(f"[hunan] 先验表载入 {len(self.book)} 个局面")

    def _start_engine(self):
        try:
            self.eng = Engine(exe=ENGINE_EXE, cwd=ENGINE_CWD,
                              hash_mb=int(self.opt["Hash"]), threads=int(self.opt["Threads"]),
                              multipv=int(self.opt["MultiPV"]), timeout=60)
        except Exception as e:
            log(f"[hunan] 引擎启动失败: {e}")
            self.eng = None

    def current_params(self):
        b = LEVEL_BUCKET.get(int(self.opt["Level"]), "t2")
        p = self.params.get(b, {"T": 1.0, "w_b": 0.5, "tau": 100.0})
        g = float(self.opt["Temperature"]) / 100.0
        T = p["T"] * g
        w_b = p["w_b"] if int(self.opt["BookWeight"]) < 0 else int(self.opt["BookWeight"]) / 100.0
        tau = p["tau"]
        return b, T, w_b, tau

    # ---------- 协议 ----------
    def cmd_uci(self, proto):
        out(f"id name {NAME}")
        out(f"id author {AUTHOR}")
        for n, t, d, lo, hi in OPTIONS:
            if t == "spin":
                out(f"option name {n} type spin default {d} min {lo} max {hi}")
            else:
                out(f"option name {n} type {t} default {d}")
        out("uciok" if proto == "uci" else "ucciok")

    def cmd_setoption(self, line):
        try:
            body = line.split("setoption", 1)[1]
            name_part, _, val_part = body.partition(" value ")
            name = name_part.replace("name", "", 1).strip()
            val = val_part.strip()
        except Exception:
            return
        if name not in self.opt:
            return
        if name == "BookEnabled":
            self.opt[name] = val.lower() in ("true", "1")
            self._load_book(self.opt.get("BookFile", "auto"))
            return
        if name == "BookFile":
            self.opt[name] = val
            self._load_book(val)
            return
        try:
            self.opt[name] = int(val) if name != "BookEnabled" else val
        except ValueError:
            self.opt[name] = val
        if name == "Hash" and self.eng:
            self.eng.restart_with(hash_mb=int(self.opt["Hash"]))
        if name == "Threads" and self.eng:
            self.eng.restart_with(threads=int(self.opt["Threads"]))
        if name == "Seed":
            self.rng.seed(int(self.opt["Seed"]))

    def cmd_position(self, line):
        body = line.split("position", 1)[1].strip()
        moves = []
        if " moves " in body:
            head, _, tail = body.partition(" moves ")
            moves = tail.split()
        else:
            head = body
        head = head.strip()
        try:
            if head.startswith("startpos"):
                bd = Board.start()
            elif head.startswith("fen"):
                fen = head[3:].strip()
                bd = Board.from_fen(fen if len(fen.split()) >= 2 else fen + " w - - 0 1")
            else:
                bd = Board.start()
            for mv in moves:
                if mv in ("0000", "(none)"):
                    continue
                bd.apply_uci(mv)
            self.board = bd
        except Exception as e:
            log(f"[hunan] position 解析失败: {e} | {line}")
            self.board = Board.start()

    def cmd_banmoves(self, line):
        self.banned = line.split()[1:]

    # ---------- 走子 ----------
    def _sample_move(self, depth):
        bd = self.board
        legal = set(bd.gen_moves())
        if not legal:
            return None, 0, 0
        if not self.eng:
            return sorted(legal)[0], 0, 0
        cands = self.eng.analyse(bd.to_fen(), depth=depth, multipv=int(self.opt["MultiPV"]))
        cands = [c for c in cands if c["move"] in legal and c["move"] not in self.banned]
        if not cands:
            return sorted(legal)[0], 0, 0
        cps = [score_to_cp(c) for c in cands]
        best = max(cps)
        deltas = [min(max(best - c, 0), 1500) for c in cps]
        keep = [i for i, d in enumerate(deltas) if d <= 300] or [0]
        _, T, w_b, tau = self.current_params()
        w_e = 1.0 - w_b
        cnt = self.book.get(bd.hash) if self.book else None
        z = []
        for i in keep:
            if cnt:
                total = sum(cnt.values())
                lb = math.log((cnt.get(_mv_id(cands[i]["move"]), 0) + 1.0) / (total + 1.0 * len(keep)))
                z.append((w_b * lb - (w_e / tau) * deltas[i]) / T)
            else:
                z.append((-(w_e / tau) * deltas[i]) / T)
        m = max(z)
        ex = [math.exp(x - m) for x in z]
        s = sum(ex)
        pr = [e / s for e in ex]
        x = self.rng.random()
        acc, pick = 0.0, len(pr) - 1
        for k, pk in enumerate(pr):
            acc += pk
            if x <= acc:
                pick = k
                break
        chosen = cands[keep[pick]]
        return chosen["move"], chosen["cp"], pr[pick]

    def cmd_go(self, line):
        toks = line.split()[1:]
        depth = int(self.opt["Depth"])
        infinite = False
        i = 0
        while i < len(toks):
            t = toks[i]
            if t == "depth" and i + 1 < len(toks):
                depth = max(2, min(int(toks[i + 1]), 16)); i += 2
            elif t == "movetime" and i + 1 < len(toks):
                i += 2
            elif t in ("wtime", "btime", "winc", "binc", "time", "nodes", "mate", "movestogo"):
                i += 2
            elif t in ("infinite", "ponder"):
                infinite = True; i += 1
            else:
                i += 1

        self._stop_flag = False
        self._pending = None
        if infinite:
            self._search_thread = threading.Thread(
                target=self._run_search, args=(depth, True), daemon=True)
            self._search_thread.start()
        else:
            self._run_search(depth, False)

    def _run_search(self, depth, wait_stop):
        try:
            mv, cp, pr = self._sample_move(depth)
        except Exception as e:
            log(f"[hunan] 搜索异常: {e}")
            legal = sorted(self.board.gen_moves())
            mv, cp, pr = (legal[0] if legal else None), 0, 0.0
        if mv is None:
            self._pending = "0000"
            if not wait_stop:
                out("bestmove 0000")
            return
        out(f"info depth {depth} score cp {cp} pv {mv}")
        b0, T0, wb0, _ = self.current_params()
        out(f"info string bucket={b0} T={T0:.3f} w_b={wb0:.2f} p={pr:.4f}")
        if wait_stop:
            self._pending = mv
            while not self._stop_flag:
                time.sleep(0.01)
            self._pending = None
        out(f"bestmove {mv}")

    def cmd_stop(self):
        self._stop_flag = True
        if self._search_thread:
            self._search_thread.join(timeout=5)
            self._search_thread = None
        self._pending = None

    # ---------- 主循环 ----------
    def loop(self):
        for raw in sys.stdin:
            line = raw.strip()
            if not line:
                continue
            head = line.split()[0]
            if head == "uci":
                self.cmd_uci("uci")
            elif head == "ucci":
                self.cmd_uci("ucci")
            elif head == "isready":
                out("readyok")
            elif head == "ucinewgame":
                self.board = Board.start()
                if self.eng:
                    try:
                        self.eng.newgame()
                    except Exception:
                        self._start_engine()
            elif head == "setoption":
                self.cmd_setoption(line)
            elif head == "position":
                self.cmd_position(line)
            elif head == "banmoves":
                self.cmd_banmoves(line)
            elif head == "go":
                self.cmd_go(line)
            elif head == "stop":
                self.cmd_stop()
            elif head in ("ponderhit", "nobestmove", "debug", "register", "setboard"):
                pass
            elif head == "quit":
                break
            else:
                pass
        if self.eng:
            try:
                self.eng.close()
            except Exception:
                pass


def _mv_id(mv):
    from .board import parse_uci
    f, t = parse_uci(mv)
    return f * 90 + t


def main():
    Sampler().loop()


if __name__ == "__main__":
    main()
