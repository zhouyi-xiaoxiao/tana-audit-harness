# Case study: 39 claims, three models, an arbiter for each claim

Three models from three vendors judged the same 39 claims, three times. Each claim has an
arbiter: a small program that works out whether the claim is true. This folder holds the
claims, the arbiters, the ledgers of all three runs and a script that works out every number
below again.

## Results

Not run yet. The claims, the arbiters, the settings and the rules below are committed first.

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

**Claims.** I wrote the claims by hand: 10 from mathematics, 9 about algorithms, 12 about the
Python standard library and 8 about code in my own public repositories. 19 are true and 20 are
false. I picked many of them because the wrong answer is tempting, so the results say nothing
about how often these models are wrong in general. I knew the answers before the runs.
`expected.json` lists them.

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
(`"model_source": "config"`).

**Runs.** One run asks every model once about every claim. Nothing is asked twice if a reply is
missing. The three runs have the same settings and do not know of each other. All three are
published. If a service or the local model breaks down in the middle of a run, that run starts
again from the first claim, and this page says so.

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
