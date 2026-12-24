# From https://github.com/zhouyi-xiaoxiao/macos-schedule-registry
# at commit 49fd414948213617ebca02bada0c5616050bdeef,
# src/macos_schedule_registry/models.py and src/macos_schedule_registry/analyzer.py. MIT License.
import stat
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

@dataclass
class ScheduleEntry:
    label: str
    source: str
    path: Optional[str] = None
    program: Optional[str] = None
    arguments: List[str] = field(default_factory=list)
    cadence: str = "unspecified"
    cadence_seconds: Optional[int] = None
    enabled: bool = True
    run_at_load: bool = False
    keep_alive: bool = False
    throttle_interval: Optional[int] = None
    watch_paths: List[str] = field(default_factory=list)
    stdout_path: Optional[str] = None
    stderr_path: Optional[str] = None
    working_directory: Optional[str] = None
    raw_schedule: Dict[str, Any] = field(default_factory=dict)
    metadata: Dict[str, Any] = field(default_factory=dict)

    @property
    def target(self) -> Optional[str]:
        return self.program or (self.arguments[0] if self.arguments else None)

    def to_dict(self) -> Dict[str, Any]:
        return {"label": self.label, "source": self.source, "path": self.path,
                "program": self.program, "arguments": list(self.arguments),
                "cadence": self.cadence, "cadence_seconds": self.cadence_seconds,
                "enabled": self.enabled, "run_at_load": self.run_at_load,
                "keep_alive": self.keep_alive, "throttle_interval": self.throttle_interval,
                "watch_paths": list(self.watch_paths), "stdout_path": self.stdout_path,
                "stderr_path": self.stderr_path, "working_directory": self.working_directory,
                "raw_schedule": self.raw_schedule, "metadata": self.metadata}


@dataclass
class ScheduleFinding:
    severity: str
    code: str
    message: str
    labels: List[str] = field(default_factory=list)
    details: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {"severity": self.severity, "code": self.code, "message": self.message,
                "labels": list(self.labels), "details": self.details}


def _finding(severity, code, message, labels, **details): return ScheduleFinding(severity, code, message, list(labels), details)


def analyze(entries: Iterable[ScheduleEntry]) -> List[ScheduleFinding]:
    rows, findings = list(entries), []
    by_label = defaultdict(list)
    for entry in rows: by_label[entry.label].append(entry)
    for label, group in by_label.items():
        if len(group) > 1: findings.append(_finding("error", "duplicate-label", f"label {label!r} appears more than once", [label]))
    by_log = defaultdict(list)
    for entry in rows:
        for kind, value in (("stdout", entry.stdout_path), ("stderr", entry.stderr_path)):
            if value: by_log[value].append((entry, kind))
        if entry.stdout_path and entry.stderr_path and entry.stdout_path == entry.stderr_path:
            findings.append(_finding("warning", "stdout-stderr-collision", f"stdout and stderr share {entry.stdout_path!r}", [entry.label]))
        target = entry.target
        if target and target.startswith(("/", "./", "../")) and not Path(target).exists():
            findings.append(_finding("warning", "missing-target", f"executable target does not exist: {target}", [entry.label], target=target))
        if target and target.startswith(("/", "./", "../")) and Path(target).exists():
            try:
                mode = Path(target).stat().st_mode
                if not (mode & stat.S_IXUSR): findings.append(_finding("warning", "not-executable", f"target is not executable: {target}", [entry.label]))
                if mode & stat.S_IWOTH: findings.append(_finding("error", "world-writable-target", f"target is world-writable: {target}", [entry.label]))
            except OSError as exc: findings.append(_finding("warning", "target-stat-failed", f"could not inspect target: {exc}", [entry.label]))
        if not entry.run_at_load and not entry.keep_alive and entry.throttle_interval is None:
            findings.append(_finding("info", "launch-lint", "no RunAtLoad, KeepAlive, or ThrottleInterval safeguard is declared", [entry.label]))
    for path, owners in by_log.items():
        labels = [item[0].label for item in owners]
        if len(labels) > 1: findings.append(_finding("warning", "duplicate-log-risk", f"multiple schedules write {path!r}", labels, path=path))
    return findings
