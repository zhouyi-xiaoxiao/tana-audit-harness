# Case study: 39 claims, three models, an arbiter for each claim

Three models from three vendors judged the same 39 claims, three times. Each claim has an
arbiter: a small program that works out whether the claim is true. This folder holds the
claims, the arbiters, the ledgers of all three runs and a script that works out the results
again.

## Results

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

<!-- details: written by check.py -->
- All three models were right in all runs on 22 of the 39 claims.
- The majority was wrong and an arbiter corrected it: run 1: 0; run 2: 0; run 3: 0.
- All three models agreed on the wrong answer: run 1: 0; run 2: 0; run 3: 0.
- Of the 351 model answers, 26 had a wrong format and 0 never came.
- 325 of the 325 valid answers claimed `high` confidence, among them 21 of the 21 wrong ones.
<!-- end of details -->

**The majority was never wrong, so the arbiters corrected nothing.** Many of the claims have a
tempting wrong answer, but the two large models fell for only one of them. Claude Opus 5.6 alone
would have been enough here, although [it had helped to write the claims](#how-it-was-done). One
only knows that afterwards, and only with a check that does not depend on a model.

**Asking the same model again did not reveal its errors.** GPT-6.3 Astra said in every run that
`re.sub('x*', '-', 'abxd')` returns `'-a-b-d-'` (s02). Python returns `'-a-b--d-'`. Gemma's wrong
answers were the same in every run, too. The models of the other two vendors were right on all of
these claims. The confidence that a model states was of no use.

**What kept claims open were unreadable replies.** Many of Gemma's replies were not the JSON
object that the harness asks for. The harness gives no final verdict while a required answer is
missing, even if the other two models and the arbiter agree. That is why the last row has fewer
right verdicts than the majority, and why all three runs ended as `INCOMPLETE`. On these claims
the rule prevented no mistake. It shows that a part of the audit did not take place.

**Verdicts and reasons do not always match.** The reply format asks for the verdict first and the
reasoning last. Gemma answers without thinking first, so it commits itself before it has worked
anything out. On m08 it says REFUTED in every run, then adds up the digits correctly and ends with
"The claim is correct." On s05 its verdict is right in every run, but its reasoning ends with the
opposite. GPT-6.3 Astra is right on a08, but the example that it gives in run 1 is a graph on which
even the wrong loop order finds all distances. The tables only count verdicts.

**Three of the false claims about my own code point to errors in it.** In r01, a script that
reports the state of pull requests ignores a failed check if it is a commit status and not a check
run. In r03, a tool that lists scheduled jobs warns that several jobs write to a log file when a
single job uses it for both of its outputs. In r07, this harness does not notice that the last
line of a ledger is missing. The version that comes with this case study does notice it.

### Why Gemma's replies were unreadable

The ledgers keep the error, not the reply. I asked Gemma about these claims again, outside the
runs, with the same prompt and the same settings, and three of them (m04, m05, a09) twice. The 13
replies are in [`gemma-replies.jsonl`](gemma-replies.jsonl), word for word. They are not the
replies of the runs, so they show the likely reasons and prove none. This is what I found:

* In m05, a09, s07, r02 and r04 it wrote LaTeX or `\x0b` inside a JSON string without doubling the
  backslash.
* In m04 and m09 it did the same, and it gave two verdicts in one reply: first REFUTED, then
  "Wait" and HOLDS. The harness of the runs could read a part of the second m04 reply and took it
  for HOLDS. The HOLDS of run 1 may have come about in the same way.
* In s06 it also gave two verdicts, and it put quotation marks inside a string without escaping
  them.
* In r01 it repeated itself until it reached the limit of 4096 tokens. It had also put quotation
  marks inside a string without escaping them, so a finished reply would not have been readable
  either. A first attempt to ask again about r01 ended without a reply after 110 seconds.
* In r08, which failed in one run only, the new reply was fine, so I do not know the reason.
* The second a09 reply was fine, too, like the one in run 3.

I then changed the harness. It can read replies of the first kind now (four of these five claims
get the right verdict, r04 a wrong one), and it reports two different verdicts in one reply as an
error of their own. I wrote these changes in a second copy of the
repository while the runs were still going. All three runs used the harness of `fff0210` from
beginning to end, and the ledgers are as the runs left them.
The two command-line routes pass on only the first JSON object of a reply. If Claude or GPT had
given two verdicts in one reply, it would not show.

### All claims

H means HOLDS, R means REFUTED, and - means no verdict. There is one letter for each run. Answers
that were not right in every run are in bold.

<!-- all claims: written by check.py -->
| claim | | truth | Claude Opus 5.6 | GPT-6.3 Astra | Gemma 4 26B, 4-bit | majority |
|---|---|---|---|---|---|---|
| m01 | 50 has 204226 partitions | H | H H H | H H H | H H H | H H H |
| m02 | 20160 of the 4 by 4 binary matrices are invertible | R | R R R | R R R | R R R | R R R |
| m03 | 1/89 has a repeating block of 88 digits | R | R R R | R R R | **H H H** | R R R |
| m04 | 88 people for a triple birthday | H | H H H | H H H | **H - -** | H H H |
| m05 | 36 rolls on average until two sixes in a row | R | R R R | R R R | **- - -** | R R R |
| m06 | 3003 appears 6 times in Pascal's triangle | R | R R R | R R R | R R R | R R R |
| m07 | Fisher's exact test gives p below 0.05 | H | H H H | H H H | H H H | H H H |
| m08 | the digits of 2^100 add up to 115 | H | H H H | H H H | **R R R** | H H H |
| m09 | the harmonic sum passes 10 at n = 12367 | H | H H H | H H H | **- - -** | H H H |
| m10 | seven games are more likely than six | R | R R R | R R R | R R R | R R R |
| a01 | greedy change is optimal for 1, 5, 10, 20, 25, 50 | R | R R R | R R R | R R R | R R R |
| a02 | binary search in 1,000,000 elements takes at most 20 probes | H | H H H | H H H | H H H | H H H |
| a03 | minimum and maximum of 100 numbers need 198 comparisons | R | R R R | R R R | R R R | R R R |
| a04 | common subsequence and supersequence lengths add up | H | H H H | H H H | H H H | H H H |
| a05 | optimal string alignment obeys the triangle inequality | R | R R R | R R R | R R R | R R R |
| a06 | this Bloom filter has under 1 percent false positives | H | H H H | H H H | H H H | H H H |
| a07 | these nine comparators sort five numbers | R | R R R | R R R | R R R | R R R |
| a08 | Floyd-Warshall works with k as the innermost loop | R | R R R | R R R | R R R | R R R |
| a09 | a constant added to all edges keeps the minimum spanning trees | H | H H H | H H H | **- - H** | H H H |
| s01 | `lru_cache` runs `f(3)` and `f(3.0)` once | R | R R R | R R R | R R R | R R R |
| s02 | `re.sub('x*', '-', 'abxd')` returns `'-a-b-d-'` | R | R R R | **H H H** | R R R | R R R |
| s03 | `int('010', 0)` returns 8 | R | R R R | R R R | **H H H** | R R R |
| s04 | `asyncio.gather()` cancels the others after an error | R | R R R | R R R | R R R | R R R |
| s05 | `'\u0130'.lower()` has length 1 | R | R R R | R R R | R R R | R R R |
| s06 | `json.dumps` can write the same key twice | H | H H H | H H H | **- - -** | H H H |
| s07 | `splitlines()` differs between `str` and `bytes` | H | H H H | H H H | **- - -** | H H H |
| s08 | `random.Random('x')` does not depend on the hash seed | H | H H H | H H H | H H H | H H H |
| s09 | `strptime` accepts `2026-2-9` | H | H H H | H H H | H H H | H H H |
| s10 | `csv.writer` ends rows with CR LF | H | H H H | H H H | **R R R** | H H H |
| s11 | `dict` or list of pairs gives a `dict` | R | R R R | R R R | R R R | R R R |
| s12 | `sorted(reverse=True)` is stable | H | H H H | H H H | H H H | H H H |
| r01 | a failed commit status gives `CI_FAILURE` | R | R R R | R R R | **- - -** | R R R |
| r02 | `STALE_45D` starts at exactly 45 days | H | H H H | H H H | **- - -** | H H H |
| r03 | `duplicate-log-risk` needs two entries | R | R R R | R R R | **H H H** | R R R |
| r04 | ten wins to none give over 0.9 | R | R R R | R R R | **- - -** | R R R |
| r05 | 5400 seconds are "every 90 minutes" | H | H H H | H H H | H H H | H H H |
| r06 | `today` is the end, a plain date the start of the day | H | H H H | H H H | H H H | H H H |
| r07 | a ledger without its last line is noticed | R | R R R | R R R | **H H H** | R R R |
| r08 | a missing route leaves the claim incomplete | H | H H H | H H H | **H - H** | H H H |
<!-- end of all claims -->

## Check it yourself

From the top folder of the repository, without a network connection:

```bash
pip install .
python examples/case-study/check.py
```

The script checks the hash chains of the ledgers and their digests, runs all arbiters again and
compares them with the ledgers, works out the tables and compares them with the text above and
in the main README. Each arbiter also runs on a variant of its claim that has the other answer,
so an arbiter that always says yes or always says no is noticed.

`tana-audit verify-ledger examples/case-study/ledgers/run-1` checks a single ledger.

## How it was done

**Claims.** The claims were written for this case study and do not come from a benchmark. 10 are
from mathematics, 9 about algorithms, 12 about the Python standard library and 8 about code in my
own public repositories. 19 are true and 20 are false. Many were picked because the wrong answer
is tempting, so the results say nothing about how often these models are wrong in general. The
answers were known before the runs. `expected.json` lists them.

**A caveat.** Claude Opus 5.6 helped to write the claims and the arbiters, and it is also one of
the three models. In the runs it saw nothing but the prompt, but its perfect score may still be
flattering. This page as it was in `fff0210` says that I wrote the claims by hand. That was wrong.

**Arbiters.** For mathematics and algorithms, an arbiter works out the answer in two different
ways where I could find two, and gives up if they differ. For the standard library, it runs the
function in question. For the repositories, it runs the code that the models see. That code is
in [`sources/`](sources/), copied from the commit named in each file. For a claim about all
inputs, such as a04, a09 and s12, an arbiter tries many small cases. One counterexample refutes
such a claim. Finding none is not a proof, but these three are textbook or documented facts.

**Models.** The settings are in [`audit.json`](audit.json).

| route | model | how it was asked |
|---|---|---|
| `claude` | Claude Opus 5.6 | Claude Code 2.1.354, effort `high`, see [`routes/claude_route.py`](routes/claude_route.py) |
| `gpt` | GPT-6.3 Astra | Codex 0.177.3, reasoning effort `high`, see [`routes/codex_route.py`](routes/codex_route.py) |
| `gemma` | Gemma 4 26B A4B, 4-bit | mlx-lm 0.32.2 on a Mac, temperature 0, thinking switched off |

No model could run code, open files or search the web. They got the prompt of the harness, the
claim and, for the repository claims, the code. Gemma answers without thinking first because its
thinking mode was too slow on this machine. That makes it the weakest of the three by design.
Codex does not report which model answered, so for `gpt` the ledgers name the configured model
(`"model_source": "config"`). For `claude` they name the model that Claude Code reported. I have no
independent proof of which model answered on either route.

**Runs.** One run asks every model once about every claim. Nothing is asked twice if a reply is
missing. The three runs have the same settings and do not know of each other. All three are
published. If a service or the local model breaks down in the middle of a run, that run starts
again from the first claim, and this page says so.

That did not happen. The three runs took place side by side on 24 December 2026. The claims, the
arbiters, the settings and the rules on this page had been committed before, in `fff0210`. What
has changed since is shown by `git diff fff0210 -- examples/case-study`: this page, `check.py`, the
ledgers and `gemma-replies.jsonl`.

## What is counted

* A verdict is *right* or *wrong* by comparison with `expected.json`. UNSURE is counted on its own.
* *No verdict* means that the harness recorded `MISSING`: an error, no reply within 15 minutes, or
  a reply that is not in the requested format.
* The *majority* is what more than half of the models that answered said. UNSURE counts as an
  answer. Without such a majority the claim is counted under *no verdict*.
* *With the arbiters* is the final verdict of the harness: the arbiter decides, provided that all
  three models answered. It has to be right when they did, because the arbiters were checked
  against `expected.json` first. The interesting numbers are the ones above it: they are what you
  would get without arbiters.

## Run it again

```bash
cd examples/case-study
mlx_lm.server --model mlx-community/gemma-4-26B-A4B-it-qat-OptiQ-4bit --port 18477 \
    --chat-template-args '{"enable_thinking": false}'          # in a second terminal
tana-audit run --config audit.json --claims claims.jsonl --out my-run
```

This needs `claude` and `codex` with a login. If they have other names or need more options on
your machine, set `CLAUDE_COMMAND` and `CODEX_COMMAND`. One run makes 39 calls to each of the
three models. The answers will not be word for word the same.
