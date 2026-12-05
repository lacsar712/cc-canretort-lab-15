# -*- coding: utf-8 -*-
"""失败测甲（test_cr_f15_q_a）：

CAN-班章06 的 F0累计 / 商检抽样 / 保温试验三项缺一项（默认缺保温试验），
点「签发」盖签章必须被拒：
  1. 签发调用抛错（ValueError 族），合格单仍是草稿；
  2. 拒因写在合格单条（out_cert.reject_reason），合格单列表能读到；
  3. 已签发列数量不增；
  4. 联读详情对 F0/商检/保温逐项打勾，缺项明确；
  5. 三项形态仍缺（系统不得补造记录）；
  6. 拒签尝试落入签发账册（影子轨）与占用锁。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from f15_harness import make_world  # noqa: E402

W = make_world("qa")


@pytest.fixture(autouse=True)
def _clean_tables():
    W.reset_business()
    yield


ISSUED_SQL = "SELECT COUNT(*) c FROM out_cert WHERE batch_no=? AND status='已签发'"


def _issued_count(batch: str) -> int:
    return W.scalar(ISSUED_SQL, (batch,))


def test_a1_missing_one_item_seal_must_be_rejected_with_reason_on_cert():
    fix = W.seed_banzhang("CAN-班章06", f0=("已达标", 15.6), insp=("已过", 12))
    cert_id = fix["cert_id"]
    before = W.count("out_cert", "status='已签发'")

    with pytest.raises(ValueError) as ei:
        W.cert_svc.update_status(cert_id, "已签发", "dispatcher")
    # 拒因必须点名缺的是保温试验
    assert "保温" in str(ei.value)

    cert = W.cert_svc.get_item(cert_id)
    assert cert["status"] == "草稿"  # 没有被盖成已签发
    assert (cert.get("reject_reason") or "").strip() != ""
    assert "保温" in cert["reject_reason"]
    assert int(cert.get("reject_count") or 0) >= 1

    # 合格单列表读得到拒因
    listed = [r for r in W.cert_svc.list_items() if r["id"] == cert_id]
    assert len(listed) == 1
    assert listed[0]["status"] == "草稿"
    assert "保温" in (listed[0].get("reject_reason") or "")

    # 已签发列不增（全局与本批都不增）
    assert W.count("out_cert", "status='已签发'") == before
    assert _issued_count("CAN-班章06") == 0


def test_a2_linked_detail_checks_three_items_one_by_one():
    W.seed_banzhang("CAN-班章06", f0=("已达标", 15.6), insp=("已过", 12))
    triad = W.batch_gate.triad_evaluate("CAN-班章06")
    assert triad["batch_no"] == "CAN-班章06"
    assert triad["complete"] is False
    codes = {it["code"]: it for it in triad["items"]}
    assert set(codes) == {"f0", "insp", "incu"}
    assert codes["f0"]["ok"] is True
    assert codes["insp"]["ok"] is True
    assert codes["incu"]["ok"] is False
    assert codes["incu"]["status"] in (None, "", "缺失") or not codes["incu"]["ok"]
    assert "保温试验" in triad["missing_titles"]

    # 三联检屏快照同源带出 triad，前端逐项勾验
    snap = W.batch_gate.snapshot("CAN-班章06")
    assert snap["triad"]["complete"] is False
    assert {it["code"]: it["ok"] for it in snap["triad"]["items"]} == {
        "f0": True,
        "insp": True,
        "incu": False,
    }


@pytest.mark.parametrize(
    "f0,insp,incu,missing_word",
    [
        (None, ("已过", 12), ("已通过", 48), "F0"),                 # F0 形态缺失
        (("已达标", 15.6), None, ("已通过", 48), "商检"),           # 商检形态缺失
        (("已达标", 15.6), ("已过", 12), None, "保温"),            # 保温形态缺失（故事批）
        (("未达", 8.0), ("已过", 12), ("已通过", 48), "F0"),        # F0 累计尺不达标
        (("已达标", 15.6), ("未过", 6), ("已通过", 48), "商检"),    # 商检未过
        (("已达标", 15.6), ("已过", 12), ("进行中", 24), "保温"),  # 保温仍在进行
        (("已达标", 15.6), ("已过", 12), ("失败", 48), "保温"),    # 保温失败
    ],
)
def test_a3_each_of_three_items_missing_or_invalid_blocks_seal(f0, insp, incu, missing_word):
    batch = f"CAN-缺项-{missing_word}-{abs(hash((f0, insp, incu))) % 100000}"
    fix = W.seed_banzhang(batch, f0=f0, insp=insp, incu=incu)
    with pytest.raises(ValueError) as ei:
        W.cert_svc.sign_certificate(fix["cert_id"], "dispatcher")
    assert missing_word in str(ei.value)
    assert _issued_count(batch) == 0
    cert = W.cert_svc.get_item(fix["cert_id"])
    assert cert["status"] == "草稿"
    assert missing_word in (cert.get("reject_reason") or "")


def test_a4_stealth_create_with_issued_status_is_blocked():
    W.seed_banzhang("CAN-班章06", f0=("已达标", 15.6), insp=("已过", 12))
    before = W.count("out_cert", "status='已签发'")
    with pytest.raises(ValueError):
        W.cert_svc.create_item(
            {
                "cert_no": "CERT-偷签06",
                "batch_no": "CAN-班章06",
                "f0_ref": "F0-CAN-班章06",
                "status": "已签发",
            },
            "dispatcher",
        )
    assert W.count("out_cert", "status='已签发'") == before
    assert W.scalar(
        "SELECT COUNT(*) FROM out_cert WHERE cert_no='CERT-偷签06'"
    ) == 0


def test_a5_rejected_attempt_recorded_in_issue_ledger_and_lock():
    fix = W.seed_banzhang("CAN-班章06", f0=("已达标", 15.6), insp=("已过", 12))
    with pytest.raises(ValueError):
        W.cert_svc.update_status(fix["cert_id"], "已签发", "dispatcher")
    blocked = W.rows(
        "SELECT * FROM cert_issue_ledger WHERE batch_no=? AND result='blocked'",
        ("CAN-班章06",),
    )
    assert len(blocked) >= 1
    assert all(r["track"] == "shadow" for r in blocked)
    lock = W.rows("SELECT * FROM cert_issue_lock WHERE batch_no=?", ("CAN-班章06",))
    assert len(lock) == 1
    assert lock[0]["state"] == "occupied"
    assert W.count(
        "audit_log", "table_name='out_cert' AND action LIKE '%sign%' OR table_name='out_cert' AND detail LIKE '%未齐%'"
    ) >= 1


def test_a6_complete_triad_batch_can_be_sealed_positive_control():
    fix = W.seed_banzhang(
        "CAN-班章07",
        f0=("已达标", 15.6),
        insp=("已过", 12),
        incu=("已通过", 48),
        cert_no="CERT-班章07",
    )
    item = W.cert_svc.sign_certificate(fix["cert_id"], "dispatcher")
    assert item["status"] == "已签发"
    assert (item.get("reject_reason") or "") == ""
    assert _issued_count("CAN-班章07") == 1
