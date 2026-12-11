"""Building models on disk, looked up by address (only when an incident is created)."""

from __future__ import annotations

import json
import re
from pathlib import Path

from ..model import Building

ABBREV = {
    "street": "st", "avenue": "ave", "road": "rd", "drive": "dr", "lane": "ln", "court": "ct",
    "boulevard": "blvd", "place": "pl", "terrace": "ter", "circle": "cir", "parkway": "pkwy",
    "highway": "hwy", "north": "n", "south": "s", "east": "e", "west": "w", "apartment": "apt",
}  # fmt: skip


def normalize_address(s: str) -> str:
    words = re.sub(r"[^a-z0-9 ]+", " ", s.lower()).split()
    return " ".join(ABBREV.get(w, w) for w in words)


class BuildingStore:
    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.by_id: dict[str, Building] = {}
        self.by_street: dict[str, list[str]] = {}
        if directory.is_dir():
            for path in sorted(directory.glob("*.json")):
                self._index(Building.model_validate_json(path.read_text()))

    def _index(self, b: Building) -> None:
        self.by_id[b.id] = b
        key = normalize_address(b.address.line1)
        ids = self.by_street.setdefault(key, [])
        if b.id not in ids:
            ids.append(b.id)

    def get(self, building_id: str) -> Building | None:
        return self.by_id.get(building_id)

    def find(self, address: str) -> Building | None:
        """Match the street line, then use city/ZIP to break ties between same-named streets."""
        q = normalize_address(address)
        best: tuple[int, int, Building] | None = None
        for street, ids in self.by_street.items():
            if q == street or q.startswith(street + " "):
                for bid in ids:
                    b = self.by_id[bid]
                    tail = q[len(street) :]
                    extra = sum(1 for part in (b.address.city, b.address.postal_code) if part and normalize_address(part) in tail)
                    cand = (len(street), extra, b)
                    if best is None or cand[:2] > best[:2]:
                        best = cand
        return best[2] if best else None

    def put(self, b: Building) -> Path:
        self.directory.mkdir(parents=True, exist_ok=True)
        path = self.directory / f"{b.id}.json"
        path.write_text(json.dumps(b.model_dump(mode="json"), indent=1) + "\n")
        self._index(b)
        return path
