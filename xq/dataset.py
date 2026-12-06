"""数据管线：PGN -> 分桶 -> 训练/留出切分 -> 棋谱先验表 + 留出局面集。

分桶（路径 2：按赛事规格，强到弱）
  t1  全国个人赛 / 冠军赛      最终荣誉，主力全上
  t2  联赛 / 团体赛 / 队际赛    有轮换、有弃分，强度略低
  t3  杯赛 / 国际赛 / 邀请赛 / 快棋   规格最低，噪声最大
"""
import hashlib
import json
import pickle
import random
import re
from collections import Counter, defaultdict
from pathlib import Path

from .board import Board

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw" / "xqdb_masters_40711_UCI_games.pgn"
OUT = ROOT / "data"

MOVE_RE = re.compile(r"\b([a-i]\d[a-i]\d)\b")
HDR_RE = re.compile(r'^\[(\w+)\s+"([^"]*)"\]')

PLY_MIN, PLY_MAX = 3, 40      # 留出局面的取样区间
BOOK_MAX_PLY = 32             # 先验表统计上限（再往后先验已无意义）
HOLDOUT_PER_BUCKET_POS = 10000


def bucket_of(event: str) -> str:
    e = (event or "").lower()
    if any(k in e for k in ("world xiangqi", "asian", "ixpa", "north america",
                            "europe", "world xiangqi challenge")):
        return "t3"
    if any(k in e for k in (" cup", "open", "invitation", "masters", "master champion",
                            "all-star", "fast", "blitz", "tv ")):
        return "t3"
    if "league" in e:
        return "t2"
    if "team" in e:
        return "t2"
    if "national champion" in e or "national championships" in e:
        return "t1"
    if "individual championship" in e:
        return "t2" if "hong kong" in e else "t1"
    return "t3"


def parse_games(path=RAW):
    games, cur, body = [], {}, []
    for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("["):
            m = HDR_RE.match(line)
            if m:
                if body:
                    games.append((cur, body))
                    cur, body = {}, []
                cur[m.group(1)] = m.group(2)
        elif line.strip():
            body.append(line.strip())
    if body:
        games.append((cur, body))
    return games


def build(holdout_games_per_bucket=None, seed=20261204, verbose=True):
    rng = random.Random(seed)
    raw = parse_games()
    uniq, seen = [], set()
    for hdr, body in raw:
        moves = MOVE_RE.findall(" ".join(body))
        if len(moves) < PLY_MAX + 2:
            continue
        sig = hashlib.md5(" ".join(moves).encode()).hexdigest()
        if sig in seen:
            continue
        seen.add(sig)
        uniq.append((bucket_of(hdr.get("Event", "")), moves, hdr.get("Event", "")))

    by_bucket = Counter(b for b, _, _ in uniq)
    if verbose:
        print(f"去重对局 {len(uniq)}  分桶: {dict(by_bucket)}")

    per_bucket_games = holdout_games_per_bucket
    if per_bucket_games is None:
        n_pos = PLY_MAX - PLY_MIN + 1
        per_bucket_games = -(-HOLDOUT_PER_BUCKET_POS // n_pos)

    buckets = defaultdict(list)
    for item in uniq:
        buckets[item[0]].append(item)

    holdout, train = [], []
    for b, items in buckets.items():
        rng.shuffle(items)
        holdout.extend(items[:per_bucket_games])
        train.extend(items[per_bucket_games:])

    if verbose:
        print(f"留出对局 {len(holdout)}  训练对局 {len(train)}")

    # ---- 先验表 ----
    book = defaultdict(Counter)
    npos = 0
    for _, moves, _ in train:
        bd = Board.start()
        for ply, mv in enumerate(moves):
            if ply >= BOOK_MAX_PLY:
                break
            try:
                book[bd.hash][_mv_id(mv)] += 1
                npos += 1
                bd.apply_uci(mv)
            except Exception:
                break
    # 单个观测不给先验（噪声），清掉
    pruned, removed = {}, 0
    for h, c in book.items():
        if sum(c.values()) >= 2:
            pruned[h] = dict(c)
        else:
            removed += 1
    book = pruned
    if verbose:
        print(f"先验表: {len(book)} 个局面, 剪枝 {removed}, 覆盖 {npos} 个着法样本")

    # ---- 留出局面 ----
    rows = []
    pid = 0
    for b, moves, _ in holdout:
        bd = Board.start()
        for ply, mv in enumerate(moves):
            if ply >= BOOK_MAX_PLY + 8:
                break
            if PLY_MIN <= ply + 1 <= PLY_MAX:
                rows.append({
                    "id": pid,
                    "bucket": b,
                    "ply": ply + 1,
                    "fen": bd.to_fen(ply + 1),
                    "human": mv,
                })
                pid += 1
            try:
                bd.apply_uci(mv)
            except Exception:
                break

    OUT.mkdir(parents=True, exist_ok=True)
    with open(OUT / "book.pkl", "wb") as f:
        pickle.dump({"book": book, "book_max_ply": BOOK_MAX_PLY,
                     "train_games": len(train)}, f, protocol=4)
    with open(OUT / "heldout.jsonl", "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    meta = {
        "games_total": len(uniq),
        "games_train": len(train),
        "games_holdout": len(holdout),
        "bucket_games": dict(Counter(b for b, _, _ in holdout)),
        "bucket_games_all": dict(by_bucket),
        "positions": dict(Counter(r["bucket"] for r in rows)),
        "positions_total": len(rows),
        "book_states": len(book),
        "seed": seed,
        "ply_min": PLY_MIN, "ply_max": PLY_MAX,
    }
    (OUT / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    if verbose:
        print(f"留出局面 {len(rows)}  分布 {meta['positions']}")
    return meta


def _mv_id(mv):
    from .board import parse_uci
    f, t = parse_uci(mv)
    return f * 90 + t


def mv_str(mid):
    from .board import FILES
    f, t = divmod(mid, 90)
    return FILES[f % 9] + str(f // 9) + FILES[t % 9] + str(t // 9)


if __name__ == "__main__":
    build()
