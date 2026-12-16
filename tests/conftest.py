import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "domino"))

from app.db import Database  # noqa: E402
from app.seed import seed_demo  # noqa: E402


@pytest.fixture
def demo_db(tmp_path):
    db = Database(tmp_path / "map.db")
    db.migrate()
    seed_demo(db)
    return db
