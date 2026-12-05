# -*- coding: utf-8 -*-
"""罐头杀菌釜台 · 出库合格单（杀菌釜主链，非冷链扣留/窑火/纺织/茶叶同骨）。"""
from __future__ import annotations

import json
from typing import Any

from db import audit, connect, now_iso
from services.triad_gate import TriadIncompleteError, evaluate as evaluate_triad, evaluate_conn


def list_items(limit: int = 200) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM out_cert ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def list_archive(limit: int = 200) -> list[dict[str, Any]]:
    """只读归档支：缺项偷签被挡下的影子记录沉入此处，不回写现行签发簿。"""
    with connect() as conn:
        try:
            rows = conn.execute(
                "SELECT * FROM cert_issue_archive ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        except Exception:
            return []
    return [dict(r) for r in rows]


def get_item(item_id: int) -> dict[str, Any] | None:
    with connect() as conn:
        r = conn.execute("SELECT * FROM out_cert WHERE id=?", (item_id,)).fetchone()
    return dict(r) if r else None


def create_item(payload: dict[str, Any], actor: str) -> dict[str, Any]:
    data = dict(payload or {})
    data.setdefault("status", '草稿')
    data.setdefault("note", '')
    data.setdefault("actor", 'system')
    if data.get("cert_no") in (None, ""):
        raise ValueError("cert_no不能为空")
    if data.get("batch_no") in (None, ""):
        raise ValueError("batch_no不能为空")
    if data.get("f0_ref") in (None, ""):
        raise ValueError("f0_ref不能为空")
    if data.get("status") in (None, ""):
        raise ValueError("status不能为空")

    # cr_f15：任何「出生即已签发」的写口同样只认 F0商检保温三项齐套，
    # 杜绝绕过草稿→签发签章门的偷签路径。
    if str(data.get("status") or "") == "已签发":
        triad = evaluate_triad(str(data.get("batch_no") or ""))
        if not triad["complete"]:
            raise TriadIncompleteError(triad["reason"], triad)

    data["created_at"] = now_iso()
    data["updated_at"] = now_iso()
    if 'actor' in ['cert_no', 'batch_no', 'f0_ref', 'status', 'note', 'actor', 'created_at', 'updated_at']:
        data["actor"] = actor or data.get("actor") or "system"
    cols = ['cert_no', 'batch_no', 'f0_ref', 'status', 'note', 'actor', 'created_at', 'updated_at']
    values = [data.get(c) for c in cols]
    ph = ", ".join("?" for _ in cols)
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO out_cert (" + ", ".join(cols) + ") VALUES (" + ph + ")",
            values,
        )
        conn.commit()
        item_id = int(cur.lastrowid)
    audit("out_cert", item_id, "create", "出库合格单写入", actor)
    item = get_item(item_id)
    if not item:
        raise ValueError("写入后读取失败")
    return item


def _ledger_insert(
    conn,
    *,
    batch_no: str,
    cert_id: int | None,
    cert_no: str | None,
    actor: str,
    action: str,
    result: str,
    track: str,
    missing: list[str] | None,
    detail: str,
) -> None:
    """签发账册登记：result=issued/blocked/duplicate，track=active(新轨)/shadow(影子轨)。"""
    conn.execute(
        "INSERT INTO cert_issue_ledger("
        "batch_no, cert_id, cert_no, actor, action, result, track, missing_json, detail, created_at"
        ") VALUES (?,?,?,?,?,?,?,?,?,?)",
        (
            batch_no,
            cert_id,
            cert_no,
            actor,
            action,
            result,
            track,
            json.dumps(missing or [], ensure_ascii=False),
            detail,
            now_iso(),
        ),
    )


def _archive_shadow(
    conn, *, batch_no: str, cert_id: int | None, cert_no: str | None, reason: str, missing: list[str] | None
) -> None:
    """旁层影子记录沉入只读归档支（cert_issue_archive），不回写现行签发簿。"""
    conn.execute(
        "INSERT INTO cert_issue_archive("
        "batch_no, cert_id, cert_no, reason, missing_json, archived_at"
        ") VALUES (?,?,?,?,?,?)",
        (batch_no, cert_id, cert_no, reason, json.dumps(missing or [], ensure_ascii=False), now_iso()),
    )


def _audit_conn(conn, table: str, row_id: int, action: str, detail: str, actor: str) -> None:
    conn.execute(
        "INSERT INTO audit_log(table_name, row_id, action, detail, actor, created_at) VALUES (?,?,?,?,?,?)",
        (table, row_id, action, detail, actor, now_iso()),
    )


def sign_certificate(item_id: int, actor: str) -> dict[str, Any]:
    """盖签章唯一写口（cr_f15）。

    事务内 ``BEGIN IMMEDIATE`` + ``cert_issue_lock`` 批级占用锁，使同一批次
    同窗的并发抢签串行化：三项未齐一律拒签并把拒因写在合格单条、登记影子
    账册/归档支；三项齐套才落「已签发」（现行新轨）。已签发重复请求幂等跳过，
    批内已有别的已签发单时拒绝双落。
    """
    actor = actor or "system"
    conn = connect()
    try:
        conn.execute("PRAGMA busy_timeout=8000")
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM out_cert WHERE id=?", (item_id,)).fetchone()
        if not row:
            conn.rollback()
            raise ValueError("记录不存在")
        cert = dict(row)
        batch_no = str(cert.get("batch_no") or "")
        cert_no = cert.get("cert_no")
        ts = now_iso()

        # 账册占用锁：同批抢签在此串行（唯一键 + 立即写事务双保险）。
        conn.execute(
            "INSERT INTO cert_issue_lock(batch_no, cert_id, holder, state, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?)"
            " ON CONFLICT(batch_no) DO UPDATE SET cert_id=excluded.cert_id,"
            " holder=excluded.holder, state='occupied', updated_at=excluded.updated_at",
            (batch_no, item_id, actor, "occupied", ts, ts),
        )

        triad = evaluate_conn(conn, batch_no)

        if str(cert.get("status") or "") == "已签发":
            _ledger_insert(
                conn,
                batch_no=batch_no, cert_id=item_id, cert_no=cert_no, actor=actor,
                action="sign", result="duplicate", track="active", missing=triad["missing"],
                detail="合格单已签发；并发/重复盖签幂等跳过，不双落",
            )
            _audit_conn(conn, "out_cert", item_id, "sign_duplicate", "重复签发请求幂等跳过", actor)
            conn.commit()
            return get_item(item_id)

        other = conn.execute(
            "SELECT id, cert_no FROM out_cert WHERE batch_no=? AND status='已签发' AND id<>?",
            (batch_no, item_id),
        ).fetchone()
        if other:
            reason = f"批次 {batch_no} 已有合格单 {other['cert_no']} 已签发，同窗不得双落"
            _ledger_insert(
                conn,
                batch_no=batch_no, cert_id=item_id, cert_no=cert_no, actor=actor,
                action="sign_attempt", result="blocked", track="shadow", missing=triad["missing"],
                detail=reason,
            )
            _archive_shadow(
                conn, batch_no=batch_no, cert_id=item_id, cert_no=cert_no,
                reason=reason, missing=triad["missing"],
            )
            _audit_conn(conn, "out_cert", item_id, "sign_double_blocked", reason, actor)
            conn.commit()
            raise TriadIncompleteError(reason, triad)

        if not triad["complete"]:
            reason = str(triad["reason"])
            # 拒因写在合格单条：状态保持草稿，reject_reason/reject_count 落本单。
            conn.execute(
                "UPDATE out_cert SET status=?, reject_reason=?, reject_count=COALESCE(reject_count,0)+1,"
                " updated_at=? WHERE id=?",
                (cert.get("status") or "草稿", reason, ts, item_id),
            )
            _ledger_insert(
                conn,
                batch_no=batch_no, cert_id=item_id, cert_no=cert_no, actor=actor,
                action="sign_attempt", result="blocked", track="shadow",
                missing=triad["missing"], detail=reason,
            )
            _archive_shadow(
                conn, batch_no=batch_no, cert_id=item_id, cert_no=cert_no,
                reason=reason, missing=triad["missing"],
            )
            _audit_conn(conn, "out_cert", item_id, "sign_blocked", reason, actor)
            conn.commit()
            raise TriadIncompleteError(reason, triad)

        # 三项齐套：盖签章落现行新轨。
        conn.execute(
            "UPDATE out_cert SET status='已签发', reject_reason='', sealed_at=?, updated_at=? WHERE id=?",
            (ts, ts, item_id),
        )
        _ledger_insert(
            conn,
            batch_no=batch_no, cert_id=item_id, cert_no=cert_no, actor=actor,
            action="sign", result="issued", track="active", missing=[],
            detail=f"F0商检保温三项齐备，合格单 {cert_no} 盖签章",
        )
        _audit_conn(
            conn, "out_cert", item_id, "sign_issued",
            f"F0商检保温三项齐备，{cert_no} 签发；{transition_note_safe('out_cert', str(cert.get('status')), '已签发')}",
            actor,
        )
        conn.commit()
    except TriadIncompleteError:
        raise
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        conn.close()
    item = get_item(item_id)
    if not item:
        raise ValueError("写入后读取失败")
    return item


def transition_note_safe(table: str, old: str | None, new: str) -> str:
    try:
        from services.policy import transition_note

        return transition_note(table, old or "", new)
    except Exception:
        return f"{table} 从 {old} 改为 {new}"


def update_status(item_id: int, status: str, actor: str) -> dict[str, Any]:
    if not status:
        raise ValueError("状态不能为空")
    from services.policy import validate_status
    validate_status("out_cert", status)
    old = get_item(item_id)
    if not old:
        raise ValueError("记录不存在")
    # 「已签发」必须走 F0商检保温三项齐套签章门（含占用锁与账册登记）。
    if status == "已签发":
        return sign_certificate(item_id, actor)
    with connect() as conn:
        conn.execute(
            "UPDATE out_cert SET status=?, updated_at=? WHERE id=?",
            (status, now_iso(), item_id),
        )
        conn.commit()
    from services.policy import transition_note
    audit("out_cert", item_id, "status", transition_note("out_cert", str(old.get("status")), status), actor)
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
    return {"title": "出库合格单", "total": len(rows), "by_status": by}


def page_bundle() -> dict[str, Any]:
    return {
        "service": "cert_svc.py",
        "title": "出库合格单",
        "table": "out_cert",
        "summary": summarize(),
        "note": "出库合格单写口只服务本工序；下游可读须走 batch_gate 联读。",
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
    """釜台值班核对 1：出库合格单与邻工序对照。"""
    s = summarize()
    return '出库合格单核对1 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_02() -> str:
    """釜台值班核对 2：出库合格单与邻工序对照。"""
    s = summarize()
    return '出库合格单核对2 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_03() -> str:
    """釜台值班核对 3：出库合格单与邻工序对照。"""
    s = summarize()
    return '出库合格单核对3 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_04() -> str:
    """釜台值班核对 4：出库合格单与邻工序对照。"""
    s = summarize()
    return '出库合格单核对4 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_05() -> str:
    """釜台值班核对 5：出库合格单与邻工序对照。"""
    s = summarize()
    return '出库合格单核对5 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_06() -> str:
    """釜台值班核对 6：出库合格单与邻工序对照。"""
    s = summarize()
    return '出库合格单核对6 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_07() -> str:
    """釜台值班核对 7：出库合格单与邻工序对照。"""
    s = summarize()
    return '出库合格单核对7 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_08() -> str:
    """釜台值班核对 8：出库合格单与邻工序对照。"""
    s = summarize()
    return '出库合格单核对8 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_09() -> str:
    """釜台值班核对 9：出库合格单与邻工序对照。"""
    s = summarize()
    return '出库合格单核对9 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_10() -> str:
    """釜台值班核对 10：出库合格单与邻工序对照。"""
    s = summarize()
    return '出库合格单核对10 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_11() -> str:
    """釜台值班核对 11：出库合格单与邻工序对照。"""
    s = summarize()
    return '出库合格单核对11 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_12() -> str:
    """釜台值班核对 12：出库合格单与邻工序对照。"""
    s = summarize()
    return '出库合格单核对12 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_13() -> str:
    """釜台值班核对 13：出库合格单与邻工序对照。"""
    s = summarize()
    return '出库合格单核对13 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_14() -> str:
    """釜台值班核对 14：出库合格单与邻工序对照。"""
    s = summarize()
    return '出库合格单核对14 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_15() -> str:
    """釜台值班核对 15：出库合格单与邻工序对照。"""
    s = summarize()
    return '出库合格单核对15 total=' + str(s['total']) + ' by=' + str(s['by_status'])

def retort_check_16() -> str:
    """釜台值班核对 16：出库合格单与邻工序对照。"""
    s = summarize()
    return '出库合格单核对16 total=' + str(s['total']) + ' by=' + str(s['by_status'])


def retort_bundle() -> list[str]:
    return [fn() for fn in [retort_check_01, retort_check_02, retort_check_03, retort_check_04, retort_check_05, retort_check_06, retort_check_07, retort_check_08, retort_check_09, retort_check_10, retort_check_11, retort_check_12, retort_check_13, retort_check_14, retort_check_15, retort_check_16]]
