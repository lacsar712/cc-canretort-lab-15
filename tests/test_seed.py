# -*- coding: utf-8 -*-
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
os.environ.setdefault("CANRETORT_DATA", str(ROOT / ".testdata"))

from db import connect, ensure_db  # noqa: E402
from seed import seed_data  # noqa: E402


def test_seed_has_main_chain_rows():
    ensure_db()
    seed_data()
    with connect() as conn:
        assert conn.execute("SELECT COUNT(*) c FROM can_batch").fetchone()["c"] >= 4
        assert conn.execute("SELECT COUNT(*) c FROM vent_seal").fetchone()["c"] >= 1
        assert conn.execute("SELECT COUNT(*) c FROM out_cert").fetchone()["c"] >= 1