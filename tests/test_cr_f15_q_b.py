# -*- coding: utf-8 -*-
"""失败测乙（test_cr_f15_q_b）：

齐套批 CAN-班章07 正常签发时，缺项批 CAN-班章06（F0/商检/保温缺一）
不得被「误刷签绿」。假绿分属三层，必须各自钉死、禁止单点抹平：

  * cert_svc  —— 签发写口只认三项齐套，缺项批的合格单不得变已签发；
  * batch_gate —— 签发簿改读「三项齐备集合」，缺项批进关闸册而非齐套册，
                   三联检屏/看板不得把缺项批报成可出库；
  * fzero_svc —— F0 累计尺对无记录/未达/低于 MIN_F0 的批必须判不达标，
                   齐套签发动作不得回刷缺项批的 F0 形态与状态。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from f15_harness import make_world  # noqa: E402

W = make_world("qb")


@pytest.fixture(autouse=True)
def _clean_tables():
    W.reset_business()
    yield


def _seed_two_batches():
    # 缺项批：F0、商检齐，保温缺（故事中的 CAN-班章06）
    missing = W.seed_banzhang(
        "CAN-班章06",
        f0=("已达标", 15.6),
        insp=("已过", 12),
    )
    # 齐套批：三项齐备
    complete = W.seed_banzhang(
        "CAN-班章07",
        f0=("已达标", 15.8),
        insp=("已过", 12),
        incu=("已通过", 48),
        cert_no="CERT-班章07",
    )
    return missing, complete


def test_b1_issue_book_reads_three_item_complete_set_and_gates_missing():
    _seed_two_batches()
    book = W.batch_gate.issue_book()
    complete_nos = {t["batch_no"] for t in book["complete_set"]}
    blocked_nos = {t["batch_no"] for t in book["blocked"]}

    assert "CAN-班章07" in complete_nos
    assert "CAN-班章06" not in complete_nos  # 缺项不得混入齐套集合
    assert "CAN-班章06" in blocked_nos        # 缺项批关闸
    bz06 = next(t for t in book["blocked"] if t["batch_no"] == "CAN-班章06")
    assert bz06["complete"] is False
    assert "保温试验" in bz06["missing_titles"]

    # 已签发册只含真正已签发的合格单（此时基线黄桃01已签发）
    issued_nos = {r["batch_no"] for r in book["issued"]}
    assert "BATCH-黄桃01" in issued_nos
    assert "CAN-班章06" not in issued_nos
    assert "CAN-班章07" not in issued_nos  # 尚未点签发


def test_b2_sign_complete_batch_does_not_brush_missing_batch_green():
    missing, complete = _seed_two_batches()
    # 先对缺项批发起一次被拒的签发，留下拒因
    with pytest.raises(ValueError):
        W.cert_svc.sign_certificate(missing["cert_id"], "dispatcher")
    missing_cert_before = W.cert_svc.get_item(missing["cert_id"])
    f0_before = W.rows("SELECT id, f0_no, f0_min, status FROM f0_total WHERE batch_no='CAN-班章06'")

    # 齐套批签发成功
    issued = W.cert_svc.sign_certificate(complete["cert_id"], "dispatcher")
    assert issued["status"] == "已签发"

    # cert_svc 层：缺项批合格单仍是草稿且带拒因，绝不变绿
    missing_cert_after = W.cert_svc.get_item(missing["cert_id"])
    assert missing_cert_after["status"] == "草稿"
    assert "保温" in (missing_cert_after.get("reject_reason") or "")
    assert W.scalar(
        "SELECT COUNT(*) FROM out_cert WHERE batch_no='CAN-班章06' AND status='已签发'"
    ) == 0

    # batch_gate 层：签发簿里 07 进已签发册，06 仍在关闸册
    book = W.batch_gate.issue_book()
    assert any(r["cert_no"] == "CERT-班章07" and r["status"] == "已签发" for r in book["issued"])
    assert "CAN-班章06" in {t["batch_no"] for t in book["blocked"]}
    assert "CAN-班章06" not in {t["batch_no"] for t in book["complete_set"]}

    snap06 = W.batch_gate.snapshot("CAN-班章06")
    assert snap06["triad"]["complete"] is False
    assert snap06["readiness"]["blocked_count"] >= 1
    assert "主链可出库" not in snap06["readiness"]["summary_zh"]
    board = {c["batch_no"]: c for c in W.batch_gate.board()["items"]}
    assert board["CAN-班章06"]["blocked_count"] >= 1

    # fzero_svc 层：齐套签发不得回刷缺项批 F0 形态/状态/数值
    f0_after = W.rows("SELECT id, f0_no, f0_min, status FROM f0_total WHERE batch_no='CAN-班章06'")
    assert f0_after == f0_before


@pytest.mark.parametrize(
    "f0_row,expected_ok,word",
    [
        (None, False, "无F0记录"),
        (("F0-差", "CAN-班章F0差", 8.0, "未达"), False, "低于阈值"),
        (("F0-临界", "CAN-班章F0临界", 12.0, "已达标"), True, "等于阈值"),
        (("F0-足", "CAN-班章F0足", 15.2, "已达标"), True, "达标"),
        (("F0-假绿", "CAN-班章F0假绿", 20.0, "未达"), False, "状态未达"),
    ],
)
def test_b3_fzero_ruler_does_not_fake_green(f0_row, expected_ok, word):
    if f0_row is not None:
        f0_no, batch, f0_min, status = f0_row
        ts = W.db.now_iso()
        with W.db.connect() as conn:
            conn.execute(
                "INSERT INTO can_batch(batch_no, sku, qty, status, note, actor, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (batch, "F0尺夹具", 100, "齐套", word, "fixture", ts, ts),
            )
            conn.execute(
                "INSERT INTO f0_total(f0_no, batch_no, f0_min, status, note, actor, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (f0_no, batch, f0_min, status, word, "fixture", ts, ts),
            )
            conn.commit()
        ruler_batch = batch
    else:
        ruler_batch = "CAN-班章无F0"
        ts = W.db.now_iso()
        with W.db.connect() as conn:
            conn.execute(
                "INSERT INTO can_batch(batch_no, sku, qty, status, note, actor, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (ruler_batch, "无F0夹具", 100, "齐套", word, "fixture", ts, ts),
            )
            conn.commit()

    ruler = W.fzero_svc.f0_ruler(ruler_batch)
    assert ruler["ok"] is expected_ok, ruler
    assert ruler["required_min"] >= 12.0
    if not expected_ok:
        assert ruler["reached"] is False or ruler["status_ok"] is False


def test_b4_triage_flags_missing_triad_as_gate_hint():
    _seed_two_batches()
    triage = W.batch_gate.triage()
    refs_text = " | ".join(f"{i['kind']}:{i['ref']}:{i['text']}" for i in triage["items"])
    assert "CAN-班章06" in refs_text
    assert ("F0商检保温" in refs_text or "三项" in refs_text)
    assert "保温" in refs_text
