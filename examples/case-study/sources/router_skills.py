# From https://github.com/zhouyi-xiaoxiao/cascaded-bt-ucb-router
# at commit a27d4729a9cdd0bdaef30cd3448f7e94045be122,
# src/cascaded_bt_ucb/linalg.py and src/cascaded_bt_ucb/bradley_terry.py. MIT License.
from __future__ import annotations

import math
from typing import Dict, List, Mapping, Sequence

Matrix = List[List[float]]

def dot(a: Sequence[float], b: Sequence[float]) -> float:
    total = 0.0
    for x, y in zip(a, b):
        total += x * y
    return total


def mat_vec(a: Matrix, x: Sequence[float]) -> List[float]:
    return [dot(row, x) for row in a]


def inverse(a: Matrix) -> Matrix:
    """Gauss-Jordan inverse with partial pivoting; raises ValueError if singular."""
    n = len(a)
    aug = [list(row) + [1.0 if i == j else 0.0 for j in range(n)] for i, row in enumerate(a)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(aug[r][col]))
        if abs(aug[pivot][col]) < 1e-12:
            raise ValueError("matrix is singular")
        aug[col], aug[pivot] = aug[pivot], aug[col]
        divisor = aug[col][col]
        pivot_row = [value / divisor for value in aug[col]]
        aug[col] = pivot_row
        for row in range(n):
            factor = aug[row][col]
            if row != col and factor:
                aug[row] = [value - factor * p for value, p in zip(aug[row], pivot_row)]
    return [row[n:] for row in aug]


def win_probability(skill_a: float, skill_b: float) -> float:
    z = skill_a - skill_b
    if z >= 0:
        return 1.0 / (1.0 + math.exp(-z))
    return math.exp(z) / (1.0 + math.exp(z))


def _log_sigmoid(z: float) -> float:
    return -math.log1p(math.exp(-z)) if z >= 0 else z - math.log1p(math.exp(z))


def fit_skills(arms: Sequence[str], wins: Mapping[str, Mapping[str, float]],
               ridge: float = 1.0, tolerance: float = 1e-9, max_iterations: int = 100) -> Dict[str, float]:
    """Return the penalised maximum-likelihood skill of every arm (damped Newton)."""
    if ridge <= 0:
        raise ValueError("ridge must be positive")
    n = len(arms)
    w = [[float(wins.get(a, {}).get(b, 0.0)) if a != b else 0.0 for b in arms] for a in arms]
    s = [0.0] * n

    def objective(values: Sequence[float]) -> float:
        total = 0.0
        for i in range(n):
            for j in range(n):
                if w[i][j]:
                    total += w[i][j] * _log_sigmoid(values[i] - values[j])
        return total - 0.5 * ridge * dot(values, values)

    current = objective(s)
    for _ in range(max_iterations):
        gradient = [-ridge * value for value in s]
        curvature = [[ridge if i == j else 0.0 for j in range(n)] for i in range(n)]
        for i in range(n):
            for j in range(i + 1, n):
                games = w[i][j] + w[j][i]
                if not games:
                    continue
                p = win_probability(s[i], s[j])
                surplus = w[i][j] - games * p
                gradient[i] += surplus
                gradient[j] -= surplus
                h = games * p * (1.0 - p)
                curvature[i][i] += h
                curvature[j][j] += h
                curvature[i][j] -= h
                curvature[j][i] -= h
        if max((abs(g) for g in gradient), default=0.0) < tolerance:
            break
        step = mat_vec(inverse(curvature), gradient)
        scale = 1.0
        while scale > 1e-10:
            candidate = [value + scale * d for value, d in zip(s, step)]
            value = objective(candidate)
            if value >= current:
                break
            scale *= 0.5
        else:
            break
        s, current = candidate, value
    return dict(zip(arms, s))
