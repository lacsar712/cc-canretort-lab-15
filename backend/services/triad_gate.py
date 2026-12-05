# -*- coding: utf-8 -*-
"""F0累计 · 商检抽样 · 保温试验 —— 三项齐套签发门（cr_f15 唯一切口）。

切口纪律：本门只钉「F0商检保温三项未齐禁签发合格单」，不把装罐/排气/
曲线/冷却等邻链状态塞进签发判定；邻链全量 readiness 仍由
``services.retort_rules`` / ``batch_gate.snapshot`` 展示。

三个形态各自的合格口径：
  * f0   : ``f0_total`` 最新一条存在，status=已达标 且 f0_min >= policy.MIN_F0
           （累计尺判定复用 ``fzero_svc.f0_ruler_row``，避免两处尺子各说各话）；
  * insp : ``qc_inspection`` 最新一条存在，status=已过；
  * incu : ``hold_incubation`` 最新一条存在，status=已通过。

所有判定支持传入同一个 sqlite 连接/已取行，以便 cert_svc 在
``BEGIN IMMEDIATE`` 占用锁事务内读到一致快照。
"""
from __future__ import annotations

from typing import Any

from db import connect
from services import fzero_svc

TRIAD_CODES: tuple[str, ...] = ("f0", "insp", "incu")
TRIAD_TITLES: dict[str, str] = {
    "f0": "F0累计",
    "insp": "商检抽样",
    "incu": "保温试验",
}


class TriadIncompleteError(ValueError):
    """三项未齐却尝试签发；携带逐项 triad 结论与缺项 code。"""

    def __init__(self, reason: str, triad: dict[str, Any] | None = None):
        super().__init__(reason)
        self.triad: dict[str, Any] = triad or {}
        self.missing: list[str] = list(self.triad.get("missing") or [])
        self.missing_titles: list[str] = list(self.triad.get("missing_titles") or [])


def _insp_item(row: dict[str, Any] | None) -> dict[str, Any]:
    base = {"code": "insp", "title": TRIAD_TITLES["insp"]}
    if not row:
        return {
            **base,
            "ok": False,
            "present": False,
            "status": None,
            "ref": None,
            "detail": "商检抽样形态缺失：无 qc_inspection 记录",
        }
    status = str(row.get("status") or "") or None
    ok = status == "已过"
    if ok:
        detail = f"商检抽样已过（抽样 {row.get('sample_n')} 件）"
    elif status == "待抽":
        detail = "商检抽样状态「待抽」，尚未放行"
    else:
        detail = f"商检抽样状态「{status or '空'}」非已过，禁开保温/签发"
    return {
        **base,
        "ok": ok,
        "present": True,
        "status": status,
        "ref": row.get("insp_no"),
        "sample_n": row.get("sample_n"),
        "detail": detail,
    }


def _incu_item(row: dict[str, Any] | None) -> dict[str, Any]:
    base = {"code": "incu", "title": TRIAD_TITLES["incu"]}
    if not row:
        return {
            **base,
            "ok": False,
            "present": False,
            "status": None,
            "ref": None,
            "detail": "保温试验形态缺失：无 hold_incubation 记录",
        }
    status = str(row.get("status") or "") or None
    ok = status == "已通过"
    if ok:
        detail = f"48h 保温试验已通过（{row.get('hours_48')}h）"
    elif status == "失败":
        detail = "保温试验失败，禁签发合格单"
    else:
        detail = f"保温试验状态「{status or '空'}」未通过，三项未齐"
    return {
        **base,
        "ok": ok,
        "present": True,
        "status": status,
        "ref": row.get("incu_no"),
        "hours_48": row.get("hours_48"),
        "detail": detail,
    }


def evaluate_rows(
    batch_no: str,
    f0_row: Any = None,
    insp_row: Any = None,
    incu_row: Any = None,
) -> dict[str, Any]:
    """由三张表的最新行拼出三项逐项结论（行可为 sqlite.Row/dict/None）。"""
    f0_dict = dict(f0_row) if f0_row is not None else None
    insp_dict = dict(insp_row) if insp_row is not None else None
    incu_dict = dict(incu_row) if incu_row is not None else None

    f0_item = fzero_svc.f0_ruler_row(f0_dict)
    f0_item["code"] = "f0"
    f0_item["title"] = TRIAD_TITLES["f0"]
    items = [f0_item, _insp_item(insp_dict), _incu_item(incu_dict)]

    missing = [it["code"] for it in items if not it["ok"]]
    missing_titles = [it["title"] for it in items if not it["ok"]]
    complete = not missing
    if complete:
        reason = f"F0商检保温三项齐备（{ '、'.join(TRIAD_TITLES[c] for c in TRIAD_CODES) }），准予签发 {batch_no}"
    else:
        reason = (
            f"F0商检保温三项未齐，缺：{'、'.join(missing_titles)}；"
            f"批次 {batch_no} 禁签发合格单"
        )
    return {
        "batch_no": batch_no,
        "complete": complete,
        "items": items,
        "missing": missing,
        "missing_titles": missing_titles,
        "reason": reason,
    }


def evaluate_conn(conn: Any, batch_no: str) -> dict[str, Any]:
    f0 = conn.execute(
        "SELECT * FROM f0_total WHERE batch_no=? ORDER BY id DESC LIMIT 1",
        (batch_no,),
    ).fetchone()
    insp = conn.execute(
        "SELECT * FROM qc_inspection WHERE batch_no=? ORDER BY id DESC LIMIT 1",
        (batch_no,),
    ).fetchone()
    incu = conn.execute(
        "SELECT * FROM hold_incubation WHERE batch_no=? ORDER BY id DESC LIMIT 1",
        (batch_no,),
    ).fetchone()
    return evaluate_rows(batch_no, f0, insp, incu)


def evaluate(batch_no: str) -> dict[str, Any]:
    with connect() as conn:
        return evaluate_conn(conn, batch_no)


def assert_complete(batch_no: str) -> dict[str, Any]:
    triad = evaluate(batch_no)
    if not triad["complete"]:
        raise TriadIncompleteError(triad["reason"], triad)
    return triad
