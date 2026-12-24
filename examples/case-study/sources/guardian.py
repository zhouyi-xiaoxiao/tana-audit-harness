# From https://github.com/zhouyi-xiaoxiao/oss-portfolio-guardian
# at commit 47c9fb78fcaf730dca4a1019058981f27cd8b4d5,
# src/oss_portfolio_guardian/models.py and src/oss_portfolio_guardian/analyzer.py. MIT License.
from __future__ import annotations

import datetime as dt
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, Optional

@dataclass
class PRSnapshot:
    repo: str
    number: int
    title: str = ""
    url: str = ""
    state: str = "OPEN"
    is_draft: bool = False
    mergeable: str = ""
    merge_state_status: str = ""
    review_decision: str = ""
    labels: List[str] = field(default_factory=list)
    checks: Dict[str, int] = field(default_factory=dict)
    failed_checks: List[str] = field(default_factory=list)
    pending_checks: List[str] = field(default_factory=list)
    cla_not_signed: bool = False
    human_feedback: List[Dict[str, Any]] = field(default_factory=list)
    created_at: str = ""
    updated_at: str = ""
    idle_days: int = 0
    statuses: List[str] = field(default_factory=list)
    fetch_status: str = "ok"

    @property
    def key(self) -> str:
        return "%s#%s" % (self.repo, self.number)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_mapping(cls, value: Dict[str, Any]) -> "PRSnapshot":
        aliases = {"isDraft": "is_draft", "mergeStateStatus": "merge_state_status",
                   "reviewDecision": "review_decision", "failed_checks": "failed_checks",
                   "pending_checks": "pending_checks", "cla_not_signed": "cla_not_signed",
                   "createdAt": "created_at", "updatedAt": "updated_at",
                   "idle_days": "idle_days", "fetch_status": "fetch_status"}
        data = dict(value)
        for old, new in aliases.items():
            if old in data and new not in data:
                data[new] = data.pop(old)
        data["repo"] = str(data.get("repo") or data.get("repository") or "")
        data["number"] = int(data.get("number") or 0)
        for key in ("labels", "failed_checks", "pending_checks", "statuses", "human_feedback"):
            if not isinstance(data.get(key), list):
                data[key] = []
        if not isinstance(data.get("checks"), dict):
            data["checks"] = {}
        allowed = {f.name for f in cls.__dataclass_fields__.values()}
        return cls(**{key: data[key] for key in allowed if key in data})


def utc_now() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def parse_time(value: str) -> Optional[dt.datetime]:
    if not value:
        return None
    try:
        return dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def is_bot_login(login: str, configured: Iterable[str] = ()) -> bool:
    low = (login or "").strip().lower()
    bots = {item.lower() for item in configured}
    return not low or low in bots or low.endswith("[bot]") or low.endswith("-bot")


def _author(item: Mapping[str, Any]) -> str:
    value = item.get("author") or {}
    return str(value.get("login") if isinstance(value, Mapping) else value or "")


def human_feedback(data: Mapping[str, Any], user: str, bots: Iterable[str]) -> List[Dict[str, Any]]:
    output: List[Dict[str, Any]] = []
    for section, date_key in (("comments", "createdAt"), ("reviews", "submittedAt")):
        for entry in data.get(section) or []:
            if not isinstance(entry, Mapping):
                continue
            author = _author(entry)
            if author.lower() == user.lower() or is_bot_login(author, bots):
                continue
            body = str(entry.get("body") or "").replace("\n", " ").strip()
            output.append({"id": entry.get("id"), "author": author, "at": entry.get(date_key),
                           "state": entry.get("state"), "snippet": body[:180]})
    return output


def classify_pr(data: Mapping[str, Any], stale_days: int = 45, user: str = "",
                bot_logins: Iterable[str] = (), now: Optional[dt.datetime] = None) -> PRSnapshot:
    now = now or utc_now()
    repository = data.get("repository")
    repository_name = repository.get("nameWithOwner") if isinstance(repository, Mapping) else repository
    repo = str(data.get("repo") or repository_name or "")
    number = int(data.get("number") or 0)
    updated = str(data.get("updatedAt") or data.get("updated_at") or "")
    updated_dt = parse_time(updated)
    idle = max(0, int((now - updated_dt).total_seconds() // 86400)) if updated_dt else 0
    failed: List[str] = []
    pending: List[str] = []
    checks: Dict[str, int] = {}
    for check in data.get("statusCheckRollup") or data.get("checks_raw") or []:
        if not isinstance(check, Mapping):
            continue
        name = str(check.get("name") or check.get("context") or "check")
        conclusion = str(check.get("conclusion") or "").upper()
        status = str(check.get("status") or check.get("state") or "").upper()
        bucket = conclusion or status or "UNKNOWN"
        checks[bucket] = checks.get(bucket, 0) + 1
        if conclusion in {"FAILURE", "ERROR", "TIMED_OUT", "ACTION_REQUIRED"}:
            failed.append(name)
        elif status in {"IN_PROGRESS", "QUEUED", "PENDING", "EXPECTED"}:
            pending.append(name)
    labels = [str(item.get("name") if isinstance(item, Mapping) else item) for item in (data.get("labels") or [])]
    labels = [item for item in labels if item]
    cla = bool(data.get("cla_not_signed"))
    for check in data.get("statusCheckRollup") or []:
        text = str(check).lower()
        if "cla" in text and any(token in text for token in ("not_signed", "pending", "failure")):
            cla = True
    for comment in data.get("comments") or []:
        body = str((comment or {}).get("body") or "")
        author = _author(comment or {})
        if author.lower() == "claassistant" and "not_signed" in body.lower():
            cla = True
    feedback = human_feedback(data, user, bot_logins)
    mergeable = str(data.get("mergeable") or "")
    merge_state = str(data.get("mergeStateStatus") or data.get("merge_state_status") or "")
    review = str(data.get("reviewDecision") or data.get("review_decision") or "")
    statuses: List[str] = []
    if mergeable.upper() == "CONFLICTING" or merge_state.upper() == "DIRTY" or any(label.lower() == "merge-conflict" for label in labels):
        statuses.append("MERGE_CONFLICT")
    if failed:
        statuses.append("CI_FAILURE")
    if review.upper() == "CHANGES_REQUESTED":
        statuses.append("CHANGES_REQUESTED")
    if cla:
        statuses.append("CLA_BLOCKED")
    if feedback:
        statuses.append("HUMAN_FEEDBACK")
    if idle >= stale_days:
        statuses.append("STALE_%dD" % idle)
    if not statuses:
        statuses.append("ALL_GREEN")
    return PRSnapshot(repo=repo, number=number, title=str(data.get("title") or ""), url=str(data.get("url") or ""),
                      state=str(data.get("state") or "OPEN"), is_draft=bool(data.get("isDraft") or data.get("is_draft")),
                      mergeable=mergeable, merge_state_status=merge_state, review_decision=review,
                      labels=labels, checks=checks, failed_checks=failed, pending_checks=pending,
                      cla_not_signed=cla, human_feedback=feedback, created_at=str(data.get("createdAt") or ""),
                      updated_at=updated, idle_days=idle, statuses=statuses)
