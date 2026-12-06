"""拟合与标定：分桶 MLE -> 全局温度标定 -> 单调投影 -> 存参数。

用法: python -m xq.fit
"""
import itertools
import json
import math
from pathlib import Path

from .policy import Dataset, metrics

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"

BUCKETS = ("t1", "t2", "t3")
TUNE_MOD = 3                 # gid % 3 == 0 -> 标定集，其余 -> 测试集
TARGET_TOP1 = 0.38           # 预先声明的标定中点
WINDOW = (0.33, 0.43)        # 预先声明的验收窗口


def split(ds):
    tune = {b: [] for b in BUCKETS}
    test = {b: [] for b in BUCKETS}
    for b, items in ds.by_bucket.items():
        for it in items:
            (tune if it["gid"] % TUNE_MOD == 0 else test)[b].append(it)
    return tune, test


def fit_bucket(items, verbose=False):
    """三参数坐标下降：先粗网格，再逐维细化。"""
    best = (float("inf"), 1.0, 0.5, 100.0)
    grid_T = [0.4, 0.6, 0.8, 1.0, 1.3, 1.7, 2.2]
    grid_wb = [0.0, 0.2, 0.35, 0.5, 0.65, 0.8, 0.95]
    grid_tau = [40.0, 70.0, 110.0, 160.0, 240.0, 350.0]
    for T, wb, tau in itertools.product(grid_T, grid_wb, grid_tau):
        ll = metrics(items, T, wb, tau)["ll"]
        if ll < best[0]:
            best = (ll, T, wb, tau)
    ll, T, wb, tau = best
    for _ in range(3):
        for idx, cands in (
            (1, [T * f for f in (0.85, 0.93, 1.0, 1.08, 1.18)]),
            (2, [wb + d for d in (-0.12, -0.06, 0.0, 0.06, 0.12) if 0 <= wb + d <= 1]),
            (3, [tau * f for f in (0.8, 0.9, 1.0, 1.12, 1.25)]),
        ):
            for c in cands:
                args = [T, wb, tau]
                args[idx - 1] = c
                l2 = metrics(items, *args)["ll"]
                if l2 < ll - 1e-6:
                    ll, T, wb, tau = l2, *args
    if verbose:
        print(f"    MLE logloss={ll:.4f} T={T:.3f} w_b={wb:.3f} tau={tau:.1f}")
    return {"logloss": ll, "T": T, "w_b": wb, "tau": tau}


def pava_nondecreasing(vals):
    """保序回归：最小的单调不减近似（PAVA）。"""
    blocks = [[v, 1] for v in vals]
    i = 0
    while i < len(blocks) - 1:
        if blocks[i][0] > blocks[i + 1][0] + 1e-12:
            s = blocks[i][0] * blocks[i][1] + blocks[i + 1][0] * blocks[i + 1][1]
            n = blocks[i][1] + blocks[i + 1][1]
            blocks[i:i + 2] = [[s / n, n]]
            i = max(i - 1, 0)
        else:
            i += 1
    out = []
    for v, n in blocks:
        out.extend([v] * n)
    return out


def calibrate(tune, params, g_lo=0.05, g_hi=20.0, target=TARGET_TOP1):
    """全局标量 g 乘到 T 上，二分使标定集 meanp 命中 target。

    meanp = E[p(人类着法)]，即"让模型走一步、期望与人类一致的概率"。
    注意：argmax 命中率对 T 不变（softmax 不改排序），所以标定只能作用在概率指标上。
    """

    def top1(g):
        acc = n = 0
        for b in BUCKETS:
            m = metrics(tune[b], params[b]["T"] * g, params[b]["w_b"], params[b]["tau"])
            acc += m["meanp"] * m["n"]
            n += m["n"]
        return acc / n

    lo, hi = g_lo, g_hi
    v_lo, v_hi = top1(lo), top1(hi)
    print(f"  标定: g={lo:.2f} -> top1={v_lo:.4f}   g={hi:.2f} -> top1={v_hi:.4f}")
    if not (v_lo >= target >= v_hi):
        print("  !! target 不在可达区间，取边界")
        return lo if v_lo < target else hi
    for _ in range(40):
        mid = (lo + hi) / 2
        if top1(mid) > target:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def main():
    print("载入数据 ...")
    ds = Dataset()
    print(f"  局面 {len(ds.rows)}  无先验 {ds.stats['no_book']}  人类着法不在候选 {ds.stats['human_missing']}")
    tune, test = split(ds)

    print("分桶 MLE ...")
    params = {}
    for b in BUCKETS:
        print(f"  {b}  n={len(tune[b])}")
        params[b] = fit_bucket(tune[b], verbose=True)

    print("单调投影: T 不减 / w_b 不减(= w_e 不减)")
    Ts = pava_nondecreasing([params[b]["T"] for b in BUCKETS])
    wbs = pava_nondecreasing([params[b]["w_b"] for b in BUCKETS])
    for b, T, wb in zip(BUCKETS, Ts, wbs):
        params[b]["T_raw"] = params[b]["T"]
        params[b]["w_b_raw"] = params[b]["w_b"]
        params[b]["T"] = T
        params[b]["w_b"] = wb

    print("全局温度标定 ...")
    g = calibrate(tune, params)
    for b in BUCKETS:
        params[b]["T_cal"] = params[b]["T"]
        params[b]["T"] = params[b]["T"] * g
    params["_global_g"] = g
    params["_window"] = WINDOW
    params["_target_top1"] = TARGET_TOP1

    DATA.mkdir(exist_ok=True)
    (DATA / "params.json").write_text(json.dumps(params, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n参数已存 data/params.json  (g={g:.3f})")
    print(f"{'桶':4s} {'T':>7s} {'w_b':>7s} {'w_e':>7s} {'tau':>8s}")
    for b in BUCKETS:
        p = params[b]
        print(f"{b:4s} {p['T']:7.3f} {p['w_b']:7.3f} {1-p['w_b']:7.3f} {p['tau']:8.1f}")


if __name__ == "__main__":
    main()
