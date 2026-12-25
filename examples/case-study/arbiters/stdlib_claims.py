"""Arbiters for claims s01 to s12: behaviour of the Python standard library.

They run the behaviour in question on the interpreter that runs the arbiter.
"""

from __future__ import annotations

import asyncio
import csv
import datetime
import functools
import io
import json
import os
import random
import re
import subprocess
import sys
from fractions import Fraction

from common import arbiter, main


@arbiter("s01", first=3.0, second=Fraction(3))
def lru_cache_int_and_float(first=3, second=3.0):
    ran = []

    @functools.lru_cache
    def f(x):
        ran.append(x)

    f(first)
    f(second)
    entries = f.cache_info().currsize
    if entries != len(ran):
        raise RuntimeError("the cache and the calls disagree")
    return len(ran) == 1, f"the body ran {len(ran)} times, {entries} cache entries"


@arbiter("s02", claimed="-a-b--d-")
def substitute_empty_matches(claimed="-a-b-d-"):
    result = re.sub("x*", "-", "abxd")
    return result == claimed, f"the result is {result!r}"


@arbiter("s03", text="0o10")
def int_base_zero(text="010"):
    try:
        result = int(text, 0)
    except ValueError:
        return False, "ValueError"
    return result == 8, f"the result is {result}"


@arbiter("s04", cancel_gather=True)
def gather_cancels_the_others(cancel_gather=False):
    async def run():
        release, outcome = asyncio.Event(), []

        async def fails():
            raise KeyError

        async def slow():
            try:
                await release.wait()
                outcome.append("finished")
            except asyncio.CancelledError:
                outcome.append("cancelled")
                raise

        other = asyncio.ensure_future(slow())
        if cancel_gather:
            together = asyncio.gather(asyncio.sleep(60), other)
            await asyncio.sleep(0)
            together.cancel()
        else:
            together = asyncio.gather(fails(), other)
        try:
            await together
        except (KeyError, asyncio.CancelledError):
            pass
        for _ in range(5):  # a cancellation would arrive now
            await asyncio.sleep(0)
        release.set()
        await asyncio.wait([other])
        return outcome

    outcome = asyncio.run(run())
    if len(outcome) != 1:
        raise RuntimeError(f"unexpected outcome {outcome}")
    return outcome == ["cancelled"], f"the other awaitable was {outcome[0]}"


@arbiter("s05", letter="I")
def lower_keeps_length(letter="\u0130"):
    length = len(letter.lower())
    return length == 1, f"the length is {length}"


@arbiter("s06", data={1: "a", "2": "b"})
def json_repeats_a_key(data={1: "a", "1": "b"}):
    keys = [key for key, _ in json.loads(json.dumps(data), object_pairs_hook=list)]
    return keys.count("1") == 2, f"keys in the JSON text: {keys}"


@arbiter("s07", separator="\r")
def splitlines_vertical_tab(separator="\x0b"):
    text = f"a{separator}b"
    as_str, as_bytes = len(text.splitlines()), len(text.encode().splitlines())
    return (as_str, as_bytes) == (2, 1), f"str gives {as_str} items, bytes gives {as_bytes}"


@arbiter("s08", expression="random.Random(hash('x')).random()")
def string_seed_in_other_processes(expression="random.Random('x').random()"):
    results = set()
    for hash_seed in ("0", "1", "2", "random"):
        done = subprocess.run(
            [sys.executable, "-c", f"import random; print({expression})"],
            env={**os.environ, "PYTHONHASHSEED": hash_seed}, capture_output=True, text=True, check=True)
        results.add(done.stdout)
    many = len(results) > 1
    return not many, f"{'different numbers' if many else 'one number'} in 4 processes"


@arbiter("s09", parse=datetime.date.fromisoformat)
def date_without_zeros(parse=lambda text: datetime.datetime.strptime(text, "%Y-%m-%d").date()):
    try:
        result = parse("2026-2-9")
    except ValueError:
        return False, "ValueError"
    return result == datetime.date(2026, 2, 9), f"the result is {result}"


@arbiter("s10", dialect="unix")
def csv_line_ending(dialect="excel"):
    out = io.StringIO(newline="")
    csv.writer(out, dialect).writerow([1, 2])
    plain = io.StringIO(newline="")
    csv.writer(plain).writerow([1, 2])
    if dialect == "excel" and out.getvalue() != plain.getvalue():
        raise RuntimeError("excel is not the default dialect")
    return out.getvalue() == "1,2\r\n", f"the row is written as {out.getvalue()!r}"


@arbiter("s11", in_place=True)
def dict_or_list_of_pairs(in_place=False):
    result = {"a": 1}
    try:
        if in_place:
            result |= [("b", 2)]
        else:
            result = result | [("b", 2)]
    except TypeError:
        return False, "TypeError"
    return result == {"a": 1, "b": 2}, f"the result is {result}"


@arbiter("s12", sort=lambda rows, key: sorted(rows, key=key)[::-1])
def reverse_sort_is_stable(sort=lambda rows, key: sorted(rows, key=key, reverse=True)):
    rng = random.Random(1)
    for trial in range(500):
        rows = [(rng.randrange(4), position) for position in range(rng.randrange(2, 40))]
        result = sort(rows, lambda row: row[0])
        if result != sorted(rows, key=lambda row: (-row[0], row[1])):
            return False, f"trial {trial}: rows with equal keys changed their order"
    return True, "rows with equal keys kept their order in 500 lists"


if __name__ == "__main__":
    sys.exit(main())
