# -*- coding: utf-8 -*-
"""杀菌釜工序 readiness：联读快照翻成中文结论。"""
from __future__ import annotations

from typing import Any

from services.policy import MIN_F0


def _st(row: dict[str, Any] | None, key: str = "status") -> str | None:
    if not row:
        return None
    return str(row.get(key) or "") or None


def readiness_from_snapshot(snap: dict[str, Any]) -> dict[str, Any]:
    can = snap.get("can") or {}
    vent = snap.get("vent") or {}
    curve = snap.get("curve") or {}
    f0 = snap.get("f0") or {}
    cool = snap.get("cool") or {}
    insp = snap.get("insp") or {}
    incu = snap.get("incu") or {}
    cert = snap.get("cert") or {}

    checks: list[dict[str, Any]] = []

    kit = _st(can) == "齐套"
    checks.append(
        {
            "code": "can_kit",
            "title": "装罐齐套",
            "ok": kit,
            "detail": "齐套" if kit else "草稿装罐不得开排气封口",
        }
    )

    vent_ok = _st(vent) == "正式排气"
    checks.append(
        {
            "code": "vent_formal",
            "title": "正式排气",
            "ok": vent_ok,
            "detail": "正式排气" if vent_ok else "试排禁开杀菌曲线",
        }
    )

    curve_ok = _st(curve) == "已闭档"
    checks.append(
        {
            "code": "curve_closed",
            "title": "曲线闭档",
            "ok": curve_ok,
            "detail": "已闭档" if curve_ok else "曲线未闭禁累计 F0",
        }
    )

    f0_ok = _st(f0) == "已达标" and float(f0.get("f0_min") or 0) >= MIN_F0
    checks.append(
        {
            "code": "f0_ok",
            "title": "F0 达标",
            "ok": f0_ok,
            "detail": "F0 已达标" if f0_ok else "F0 未达禁开冷却减压",
        }
    )

    cool_ok = _st(cool) == "已稳温"
    checks.append(
        {
            "code": "cool_stable",
            "title": "冷却稳温",
            "ok": cool_ok,
            "detail": "已稳温" if cool_ok else "冷却未稳禁商检抽样",
        }
    )

    insp_ok = _st(insp) == "已过"
    checks.append(
        {
            "code": "insp_pass",
            "title": "商检已过",
            "ok": insp_ok,
            "detail": "商检已过" if insp_ok else "商检未过禁开保温试验",
        }
    )

    incu_ok = _st(incu) == "已通过"
    checks.append(
        {
            "code": "incu_pass",
            "title": "保温通过",
            "ok": incu_ok,
            "detail": "保温通过" if incu_ok else "保温失败禁签发合格单",
        }
    )

    cert_ok = _st(cert) == "已签发"
    checks.append(
        {
            "code": "cert_issued",
            "title": "合格单签发",
            "ok": cert_ok,
            "detail": "已签发" if cert_ok else "草稿合格单不得冒充已签发",
        }
    )

    blocked = [c for c in checks if not c["ok"]]
    return {
        "batch_no": snap.get("batch_no"),
        "ready_count": sum(1 for c in checks if c["ok"]),
        "blocked_count": len(blocked),
        "checks": checks,
        "blocked": blocked,
        "summary_zh": ("主链可出库" if not blocked else "；".join(c["detail"] for c in blocked[:4])),
    }