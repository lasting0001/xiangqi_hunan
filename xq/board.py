"""象棋棋盘：FEN 读写 / UCI 走法 / 合法性判定 / Zobrist。

坐标系与 UCCI 一致：
    file 0..8  -> a..i（红方视角从左到右）
    rank 0..9  -> 红方底线为 0，黑方底线为 9
    index = rank * 9 + file
FEN 行序从 rank 9 到 rank 0。
"""

FILES = "abcdefghi"
PIECES = "KABNRCP"

RED = "r"
BLACK = "b"

_PALACE_FILES = (3, 4, 5)

START_FEN = "rnbakabnr/9/1c5c1/p1p1p1p1p/9/9/P1P1P1P1P/1C5C1/9/RNBAKABNR w - - 0 1"


def file_of(sq):
    return sq % 9


def rank_of(sq):
    return sq // 9


def in_board(f, r):
    return 0 <= f <= 8 and 0 <= r <= 9


def to_uci(frm, to):
    return FILES[frm % 9] + str(frm // 9) + FILES[to % 9] + str(to // 9)


def parse_uci(mv):
    frm = int(mv[1]) * 9 + FILES.index(mv[0])
    to = int(mv[3]) * 9 + FILES.index(mv[2])
    return frm, to


def color_of(p):
    return RED if p.isupper() else BLACK


def _zobrist_tables(seed=0x5EED):
    import random

    rng = random.Random(seed)
    tab = {(c, i): rng.getrandbits(64) for c in "KABNRCPkabnrcp" for i in range(90)}
    side = rng.getrandbits(64)
    return tab, side


_ZOB, _ZOB_SIDE = _zobrist_tables()


class Board:
    __slots__ = ("sq", "side", "hash", "history")

    def __init__(self, sq, side):
        self.sq = sq
        self.side = side
        self.hash = self._compute_hash()
        self.history = [self.hash]

    # ---------- 构造 ----------
    @classmethod
    def start(cls):
        return cls.from_fen(START_FEN)

    @classmethod
    def from_fen(cls, fen):
        rows = fen.split()[0].split("/")
        assert len(rows) == 10, f"bad FEN rows: {fen}"
        sq = [None] * 90
        for ri, row in enumerate(rows):
            r = 9 - ri
            f = 0
            for ch in row:
                if ch.isdigit():
                    f += int(ch)
                else:
                    sq[r * 9 + f] = ch
                    f += 1
            assert f == 9, f"bad FEN row width: {row}"
        toks = fen.split()
        side = toks[1].lower() if len(toks) > 1 else "w"
        # UCI/多数 GUI 用 "w"；部分 UCCI 软件（象棋巫师等）用 "r"/"red" 表示红方。
        return cls(sq, BLACK if side in ("b", "black") else RED)

    def to_fen(self, ply=1, halfmove=0):
        out = []
        for ri in range(10):
            r = 9 - ri
            empty = 0
            row = []
            for f in range(9):
                p = self.sq[r * 9 + f]
                if p is None:
                    empty += 1
                else:
                    if empty:
                        row.append(str(empty))
                        empty = 0
                    row.append(p)
            if empty:
                row.append(str(empty))
            out.append("".join(row))
        return "/".join(out) + f" {'w' if self.side == RED else 'b'} - - {halfmove} {ply}"

    def copy(self):
        b = Board(self.sq[:], self.side)
        b.hash = self.hash
        b.history = self.history[:]
        return b

    # ---------- 哈希 ----------
    def _compute_hash(self):
        h = 0
        for i, p in enumerate(self.sq):
            if p is not None:
                h ^= _ZOB[(p, i)]
        if self.side == BLACK:
            h ^= _ZOB_SIDE
        return h

    # ---------- 走子 ----------
    def apply_uci(self, mv):
        frm, to = parse_uci(mv)
        return self.apply(frm, to)

    def apply(self, frm, to):
        p = self.sq[frm]
        assert p is not None, f"empty from {frm}"
        cap = self.sq[to]
        h = self.hash ^ _ZOB_SIDE
        h ^= _ZOB[(p, frm)]
        if cap is not None:
            h ^= _ZOB[(cap, to)]
        h ^= _ZOB[(p, to)]
        self.sq[frm] = None
        self.sq[to] = p
        self.hash = h
        self.side = BLACK if self.side == RED else RED
        self.history.append(h)
        return cap

    def is_repetition(self, times=3):
        h = self.hash
        return sum(1 for x in self.history if x == h) >= times

    # ---------- 攻击 / 将军 ----------
    def king_sq(self, color):
        target = "K" if color == RED else "k"
        for i, p in enumerate(self.sq):
            if p == target:
                return i
        return -1

    def _king_facing(self):
        rk, bk = self.king_sq(RED), self.king_sq(BLACK)
        if rk < 0 or bk < 0:
            return False
        if file_of(rk) != file_of(bk):
            return False
        lo, hi = min(rk, bk), max(rk, bk)
        for i in range(lo + 9, hi, 9):
            if self.sq[i] is not None:
                return False
        return True

    def attacked(self, sq, by_color):
        """sq 是否被 by_color 方攻击。"""
        f, r = file_of(sq), rank_of(sq)
        b = self.sq

        # 车 / 炮：沿四条线扫描
        for dfile, drank in ((0, 1), (0, -1), (1, 0), (-1, 0)):
            nf, nr = f + dfile, r + drank
            screened = False
            while in_board(nf, nr):
                p = b[nr * 9 + nf]
                if p is not None:
                    if not screened:
                        if color_of(p) == by_color and p.upper() in "RC":
                            if p.upper() == "R":
                                return True
                        screened = True
                        if color_of(p) == by_color and p.upper() == "C":
                            pass
                    else:
                        if color_of(p) == by_color and p.upper() == "C":
                            return True
                        break
                nf += dfile
                nr += drank

        # 马：目标格反向找马，马腿按马自身位置算
        kn = "N" if by_color == RED else "n"
        for df, dr in ((1, 2), (-1, 2), (1, -2), (-1, -2), (2, 1), (2, -1), (-2, 1), (-2, -1)):
            nf, nr = f + df, r + dr
            if not in_board(nf, nr) or b[nr * 9 + nf] != kn:
                continue
            if abs(df) == 2:
                legf, legr = nf - (1 if df > 0 else -1), nr
            else:
                legf, legr = nf, nr - (1 if dr > 0 else -1)
            if b[legr * 9 + legf] is None:
                return True

        # 兵 / 卒：反查"能走到 sq 的那个兵"。
        # 红兵向前（rank+1），所以能吃到 sq 的红兵在 sq 下方一格（rank-1）；
        # 黑卒向前（rank-1），能吃到 sq 的黑卒在 sq 上方一格（rank+1）。
        # 注意 fwd 是"兵相对 sq 的位置"，不是"兵的前进方向"，两者符号相反。
        pp = "P" if by_color == RED else "p"
        fwd = -1 if by_color == RED else 1
        for df, dr in ((0, fwd), (1, 0), (-1, 0)):
            nf, nr = f + df, r + dr
            if in_board(nf, nr) and b[nr * 9 + nf] == pp:
                if dr == 0 and not _crossed_river(by_color, r):
                    continue
                return True

        # 将 / 帅（贴脸）
        kk = "K" if by_color == RED else "k"
        for df, dr in ((0, 1), (0, -1), (1, 0), (-1, 0)):
            nf, nr = f + df, r + dr
            if in_board(nf, nr) and b[nr * 9 + nf] == kk:
                return True

        # 仕 / 士
        aa = "A" if by_color == RED else "a"
        for df, dr in ((1, 1), (1, -1), (-1, 1), (-1, -1)):
            nf, nr = f + df, r + dr
            if in_board(nf, nr) and b[nr * 9 + nf] == aa:
                return True

        # 相 / 象
        bb = "B" if by_color == RED else "b"
        for df, dr in ((2, 2), (2, -2), (-2, 2), (-2, -2)):
            nf, nr = f + df, r + dr
            if in_board(nf, nr) and b[nr * 9 + nf] == bb:
                if b[(r + dr // 2) * 9 + (f + df // 2)] is None:
                    return True
        return False

    def in_check(self, color=None):
        color = color or self.side
        k = self.king_sq(color)
        if k < 0:
            return True
        return self.attacked(k, BLACK if color == RED else RED)

    # ---------- 着法生成 ----------
    def gen_moves(self, legal_only=True):
        me = self.side
        out = []
        for i, p in enumerate(self.sq):
            if p is None or color_of(p) != me:
                continue
            out.extend(self._gen_piece(i, p))
        if not legal_only:
            return out
        res = []
        for frm, to in out:
            b = self.copy()
            b.apply(frm, to)
            if not b._king_facing() and not b.attacked(b.king_sq(me), b.side):
                res.append(to_uci(frm, to))
        return res

    def _gen_piece(self, i, p):
        f, r = file_of(i), rank_of(i)
        me = color_of(p)
        up = p.upper()
        out = []

        def push(nf, nr):
            if not in_board(nf, nr):
                return False
            t = self.sq[nr * 9 + nf]
            if t is None:
                out.append((i, nr * 9 + nf))
                return True
            if color_of(t) != me:
                out.append((i, nr * 9 + nf))
            return False

        if up == "K":
            for df, dr in ((0, 1), (0, -1), (1, 0), (-1, 0)):
                nf, nr = f + df, r + dr
                if nf in _PALACE_FILES:
                    if (me == RED and 0 <= nr <= 2) or (me == BLACK and 7 <= nr <= 9):
                        push(nf, nr)
        elif up == "A":
            for df, dr in ((1, 1), (1, -1), (-1, 1), (-1, -1)):
                nf, nr = f + df, r + dr
                if nf in _PALACE_FILES:
                    if (me == RED and 0 <= nr <= 2) or (me == BLACK and 7 <= nr <= 9):
                        push(nf, nr)
        elif up == "B":
            for df, dr in ((2, 2), (2, -2), (-2, 2), (-2, -2)):
                nf, nr = f + df, r + dr
                if not in_board(nf, nr):
                    continue
                if (me == RED and nr > 4) or (me == BLACK and nr < 5):
                    continue
                if self.sq[(r + dr // 2) * 9 + (f + df // 2)] is None:
                    push(nf, nr)
        elif up == "N":
            for df, dr, lf, lr in (
                (1, 2, 0, 1), (-1, 2, 0, 1), (1, -2, 0, -1), (-1, -2, 0, -1),
                (2, 1, 1, 0), (2, -1, 1, 0), (-2, 1, -1, 0), (-2, -1, -1, 0),
            ):
                if not in_board(f + lf, r + lr) or self.sq[(r + lr) * 9 + (f + lf)] is not None:
                    continue
                push(f + df, r + dr)
        elif up == "R":
            for df, dr in ((0, 1), (0, -1), (1, 0), (-1, 0)):
                nf, nr = f + df, r + dr
                while in_board(nf, nr):
                    t = self.sq[nr * 9 + nf]
                    if t is None:
                        out.append((i, nr * 9 + nf))
                    else:
                        if color_of(t) != me:
                            out.append((i, nr * 9 + nf))
                        break
                    nf += df
                    nr += dr
        elif up == "C":
            for df, dr in ((0, 1), (0, -1), (1, 0), (-1, 0)):
                nf, nr = f + df, r + dr
                screened = False
                while in_board(nf, nr):
                    t = self.sq[nr * 9 + nf]
                    if not screened:
                        if t is None:
                            out.append((i, nr * 9 + nf))
                        else:
                            screened = True
                    else:
                        if t is not None:
                            if color_of(t) != me:
                                out.append((i, nr * 9 + nf))
                            break
                    nf += df
                    nr += dr
        elif up == "P":
            dr = 1 if me == RED else -1
            push(f, r + dr)
            if _crossed_river(me, r):
                push(f - 1, r)
                push(f + 1, r)
        return out

    def __str__(self):
        rows = []
        for r in range(9, -1, -1):
            rows.append(" ".join(self.sq[r * 9 + f] or "." for f in range(9)))
        return "\n".join(rows)


def _crossed_river(color, rank):
    return rank >= 5 if color == RED else rank <= 4


def move_result(fen, mv):
    """返回走完一步后的 FEN。"""
    b = Board.from_fen(fen)
    b.apply_uci(mv)
    return b.to_fen()
