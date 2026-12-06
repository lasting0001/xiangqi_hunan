"""自对弈：三层策略对走，200 盘，输出棋谱与逐层使用率。

用法: python -m xq.selfplay [盘数] [并发]
"""
import json
import math
import pickle
import random
import sys
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from .board import Board, parse_uci
from .uci import Engine, score_to_cp

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
DEPTH, MULTIPV = 6, 8
MAX_PLY = 300

_eng = None
_book = None
_params = None


def _init():
    global _eng, _book, _params
    _eng = Engine(hash_mb=32, threads=1, multipv=MULTIPV, timeout=60)
    with open(DATA / "book.pkl", "rb") as f:
        _book = pickle.load(f)["book"]
    _params = json.loads((DATA / "params.json").read_text(encoding="utf-8"))


def _mv_id(mv):
    f, t = parse_uci(mv)
    return f * 90 + t


def _dist(fen, bd, bucket, rng):
    """返回 (选中的走法, 该步概率, 层标记, 候选数)。"""
    cands = _eng.analyse(fen, depth=DEPTH, multipv=MULTIPV)
    if not cands:
        return None, 0.0, "none", 0
    cps = [score_to_cp(c) for c in cands]
    best = max(cps)
    deltas = [min(best - c, 1500) for c in cps]
    keep = [i for i, d in enumerate(deltas) if d <= 300] or [0]
    mv_ids = [_mv_id(c["move"]) for c in cands]
    cnt = _book.get(bd.hash)
    p = _params[bucket]
    T, wb, tau = p["T"], p["w_b"], p["tau"]
    we = 1 - wb

    z = []
    for i in keep:
        if cnt:
            total = sum(cnt.values())
            lb = math.log((cnt.get(mv_ids[i], 0) + 1.0) / (total + 1.0 * len(keep)))
            z.append((wb * lb - (we / tau) * deltas[i]) / T)
        else:
            z.append((-(we / tau) * deltas[i]) / T)
    m = max(z)
    ex = [math.exp(x - m) for x in z]
    s = sum(ex)
    pr = [e / s for e in ex]

    x = rng.random()
    acc, pick = 0.0, len(pr) - 1
    for k, pk in enumerate(pr):
        acc += pk
        if x <= acc:
            pick = k
            break
    src = "book" if (cnt and cnt.get(mv_ids[keep[pick]], 0) >= 5) else ("mix" if cnt else "engine")
    return cands[keep[pick]]["move"], pr[pick], src, len(keep)


def _play(args):
    gi, seed, bucket = args
    rng = random.Random(seed)
    bd = Board.start()
    moves, srcs, probs = [], Counter(), []
    result, reason = "*", "max_ply"
    for ply in range(MAX_PLY):
        legal = bd.gen_moves()
        if not legal:
            in_chk = bd.in_check()
            loser = "red" if bd.side == "r" else "black"
            result = "0-1" if bd.side == "r" else "1-0"
            reason = "checkmate" if in_chk else "stalemate"
            if not in_chk:
                result = "1/2"
            break
        if bd.is_repetition(3):
            result, reason = "1/2", "repetition"
            break
        fen = bd.to_fen(ply + 1)
        mv, pr, src, k = _dist(fen, bd, bucket, rng)
        if mv is None:
            result, reason = "1/2", "no_move"
            break
        moves.append(mv)
        srcs[src] += 1
        probs.append(pr)
        bd.apply_uci(mv)
    else:
        result, reason = "1/2", "max_ply"
    # 触顶/重复的盘不计胜负
    return {"game": gi, "bucket": bucket, "plies": len(moves), "result": result,
            "reason": reason, "moves": moves, "src": dict(srcs),
            "mean_p": sum(probs) / len(probs) if probs else 0.0}


def main(n_games=200, workers=10):
    t0 = time.perf_counter()
    with open(DATA / "book.pkl", "rb"):
        pass
    jobs = [(i, 1000 + i, ("t1", "t2", "t3")[i % 3]) for i in range(n_games)]
    out = []
    with ProcessPoolExecutor(max_workers=workers, initializer=_init) as ex:
        for r in ex.map(_play, jobs, chunksize=1):
            out.append(r)
            if len(out) % 25 == 0:
                el = time.perf_counter() - t0
                print(f"  {len(out)}/{n_games}  {el:.1f}s")
    el = time.perf_counter() - t0

    with open(DATA / "selfplay.jsonl", "w", encoding="utf-8") as f:
        for r in out:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    with open(DATA / "selfplay.pgn", "w", encoding="utf-8") as f:
        for r in out:
            f.write(f'[Event "SelfPlay"]\n[Game "{r["game"]}"]\n[Result "{r["result"]}"]\n'
                    f'[Bucket "{r["bucket"]}"]\n\n')
            for i in range(0, len(r["moves"]), 2):
                f.write(f"{i//2+1}. {r['moves'][i]}"
                        + (f" {r['moves'][i+1]}" if i + 1 < len(r["moves"]) else "") + " ")
            f.write(f" {r['result']}\n\n")

    plies = sum(r["plies"] for r in out)
    res = Counter(r["result"] for r in out)
    src = Counter()
    for r in out:
        src.update(r["src"])
    print(f"\n{len(out)} 盘  总手数 {plies}  平均 {plies/len(out):.1f} 手/盘")
    print(f"耗时 {el:.1f}s  ({el/len(out):.2f}s/盘, {plies/el:.0f} 手/s)  "
          f"{'✅ <300s' if el < 300 else '❌ 超 5 分钟'}")
    print(f"结果 {dict(res)}")
    print(f"走法来源 {dict(src)}")
    print(f"平均选中概率 {sum(r['mean_p'] for r in out)/len(out):.3f}")
    print("棋谱 data/selfplay.pgn")
    return 0 if el < 300 else 1


if __name__ == "__main__":
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 200
    w = int(sys.argv[2]) if len(sys.argv) > 2 else 10
    raise SystemExit(main(n, w))
