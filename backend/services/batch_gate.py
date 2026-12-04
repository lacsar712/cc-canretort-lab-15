# -*- coding: utf-8 -*-
"""杀菌釜联读：跨表只读拼装。"""
from __future__ import annotations

from typing import Any

from db import connect
from services.retort_rules import readiness_from_snapshot


def _row(conn, sql: str, args: tuple = ()) -> Any:
    return conn.execute(sql, args).fetchone()


def snapshot(batch_no: str) -> dict[str, Any]:
    with connect() as conn:
        can = _row(conn, "SELECT * FROM can_batch WHERE batch_no=? ORDER BY id DESC LIMIT 1", (batch_no,))
        vent = _row(conn, "SELECT * FROM vent_seal WHERE batch_no=? ORDER BY id DESC LIMIT 1", (batch_no,))
        curve = _row(conn, "SELECT * FROM retort_curve WHERE batch_no=? ORDER BY id DESC LIMIT 1", (batch_no,))
        f0 = _row(conn, "SELECT * FROM f0_total WHERE batch_no=? ORDER BY id DESC LIMIT 1", (batch_no,))
        cool = _row(conn, "SELECT * FROM cool_depress WHERE batch_no=? ORDER BY id DESC LIMIT 1", (batch_no,))
        insp = _row(conn, "SELECT * FROM qc_inspection WHERE batch_no=? ORDER BY id DESC LIMIT 1", (batch_no,))
        incu = _row(conn, "SELECT * FROM hold_incubation WHERE batch_no=? ORDER BY id DESC LIMIT 1", (batch_no,))
        cert = _row(conn, "SELECT * FROM out_cert WHERE batch_no=? ORDER BY id DESC LIMIT 1", (batch_no,))
    snap = {
        "batch_no": batch_no,
        "can": dict(can) if can else None,
        "vent": dict(vent) if vent else None,
        "curve": dict(curve) if curve else None,
        "f0": dict(f0) if f0 else None,
        "cool": dict(cool) if cool else None,
        "insp": dict(insp) if insp else None,
        "incu": dict(incu) if incu else None,
        "cert": dict(cert) if cert else None,
    }
    snap["readiness"] = readiness_from_snapshot(snap)
    return snap


def triage() -> dict[str, Any]:
    hints: list[dict[str, str]] = []
    with connect() as conn:
        for row in conn.execute("SELECT * FROM can_batch WHERE status='草稿'").fetchall():
            hints.append({"kind": "装罐草稿", "ref": row["batch_no"], "text": "草稿装罐不得开排气封口"})
        for row in conn.execute("SELECT * FROM vent_seal WHERE status='试排'").fetchall():
            hints.append({"kind": "试排", "ref": row["batch_no"], "text": "试排禁开杀菌曲线"})
        for row in conn.execute("SELECT * FROM retort_curve WHERE status='杀菌中'").fetchall():
            hints.append({"kind": "杀菌中", "ref": row["batch_no"], "text": "杀菌进行中禁改目标温度工艺档"})
        for row in conn.execute("SELECT * FROM retort_curve WHERE status!='已闭档'").fetchall():
            if row["status"] == "杀菌中":
                continue
            hints.append({"kind": "曲线未闭", "ref": row["batch_no"], "text": "曲线未闭禁累计 F0"})
        for row in conn.execute("SELECT * FROM f0_total WHERE status!='已达标'").fetchall():
            hints.append({"kind": "F0未达", "ref": row["batch_no"], "text": "F0 未达禁开冷却减压"})
        for row in conn.execute("SELECT * FROM cool_depress WHERE status!='已稳温'").fetchall():
            hints.append({"kind": "冷却未稳", "ref": row["batch_no"], "text": "冷却未稳禁商检抽样"})
        for row in conn.execute("SELECT * FROM qc_inspection WHERE status!='已过'").fetchall():
            hints.append({"kind": "商检未过", "ref": row["batch_no"], "text": "商检未过禁开保温试验"})
        for row in conn.execute("SELECT * FROM hold_incubation WHERE status='失败'").fetchall():
            hints.append({"kind": "保温失败", "ref": row["batch_no"], "text": "保温失败禁签发合格单"})
        for row in conn.execute("SELECT * FROM out_cert WHERE status='草稿'").fetchall():
            hints.append({"kind": "草稿合格单", "ref": row["cert_no"], "text": "草稿合格单不得冒充已签发"})
        for row in conn.execute("SELECT * FROM out_cert WHERE status='已签发'").fetchall():
            hints.append({"kind": "已签发", "ref": row["cert_no"], "text": "已签发禁回改草稿合格单"})
    return {"count": len(hints), "items": hints[:80]}


def board() -> dict[str, Any]:
    with connect() as conn:
        batches = conn.execute("SELECT batch_no, status FROM can_batch ORDER BY id").fetchall()
    cards = []
    for p in batches:
        snap = snapshot(p["batch_no"])
        cards.append(
            {
                "batch_no": p["batch_no"],
                "status": p["status"],
                "blocked_count": snap["readiness"]["blocked_count"],
                "summary_zh": snap["readiness"]["summary_zh"],
            }
        )
    return {"count": len(cards), "items": cards}