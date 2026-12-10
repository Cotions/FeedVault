"""The Python versions of duplicates.near_pairs_uncached and duplicates._stars,
as they were before native/ took them over: the reference the parity
tests (test_native_parity.py) hold the Rust ones to. Not used by the app."""
import heapq
from functools import lru_cache


@lru_cache(maxsize=None)
def _masks(r):
    return [m for m in range(1 << 16) if m.bit_count() <= r]


# Buckets compared between two calls of near_pairs_uncached's ``pause``.
PAUSE_EVERY = 256


def near_pairs_uncached(values, threshold, pause=None):
    """Index pairs (i, j), i < j, of 64-bit values at most ``threshold`` bits
    apart. Multi-index hashing: split into four 16-bit bands, two values
    within t bits agree within t // 4 bits on at least one band, so only
    buckets whose band value is that close are compared. On ~86k hashes,
    about a second up to 7 bits, five at 10. ``pause()`` is called every
    PAUSE_EVERY buckets: the hashing worker waits there while a request is
    answered, rather than hold Python's lock for seconds."""
    r = threshold // 4
    masks = _masks(r)
    out = set()
    for shift in (0, 16, 32, 48):
        buckets = {}
        for n, v in enumerate(values):
            buckets.setdefault((v >> shift) & 0xFFFF, []).append(n)
        get = buckets.get
        for n, (band, mine) in enumerate(buckets.items()):
            if pause is not None and n % PAUSE_EVERY == 0:
                pause()
            for m in masks:
                other_band = band ^ m
                if other_band < band:
                    continue                          # each pair of buckets once
                theirs = get(other_band)
                if theirs is None:
                    continue
                for x, i in enumerate(mine):
                    vi = values[i]
                    for j in (mine[x + 1:] if theirs is mine else theirs):
                        if (vi ^ values[j]).bit_count() <= threshold:
                            out.add((i, j) if i < j else (j, i))
    return out


def _stars(links):
    """Split posts linked by near pictures into groups around a centre, so
    every member looks like the centre itself. Connected components chain
    (A near B near C...) into groups of hundreds of unrelated pictures.
    Greedy: the post with the most unassigned neighbours takes them all,
    ties to the smaller id; repeat. -> [(centre, {member: bits from centre})]."""
    near = {}
    for a, b, d in links:
        for x, y in ((a[0], b[0]), (b[0], a[0])):
            mine = near.setdefault(x, {})
            mine[y] = min(mine.get(y, 64), d)
    out, taken = [], set()
    heap = [(-len(others), p) for p, others in near.items()]
    heapq.heapify(heap)
    while heap:
        n, c = heapq.heappop(heap)
        if c in taken:
            continue
        group = {q: d for q, d in near[c].items() if q not in taken}
        if len(group) != -n:                       # stale count: queue it again
            if group:
                heapq.heappush(heap, (-len(group), c))
            continue
        taken |= {c, *group}
        out.append((c, group))
    return out
