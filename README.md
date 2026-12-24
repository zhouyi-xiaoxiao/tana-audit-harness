# tana-audit-harness

A small, dependency-free Python harness for **triangulated adversarial audits**
("TANA") of a set of claims.

Several heterogeneous model *routes* judge each claim independently and in
parallel. Where they disagree, a **computable arbiter command** decides:
ground truth beats model authority. Every judgement is written to an
append-only, hash-chained **ledger**, and a **quorum gate** guarantees that a
route that failed, timed out or answered garbage is never silently counted as
"clean".

```
            +-----------+
claim ----> | route-a   | --\
            +-----------+    \        +-----------+      +----------------+
            | route-b   | ----+-----> |  decide   | ---> | verdicts.jsonl |
            +-----------+    /        |  (quorum) |      | summary.json   |
            | route-c   | --/   +---> +-----------+      +----------------+
            +-----------+       |
            arbiter argv -------+   (exit 0 = HOLDS, exit 1 = REFUTED)
```

## A real audit

Three models from three vendors judged the same claims in three runs, and a small program worked
out the answer to each claim. The claims, the programs and the rules were committed before the
first run.

<!-- results: written by check.py -->
| | right | wrong | unsure | no verdict | same in all runs |
|---|---|---|---|---|---|
| Claude Opus 5.6 | 39 / 39 / 39 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 39 of 39 |
| GPT-6.3 Astra | 38 / 38 / 38 | 1 / 1 / 1 | 0 / 0 / 0 | 0 / 0 / 0 | 39 of 39 |
| Gemma 4 26B, 4-bit | 25 / 23 / 25 | 6 / 6 / 6 | 0 / 0 / 0 | 8 / 10 / 8 | 36 of 39 |
| majority of the three | 39 / 39 / 39 | 0 / 0 / 0 | 0 / 0 / 0 | 0 / 0 / 0 | 39 of 39 |
| **with the arbiters** | 31 / 29 / 31 | 0 / 0 / 0 | 0 / 0 / 0 | 8 / 10 / 8 | 36 of 39 |

Each cell gives run 1 / run 2 / run 3. Every run has the same 39 claims (mathematics: 10, algorithms: 9, standard library: 12, own repositories: 8). 19 are true and 20 are false.
<!-- end of results -->

The majority was always right here, so the arbiters corrected nothing. What they add is evidence
that does not come from a model. GPT-6.3 Astra gave the same wrong answer to one claim in every
run, with high confidence. Many replies of the smallest model could not be read, and the harness
gives no final verdict on such a claim. That is why the last row has fewer right verdicts than the
row above it. Claude Opus 5.6 also helped to write the claims, so its score may be flattering.

The [case study](examples/case-study/) has the claims, the arbiters, the ledgers and a longer
account. After `pip install .`, this command checks the ledgers, runs every arbiter again and
works out the numbers above. It needs no network connection.

```bash
python examples/case-study/check.py
```

## Why

Asking one model "is this right?" gives you one opinion. Asking three models
and taking a majority vote still gives you opinions, and it hides failures: a
route that timed out looks exactly like a route that had no objection. This
harness exists to make three things impossible to skip.

## The three hard rules

1. **Ground-truth arbitration.** A claim may carry an arbiter: a command (argv
   list, no shell) whose exit code is the truth. Exit `0` means the claim
   HOLDS, exit `1` means it is REFUTED, anything else (other exit code, timeout,
   spawn failure) means the arbiter itself is MISSING. When the arbiter answers,
   it decides the claim regardless of how the models voted, and the ledger
   records when it overruled the model majority.
2. **Ledger.** Every claim produces one record in `verdicts.jsonl`
   (append-only, flushed and fsynced, schema-versioned, hash-chained). Every
   configured route appears in every record, with `MISSING` and an error string
   if it did not produce a valid answer. `tana-audit verify-ledger` checks the
   hash chain, re-derives each final verdict from the recorded evidence and
   compares the ledger with the digest in `summary.json`, so edited or truncated
   ledgers are detected.
3. **Quorum gate.** A run is `CONVERGED` only if every claim is HOLDS or
   REFUTED with every required route answering. Any missing route or arbiter
   makes the run `INCOMPLETE` (with per-route failure counts) unless it was
   *explicitly* waived with a reason and an approver; a waived run reports
   `CONVERGED_WITH_WAIVERS`, never plain `CONVERGED`. At least two non-waived
   answering routes are always required: you cannot waive your way down to a
   single-model audit.

## Install

Requires Python 3.10+ and nothing else (stdlib only).

```bash
pip install .            # or: pip install -e ".[test]" for development
tana-audit --version
```

## Quickstart (offline demo)

```bash
tana-audit demo                 # or: python -m tana_audit_harness demo --out ./demo-out
```

The demo uses scripted mock routes (no network) and real local arbiter
commands (`python -c ...`). It runs the same four claims twice:

| claim               | routes a / b / c               | arbiter | result                                   |
|---------------------|--------------------------------|---------|------------------------------------------|
| `c1-agreed`         | HOLDS / HOLDS / HOLDS          | none    | HOLDS                                    |
| `c2-disagreement`   | HOLDS / REFUTED / UNSURE       | exit 0  | HOLDS (arbiter settles it)               |
| `c3-wrong-majority` | HOLDS / HOLDS / HOLDS          | exit 1  | REFUTED (arbiter overrules the majority) |
| `c4-route-failure`  | HOLDS / HOLDS / *outage*       | none    | INCOMPLETE, then HOLDS once waived       |

Run 1 has no waiver and ends `INCOMPLETE` (exit 3). Run 2 adds an explicit
waiver for `route-c` and ends `CONVERGED_WITH_WAIVERS` (exit 0). `route-b`
also reports a different model identifier than configured on one claim, which
shows up in `summary.json` as `model_mismatch_routes`. The demo command itself
exits `0` when both runs produce exactly these statuses and both ledgers
validate, `1` otherwise.

The same data is in [`examples/demo/`](examples/demo/), so you can also run:

```bash
tana-audit run --config examples/demo/audit.json --claims examples/demo/claims.jsonl --out out/demo
tana-audit run --config examples/demo/audit.json --claims examples/demo/claims.jsonl --out out/demo-waived \
    --waive "route-c=provider outage during demo" --approved-by reviewer
tana-audit verify-ledger out/demo
```

## Real routes

See [`examples/audit.example.json`](examples/audit.example.json):

```json
{
  "arbiter_timeout_s": 120,
  "routes": [
    {"name": "route-a", "type": "openai", "base_url": "http://localhost:8000/v1",
     "model": "model-a", "api_key_env": "ROUTE_A_API_KEY", "timeout_s": 180},
    {"name": "route-b", "type": "anthropic", "base_url": "https://api.example.com",
     "model": "model-b", "api_key_env": "ROUTE_B_API_KEY", "timeout_s": 180},
    {"name": "route-c", "type": "cli", "argv": ["my-local-model-cli", "--json"],
     "model": "model-c", "timeout_s": 300}
  ],
  "waivers": []
}
```

```bash
export ROUTE_A_API_KEY=...   # keys come from the environment only
export ROUTE_B_API_KEY=...
tana-audit run --config audit.json --claims claims.jsonl --out runs/2026-01-01
```

Choose routes that are genuinely heterogeneous (different model families,
providers or local models); three copies of one model are not a triangulation.

### Adapters

| `type`      | request                                                                                  |
|-------------|------------------------------------------------------------------------------------------|
| `openai`    | `POST {base_url}/chat/completions`, `Authorization: Bearer <key>` if `api_key_env` is set  |
| `anthropic` | `POST {base_url}/v1/messages`, headers `x-api-key` and `anthropic-version`               |
| `cli`       | run `argv` (list, never through a shell; `{python}` is the running interpreter), prompt on stdin, reply on stdout, exit 0 required |
| `mock`      | in-process callable (`run_audit(..., callables={...})`) or a scripted `script`/`default` table |

**Design rule: no scraping.** Adapters talk only to documented,
OpenAI- or Anthropic-compatible HTTP APIs, to local command-line tools you
control, or to in-process callables. There is no web scraping, no browser
automation and no wrapper around consumer chat web UIs, and contributions
adding them will not be accepted. They violate terms of service, break
silently, and make an audit unreproducible.

### Secrets

* A route names the environment variable holding its key (`api_key_env`). The
  config loader rejects any field that looks like a literal credential
  (`api_key`, `token`, `secret`, `password`, `authorization`, `headers`, ...)
  and any value shaped like a key, without echoing the value.
* Keys are never logged, printed, or written to the ledger or summary. Error
  text and model reasoning are scrubbed of key values before being recorded.
* URLs with embedded credentials (`https://user:pass@...`) are rejected.

### Model reply contract

Each route is asked to reply with exactly one JSON object:

```json
{"verdict": "HOLDS", "confidence": "high", "reasoning": "short justification"}
```

`verdict` is `HOLDS`, `REFUTED` or `UNSURE`; `confidence` is `high`, `medium`
or `low`. The first JSON object with a verdict is taken from the reply, so code
fences and other text around it do no harm. Line breaks inside a string are
accepted, and so are backslashes that do not start a JSON escape, as in
`\Rightarrow`. Anything else that does not validate becomes `MISSING` with error
`invalid_response`. So does a reply that contains two different verdicts. An
optional `"model"` field is used as the reported model identifier when the
transport does not report one.

## Claims file

`claims.jsonl`, one object per line (`#` comments and blank lines allowed):

```json
{"id": "lemma-3", "claim": "merge_intervals() returns intervals sorted by start.",
 "proposed_by": "route-a", "context": "optional extra text for the models",
 "arbiter": {"argv": ["{python}", "-m", "pytest", "-q", "tests/test_intervals.py::test_sorted"], "timeout_s": 300}}
```

* `id`, `claim` required; `proposed_by` defaults to `"input"`.
* `arbiter.argv` is an argv list run without a shell. The exact token
  `{python}` is replaced by the running interpreter. The recorded command contains
  only a fixed label or the interpreter placeholder and a SHA-256 digest of
  the compact, ASCII-escaped JSON argument array. Rejected commands are
  withheld. Use relative paths and keep credentials out of all inputs.
* Arbiter commands are executed as given: treat claim files as trusted code.
* Python exits with `1` when an exception is not caught, and that reads as
  REFUTED. If an arbiter can fail for another reason than the claim being wrong,
  catch the exception and exit with a code other than `0` and `1`.

## Decision rules

Per claim, over the *required, non-waived* routes:

| situation                                                           | final verdict |
|---------------------------------------------------------------------|---------------|
| any such route MISSING                                              | `INCOMPLETE`  |
| fewer than 2 such routes                                            | `INCOMPLETE`  |
| arbiter configured but MISSING (exit not 0/1, timeout, spawn error) | `INCOMPLETE`  |
| arbiter answered                                                    | arbiter's verdict (overrule recorded) |
| no arbiter, all HOLDS                                               | `HOLDS`       |
| no arbiter, all REFUTED and at least one `high` confidence          | `REFUTED`     |
| no arbiter, any UNSURE, any disagreement, or REFUTED without `high` | `DISPUTED`    |

Routes may be marked `"required": false`; they are queried and recorded but do
not vote. Run status: `INCOMPLETE` if any claim is incomplete, else `DISPUTED`
if any claim is disputed, else `CONVERGED_WITH_WAIVERS` if any waiver is in
force, else `CONVERGED`.

### Waivers

Waivers are explicit and recorded: `{"route", "reason", "approved_by"}`, all
non-empty, either in the config's `waivers` list or via
`--waive ROUTE=REASON [--approved-by NAME]`. A waived route is still queried
and its answer (or failure) is still in the ledger; it just no longer counts
toward quorum.

## Outputs

### `verdicts.jsonl` (schema_version 1)

One record per claim, appended per run:

| field | meaning |
|---|---|
| `schema_version`, `run_id`, `timestamp` | identification |
| `prev_sha256` | SHA-256 of the previous raw line (`"0"*64` for the first) |
| `claim_id`, `claim`, `proposed_by` | the claim |
| `configured_routes`, `required_routes`, `waived_routes` | the quorum context |
| `route_verdicts` | route -> `{verdict, confidence, reasoning, error, latency_s, model, model_source}`; every configured route is present |
| `arbiter` | `null`, or `{command, exit_code, timed_out, stdout_sha256, stderr_sha256, duration_s, status, error}` |
| `waivers` | waivers in force |
| `model_majority`, `arbiter_overruled_majority` | did ground truth overrule the models? |
| `final_verdict`, `final_reason` | `HOLDS` / `REFUTED` / `DISPUTED` / `INCOMPLETE` |

Arbiter output is not stored, only hashed, so a reviewer can re-run the
command and compare hashes.

### `summary.json`

`run_id`, `started_at`, `ended_at`, `status`, `exit_code`, `n_claims`,
`verdict_counts`, `n_incomplete_claims`, `n_disputed_claims`,
`missing_routes` (route -> number of claims where it was MISSING),
`missing_arbiter`, `incomplete_claims`, `disputed_claims`, `arbiter_overrules`,
`waived`, `routes` (per route: `configured_model`, `reported_models`,
`model_sources`, `model_mismatch`), `model_mismatch_routes`, `ledger`,
`ledger_sha256`, and a per-claim list.

`reported_models` lists the model identifiers actually observed (from the API
response, else from the reply JSON, else the configured label), so a silent
server-side fallback to a different model is visible.

## Exit codes

| command | code | meaning |
|---|---|---|
| `run` | 0 | `CONVERGED` or `CONVERGED_WITH_WAIVERS` |
| `run` | 2 | `DISPUTED` |
| `run` | 3 | `INCOMPLETE` |
| any | 64 | usage or config error (argparse's default 2 is remapped so it cannot be confused with DISPUTED) |
| `verify-ledger` | 0 | valid ledger, no INCOMPLETE claim |
| `verify-ledger` | 1 | invalid ledger (missing route, broken hash chain, verdict not derivable from evidence, digest in `summary.json` does not match, ...) |
| `verify-ledger` | 3 | valid ledger, but at least one INCOMPLETE claim, or records of a later run that did not finish |
| `demo` | 0 / 1 | demo produced the documented statuses / did not |

## Python API

```python
from tana_audit_harness import parse_config, parse_claims, run_audit

cfg = parse_config({"routes": [
    {"name": "a", "type": "mock"}, {"name": "b", "type": "mock"}]})
claims = parse_claims([{"id": "c1", "claim": "2 + 2 == 4",
                        "arbiter": {"argv": ["{python}", "-c", "assert 2 + 2 == 4"]}}])
result = run_audit(cfg, claims, "out", callables={
    "a": lambda prompt, claim: {"verdict": "HOLDS", "confidence": "high", "reasoning": "ok"},
    "b": lambda prompt, claim: {"verdict": "HOLDS", "confidence": "medium", "reasoning": "ok"},
})
print(result.status, result.exit_code)
```

## Development

```bash
python -m venv .venv && .venv/bin/pip install -e ".[test]"
.venv/bin/python -m pytest -q
bash scripts/leak_check.sh     # scans tracked files for home paths, private IPs and key-like strings
```

Tests are fully offline (local `http.server` on `127.0.0.1`, `sys.executable`
subprocesses).

## Limitations

* The harness checks *process*, not *truth*: models can agree and be wrong.
  Claims without an arbiter only ever reach model consensus. Write arbiters for
  anything that matters.
* An arbiter is only as good as its command. The harness hashes its output but
  does not check that the command tests what the claim says.
* Claims are audited sequentially; routes within a claim run in parallel. A
  command that runs past its timeout is killed together with the processes it
  started, and so is a running command when Ctrl-C, SIGTERM or SIGHUP ends the
  run. An HTTP call or an in-process callable that hangs is abandoned (its
  thread is not killed).
* The hash chain does not show that records are missing at the end. For that,
  `verify-ledger` needs the `summary.json` of the run next to the ledger, and it
  says so if there is none. Nothing here detects that someone with write access
  has rewritten both files. Keep `ledger_sha256` (or the whole run directory)
  somewhere tamper-evident if that matters.
* The prompt is a fixed, generic adversarial instruction. Domain-specific
  context goes in each claim's `context` field.
* No retries: a transient failure is recorded as MISSING. Re-run, or waive
  explicitly.
* The secret screen is heuristic (field names and common key shapes); it is a
  safety net, not a guarantee.

## Local output requirements

Use a local POSIX filesystem with advisory locks and a private directory.
Paths must have no user-controlled symlink components or parent traversal (OS
root-owned top-level symlinks such as macOS `/var` and `/tmp` are permitted). Concurrent full
runs in one directory are refused. Standalone writers serialize appends and
revalidate existing rows under lock. A failed run can leave a valid prefix
and an older summary; `verify-ledger` then exits with `3`.
Keep original commands in a trusted private location for reproduction.

## License

MIT. See [LICENSE](LICENSE).

## FAQ

**When should I use this harness?** Use it when a claim needs independent route evidence, an explicit executable arbiter, and an auditable record of missing responses.

**Does a failed route count as a clean result?** No. A timeout, invalid reply, or spawn failure produces `MISSING` evidence and keeps the run `INCOMPLETE` unless an explicit route waiver is recorded; waivers apply only to routes, so a missing arbiter always yields `INCOMPLETE`.

**Can a majority vote override ground truth?** No. Once route quorum is met (all required routes answered or explicitly waived, with at least two non-waived routes), an arbiter that exits `0` or `1` determines the claim verdict, and the ledger records when it overrules the model majority.

**Is the audit reproducible offline?** Yes. The `demo` command uses scripted mock routes and local arbiter commands, then verifies both ledgers.

**Does it scrape consumer chat websites?** No. Adapters use documented compatible HTTP APIs, controlled local CLIs, or in-process callables.

## Related Repositories & Author

Created by [Xiaoxiao Zhouyi](https://zhouyixiaoxiao.com/). Related work includes [cascaded-bt-ucb-router](https://github.com/zhouyi-xiaoxiao/cascaded-bt-ucb-router), [oss-portfolio-guardian](https://github.com/zhouyi-xiaoxiao/oss-portfolio-guardian), and [research-agent-skills](https://github.com/zhouyi-xiaoxiao/research-agent-skills).
