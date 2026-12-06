"""校验：meanp（期望匹配率）是否等于实际采样匹配率。

温度标定用的是 E[p(human)]，这里用重复采样验证两者一致，
避免"标定的是一个算不出来的量"。
"""
import json
import random
from pathlib import Path

from .policy import Dataset, sample, metrics

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
BUCKETS = ("t1", "t2", "t3")


def main(trials=8, per_bucket=1200, seed=11):
    params = json.loads((DATA / "params.json").read_text(encoding="utf-8"))
    ds = Dataset()
    rng = random.Random(seed)
    print(f"{'桶':4s} {'meanp':>8s} {'实采':>8s} {'差':>7s} {'trials':>7s}")
    for b in BUCKETS:
        items = [it for it in ds.by_bucket[b] if it["h"] >= 0]
        rng.shuffle(items)
        items = items[:per_bucket]
        p = params[b]
        hit = tot = 0
        for it in items:
            for _ in range(trials):
                if sample(it, p["T"], p["w_b"], p["tau"], rng) == it["h"]:
                    hit += 1
                tot += 1
        emp = hit / tot
        exp_ = metrics(items, p["T"], p["w_b"], p["tau"])["meanp"]
        print(f"{b:4s} {exp_:8.3f} {emp:8.3f} {emp-exp_:+7.3f} {tot:7d}")


if __name__ == "__main__":
    main()
