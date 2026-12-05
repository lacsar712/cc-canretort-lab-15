# -*- coding: utf-8 -*-
"""罐头杀菌釜台 · F0累计（杀菌釜主链，非冷链扣留/窑火/纺织/茶叶同骨）。"""
from __future__ import annotations

from typing import Any

from db import audit, connect, now_iso
from services.policy import MIN_F0


def list_items(limit: int = 200) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM f0_total ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def get_item(item_id: int) -> dict[str, Any] | None:
    with connect() as conn:
        r = conn.execute("SELECT * FROM f0_total WHERE id=?", (item_id,)).fetchone()
    return dict(r) if r else None


def f0_ruler_row(row: dict[str, Any] | None) -> dict[str, Any]:
    """F0 累计尺纯判定：形态在不在、状态是否已达标、累计分钟是否过线。

    cr_f15 切口里它是 F0商检保温三项的第一项；任何一环不成立都不得判绿。
    """
    base = {
        "code": "f0",
        "title": "F0累计",
        "required_min": MIN_F0,
    }
    if not row:
        return {
            **base,
            "ok": False,
            "present": False,
            "status": None,
            "f0_no": None,
            "f0_min": None,
            "status_ok": False,
            "reached": False,
            "detail": f"F0累计形态缺失：无 F0 记录（阈值 {MIN_F0:g} min）",
        }
    status = str(row.get("status") or "") or None
    f0_min = float(row.get("f0_min") or 0.0)
    status_ok = status == "已达标"
    reached = f0_min + 1e-9 >= MIN_F0
    ok = status_ok and reached
    if ok:
        detail = f"F0 {f0_min:g} min ≥ {MIN_F0:g}，状态已达标"
    elif not status_ok:
        detail = f"F0 状态「{status or '空'}」非已达标，累计尺不放行"
    else:
        detail = f"F0 {f0_min:g} min 低于阈值 {MIN_F0:g}，累计不足"
    return {
        **base,
        "ok": ok,
        "present": True,
        "status": status,
        "f0_no": row.get("f0_no"),
        "f0_min": f0_min,
        "status_ok": status_ok,
        "reached": reached,
        "detail": detail,
    }


def f0_ruler(batch_no: str) -> dict[str, Any]:
    """按批次读最新一条 F0 累计并出尺判。"""
    with connect() as conn:
        r = conn.execute(
            "SELECT * FROM f0_total WHERE batch_no=? ORDER BY id DESC LIMIT 1",
            (batch_no,),
        ).fetchone()
    return f0_ruler_row(dict(r) if r else None)


def create_item(payload: dict[str, Any], actor: str) -> dict[str, Any]:
    data = dict(payload or {})
    data.setdefault("status", '未计')
    data.setdefault("note", '')
    data.setdefault("actor", 'system')
    if data.get("f0_no") in (None, ""):
        raise ValueError("f0_no不能为空")
    if data.get("batch_no") in (None, ""):
        raise ValueError("batch_no不能为空")
    if data.get("f0_min") in (None, ""):
        raise ValueError("f0_min不能为空")
    if data.get("status") in (None, ""):
        raise ValueError("status不能为空")
    data["f0_min"] = float(data["f0_min"])

    data["created_at"] = now_iso()
    data["updated_at"] = now_iso()
    if 'actor' in ['f0_no', 'batch_no', 'f0_min', 'status', 'note', 'actor', 'created_at', 'updated_at']:
        data["actor"] = actor or data.get("actor") or "system"
    cols = ['f0_no', 'batch_no', 'f0_min', 'status', 'note', 'actor', 'created_at', 'updated_at']
    values = [data.get(c) for c in cols]
    ph = ", ".join("?" for _ in cols)
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO f0_total (" + ", ".join(cols) + ") VALUES (" + ph + ")",
            values,
        )
        conn.commit()
        item_id = int(cur.lastrowid)
    audit("f0_total", item_id, "create", "F0累计写入", actor)
    item = get_item(item_id)
    if not item:
        raise ValueError("写入后读取失败")
    return item


def update_status(item_id: int, status: str, actor: str) -> dict[str, Any]:
    if not status:
        raise ValueError("状态不能为空")
    from services.policy import transition_note, validate_status
    validate_status("f0_total", status)
    old = get_item(item_id)
    if not old:
        raise ValueError("记录不存在")
    with connect() as conn:
        conn.execute(
            "UPDATE f0_total SET status=?, updated_at=? WHERE id=?",
            (status, now_iso(), item_id),
        )
        conn.commit()
    audit("f0_total", item_id, "status", transition_note("f0_total", str(old.get("status")), status), actor)
    item = get_item(item_id)
    if not item:
        raise ValueError("记录不存在")
    return item


def search_keyword(kw: str) -> list[dict[str, Any]]:
    kw = (kw or "").strip()
    rows = list_items(500)
    if not kw:
        return rows
    return [r for r in rows if kw in "|".join(str(v) for v in r.values())]


def summarize() -> dict[str, Any]:
    rows = list_items(500)
    by: dict[str, int] = {}
    for r in rows:
        st = str(r.get("status") or "未知")
        by[st] = by.get(st, 0) + 1
    return {"title": "F0累计", "total": len(rows), "by_status": by}


def page_bundle() -> dict[str, Any]:
    return {
        "service": "fzero_svc.py",
        "title": "F0累计",
        "table": "f0_total",
        "summary": summarize(),
        "note": "F0累计写口只服务本工序；下游可读须走 batch_gate 联读。",
    }


def batch_cross_snapshot(batch_no: str) -> dict[str, Any]:
    with connect() as conn:
        pile = conn.execute("SELECT * FROM pile_batch WHERE batch_no=? ORDER BY id DESC LIMIT 1", (batch_no,)).fetchone()
        intake = None
        if pile:
            intake = conn.execute("SELECT * FROM leaf_intake WHERE intake_no=? ORDER BY id DESC LIMIT 1", (pile["intake_no"],)).fetchone()
        turn = conn.execute("SELECT * FROM turn_log WHERE batch_no=? ORDER BY id DESC LIMIT 1", (batch_no,)).fetchone()
        climate = conn.execute("SELECT * FROM climate_patrol WHERE batch_no=? ORDER BY id DESC LIMIT 1", (batch_no,)).fetchone()
        moisture = conn.execute("SELECT * FROM moisture_test WHERE batch_no=? ORDER BY id DESC LIMIT 1", (batch_no,)).fetchone()
        judge = conn.execute("SELECT * FROM ferment_judge WHERE batch_no=? ORDER BY id DESC LIMIT 1", (batch_no,)).fetchone()
        store = conn.execute("SELECT * FROM dry_store WHERE batch_no=? ORDER BY id DESC LIMIT 1", (batch_no,)).fetchone()
        blend = conn.execute("SELECT * FROM blend_seal WHERE batch_no=? ORDER BY id DESC LIMIT 1", (batch_no,)).fetchone()
    return {
        "batch_no": batch_no,
        "intake": dict(intake) if intake else None,
        "pile": dict(pile) if pile else None,
        "turn": dict(turn) if turn else None,
        "climate": dict(climate) if climate else None,
        "moisture": dict(moisture) if moisture else None,
        "judge": dict(judge) if judge else None,
        "store": dict(store) if store else None,
        "blend": dict(blend) if blend else None,
    }


def retort_check_01() -> str:
    """釜台值班核对 1：F0累计与邻工序对照。"""
    s = summarize()
    return 'F0累计核对1 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_02() -> str:
    """釜台值班核对 2：F0累计与邻工序对照。"""
    s = summarize()
    return 'F0累计核对2 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_03() -> str:
    """釜台值班核对 3：F0累计与邻工序对照。"""
    s = summarize()
    return 'F0累计核对3 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_04() -> str:
    """釜台值班核对 4：F0累计与邻工序对照。"""
    s = summarize()
    return 'F0累计核对4 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_05() -> str:
    """釜台值班核对 5：F0累计与邻工序对照。"""
    s = summarize()
    return 'F0累计核对5 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_06() -> str:
    """釜台值班核对 6：F0累计与邻工序对照。"""
    s = summarize()
    return 'F0累计核对6 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_07() -> str:
    """釜台值班核对 7：F0累计与邻工序对照。"""
    s = summarize()
    return 'F0累计核对7 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_08() -> str:
    """釜台值班核对 8：F0累计与邻工序对照。"""
    s = summarize()
    return 'F0累计核对8 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_09() -> str:
    """釜台值班核对 9：F0累计与邻工序对照。"""
    s = summarize()
    return 'F0累计核对9 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_10() -> str:
    """釜台值班核对 10：F0累计与邻工序对照。"""
    s = summarize()
    return 'F0累计核对10 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_11() -> str:
    """釜台值班核对 11：F0累计与邻工序对照。"""
    s = summarize()
    return 'F0累计核对11 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_12() -> str:
    """釜台值班核对 12：F0累计与邻工序对照。"""
    s = summarize()
    return 'F0累计核对12 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_13() -> str:
    """釜台值班核对 13：F0累计与邻工序对照。"""
    s = summarize()
    return 'F0累计核对13 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_14() -> str:
    """釜台值班核对 14：F0累计与邻工序对照。"""
    s = summarize()
    return 'F0累计核对14 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_15() -> str:
    """釜台值班核对 15：F0累计与邻工序对照。"""
    s = summarize()
    return 'F0累计核对15 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_16() -> str:
    """釜台值班核对 16：F0累计与邻工序对照。"""
    s = summarize()
    return 'F0累计核对16 total=' + str(s['total']) + ' by=' + str(s['by_status'])


def retort_bundle() -> list[str]:
    return [fn() for fn in [retort_check_01, retort_check_02, retort_check_03, retort_check_04, retort_check_05, retort_check_06, retort_check_07, retort_check_08, retort_check_09, retort_check_10, retort_check_11, retort_check_12, retort_check_13, retort_check_14, retort_check_15, retort_check_16]]
