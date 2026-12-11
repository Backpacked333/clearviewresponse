import json
import shutil
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from clearview.model import Building  # noqa: E402

DEMO = ROOT / "data" / "buildings" / "demo-318-larkspur.json"


@pytest.fixture
def demo_building() -> Building:
    return Building.model_validate_json(DEMO.read_text())


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    (tmp_path / "buildings").mkdir()
    shutil.copy(DEMO, tmp_path / "buildings" / DEMO.name)
    return tmp_path


def load_json(path: Path) -> dict:
    return json.loads(path.read_text())
