"""Check the ledgers of this case study and work out its result tables again. Works offline.

    python examples/case-study/check.py            compare with the tables in the two READMEs
    python examples/case-study/check.py --write    write the tables into the two READMEs

It needs the harness (`pip install .` in the top folder). The exit code is 0 if everything
matches and 1 if something does not.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

from tana_audit_harness import ledger
from tana_audit_harness.arbiter import run_arbiter
from tana_audit_harness.config import load_claims, load_config

HERE = Path(__file__).resolve().parent
READMES = (HERE / "README.md", HERE.parent.parent / "README.md")
MODELS = {"claude": "Claude Opus 5.6", "gpt": "GPT-6.3 Astra", "gemma": "Gemma 4 26B, 4-bit"}
OPPOSITE = {"HOLDS": "REFUTED", "REFUTED": "HOLDS"}
LETTER = {"HOLDS": "H", "REFUTED": "R", "UNSURE": "U", "MISSING": "-", None: "-"}


def check_arbiters(claims, expected) -> tuple[dict, list[str]]:
    """Run every arbiter on its claim and on a variant that has the other answer."""

    def both(claim):
        spec = claim.arbiter
        return run_arbiter(spec), run_arbiter(replace(spec, argv=[*spec.argv, "--opposite"]))

    with ThreadPoolExecutor(8) as pool:
        results = dict(zip([c.id for c in claims], pool.map(both, claims)))
    problems = []
    for cid, (on_claim, on_opposite) in results.items():
        wanted = expected[cid]["expected"]
        if on_claim["status"] != wanted:
            problems.append(f"{cid}: the arbiter says {on_claim['status']}, expected {wanted}")
        if on_opposite["status"] != OPPOSITE[wanted]:
            problems.append(f"{cid}: the arbiter does not tell the opposite variant apart")
    return {cid: on_claim for cid, (on_claim, _) in results.items()}, problems


def check_run(folder: Path, claims, routes: list[str], arbiters: dict) -> tuple[dict, list[str]]:
    """Validate one ledger and compare it with the claims and with the arbiters run just now."""
    path = folder / "verdicts.jsonl"
    records, problems = ledger.check(path, routes)
    later, wrong = ledger.check_summary(path)
    problems += wrong
    if later is None and not wrong:
        problems.append("no summary.json for this ledger")
    elif later:
        problems.append("records after the end of the run")
    if [(r["claim_id"], r["claim"]) for r in records] != [(c.id, c.claim) for c in claims]:
        problems.append("not the claims of claims.jsonl, each once and in the same order")
    for record in records:
        now, then = arbiters.get(record["claim_id"]), record["arbiter"] or {}
        if now and any(now[k] != then.get(k) for k in ("command", "status", "stdout_sha256", "stderr_sha256")):
            problems.append(f"{record['claim_id']}: the arbiter does not give the recorded result")
    return {r["claim_id"]: r for r in records}, [f"{folder.name}: {p}" for p in problems]


def outcome(verdict: str | None, wanted: str) -> str:
    if verdict in ("HOLDS", "REFUTED"):
        return "right" if verdict == wanted else "wrong"
    return "unsure" if verdict == "UNSURE" else "none"


def blocks(runs: list[dict], expected: dict, routes: list[str]) -> dict[str, str]:
    """Return the generated parts of the two READMEs, as Markdown."""
    total = len(expected)
    votes = {route: {cid: [run[cid]["route_verdicts"][route]["verdict"] for run in runs] for cid in expected}
             for route in routes}
    majority = {cid: [run[cid]["model_majority"] for run in runs] for cid in expected}
    final = {cid: [run[cid]["final_verdict"] for run in runs] for cid in expected}

    def row(name, verdicts):
        counts = [Counter(outcome(v[n], expected[cid]["expected"]) for cid, v in verdicts.items())
                  for n in range(len(runs))]
        cells = [" / ".join(str(c[key]) for c in counts) for key in ("right", "wrong", "unsure", "none")]
        stable = sum(len(set(v)) == 1 for v in verdicts.values())
        return f"| {name} | {' | '.join(cells)} | {stable} of {total} |"

    results = [
        "| | right | wrong | unsure | no verdict | same in all runs |",
        "|---|---|---|---|---|---|",
        *(row(MODELS[route], votes[route]) for route in routes),
        row("majority of the three", majority),
        row("**with the arbiters**", final),
        "",
        f"Each cell gives run 1 / run 2 / run 3. Every run has the same {total} claims "
        f"({', '.join(f'{topic}: {n}' for topic, n in Counter(e['topic'] for e in expected.values()).items())}). "
        f"{sum(e['expected'] == 'HOLDS' for e in expected.values())} are true and "
        f"{sum(e['expected'] == 'REFUTED' for e in expected.values())} are false.",
    ]
    answers = [(run[cid]["route_verdicts"][route], expected[cid]["expected"])
               for run in runs for cid in expected for route in routes]
    missing = Counter("bad format" if "invalid_response" in a["error"] else "no reply"
                      for a, _ in answers if a["verdict"] == "MISSING")
    valid = Counter(a["confidence"] for a, _ in answers if a["verdict"] != "MISSING")
    wrong = Counter(a["confidence"] for a, wanted in answers if outcome(a["verdict"], wanted) == "wrong")
    always_right = [cid for cid in expected if all(set(votes[r][cid]) == {expected[cid]["expected"]} for r in routes)]
    overruled = [[cid for cid in expected if run[cid]["arbiter_overruled_majority"]] for run in runs]
    together = [[cid for cid in expected
                 if {votes[r][cid][n] for r in routes} == {OPPOSITE[expected[cid]["expected"]]}]
                for n in range(len(runs))]

    def per_run(lists):
        return "; ".join(f"run {n}: {len(ids)}{' (' + ', '.join(ids) + ')' if ids else ''}"
                         for n, ids in enumerate(lists, 1))

    details = [
        f"- All three models were right in all runs on {len(always_right)} of the {total} claims.",
        f"- The majority was wrong and an arbiter corrected it: {per_run(overruled)}.",
        f"- All three models agreed on the wrong answer: {per_run(together)}.",
        f"- Of the {len(answers)} model answers, {missing['bad format']} had a wrong format and "
        f"{missing['no reply']} never came.",
        f"- {valid['high']} of the {valid.total()} valid answers claimed `high` confidence, "
        f"among them {wrong['high']} of the {wrong.total()} wrong ones.",
    ]

    def letters(verdicts):
        return " ".join(LETTER[v] for v in verdicts)

    listing = [
        f"| claim | | truth | {' | '.join(MODELS[r] for r in routes)} | majority |",
        "|---|---|---|" + "---|" * (len(routes) + 1),
    ]
    for cid, entry in expected.items():
        cells = [letters(votes[r][cid]) for r in routes] + [letters(majority[cid])]
        right = {LETTER[entry["expected"]]}
        cells = [c if set(c.split()) == right else f"**{c}**" for c in cells]
        listing.append(f"| {cid} | {entry['title']} | {LETTER[entry['expected']]} | {' | '.join(cells)} |")
    return {"results": "\n".join(results), "details": "\n".join(details), "all claims": "\n".join(listing)}


def update(generated: dict[str, str], write: bool) -> list[str]:
    """Compare the text between the markers in the two READMEs with ``generated``, or replace it."""
    problems, found = [], set()
    for readme in READMES:
        old = text = readme.read_text(encoding="utf-8")
        name_of_file = readme.relative_to(HERE.parent.parent)
        for name, block in generated.items():
            start, end = f"<!-- {name}: written by check.py -->\n", f"\n<!-- end of {name} -->"
            if start not in text or end not in text:
                continue
            found.add(name)
            head, rest = text.split(start, 1)
            published, tail = rest.split(end, 1)
            if published != block:
                text = head + start + block + end + tail
                if not write:
                    problems.append(f"{name_of_file}: the part '{name}' is not up to date")
        if write and text != old:
            readme.write_text(text, encoding="utf-8")
            print(f"wrote {name_of_file}")
    return problems + [f"no README has the part '{name}'" for name in generated if name not in found]


def main(argv: list[str]) -> int:
    if argv not in ([], ["--write"]):
        print(__doc__)
        return 64
    os.chdir(HERE)  # the arbiters are given as paths relative to this folder
    claims = load_claims("claims.jsonl")
    routes = [route.name for route in load_config("audit.json").routes]
    expected = json.loads(Path("expected.json").read_text(encoding="utf-8"))
    problems = []
    if [c.id for c in claims] != list(expected):
        problems.append("claims.jsonl and expected.json do not list the same claims")
    for claim in claims:
        source = expected[claim.id].get("source")
        if claim.context != (Path(source).read_text(encoding="utf-8") if source else None):
            problems.append(f"{claim.id}: the context is not the text of {source}")
    arbiters, wrong = check_arbiters(claims, expected)
    problems += wrong
    print(f"arbiters: {len(claims)} run on the claim and on its opposite, {len(wrong)} problem(s)")

    runs = []
    for folder in sorted(Path("ledgers").glob("run-*")):
        records, wrong = check_run(folder, claims, routes, arbiters)
        digest = hashlib.sha256((folder / "verdicts.jsonl").read_bytes()).hexdigest()
        print(f"{folder.name}: {len(records)} records, {len(wrong)} problem(s), sha256 {digest[:16]}...")
        problems += wrong
        runs.append(records)
    if not runs:
        problems.append("there are no ledgers")
    if not problems:
        generated = blocks(runs, expected, routes)
        print(f"\n{generated['results']}\n\n{generated['details']}\n")
        problems += update(generated, argv == ["--write"])
    for problem in problems:
        print(f"PROBLEM {problem}")
    print("FAILED" if problems else "OK")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
