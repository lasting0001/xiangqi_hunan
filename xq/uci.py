"""Duffish3 UCI 封装：常驻进程 + 读线程 + 超时重拉 + MultiPV 解析。

教训写在前面：
  * 绝不为每次调用起进程（Windows 下 CreateProcess + 10.7MB NNUE 加载 300-600ms）
  * 每个 worker 一个常驻进程，靠 isready/readyok 做同步屏障
  * 管道读必须带超时，否则引擎卡死会拖死整个批处理
"""
import os
import queue
import subprocess
import threading
import time

from . import paths as _paths

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# 引擎二进制与 NNUE 权重不入库（第三方再分发风险）。默认去找 引擎/Duffish3/，
# 也可以直接用环境变量指定：XIANGQI_ENGINE_DIR 或 XIANGQI_ENGINE_EXE。
# 打包成 exe 后由 xq.paths 解析：exe 同级优先，其次内置 engine/，最后仓库布局。
_ENGINE_DIR = _paths.engine_dir()
_ENGINE_EXE = _paths.engine_exe()

ENGINE_CWD = os.environ.get("XIANGQI_ENGINE_DIR") or (
    str(_ENGINE_DIR) if _ENGINE_DIR else os.path.join(_REPO_ROOT, "引擎", "Duffish3"))
ENGINE_EXE = os.environ.get("XIANGQI_ENGINE_EXE") or (
    str(_ENGINE_EXE) if _ENGINE_EXE else os.path.join(ENGINE_CWD, "Duffish3_bmi2.exe"))


class EngineError(RuntimeError):
    pass


class Engine:
    def __init__(self, exe=ENGINE_EXE, cwd=ENGINE_CWD, hash_mb=128, threads=1,
                 multipv=6, timeout=30.0):
        self.exe, self.cwd = exe, cwd
        self.hash_mb, self.threads = hash_mb, threads
        self.timeout = timeout
        self.multipv = None
        self._want_mpv = multipv
        self._proc = None
        self._q = None
        self._reader = None
        self.calls = 0
        self._start(multipv)

    # ---------------- 生命周期 ----------------
    def _start(self, multipv):
        self._proc = subprocess.Popen(
            [self.exe], cwd=self.cwd,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, encoding="utf-8", errors="replace", bufsize=1,
        )
        # 兜底：父进程被 GUI 强杀时，子进程跟着 Job 一起结束，不留僵尸
        try:
            from .winjob import attach as _attach_job
            _attach_job(self._proc)
        except Exception:
            pass
        self._q = queue.Queue()
        self._reader = threading.Thread(target=self._pump, daemon=True)
        self._reader.start()
        self._send("uci")
        self._expect("uciok")
        self._send(f"setoption name Hash value {self.hash_mb}")
        self._send(f"setoption name Threads value {self.threads}")
        self._set_multipv(multipv)
        self._send("setoption name usemillisec value true")
        self.sync()
        # 冒烟：一条深度 4 的搜索，确认 NNUE 正常
        r = self.analyse("rnbakabnr/9/1c5c1/p1p1p1p1p/9/9/P1P1P1P1P/1C5C1/9/RNBAKABNR w - - 0 1", depth=4)
        if not r:
            raise EngineError("engine smoke test failed")

    def _pump(self):
        try:
            for line in self._proc.stdout:
                self._q.put(line.rstrip("\r\n"))
        except Exception:
            pass
        self._q.put(None)

    def close(self):
        try:
            self._send("quit")
            self._proc.wait(timeout=2)
        except Exception:
            pass
        finally:
            try:
                self._proc.kill()
            except Exception:
                pass

    def restart(self):
        try:
            self._proc.kill()
        except Exception:
            pass
        self._start(self._want_mpv)

    def restart_with(self, hash_mb=None, threads=None, multipv=None):
        if hash_mb is not None:
            self.hash_mb = int(hash_mb)
        if threads is not None:
            self.threads = int(threads)
        if multipv is not None:
            self._want_mpv = int(multipv)
            self.multipv = None
        self.restart()

    # ---------------- 底层收发 ----------------
    def _send(self, cmd):
        if self._proc.poll() is not None:
            raise EngineError("engine died")
        self._proc.stdin.write(cmd + "\n")
        self._proc.stdin.flush()

    def _readline(self, deadline=None, poll=1.0):
        deadline = deadline or (time.time() + self.timeout)
        while True:
            remain = deadline - time.time()
            if remain <= 0:
                raise TimeoutError("engine read timeout")
            try:
                line = self._q.get(timeout=min(remain, poll))
            except queue.Empty:
                continue
            if line is None:
                raise EngineError("engine closed pipe")
            return line

    def _expect(self, token, deadline=None):
        while True:
            line = self._readline(deadline)
            if line.startswith(token):
                return line

    def sync(self):
        self._send("isready")
        self._expect("readyok", time.time() + max(self.timeout, 60))

    def _set_multipv(self, k):
        if self.multipv == k:
            return
        self._send(f"setoption name MultiPV value {k}")
        self.multipv = k

    def newgame(self):
        self._send("ucinewgame")
        self.sync()

    # ---------------- 分析 ----------------
    def analyse(self, fen, depth=6, multipv=6, timeout=None, cancel=None,
                searchmoves=None):
        """返回按引擎排名排序的候选： [{'move','cp','mate','depth'}]

        cancel 给一个 threading.Event：收到 stop 后置位，这里会向引擎发 stop，
        用当前已有候选尽快收尾，避免 GUI 里"点了停止还要等好几秒"。

        searchmoves 限定根节点的候选集合（UCI 标准参数）。传进来之后引擎会
        只在这些着法里搜索，也就是"排除式重搜"——把违规着法从根节点拿掉，
        让它真的重新规划，而不是退化成"取第二名"。实测 Duffish3 支持该参数，
        且因为搜索树变窄，通常比全量搜索更快。
        """
        if timeout:
            self.timeout = timeout
        self._set_multipv(multipv)
        self._send("position fen " + fen)
        go = f"go depth {depth}"
        if searchmoves:
            go += " searchmoves " + " ".join(searchmoves)
        self._send(go)
        deadline = time.time() + self.timeout
        best = {}
        stopped = False
        while True:
            if cancel is not None and cancel.is_set() and not stopped:
                stopped = True
                try:
                    self._send("stop")
                except Exception:
                    pass
                deadline = time.time() + 5.0
            try:
                line = self._readline(deadline, poll=0.02 if cancel is not None else 1.0)
            except TimeoutError:
                if stopped:
                    # 引擎没回 bestmove：重启一条干净管道，防止污染下一次分析
                    self.restart()
                    break
                raise
            if line.startswith("bestmove"):
                break
            if " score " not in line or " pv " not in line:
                continue
            d = self._parse_info(line)
            if d:
                best[d["rank"]] = d
        self.calls += 1
        out = [best[k] for k in sorted(best)]
        for o in out:
            o.pop("rank", None)
        return out

    def bestmove(self, fen, depth=6):
        r = self.analyse(fen, depth=depth, multipv=1)
        return r[0]["move"] if r else None

    @staticmethod
    def _parse_info(line):
        try:
            tok = line.split()
            mpv, cp, mate, d = 1, None, None, 0
            i = 1
            while i < len(tok):
                t = tok[i]
                if t == "depth":
                    d = int(tok[i + 1]); i += 2
                elif t == "multipv":
                    mpv = int(tok[i + 1]); i += 2
                elif t == "score":
                    if tok[i + 1] == "cp":
                        cp = int(tok[i + 2]); i += 3
                    elif tok[i + 1] == "mate":
                        mate = int(tok[i + 2]); i += 3
                    else:
                        i += 2
                elif t == "pv":
                    mv = tok[i + 1]
                    return {"rank": mpv, "move": mv, "cp": cp, "mate": mate, "depth": d}
                else:
                    i += 1
        except (IndexError, ValueError):
            return None
        return None


def score_to_cp(item):
    """把 mate 分压到 cp 尺度，保持单调且不与普通分混淆。"""
    if item is None:
        return -10000
    if item.get("mate") is not None:
        m = item["mate"]
        return 9000 - abs(m) * 10 if m > 0 else -9000 + abs(m) * 10
    return item.get("cp") or 0
