"""验收脚本：留出集上测 top-1 / top-3，对照基线，断言窗口与单调性。

用法: python -m xq.eval
"""
import json
import math
from pathlib import Path

from .policy import Dataset, metrics

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
BUCKETS = ("t1", "t2", "t3")


def split(ds, mod=3):
    tune = {b: [] for b in BUCKETS}
    test = {b: [] for b in BUCKETS}
    for b, items in ds.by_bucket.items():
        for it in items:
            (tune if it["gid"] % mod == 0 else test)[b].append(it)
    return tune, test


def baselines(items):
    """纯引擎（cp 最大）/ 纯先验（计数最大）两条基线，以及候选集上限。"""
    n = len(items)
    eng = book = book_n = top = 0
    for it in items:
        h = it["h"]
        if h < 0:
            continue
        top += 1
        if h == 0:
            eng += 1
        bk = it["bk"]
        if bk:
            book_n += 1
            if bk[h] > 0 and bk[h] == max(bk):
                book += 1
    return {"engine_top1": eng / n, "book_top1": (book / book_n) if book_n else 0.0,
            "book_cov": book_n / n, "in_candidates": top / n, "n": n}


def main():
    params = json.loads((DATA / "params.json").read_text(encoding="utf-8"))
    ds = Dataset()
    _, test = split(ds)

    rows = []
    ok_window = ok_top3 = ok_mono = True
    w_lo, w_hi = params["_window"]

    print(f"{'桶':4s} {'n':>6s} {'采样匹配':>9s} {'argmax':>8s} {'top3':>7s} {'logloss':>9s} "
          f"{'引擎':>7s} {'先验':>7s} {'先验覆盖':>8s} {'候选上限':>8s} {'T':>6s} {'w_e':>6s}")
    for b in BUCKETS:
        p = params[b]
        m = metrics(test[b], p["T"], p["w_b"], p["tau"])
        ll, t1, t3, n = m["ll"], m["t1"], m["t3"], m["n"]
        bl = baselines(test[b])
        rows.append({"bucket": b, "n": n, "top1": t1, "top3": t3, "meanp": m["meanp"],
                     "logloss": ll, "T": p["T"], "w_b": p["w_b"],
                     "w_e": 1 - p["w_b"], "tau": p["tau"], **bl})
        print(f"{b:4s} {n:6d} {m['meanp']:9.1%} {t1:8.1%} {t3:7.1%} {ll:9.4f} "
              f"{bl['engine_top1']:7.1%} {bl['book_top1']:7.1%} {bl['book_cov']:8.1%} "
              f"{bl['in_candidates']:8.1%} {p['T']:6.3f} {1-p['w_b']:6.3f}")

    tot = sum(r["n"] for r in rows)
    mean_t1 = sum(r["top1"] * r["n"] for r in rows) / tot
    mean_mp = sum(r["meanp"] * r["n"] for r in rows) / tot
    print(f"\n整体 采样匹配 = {mean_mp:.2%}   argmax top-1 = {mean_t1:.2%}")

    print("\n断言:")
    for r in rows:
        if not (w_lo <= r["meanp"] <= w_hi):
            ok_window = False
            print(f"  [FAIL] {r['bucket']} 采样匹配={r['meanp']:.1%} 不在 [{w_lo:.0%},{w_hi:.0%}]")
        if r["top3"] < 0.60:
            ok_top3 = False
            print(f"  [FAIL] {r['bucket']} top3={r['top3']:.1%} < 60%")
    Ts = [params[b]["T"] for b in BUCKETS]
    wes = [1 - params[b]["w_b"] for b in BUCKETS]
    if not all(Ts[i] <= Ts[i + 1] + 1e-9 for i in range(2)):
        ok_mono = False
        print(f"  [FAIL] T 非单调递减: {Ts}")
    if not all(wes[i] >= wes[i + 1] - 1e-9 for i in range(2)):
        ok_mono = False
        print(f"  [FAIL] w_e 非单调递减: {wes}")
    print(f"  采样匹配 ∈ [{w_lo:.0%},{w_hi:.0%}] : {'PASS' if ok_window else 'FAIL'}")
    print(f"  top-3 >= 60%                : {'PASS' if ok_top3 else 'FAIL'}")
    print(f"  参数单调 (T↑ / w_e↓)        : {'PASS' if ok_mono else 'FAIL'}")

    (DATA / "eval_result.json").write_text(
        json.dumps({"rows": rows, "mean_top1": mean_t1, "mean_meanp": mean_mp,
                    "pass": {"window": ok_window, "top3": ok_top3, "monotonic": ok_mono}},
                   ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n结果已存 data/eval_result.json")
    return 0 if (ok_window and ok_top3 and ok_mono) else 1


if __name__ == "__main__":
    raise SystemExit(main())
