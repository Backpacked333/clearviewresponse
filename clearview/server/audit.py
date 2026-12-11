"""Append-only access log: who opened which building, under which incident, and when.

Every read of a floor plan is recorded. Agencies should review this log and keep it longer
than the incident data itself.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path


class AuditLog:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def write(self, action: str, *, actor: str, role: str, incident_id: str | None = None, building_id: str | None = None, ip: str | None = None, **detail) -> None:
        entry = {
            "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "action": action,
            "actor": actor,
            "role": role,
            "incident_id": incident_id,
            "building_id": building_id,
            "ip": ip,
        }
        if detail:
            entry["detail"] = detail
        with self.path.open("a") as f:
            f.write(json.dumps(entry, sort_keys=True) + "\n")

    def entries(self) -> list[dict]:
        if not self.path.exists():
            return []
        return [json.loads(line) for line in self.path.read_text().splitlines() if line.strip()]
