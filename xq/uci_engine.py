"""UCI / UCCI 双协议引擎外壳。

象棋 GUI（象棋巫师、兵河五四、Arena、弈天…）加载本文件启动的进程，
本进程内部再拉起 Duffish3 取分，用三层策略采样后回 bestmove。

启动：
    python -m xq.uci_engine
或双击 hunan_uci.bat
或直接加载打包后的 HunanSampler.exe（dist/ 下）

设计要点：
  * stdout 只允许协议行，任何调试信息走 stderr
  * 所有路径相对 exe/包目录解析，不依赖 GUI 的 cwd
  * 任何异常都要退化成一个合法 bestmove，绝不能让 GUI 等死
"""
import json
import math
import os
import random
import sys
import threading
import time
from pathlib import Path

from . import paths as _paths
from . import uilog
from .board import Board, FILES, RED
from .uci import Engine, score_to_cp, ENGINE_CWD, ENGINE_EXE

ROOT = _paths.app_dir()
DATA = _paths.data_dir()

NAME = "Hunan Sampler"
VERSION = "1.5"
AUTHOR = "xiangqi_hunan"

# 握手必须在 GUI 的超时窗口内回，所以重活（载先验表、拉引擎、加载 NNUE）
# 全部丢到后台线程；这里只保留可静态回答的选项表。
HANDSHAKE_DEADLINE_MS = 500
# isready 最多为初始化等这么久；超过就先回 readyok（首步会慢一点，但不至于让 GUI 判死）
READY_WAIT_MS = 1500

# ---------- 时间控制 ----------
# 耗时结构：搜索只负责"按 Depth 出分"（固定工作量），不负责控制节奏。
# 所以时间预算要分两步花：
#   A 兜底 —— 预算太小就压低 Depth，保证不超时（宁可变弱，不可超时判负）
#   B 补齐 —— 出分之后补一段停顿，保证不会 10ms 落子（人不会那么快）
# 两步都只在 GUI 真的给了时间预算时启用；go depth N / infinite / ponder 一律不介入。
MIN_DEPTH = 4              # A 允许降到的最低深度，再低 Δcp 就没意义了
BUDGET_SAFETY = 0.9        # 只拿 90% 预算出分，剩下 10% 留给 IPC 与采样开销
# B 的目标时长 = 棋软给的预算 + [ThinkRandomMin, ThinkRandMax] 的随机抖动，
# 再夹进这个区间。抖动可为负（提前落子）也可为正（故意想久一点）；
# 夹紧是为了兜住"预算 0"和"预算十分钟"这两种极端，别真等成 0 或等成小时。
THINK_MIN_MS = 100
THINK_MAX_MS = 30000
# Depth -> 单步耗时上界（ms，MultiPV=8）。运行时用实测值做 EMA 修正，
# 所以换机器、换局面类型都会自动收敛，不需要重标。
DEPTH_COST_MS = {2: 1, 3: 3, 4: 6, 5: 10, 6: 20, 7: 45, 8: 100,
                 9: 200, 10: 400, 11: 800, 12: 1600, 13: 3200,
                 14: 6400, 15: 12800, 16: 25600}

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
    # 重复禁令：禁止走成同一局面的第 N 次出现，0 = 关闭。
    # 默认 3 是"三次重复"，比天天象棋的 5 次更严一点，想要贴平台就调到 5。
    ("RepeatBan", "spin", 3, 0, 20),
    ("ThinkRandomMin", "spin", 0, -30000, 30000),
    ("ThinkRandMax", "spin", 0, -30000, 30000),
    ("Seed", "spin", 0, 0, 999999),
]

_OPT_CANON = {n.lower(): n for n, _, _, _, _ in OPTIONS}


def setup_stdio():
    """输出统一走 UTF-8 + Replace，绝不因为编码问题崩掉。

    输入不像输出那样能一刀切：命令本身是 ASCII，但 `BookFile` 这类选项值可能是
    中文路径，国产 GUI 有的按 GBK 发、有的按 UTF-8 发。所以 stdin 不在这里改编码，
    交给 input_lines() 逐行嗅探。
    """
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name, None)
        if stream is None:
            try:
                setattr(sys, name, open(os.devnull, "w"))
            except OSError:
                pass
            continue
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError, OSError):
            pass
    if getattr(sys, "stdin", None) is None:
        try:
            sys.stdin = open(os.devnull, "r")
        except OSError:
            pass


def input_lines():
    """逐行读命令：先按 UTF-8 解，失败退到本机 ANSI（中文 Windows 是 GBK）。"""
    stream = sys.stdin
    buf = getattr(stream, "buffer", None)
    if buf is None:
        for line in stream:
            yield line
        return
    for raw in buf:
        try:
            yield raw.decode("utf-8")
        except UnicodeDecodeError:
            try:
                yield raw.decode("mbcs", errors="replace")
            except LookupError:
                yield raw.decode("latin-1", errors="replace")


def out(line=""):
    try:
        sys.stdout.write(line + "\n")
        sys.stdout.flush()
    except (BrokenPipeError, ValueError, OSError):
        # GUI 已经关掉管道，直接安静退出（子进程由 Job 对象连带清理）
        uilog.write("stdout 管道已断，退出")
        os._exit(0)
    uilog.write(f"<< {line}")


def log(msg):
    try:
        sys.stderr.write(msg + "\n")
        sys.stderr.flush()
    except (BrokenPipeError, ValueError, OSError):
        pass
    uilog.write(f"!! {msg}")


def _is_move(mv):
    return (len(mv) == 4 and mv[0] in FILES and mv[2] in FILES
            and mv[1].isdigit() and mv[3].isdigit())


def _ms(t0):
    return (time.perf_counter() - t0) * 1000.0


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
        self.opt["RepeatBan"] = 3
        self.opt["ThinkRandomMin"] = 0
        self.opt["ThinkRandMax"] = 0
        self.opt["Seed"] = 0
        self.rng = random.Random()
        # 停顿用独立的随机流：否则补齐会消耗采样流，让 Seed 的可复现性
        # 变成"依赖 GUI 有没有给时间参数"，这不该发生。
        self.pad_rng = random.Random()
        self._cost = dict(DEPTH_COST_MS)
        self.banned = []
        self.board = Board.start()
        # 上一步 bestmove 走完之后的局面。GUI 只发当前 FEN 时，靠它把
        # "对面刚走的那一步"反推出来，历史才不会断。
        self._after_my = None
        self.eng = None
        self._eng_lock = threading.Lock()
        self._ready = threading.Event()
        self._search_thread = None
        self._stop_flag = True
        self._cancel = threading.Event()
        self._pending = None
        self._gen = 0
        self._opt_dirty = False

    # ---------- 初始化（后台线程，握手不等它） ----------
    def start_init(self):
        """重活放后台：GUI 发 ucci 时立刻能拿到 ucciok，不会判"未响应"。"""
        threading.Thread(target=self._init_heavy, name="init", daemon=True).start()

    def _init_heavy(self):
        t_all = time.perf_counter()
        try:
            t = time.perf_counter()
            self._load_params()
            uilog.write(f"init 参数 {_ms(t):.0f}ms")
            t = time.perf_counter()
            self._load_book("auto")
            uilog.write(f"init 先验表 {_ms(t):.0f}ms（{len(self.book)} 局面）")
            t = time.perf_counter()
            self._start_engine()
            uilog.write(f"init 引擎 {_ms(t):.0f}ms")
            self._sync_engine_options()
        except Exception as e:
            uilog.write(f"init 异常 {e!r}")
            log(f"[hunan] 初始化异常: {e!r}")
        finally:
            self._ready.set()
            uilog.write(f"init 完成 total={_ms(t_all):.0f}ms")
            log(f"[hunan] 初始化完成 {_ms(t_all):.0f}ms")

    def _sync_engine_options(self):
        """初始化期间 GUI 可能已经改过 Hash/Threads，这里补一次重启。"""
        eng = self.eng
        if eng is None:
            return
        try:
            want_hash, want_threads = int(self.opt["Hash"]), int(self.opt["Threads"])
            if want_hash != eng.hash_mb or want_threads != eng.threads:
                uilog.write(f"init 后补重启引擎 Hash={want_hash} Threads={want_threads}")
                eng.restart_with(hash_mb=want_hash, threads=want_threads)
        except Exception as e:
            log(f"[hunan] 引擎重启失败: {e}")

    def ensure_ready(self, timeout=120.0, quiet=False):
        if self._ready.is_set():
            return True
        t = time.perf_counter()
        ok = self._ready.wait(timeout)
        uilog.write(f"等待初始化 {_ms(t):.0f}ms ok={ok}")
        if not ok and not quiet:
            log("[hunan] 初始化超时，退化成合法随机着")
        return ok

    def cmd_isready(self):
        t = time.perf_counter()
        ok = self.ensure_ready(timeout=READY_WAIT_MS / 1000.0, quiet=True)
        out("readyok")
        waited = _ms(t)
        if not ok:
            uilog.write(f"isready 等满 {READY_WAIT_MS}ms 仍未就绪，先回 readyok")
            log(f"[hunan] isready 等满 {READY_WAIT_MS}ms 仍未就绪，后续首步会慢")
        elif waited > 300:
            uilog.write(f"isready 因初始化等待 {waited:.0f}ms")
            log(f"[hunan] isready 等待初始化 {waited:.0f}ms")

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
            log(f"[hunan] 引擎 {ENGINE_EXE}")
            t = time.perf_counter()
            eng = Engine(exe=ENGINE_EXE, cwd=ENGINE_CWD,
                         hash_mb=int(self.opt["Hash"]), threads=int(self.opt["Threads"]),
                         multipv=int(self.opt["MultiPV"]), timeout=60)
            with self._eng_lock:
                self.eng = eng
            uilog.write(f"引擎就绪 {_ms(t):.0f}ms")
        except Exception as e:
            log(f"[hunan] 引擎启动失败: {e}（只能下合法但很弱的随机着）")
            with self._eng_lock:
                self.eng = None

    def current_params(self):
        b = LEVEL_BUCKET.get(int(self.opt["Level"]), "t2")
        p = self.params.get(b, {"T": 1.0, "w_b": 0.5, "tau": 100.0})
        g = float(self.opt["Temperature"]) / 100.0
        T = p["T"] * g
        w_b = p["w_b"] if int(self.opt["BookWeight"]) < 0 else int(self.opt["BookWeight"]) / 100.0
        tau = p["tau"]
        return b, T, w_b, tau

    # ---------- 时间控制 ----------
    def _est_ms(self, depth, mpv=None):
        """按标定表估算某深度要花多久。MultiPV 近似线性放大节点量。"""
        base = self._cost.get(int(depth))
        if base is None:
            base = DEPTH_COST_MS[max(DEPTH_COST_MS)]
        m = max(1.0, (int(mpv or self.opt["MultiPV"]) / 8.0))
        return base * m

    def _note_cost(self, depth, ms):
        """把实测耗时回灌进标定表（非对称 EMA：涨得快、落得慢）。

        时间预算是硬约束，估算宁可偏高——偏低的代价是超时判负，偏高的代价
        只是白白降一层深度。换机器/换局面风格靠它自动收敛。
        """
        d = int(depth)
        ms = min(60000.0, max(0.5, float(ms)))
        old = self._cost.get(d)
        if old is None:
            self._cost[d] = ms
            return
        w = 0.40 if ms > old else 0.20
        self._cost[d] = min(60000.0, max(0.5, old + w * (ms - old)))

    def _move_budget(self, times):
        """把 go 的时间参数折算成"这一步最多能花多少 ms"。None = 不做时间控制。"""
        if not times:
            return None
        if "movetime" in times:
            return max(1, times["movetime"])
        if "time" in times:
            # UCCI：go time <ms> 就是本步可用时间
            return max(1, times["time"])
        red = self.board.side == RED
        remain = times.get("wtime" if red else "btime")
        if remain is None:
            return None
        if remain <= 0:
            return 1                       # 读秒读光了：立刻回，别拖
        inc = max(0, times.get("winc" if red else "binc", 0) or 0)
        mtg = times.get("movestogo", 0) or 0
        if mtg <= 0:
            mtg = 30 if remain > 20000 else 20     # 包干制：按 30/20 步均分
        budget = remain / float(mtg) + 0.7 * inc
        # 硬上限：任何时候都不许吃掉超过两成的钟，快棋更保守
        budget = min(budget, remain * (0.20 if remain > 5000 else 0.12))
        return max(5, int(budget))

    def _depth_for_budget(self, want, budget):
        """A 兜底：估出来会超预算就一路压低深度。"""
        lim = budget * BUDGET_SAFETY
        mpv = max(2, int(self.opt["MultiPV"]))
        d = int(want)
        while d > MIN_DEPTH and self._est_ms(d, mpv) > lim:
            d -= 1
        return d

    def _pad_target(self, budget):
        """B 补齐：这一步"看起来思考"多久。None = 不补（棋软没给时间）。

        目标 = 棋软给的预算 + [ThinkRandomMin, ThinkRandMax] 里抽一个抖动，
        再夹进 [THINK_MIN_MS, THINK_MAX_MS]。两个参数默认都是 0，也就是
        "预算多少就补多少"；把 Min 调负就是提前落子，把 Max 调正就是想久一点。
        """
        if budget is None:
            return None
        lo = int(self.opt.get("ThinkRandomMin") or 0)
        hi = int(self.opt.get("ThinkRandMax") or 0)
        if lo > hi:                      # 填反了也认，按区间处理
            lo, hi = hi, lo
        t = budget + self.pad_rng.randint(lo, hi)
        return float(min(max(t, THINK_MIN_MS), THINK_MAX_MS))

    def _pad_until(self, t0, target_ms):
        """补停顿，期间随时响应 stop / position（它们会置 _stop_flag）。"""
        while not self._stop_flag:
            left = target_ms - _ms(t0)
            if left <= 0:
                return
            time.sleep(min(left, 5.0) / 1000.0)

    # ---------- 协议 ----------
    def cmd_uci(self, proto):
        out(f"id name {NAME} {VERSION}")
        out(f"id author {AUTHOR}")
        for n, t, d, lo, hi in OPTIONS:
            if t == "spin":
                out(f"option name {n} type spin default {d} min {lo} max {hi}")
            else:
                out(f"option name {n} type {t} default {d}")
        out("uciok" if proto == "uci" else "ucciok")
        uilog.write(f"握手 {proto} 回复于 {uilog.elapsed_ms():.0f}ms"
                    f"（阈值 {HANDSHAKE_DEADLINE_MS}ms）")
        if uilog.elapsed_ms() > HANDSHAKE_DEADLINE_MS:
            log(f"[hunan] 握手耗时 {uilog.elapsed_ms():.0f}ms，"
                f"若 GUI 判超时请改用目录版（见 UCI使用说明.md §1）")

    def cmd_setoption(self, line):
        try:
            body = line.split("setoption", 1)[1].strip()
        except IndexError:
            return
        # 三种写法都要吃下：`setoption name Hash value 128` /
        # `setoption name Hash 128` / `setoption hash 128`
        if " value " in body:
            name_part, _, val = body.partition(" value ")
        else:
            toks = body.split()
            if toks and toks[0].lower() == "name":
                toks = toks[1:]
            if not toks:
                return
            name_part, val = toks[0], " ".join(toks[1:])
        name = name_part.replace("name", "", 1).strip()
        # 有的 GUI 会把选项名写成小写（hash / depth），统一按规范名匹配
        name = _OPT_CANON.get(name.lower())
        if name is None:
            log(f"[hunan] 未知选项，忽略: {line}")
            return
        val = val.strip()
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
        if name in ("Hash", "Threads"):
            self._apply_engine_options()
        if name == "Seed":
            self.rng.seed(int(self.opt["Seed"]))
            self.pad_rng.seed(int(self.opt["Seed"]) ^ 0x5EED5EED)

    def _apply_engine_options(self, force=False):
        """Hash/Threads 改动需要重拉引擎；初始化未完成时交给 _sync_engine_options 收尾。"""
        with self._eng_lock:
            eng = self.eng
        if eng is None:
            return
        t = self._search_thread
        if not force and t and t.is_alive():
            # 正在搜索时重拉引擎会把这一步打飞，推到下一步棋之前再做
            self._opt_dirty = True
            uilog.write("引擎参数变更推迟到下一步棋之前应用")
            return
        try:
            eng.restart_with(hash_mb=int(self.opt["Hash"]), threads=int(self.opt["Threads"]))
            self._opt_dirty = False
            uilog.write(f"引擎重启 Hash={self.opt['Hash']} Threads={self.opt['Threads']}")
        except Exception as e:
            log(f"[hunan] 引擎重启失败: {e}")
            self._start_engine()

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
                if len(fen.split()) < 2:
                    fen = (fen + " w - - 0 1").strip()
                bd = Board.from_fen(fen)
            elif head.count("/") == 9:
                # 少数 UCCI 软件直接扔 FEN 不给 fen 关键字
                bd = Board.from_fen(head)
            else:
                bd = Board.start()
        except Exception as e:
            log(f"[hunan] position 解析失败: {e} | {line}")
            bd = Board.start()
        for mv in moves:
            mv = mv.strip().lower()
            if mv in ("0000", "(none)", "none", "null", "--"):
                continue
            if not _is_move(mv):
                log(f"[hunan] 跳过无法识别的着法: {mv}")
                continue
            try:
                bd.apply_uci(mv)
            except Exception as e:
                # 后续着法依赖这一步，继续执行只会越来越偏，到此为止
                log(f"[hunan] 着法 {mv} 无法执行（{e}），其后着法一并放弃")
                break
        bd.history = self._merge_history(bd)
        self.board = bd

    # ---------- 历史重建 ----------
    def _merge_history(self, bd):
        """把新局面的 hash 链接到已知历史上，尽量不丢重复计数。

        GUI 发 position 有四种常见形态，这里都能接住：
          ① startpos + 全量 moves  -> 从根重建（命中 idx=0）
          ② fen + 增量 moves       -> 从该 fen 续接
          ③ 只发当前 fen           -> 反推对面刚走的那一步（_after_my 一层推断）
          ④ 悔棋 / 换局            -> 回退截断，或彻底重置
        """
        old = self.board.history if self.board else []
        new = bd.history
        if not old or not new:
            return new
        # ①/②/④：新链的起点在我们已知历史里，就从那里接上（取最后一次出现，
        # 这样"同一局面重复出现后再往前推"也能落到正确位置）
        for i in range(len(old) - 1, -1, -1):
            if old[i] == new[0]:
                return old[:i] + new
        # ③ 只给了当前局面：反推一步
        if len(new) == 1:
            for src in (self._after_my, self.board):
                if src is None:
                    continue
                if self._infer_move(src, new[0]) is not None:
                    return old + [new[0]]
        # 未知跳转（导入棋谱 / 换了对手）：只能重置
        uilog.write(f"历史无法续接（旧 {len(old)} 步），重置为 {len(new)} 步")
        return new

    @staticmethod
    def _infer_move(bd, target_hash):
        """在 bd 的所有合法着里，找出走完 hash 等于 target_hash 的那一步。"""
        try:
            for mv in bd.gen_moves():
                b = bd.copy()
                b.apply_uci(mv)
                if b.hash == target_hash:
                    return mv
        except Exception:
            return None
        return None

    def _repeat_ban(self, bd, mv, n):
        """走 mv 之后该局面是第几次出现；达到 n 次即触犯重复禁令。"""
        if n <= 0:
            return False
        try:
            b = bd.copy()
            b.apply_uci(mv)
            return bd.history.count(b.hash) + 1 >= n
        except Exception:
            return False

    def cmd_banmoves(self, line):
        self.banned = [m.lower() for m in line.split()[1:] if _is_move(m.lower())]

    # ---------- 走子 ----------
    def _apply_repeat_ban(self, bd, cands, legal, depth, cancel=None):
        """重复禁令：把"走成第 N 次重复"的候选剔掉。

        首选被禁时不做"取第二名"——那样等于让引擎带着错误计划往下走，
        而是用 searchmoves 在"合法且不重复"的集合里重搜一次，让它真的重新规划。
        若全部候选都被禁，则允许违规（平台这时候也没得变）。
        """
        n = int(self.opt.get("RepeatBan") or 0)
        if n <= 0 or not cands:
            return cands
        hit = [c["move"] for c in cands if self._repeat_ban(bd, c["move"], n)]
        if not hit:
            return cands
        if cands[0]["move"] not in hit:
            # 首选没犯规，只把犯规的候选摘掉即可
            rest = [c for c in cands if c["move"] not in hit]
            uilog.write(f"重复禁令 N={n}：摘掉 {len(hit)} 个候选 {hit[:4]}")
            return rest or cands
        allow = [m for m in sorted(legal)
                 if m not in self.banned and not self._repeat_ban(bd, m, n)]
        if not allow:
            uilog.write(f"重复禁令 N={n}：无合法变着，按原候选走")
            return cands
        uilog.write(f"重复禁令 N={n}：首选 {cands[0]['move']} 被禁，"
                    f"在 {len(allow)} 个合法着里重搜")
        t2 = time.perf_counter()
        try:
            more = self.eng.analyse(bd.to_fen(), depth=depth,
                                    multipv=max(2, min(len(allow), int(self.opt["MultiPV"]))),
                                    cancel=cancel, searchmoves=allow)
        except Exception as e:
            uilog.write(f"重搜失败 {e!r}，退化为摘候选")
            return [c for c in cands if c["move"] not in hit] or cands
        self._note_cost(depth, _ms(t2))
        ok = set(allow)
        more = [c for c in more if c["move"] in ok]
        if more:
            return more
        return [c for c in cands if c["move"] not in hit] or cands

    def _sample_move(self, depth, cancel=None):
        """返回 (move, cp, mate, p)。mate 为 None 表示普通分。"""
        self.ensure_ready()
        bd = self.board
        legal = set(bd.gen_moves())
        if not legal:
            return None, 0, None, 0.0
        fallback = sorted(legal)
        if not self.eng:
            return self.rng.choice(fallback), 0, None, 0.0
        t_eng = time.perf_counter()
        cands = self.eng.analyse(bd.to_fen(), depth=depth,
                                 multipv=int(self.opt["MultiPV"]), cancel=cancel)
        # 被 stop 打断的搜索只跑了一半深度，用它回灌会低估真实耗时，不能采信
        if cancel is None or not cancel.is_set():
            self._note_cost(depth, _ms(t_eng))
        cands = [c for c in cands if c["move"] in legal and c["move"] not in self.banned]
        if not cands:
            return self.rng.choice(fallback), 0, None, 0.0
        cands = self._apply_repeat_ban(bd, cands, legal, depth, cancel)
        if not cands:
            return self.rng.choice(fallback), 0, None, 0.0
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
        return chosen["move"], chosen.get("cp"), chosen.get("mate"), pr[pick]

    def cmd_go(self, line):
        # 预算从"收到 go"开始算，而不是从工作线程起来算：中间的引擎重启、
        # 在途搜索回收都真实占用 GUI 的钟，不能让它们躲在预算之外。
        t_go = time.perf_counter()
        toks = line.split()[1:]
        depth = int(self.opt["Depth"])
        wait_mode = None     # None = 算完立刻回；infinite/ponder = 压住等 stop/ponderhit
        times = {}
        explicit_depth = False
        i = 0
        while i < len(toks):
            t = toks[i]
            if t == "depth" and i + 1 < len(toks):
                try:
                    depth = max(2, min(int(toks[i + 1]), 16))
                    explicit_depth = True
                except ValueError:
                    pass
                i += 2
            elif t in ("infinite", "ponder"):
                wait_mode = t
                i += 1
            elif t in ("movetime", "wtime", "btime", "winc", "binc",
                       "time", "nodes", "mate", "movestogo"):
                if i + 1 < len(toks):
                    try:
                        times[t] = int(float(toks[i + 1]))
                    except ValueError:
                        pass
                i += 2
            else:
                i += 1

        # 只有 GUI 真的给了时间预算才接管；`go depth N` 是显式要固定深度，
        # infinite / ponder 是"算到被叫停"，三者都不该被时间控制改写。
        budget = None if (explicit_depth or wait_mode) else self._move_budget(times)
        if budget is not None:
            fit = self._depth_for_budget(depth, budget)
            if fit < depth:
                uilog.write(f"预算 {budget}ms 装不下 depth {depth}"
                            f"（估 {self._est_ms(depth):.0f}ms），降到 {fit}")
                depth = fit
        target = self._pad_target(budget)

        self._halt_search()
        if self._opt_dirty:
            self._apply_engine_options(force=True)
        self._stop_flag = False
        self._cancel = threading.Event()
        self._pending = None
        gen = self._gen
        # 搜索一律丢到工作线程：主循环继续读命令，stop / position 才能即时生效，
        # 否则深度调高后 GUI 发 stop 也要等整段搜索算完，容易被判超时
        self._search_thread = threading.Thread(
            target=self._run_search, args=(depth, wait_mode, gen, target, budget, t_go),
            daemon=True, name="search")
        uilog.write(f"go depth={depth} wait={wait_mode} gen={gen} "
                    f"budget={budget} target={'%.0f' % target if target else '-'}")
        self._search_thread.start()

    def _halt_search(self):
        """让在途搜索作废并收干净，避免两路搜索交叉吐 bestmove。"""
        self._gen += 1
        self._stop_flag = True
        self._cancel.set()
        t = self._search_thread
        if t and t.is_alive():
            t.join(timeout=10)
        self._search_thread = None

    def _run_search(self, depth, wait_mode, gen, target=None, budget=None, t0=None):
        t0 = t0 or time.perf_counter()
        bd0 = self.board          # 记住本次搜索的局面，历史长度和续接都以它为准
        try:
            mv, cp, mate, pr = self._sample_move(depth, self._cancel)
        except Exception as e:
            uilog.write(f"搜索异常 {e!r}")
            log(f"[hunan] 搜索异常: {e}")
            legal = sorted(self.board.gen_moves())
            mv, cp, mate, pr = (legal[0] if legal else None), 0, None, 0.0
        if gen != self._gen:
            uilog.write(f"搜索 gen={gen} 结果作废（当前 gen={self._gen}）")
            return
        if mv is None:
            # 被将死/困毙：不管 GUI 发的是 go 还是 go infinite，都必须立刻回，
            # 否则 GUI 会一直等 bestmove 卡死
            self._after_my = None
            out("bestmove 0000")
            return
        # UCI 只认 score cp <int> 或 score mate <int>，必须分开写，
        # 否则会出现 "score cp None" 这种让 GUI 解析失败的脏行
        if mate is not None:
            out(f"info depth {depth} score mate {int(mate)} pv {mv}")
        else:
            out(f"info depth {depth} score cp {int(cp or 0)} pv {mv}")
        b0, T0, wb0, _ = self.current_params()
        # budget/target 也打出来：GUI 日志里能直接看到这一步"应该"花多久，
        # 排查超时不用再翻 HunanSampler.log。
        out(f"info string bucket={b0} T={T0:.3f} w_b={wb0:.2f} p={pr:.4f}"
            f" budget={'-' if budget is None else int(budget)}"
            f" target={'-' if target is None else int(target)}"
            f" hist={len(bd0.history)} rep={int(self.opt.get('RepeatBan') or 0)}")
        # B 补齐：出分已经算完，这里只把"思考时长"垫到目标值，不改着法。
        # wait_mode 下本来就是"算完挂起等 stop"，不需要也不应该再补。
        if target is not None and not wait_mode:
            self._pad_until(t0, target)
            if gen != self._gen:
                uilog.write(f"补齐期间 gen={gen} 已过期，丢弃 bestmove")
                return
        if wait_mode:
            self._pending = mv
            while not self._stop_flag:
                time.sleep(0.005)
            self._pending = None
            if gen != self._gen:
                uilog.write(f"{wait_mode} gen={gen} 已过期，丢弃 bestmove")
                return
        out(f"bestmove {mv}")
        # 把自己这一步落到棋盘上（不动 self.board，只留一份"走完之后"的快照）。
        # 下一手 GUI 若只发当前 FEN，就能一层推断出对面走了哪步，历史不断。
        if self.board is bd0:
            try:
                after = bd0.copy()
                after.apply_uci(mv)
                self._after_my = after
            except Exception:
                self._after_my = None
        uilog.write(f"bestmove {mv} 用时 {_ms(t0):.0f}ms depth={depth}"
                    f" budget={budget} target={'%.0f' % target if target else '-'}")

    def cmd_stop(self):
        self._stop_flag = True
        self._cancel.set()
        t = self._search_thread
        if t and t.is_alive():
            t.join(timeout=10)
        self._search_thread = None
        self._pending = None

    # ---------- 主循环 ----------
    def dispatch(self, line):
        head = line.split()[0].lower()
        if head == "uci":
            self.cmd_uci("uci")
        elif head == "ucci":
            self.cmd_uci("ucci")
        elif head == "isready":
            self.cmd_isready()
        elif head == "ucinewgame":
            self._halt_search()
            self.board = Board.start()
            self.banned = []
            self._after_my = None
            self.ensure_ready()
            with self._eng_lock:
                eng = self.eng
            if eng:
                try:
                    eng.newgame()
                except Exception:
                    self._start_engine()
        elif head == "setoption":
            self.cmd_setoption(line)
        elif head == "position":
            self._halt_search()
            self.cmd_position(line)
        elif head == "banmoves":
            self.cmd_banmoves(line)
        elif head == "go":
            self.cmd_go(line)
        elif head == "stop":
            self.cmd_stop()
        elif head == "ponderhit":
            # 后台思考被采纳：放出已经算好的 bestmove
            self._stop_flag = True
        elif head in ("nobestmove", "debug", "register", "setboard", "eval", "ping"):
            pass
        elif head == "quit":
            return False
        return True

    def loop(self):
        for raw in input_lines():
            line = raw.strip()
            if not line:
                continue
            uilog.write(f">> {line}")
            try:
                if not self.dispatch(line):
                    break
            except Exception as e:
                # 单条命令炸了也不能连累整个会话
                uilog.write(f"命令异常 {e!r} | {line}")
                log(f"[hunan] 命令处理异常: {e} | {line}")
        self._halt_search()
        with self._eng_lock:
            eng = self.eng
        if eng:
            try:
                eng.close()
            except Exception:
                pass


def _mv_id(mv):
    from .board import parse_uci
    f, t = parse_uci(mv)
    return f * 90 + t


def diag():
    """命令行自检：把启动各阶段耗时打到屏上，用来判断是不是加载超时。

    用法：HunanSampler.exe --diag
    """
    setup_stdio()
    uilog.session_header(["diag"])
    t0 = time.perf_counter()
    print(f"{NAME} {VERSION}")
    print(f"exe      {sys.executable}")
    print(f"mode     {'frozen(打包)' if _paths.is_frozen() else 'source(源码)'}")
    print(f"data     {DATA}")
    print(f"engine   {ENGINE_EXE}")
    print(f"log      {uilog.path()}")
    print("-" * 60)
    s = Sampler()
    s._load_params()
    t1 = time.perf_counter()
    s._load_book("auto")
    t2 = time.perf_counter()
    s._start_engine()
    t3 = time.perf_counter()
    s._ready.set()
    print(f"参数     {(t1 - t0) * 1000:6.0f} ms")
    print(f"先验表   {(t2 - t1) * 1000:6.0f} ms（{len(s.book)} 局面）")
    print(f"引擎NNUE {(t3 - t2) * 1000:6.0f} ms")
    if s.eng:
        t4 = time.perf_counter()
        mv, _cp, _mate, _p = s._sample_move(6, None)
        print(f"试搜索   {(time.perf_counter() - t4) * 1000:6.0f} ms  depth 6 -> {mv}")
        s.eng.close()
    else:
        print("引擎未启动：只能走合法随机着")
    print(f"合计     {(t3 - t0) * 1000:6.0f} ms"
          f"（单文件版还要加进程自解包，约 0.6~1.2 s）")
    print("\nGUI 报「引擎未在预期时间内响应」时，看日志里每条命令的 +ms：")
    print(f"  {uilog.path()}")


def main():
    setup_stdio()
    args = sys.argv[1:]
    if args and args[0] in ("--version", "-v", "/version"):
        print(f"{NAME} {VERSION}")
        return
    if args and args[0] in ("--diag", "--selftest", "/diag"):
        diag()
        return

    uilog.session_header(sys.argv)
    try:
        from . import watchdog
        if watchdog.start():
            uilog.write("父进程看门狗已启用")
    except Exception:
        pass
    lp = uilog.path()
    log(f"[hunan] v{VERSION} 日志: {lp}" if lp else f"[hunan] v{VERSION}（日志已关闭）")
    sampler = Sampler()
    sampler.start_init()
    try:
        sampler.loop()
    except KeyboardInterrupt:
        pass
    except Exception as e:
        uilog.write(f"FATAL {e!r}")
        log(f"[hunan] 致命错误: {e.__class__.__name__}: {e}")
        raise
    finally:
        uilog.write("会话结束")


if __name__ == "__main__":
    main()
