"""三层策略：棋谱先验 + 引擎打分 + 温度采样。

概率形式（统一写成指数族，便于纯数值拟合）：
    logit_i = a * log p_book(m_i) - b * Δcp_i / τ
    p_i     = softmax(logit)
其中 a = w_b / T, b = w_e / T，w_b + w_e = 1。
每桶三个参数 (T, w_b, τ)，单调约束：T(t1) ≤ T(t2) ≤ T(t3)，w_e(t1) ≥ w_e(t2) ≥ w_e(t3)。
"""
import json
import math
import pickle
from pathlib import Path

from .board import Board, parse_uci

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"

ALPHA = 1.0          # 先验平滑
DELTA_MAX = 300      # 漏着阈值（cp）：超过直接剔除候选
CP_CLAMP = 1500


def mv_id(mv):
    f, t = parse_uci(mv)
    return f * 90 + t


class Dataset:
    """把 evals.jsonl + book.pkl 打成拟合用的扁平数组。"""

    def __init__(self, evals_path=None, book_path=None, buckets=("t1", "t2", "t3")):
        evals_path = evals_path or DATA / "evals.jsonl"
        book_path = book_path or DATA / "book.pkl"
        with open(book_path, "rb") as f:
            self.book = pickle.load(f)["book"]

        fens = {}
        for line in (DATA / "heldout.jsonl").read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            fens[r["id"]] = r["fen"]

        self.rows = []
        for line in Path(evals_path).read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            if r.get("cands"):
                r["fen"] = fens[r["id"]]
                self.rows.append(r)
        self.buckets = buckets
        self.by_bucket = {b: [] for b in buckets}
        self._build()

    def _build(self):
        self.stats = {"no_book": 0, "human_missing": 0}
        for r in self.rows:
            b = r["bucket"]
            if b not in self.by_bucket:
                continue
            hash_ = Board.from_fen(r["fen"]).hash
            cnt = self.book.get(hash_)
            cps = [c["cp"] for c in r["cands"]]
            if not cps:
                continue
            best = cps[0]
            deltas = [min(max(best - c, 0), CP_CLAMP) for c in cps]
            keep = [i for i, d in enumerate(deltas) if d <= DELTA_MAX]
            if not keep:
                keep = [0]
            mv_ids = [mv_id(c["mv"]) for c in r["cands"]]
            hid = mv_id(r["human"])
            hidx = -1
            for i in keep:
                if mv_ids[i] == hid:
                    hidx = i
                    break
            if hidx < 0:
                self.stats["human_missing"] += 1
            if cnt:
                total = sum(cnt.values())
                lb = [math.log((cnt.get(mv_ids[i], 0) + ALPHA) / (total + ALPHA * len(keep)))
                      for i in keep]
            else:
                self.stats["no_book"] += 1
                lb = None
            self.by_bucket[b].append({
                "gid": r["id"] // 38,
                "d": [deltas[i] for i in keep],
                "lb": lb,
                "bk": [cnt.get(mv_ids[i], 0) for i in keep] if cnt else None,
                "h": max(hidx, -1),
                "mv": [r["cands"][i]["mv"] for i in keep],
                "ply": r["ply"],
            })


def logits(item, T, w_b, tau):
    w_e = 1.0 - w_b
    d = item["d"]
    lb = item["lb"]
    if lb is None:
        return [-(w_e / tau) * x / T for x in d]
    return [(w_b * lb[i] - (w_e / tau) * d[i]) / T for i in range(len(d))]


def probs(item, T, w_b, tau):
    z = logits(item, T, w_b, tau)
    m = max(z)
    ex = [math.exp(x - m) for x in z]
    s = sum(ex)
    return [e / s for e in ex]


def metrics(items, T, w_b, tau):
    """返回 dict：
      ll       交叉熵
      t1       argmax 命中率（对 T 不变，纯排序指标）
      t3       argmax top-3 命中率
      meanp    E[p(人类着法)]，即采样一次命中人类的期望概率 —— 这才是温度可调的指标
    """
    n = len(items)
    ll = 0.0
    t1 = t3 = 0
    mp = 0.0
    for it in items:
        p = probs(it, T, w_b, tau)
        h = it["h"]
        if h < 0:
            ll += -math.log(1e-9)
            continue
        ll += -math.log(max(p[h], 1e-9))
        mp += p[h]
        order = sorted(range(len(p)), key=lambda i: -p[i])
        if order[0] == h:
            t1 += 1
        if h in order[:3]:
            t3 += 1
    return {"ll": ll / n, "t1": t1 / n, "t3": t3 / n, "meanp": mp / n, "n": n}


def sample(item, T, w_b, tau, rng):
    p = probs(item, T, w_b, tau)
    x = rng.random()
    acc = 0.0
    for i, pi in enumerate(p):
        acc += pi
        if x <= acc:
            return i
    return len(p) - 1
