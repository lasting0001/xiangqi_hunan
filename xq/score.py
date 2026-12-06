"""引擎打分包：30k 留出局面 × MultiPV，落盘缓存，可续跑。

只跑一次。之后所有调参都在纯数值层完成，秒级 —— 这是整个项目的关键解耦。
"""
import json
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from .uci import Engine, score_to_cp

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
DEPTH = 6
MULTIPV = 8

_eng = None


def _init():
    global _eng
    _eng = Engine(hash_mb=64, threads=1, multipv=MULTIPV, timeout=60)


def _work(row):
    global _eng
    try:
        res = _eng.analyse(row["fen"], depth=DEPTH, multipv=MULTIPV)
    except Exception as e:                       # 引擎异常：重拉一次
        try:
            _eng.restart()
            res = _eng.analyse(row["fen"], depth=DEPTH, multipv=MULTIPV)
        except Exception:
            return {"id": row["id"], "error": str(e)}
    cands = []
    for r in res:
        cands.append({"mv": r["move"], "cp": score_to_cp(r), "mate": r["mate"], "d": r["depth"]})
    cands.sort(key=lambda c: -c["cp"])
    return {"id": row["id"], "bucket": row["bucket"], "ply": row["ply"],
            "human": row["human"], "cands": cands}


def main(workers=10, limit=None):
    rows = [json.loads(l) for l in (DATA / "heldout.jsonl").read_text(encoding="utf-8").splitlines()]
    if limit:
        rows = rows[:limit]
    out_path = DATA / "evals.jsonl"
    done = set()
    if out_path.exists():
        for l in out_path.read_text(encoding="utf-8").splitlines():
            try:
                done.add(json.loads(l)["id"])
            except Exception:
                pass
    todo = [r for r in rows if r["id"] not in done]
    print(f"总计 {len(rows)}  已完成 {len(done)}  待跑 {len(todo)}")
    if not todo:
        return

    t0 = time.perf_counter()
    errs = 0
    with open(out_path, "a", encoding="utf-8") as f, \
            ProcessPoolExecutor(max_workers=workers, initializer=_init) as ex:
        for i, res in enumerate(ex.map(_work, todo, chunksize=64), 1):
            if "error" in res:
                errs += 1
                if errs <= 5:
                    print("  ERR", res)
            else:
                f.write(json.dumps(res, ensure_ascii=False) + "\n")
            if i % 2000 == 0:
                el = time.perf_counter() - t0
                print(f"  {i}/{len(todo)}  {el:.0f}s  {i/el:.0f}/s")
            if i % 5000 == 0:
                f.flush()
    el = time.perf_counter() - t0
    print(f"完成 {len(todo)-errs} 条，错误 {errs}，耗时 {el:.1f}s ({len(todo)/el:.0f}/s)")


if __name__ == "__main__":
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 10
    lim = int(sys.argv[2]) if len(sys.argv) > 2 else None
    main(workers=n, limit=lim)
