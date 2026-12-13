"""Shared vocabulary and constants for tana-audit-harness."""

from __future__ import annotations

SCHEMA_VERSION = 1

# Verdicts a model route may give (MISSING is assigned by the harness only).
MODEL_VERDICTS = ("HOLDS", "REFUTED", "UNSURE")
ROUTE_VERDICTS = MODEL_VERDICTS + ("MISSING",)
CONFIDENCES = ("high", "medium", "low")

# Final per-claim verdicts.
FINAL_VERDICTS = ("HOLDS", "REFUTED", "DISPUTED", "INCOMPLETE")

# Arbiter outcomes.
ARBITER_STATUSES = ("HOLDS", "REFUTED", "MISSING")

# Run statuses and CLI exit codes.
RUN_CONVERGED = "CONVERGED"
RUN_CONVERGED_WITH_WAIVERS = "CONVERGED_WITH_WAIVERS"
RUN_DISPUTED = "DISPUTED"
RUN_INCOMPLETE = "INCOMPLETE"

EXIT_CODES = {
    RUN_CONVERGED: 0,
    RUN_CONVERGED_WITH_WAIVERS: 0,
    RUN_DISPUTED: 2,
    RUN_INCOMPLETE: 3,
}
EXIT_LEDGER_INVALID = 1
EXIT_USAGE = 64

# A run can never be decided by fewer than this many non-waived answering routes.
MIN_QUORUM = 2

LEDGER_FILENAME = "verdicts.jsonl"
SUMMARY_FILENAME = "summary.json"
GENESIS_SHA256 = "0" * 64

# Placeholder in arbiter argv that is replaced by the running interpreter.
PYTHON_PLACEHOLDER = "{python}"
