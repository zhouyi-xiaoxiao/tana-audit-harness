"""Arbiters for claims a01 to a09: algorithms and data structures."""

from __future__ import annotations

import itertools
import math
import random
import sys
from fractions import Fraction
from functools import lru_cache

from common import arbiter, main, same


@arbiter("a01", coins=(1, 5, 10, 25, 50))
def greedy_change(coins=(1, 5, 10, 20, 25, 50)):
    # A smallest counterexample is below the sum of the two largest coins (Kozen and Zaks, 1994).
    # Ten times that is searched here.
    limit = 10 * (coins[-1] + coins[-2])
    best = [0] + [math.inf] * limit
    for amount in range(1, limit + 1):
        best[amount] = 1 + min(best[amount - c] for c in coins if c <= amount)
    for amount in range(1, limit + 1):
        rest, used = amount, []
        for coin in reversed(coins):
            used += [coin] * (rest // coin)
            rest %= coin
        if len(used) != best[amount]:
            return False, f"amount {amount}: greedy uses {used}, the best is {best[amount]} coins"
    return True, f"greedy is optimal for every amount up to {limit}"


@arbiter("a02", claimed=19)
def binary_search_probes(claimed=20, size=1_000_000):
    @lru_cache(None)
    def depth(n):
        return 0 if n == 0 else 1 + max(depth((n - 1) // 2), depth(n // 2))

    deepest, found, stack = 0, 0, [(0, size, 1)]
    while stack:  # visit every element at the probe that finds it
        low, high, probe = stack.pop()
        middle = (low + high) // 2
        found, deepest = found + 1, max(deepest, probe)
        if low < middle:
            stack.append((low, middle, probe + 1))
        if middle + 1 < high:
            stack.append((middle + 1, high, probe + 1))
    if found != size:
        raise RuntimeError("some elements were never probed")
    worst = same(depth(size), deepest)
    return worst <= claimed, f"the worst case takes {worst} probes"


@arbiter("a03", claimed=148)
def minimum_and_maximum(claimed=198, size=100):
    # Upper bound: compare in pairs, then look for the minimum among the smaller ones and the
    # maximum among the larger ones. The number of comparisons does not depend on the input.
    def in_pairs(values):
        small, large, comparisons = [], [], 0
        for a, b in zip(values[::2], values[1::2]):
            comparisons += 1
            small.append(min(a, b))
            large.append(max(a, b))
        low, high = small[0], large[0]
        for a, b in zip(small[1:], large[1:]):
            comparisons += 2
            low, high = min(low, a), max(high, b)
        return low, high, comparisons

    rng, used = random.Random(1), set()
    for _ in range(2000):
        values = [rng.randrange(150) for _ in range(size)]
        low, high, comparisons = in_pairs(values)
        if (low, high) != (min(values), max(values)):
            raise RuntimeError("the algorithm is wrong")
        used.add(comparisons)

    # Lower bound: an adversary answers so that each comparison tells as little as possible.
    # `fresh` values were never compared, `winners` always won, `losers` always lost.
    cost = {}
    for total in range(2, size + 1):
        for fresh in range(total + 1):
            for winners in range(total - fresh + 1):
                losers = total - fresh - winners
                if (fresh, winners, losers) == (0, 1, 1):
                    cost[fresh, winners, losers] = 0
                    continue
                after = [
                    (fresh - 2, winners + 1, losers + 1),
                    (fresh - 1, winners, losers + 1) if winners else None,
                    (fresh - 1, winners + 1, losers) if losers else None,
                    (fresh, winners - 1, losers) if winners > 1 else None,
                    (fresh, winners, losers - 1) if losers > 1 else None,
                ]
                known = [cost[s] for s in after if s in cost]
                if known:
                    cost[fresh, winners, losers] = 1 + min(known)
    needed = same(cost[size, 0, 0], *used)
    return needed >= claimed, f"{needed} comparisons are enough and necessary"


@arbiter("a04", contiguous=True)
def subsequence_and_supersequence(contiguous=False):
    def parts(s):
        if contiguous:
            return {s[i:j] for i in range(len(s) + 1) for j in range(i, len(s) + 1)}
        return {"".join(c) for n in range(len(s) + 1) for c in itertools.combinations(s, n)}

    def shortest_supersequence(a, b):
        level, steps = {(0, 0)}, 0
        while (len(a), len(b)) not in level:  # add one letter at a time
            level = {(i + (a[i:i + 1] == c), j + (b[j:j + 1] == c)) for i, j in level for c in "abc"}
            steps += 1
        return steps

    words = ["".join(w) for n in range(6) for w in itertools.product("ab", repeat=n)]
    words += ["".join(w) for n in range(4) for w in itertools.product("abc", repeat=n)]
    subsets = {w: parts(w) for w in words}
    for a, b in itertools.product(subsets, repeat=2):
        common_length = max(map(len, subsets[a] & subsets[b]))
        together = shortest_supersequence(a, b)
        if common_length + together != len(a) + len(b):
            return False, f"{a!r} and {b!r}: {common_length} + {together} != {len(a)} + {len(b)}"
    return True, f"equal for all {len(subsets) ** 2} pairs tried"


@arbiter("a05", swaps=False)
def alignment_distance_triangle(swaps=True):
    def by_prefix(a, b):
        d = [[i + j if i * j == 0 else 0 for j in range(len(b) + 1)] for i in range(len(a) + 1)]
        for i in range(1, len(a) + 1):
            for j in range(1, len(b) + 1):
                d[i][j] = min(d[i - 1][j] + 1, d[i][j - 1] + 1,
                              d[i - 1][j - 1] + (a[i - 1] != b[j - 1]))
                if swaps and i > 1 and j > 1 and a[i - 2:i] == b[j - 2:j][::-1]:
                    d[i][j] = min(d[i][j], d[i - 2][j - 2] + 1)
        return d[-1][-1]

    @lru_cache(None)
    def by_first_letter(a, b):
        if not a or not b:
            return len(a) + len(b)
        choices = [1 + by_first_letter(a[1:], b), 1 + by_first_letter(a, b[1:]),
                   (a[0] != b[0]) + by_first_letter(a[1:], b[1:])]
        if swaps and len(a) > 1 and len(b) > 1 and a[:2] == b[1::-1]:
            choices.append(1 + by_first_letter(a[2:], b[2:]))
        return min(choices)

    words = ["".join(w) for n in range(4) for w in itertools.product("ABC", repeat=n)]
    d = {(a, b): same(by_prefix(a, b), by_first_letter(a, b)) for a in words for b in words}
    for a, b, c in itertools.product(words, repeat=3):
        if d[a, c] > d[a, b] + d[b, c]:
            return False, f"d({a},{c}) = {d[a, c]} but d({a},{b}) + d({b},{c}) = {d[a, b] + d[b, c]}"
    return True, f"no counterexample among {len(words) ** 3} triples"


@arbiter("a06", percent=Fraction(1, 2))
def bloom_filter(percent=Fraction(1), stored=1000, bits=10_000, hashes=7):
    throws = stored * hashes

    def stirling(n, k):  # ways to split n things into k groups
        return sum((-1) ** (k - i) * math.comb(k, i) * i ** n for i in range(k + 1)) // math.factorial(k)

    # The query hits j different bits; all of them have to be set (inclusion and exclusion).
    by_query = Fraction(0)
    for j in range(1, hashes + 1):
        hit_j = Fraction(stirling(hashes, j) * math.perm(bits, j), bits ** hashes)
        all_set = sum((-1) ** i * math.comb(j, i) * Fraction(bits - i, bits) ** throws for i in range(j + 1))
        by_query += hit_j * all_set
    # The same as the mean of (set bits / bits) ** hashes, from the moments of the clear bits.
    clear = [sum(stirling(n, r) * math.perm(bits, r) * Fraction(bits - r, bits) ** throws
                 for r in range(n + 1)) for n in range(hashes + 1)]
    by_moments = sum((-1) ** n * math.comb(hashes, n) * clear[n] * bits ** (hashes - n)
                     for n in range(hashes + 1)) / Fraction(bits) ** hashes
    rate = same(by_query, by_moments)
    return rate < percent / 100, f"expected false-positive rate {float(rate):.4%}"


NETWORK = ((0, 3), (1, 4), (0, 2), (1, 3), (0, 1), (2, 4), (1, 2), (3, 4), (2, 3))


@arbiter("a07", network=NETWORK)
def sorting_network(network=((0, 3), (1, 4), (0, 2), (1, 3), (0, 1), (1, 2), (2, 4), (3, 4), (2, 3))):
    def run(values):
        values = list(values)
        for i, j in network:
            if values[i] > values[j]:
                values[i], values[j] = values[j], values[i]
        return values

    bits = [v for v in itertools.product((0, 1), repeat=5) if run(v) != sorted(v)]
    orders = [v for v in itertools.permutations(range(1, 6)) if run(v) != sorted(v)]
    if bool(bits) != bool(orders):  # zero-one principle
        raise RuntimeError("the two checks disagree")
    if orders:
        first = list(orders[0])
        return False, f"{len(orders)} of 120 orders fail, for example {first} becomes {run(first)}"
    return True, "all 120 orders are sorted"


@arbiter("a08", order="kij")
def floyd_warshall_loop_order(order="ijk", size=4):
    def by_loops(weight):
        d = dict(weight)
        for x, y, z in itertools.product(range(size), repeat=3):
            step = dict(zip(order, (x, y, z)))
            i, j, k = step["i"], step["j"], step["k"]
            d[i, j] = min(d[i, j], d[i, k] + d[k, j])
        return d

    def by_relaxing(weight):
        d = dict(weight)
        for _ in range(size):
            d = {(i, j): min(d[i, k] + weight[k, j] for k in range(size)) for i, j in d}
        return d

    pairs = [(i, j) for i in range(size) for j in range(size)]
    edges = [p for p in pairs if p[0] != p[1]]
    for present in itertools.product((False, True), repeat=len(edges)):
        weight = {p: 0 if p[0] == p[1] else math.inf for p in pairs}
        weight.update({e: 1 for e, there in zip(edges, present) if there})
        got, right = by_loops(weight), by_relaxing(weight)
        for i, j in pairs:
            if got[i, j] != right[i, j]:
                used = [e for e, there in zip(edges, present) if there]
                return False, f"edges {used}: distance {i} to {j} is {right[i, j]}, the loops give {got[i, j]}"
    return True, f"right for all {2 ** len(edges)} graphs with {size} nodes and unit weights"


@arbiter("a09", paths=True)
def add_constant_to_edges(paths=False, size=5):
    nodes, edges = range(size), list(itertools.combinations(range(size), 2))

    def is_tree(chosen):
        reached = {0}
        for _ in nodes:
            reached |= {v for e in chosen if reached & set(e) for v in e}
        return len(reached) == size

    if paths:  # edge sets of the simple paths from the first node to the last
        choices = [frozenset(tuple(sorted(e)) for e in zip((0, *way), (*way, size - 1)))
                   for n in range(size - 1) for way in itertools.permutations(range(1, size - 1), n)]
    else:
        choices = [c for c in itertools.combinations(edges, size - 1) if is_tree(c)]
        if len(choices) != size ** (size - 2):
            raise RuntimeError("wrong number of spanning trees")

    def best(weight):
        totals = [sum(weight[e] for e in c) for c in choices]
        return {i for i, t in enumerate(totals) if t == min(totals)}

    rng = random.Random(1)
    for trial in range(300):
        weight = {e: rng.randrange(-3, 10) for e in edges}
        constant = rng.choice([-20, -1, 1, 5, 40])
        if best(weight) != best({e: w + constant for e, w in weight.items()}):
            return False, f"trial {trial}: adding {constant} changes the best choice"
    return True, "the same trees stay minimal in all 300 trials"


if __name__ == "__main__":
    sys.exit(main())
