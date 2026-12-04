# -*- coding: utf-8 -*-
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
os.environ.setdefault("CANRETORT_DATA", str(ROOT / ".testdata2"))

from auth import login  # noqa: E402
from seed import seed_data  # noqa: E402
from services import can_svc, batch_gate  # noqa: E402
from services.policy import policy_bundle  # noqa: E402


def test_login_and_policy():
    seed_data()
    assert login("dispatcher", "canretort")
    pb = policy_bundle()
    assert "can_batch" in pb["allowed_status"]
    assert pb["cert_gates"]


def test_create_can_and_snapshot():
    seed_data()
    item = can_svc.create_item(
        {"batch_no": "BATCH-TEST-99", "sku": "测试黄桃", "qty": 100, "status": "齐套"},
        "dispatcher",
    )
    assert item["batch_no"] == "BATCH-TEST-99"
    snap = batch_gate.snapshot("BATCH-TEST-99")
    assert snap["can"]["batch_no"] == "BATCH-TEST-99"