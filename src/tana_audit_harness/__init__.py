"""tana-audit-harness: triangulated adversarial audit.

Several heterogeneous model routes judge each claim in parallel; disagreements
are settled by a computable arbiter command; everything is written to an
append-only ledger; and a quorum gate guarantees that a failed route is never
silently treated as clean.
"""

__version__ = "0.2.0"

from .adapters import (  # noqa: E402
    AdapterError,
    AdapterTimeout,
    InvalidResponse,
    Prompt,
    RawReply,
    build_adapter,
    parse_reply,
)
from .arbiter import run_arbiter  # noqa: E402
from .config import (  # noqa: E402
    ArbiterSpec,
    AuditConfig,
    Claim,
    ConfigError,
    RouteConfig,
    Waiver,
    load_claims,
    load_config,
    make_waiver,
    parse_claims,
    parse_config,
)
from .engine import RunResult, dispatch, run_audit  # noqa: E402
from .ledger import Ledger, LedgerError, LedgerValidationError  # noqa: E402
from .quorum import decide_claim, run_status  # noqa: E402

__all__ = [
    "__version__",
    "AdapterError",
    "AdapterTimeout",
    "ArbiterSpec",
    "AuditConfig",
    "Claim",
    "ConfigError",
    "InvalidResponse",
    "Ledger",
    "LedgerError",
    "LedgerValidationError",
    "Prompt",
    "RawReply",
    "RouteConfig",
    "RunResult",
    "Waiver",
    "build_adapter",
    "decide_claim",
    "dispatch",
    "load_claims",
    "load_config",
    "make_waiver",
    "parse_claims",
    "parse_config",
    "parse_reply",
    "run_arbiter",
    "run_audit",
    "run_status",
]
