"""Arbiters for claims m01 to m10: small mathematical statements."""

from __future__ import annotations

import itertools
import math
import sys
from fractions import Fraction

from common import arbiter, main, same


@arbiter("m01", claimed=204_227)
def partitions_of_50(claimed=204_226):
    # Count by largest part.
    by_part = [1] + [0] * 50
    for part in range(1, 51):
        for total in range(part, 51):
            by_part[total] += by_part[total - part]
    # Euler's pentagonal number recurrence.
    euler = [1]
    for n in range(1, 51):
        value, k = 0, 1
        while k * (3 * k - 1) // 2 <= n:
            sign = 1 if k % 2 else -1
            value += sign * euler[n - k * (3 * k - 1) // 2]
            if k * (3 * k + 1) // 2 <= n:
                value += sign * euler[n - k * (3 * k + 1) // 2]
            k += 1
        euler.append(value)
    count = same(by_part[50], euler[50])
    return count == claimed, f"50 has {count} partitions"


@arbiter("m02", claimed=22_560)
def invertible_binary_matrices(claimed=20_160):
    rows = list(itertools.product((0, 1), repeat=4))
    # 2x2 minors of the top two and bottom two rows (Laplace expansion).
    pairs = [(0, 1), (0, 2), (0, 3), (1, 2), (1, 3), (2, 3)]
    signs = [1, -1, 1, 1, -1, 1]
    minors = [[a[i] * b[j] - a[j] * b[i] for i, j in pairs] for a in rows for b in rows]
    laplace = sum(
        1 for top in minors for low in minors
        if sum(s * top[n] * low[5 - n] for n, s in enumerate(signs)))

    # Bareiss elimination on every choice of four different rows; the order does not matter.
    def determinant(m):
        m, sign, previous = [list(r) for r in m], 1, 1
        for k in range(3):
            pivot = next((r for r in range(k, 4) if m[r][k]), None)
            if pivot is None:
                return 0
            if pivot != k:
                m[k], m[pivot], sign = m[pivot], m[k], -sign
            for i in range(k + 1, 4):
                for j in range(k + 1, 4):
                    m[i][j] = (m[i][j] * m[k][k] - m[i][k] * m[k][j]) // previous
            previous = m[k][k]
        return sign * m[3][3]

    elimination = 24 * sum(1 for four in itertools.combinations(rows, 4) if determinant(four))
    count = same(laplace, elimination)
    return count == claimed, f"{count} of 65536 matrices are invertible over the reals"


@arbiter("m03", claimed=44)
def period_of_1_over_89(claimed=88):
    order = next(k for k in range(1, 89) if pow(10, k, 89) == 1)
    remainder, seen = 1, {}
    while remainder not in seen:  # long division
        seen[remainder] = len(seen)
        remainder = remainder * 10 % 89
    period = same(order, len(seen) - seen[remainder])
    return period == claimed, f"1/89 repeats after {period} digits"


@arbiter("m04", claimed=87)
def triple_birthday(claimed=88):
    def no_triple(people):
        # Choose `pairs` days shared by two people; the others have different days.
        total = Fraction(0)
        for pairs in range(people // 2 + 1):
            single = people - 2 * pairs
            if pairs + single <= 365:
                total += Fraction(
                    math.comb(365, pairs) * math.comb(365 - pairs, single) * math.factorial(people),
                    2 ** pairs * 365 ** people)
        return total

    def no_triple_by_day(people):
        # Coefficient of x^people / people! in (1 + x + x^2/2)^365, by repeated multiplication.
        poly = [Fraction(1)] + [Fraction(0)] * people
        for _ in range(365):
            for n in range(people, -1, -1):
                poly[n] += (poly[n - 1] if n > 0 else 0) + (poly[n - 2] / 2 if n > 1 else 0)
        return poly[people] * math.factorial(people) / Fraction(365) ** people

    before = 1 - same(no_triple(claimed - 1), no_triple_by_day(claimed - 1))
    at = 1 - same(no_triple(claimed), no_triple_by_day(claimed))
    half = Fraction(1, 2)
    return before < half <= at, (
        f"probability {float(before):.6f} with {claimed - 1} people, {float(at):.6f} with {claimed}")


@arbiter("m05", claimed=42)
def rolls_until_two_sixes(claimed=36):
    # E0 = 1 + 5/6 E0 + 1/6 E1 and E1 = 1 + 5/6 E0, solved exactly.
    p = Fraction(1, 6)
    e0 = (1 + p) / (1 - (1 - p) - p * (1 - p))
    # The same from the distribution: sum of P(no double six in n rolls).
    fresh, after_six, expected = 1.0, 0.0, 0.0
    for _ in range(4000):
        expected += fresh + after_six
        fresh, after_six = (fresh + after_six) * 5 / 6, fresh / 6
    if abs(expected - e0) > 1e-9:
        raise RuntimeError("independent calculations disagree")
    return e0 == claimed, f"expected number of rolls is {e0}"


@arbiter("m06", claimed=8)
def multiplicity_of_3003(claimed=6):
    target, places = 3003, set()
    for k in range(1, 16):  # C(n, k) >= C(2k, k) > 3003 for k > 7 unless k is near n
        n = 2 * k
        while math.comb(n, k) < target:
            n += 1
        if math.comb(n, k) == target:
            places |= {(n, k), (n, n - k)}
    row, by_rows = [1], 0
    for n in range(1, target + 1):  # every row that can contain 3003, capped above the target
        row = [1] + [min(a + b, target + 1) for a, b in zip(row, row[1:40])] + [1] * (n < 40)
        half = row[: n // 2 + 1]
        by_rows += sum((1 if 2 * k == n else 2) for k, value in enumerate(half) if value == target)
    count = same(len(places), by_rows)
    return count == claimed, f"3003 appears {count} times"


@arbiter("m07", table=((7, 3), (2, 4)))
def fisher_exact(table=((8, 2), (1, 5))):
    (a, b), (c, d) = table
    row, column, n = a + b, a + c, a + b + c + d

    def weight(x):  # tables with these margins and x in the first cell
        return math.comb(column, x) * math.comb(n - column, row - x)

    observed = weight(a)
    cells = range(max(0, row + column - n), min(row, column) + 1)
    by_formula = Fraction(sum(weight(x) for x in cells if weight(x) <= observed), math.comb(n, row))
    # The same by listing every way to pick who is in the first row.
    counts: dict[int, int] = {}
    for group in itertools.combinations(range(n), row):
        x = sum(1 for person in group if person < column)
        counts[x] = counts.get(x, 0) + 1
    by_listing = Fraction(sum(v for v in counts.values() if v <= counts[a]), sum(counts.values()))
    p = same(by_formula, by_listing)
    return p < Fraction(1, 20), f"two-sided p = {float(p):.6f}"


@arbiter("m08", claimed=116)
def digit_sum(claimed=115):
    value, by_division = 2 ** 100, 0
    while value:
        value, digit = divmod(value, 10)
        by_division += digit
    total = same(by_division, sum(map(int, str(1 << 100))))
    return total == claimed, f"the digits of 2^100 add up to {total}"


@arbiter("m09", claimed=12_366)
def harmonic_exceeds_10(claimed=12_367):
    # Integer arithmetic with bounds: `low` / scale <= H_n < (`low` + n) / scale.
    scale, low, n = 10 ** 30, 0, 0
    while low <= 10 * scale:
        n += 1
        low += scale // n
    if low - scale // n + (n - 1) > 10 * scale:
        raise RuntimeError("rounding is too coarse to decide")
    exact = Fraction(0)
    for k in range(1, 201):
        exact += Fraction(1, k)
    # Euler-Maclaurin from n = 200 as an independent check.
    def harmonic(m):
        tail = math.log(m / 200) + (1 / m - 1 / 200) / 2 - (1 / m ** 2 - 1 / 200 ** 2) / 12
        return float(exact) + tail
    first = same(n, next(m for m in range(12_000, 13_000) if harmonic(m) > 10))
    return first == claimed, f"H_n first exceeds 10 at n = {first}"


@arbiter("m10", longer=6, shorter=5)
def best_of_seven(longer=7, shorter=6):
    def by_formula(games):  # the winner takes the last game and three of the others
        return Fraction(2 * math.comb(games - 1, 3), 2 ** games)

    lengths = []
    for results in itertools.product((0, 1), repeat=7):
        lengths.append(next(n for n in range(4, 8) if 4 in (sum(results[:n]), n - sum(results[:n]))))

    def by_listing(games):
        return Fraction(lengths.count(games), 2 ** 7)

    long, short = (same(by_formula(g), by_listing(g)) for g in (longer, shorter))
    return long > short, f"P({longer} games) = {long}, P({shorter} games) = {short}"


if __name__ == "__main__":
    sys.exit(main())
