"""棋谱库体检：解析 PGN、去重、统计可用局面、给出切分建议。

用法:
    python tools/pgn_inventory.py data/raw/xqdb_masters_40711_UCI_games.pgn
"""
import sys, re, json, hashlib, collections
from pathlib import Path

MOVE_RE = re.compile(r"\b([a-i]\d[a-i]\d)\b")
HDR_RE = re.compile(r'^\[(\w+)\s+"([^"]*)"\]')


def parse(path):
    games, cur, body = [], {}, []
    for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("["):
            m = HDR_RE.match(line)
            if m:
                if body:                       # 上一条记录结束
                    games.append((cur, " ".join(body)))
                    cur, body = {}, []
                cur[m.group(1)] = m.group(2)
        elif line.strip():
            body.append(line.strip())
    if body:
        games.append((cur, " ".join(body)))
    return games


def main(path):
    games = parse(path)
    seen, kept, dup = set(), [], 0
    stats = collections.Counter()
    ply_hist = collections.Counter()
    players = collections.Counter()
    events = collections.Counter()

    for i, (hdr, body) in enumerate(games):
        moves = MOVE_RE.findall(body)
        if len(moves) < 10:
            stats["drop_too_short"] += 1
            continue
        sig = hashlib.md5(" ".join(moves).encode()).hexdigest()
        if sig in seen:
            dup += 1
            continue
        seen.add(sig)
        kept.append({"id": f"g{i:06d}", "n_ply": len(moves), "event": hdr.get("Event", "")})
        ply_hist[len(moves) // 10 * 10] += 1
        events[hdr.get("Event", "")] += 1
        for k in ("Red", "Black"):
            if hdr.get(k):
                players[hdr[k]] += 1

    total_ply = sum(g["n_ply"] for g in kept)
    opening = sum(min(g["n_ply"], 40) for g in kept)      # 前 20 回合：先验真正有用的区间
    mid = sum(max(0, min(g["n_ply"], 100) - 40) for g in kept)

    print(f"文件            : {path}")
    print(f"原始对局        : {len(games)}")
    print(f"重复/过短剔除   : {dup} 重复 / {stats['drop_too_short']} 过短")
    print(f"有效对局        : {len(kept)}")
    print(f"总局面          : {total_ply:,}")
    print(f"  前 40 手内    : {opening:,}   (先验可用区间)")
    print(f"  41-100 手     : {mid:,}")
    print(f"赛事数          : {len(events)}")
    print(f"棋手数          : {len(players)}")
    print(f"平均手数        : {total_ply/len(kept):.1f}")
    print("\n手数分布 (十位取整):")
    for k in sorted(ply_hist):
        print(f"  {k:3d}-{k+9:3d} 手 : {ply_hist[k]:6d}")
    print("\nTop 8 赛事:")
    for k, v in events.most_common(8):
        print(f"  {v:5d}  {k or '(无)'}")

    out = Path(path).with_suffix(".index.jsonl")
    out.write_text("\n".join(json.dumps(g, ensure_ascii=False) for g in kept), encoding="utf-8")
    print(f"\n索引已写出: {out}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "data/raw/xqdb_masters_40711_UCI_games.pgn")
