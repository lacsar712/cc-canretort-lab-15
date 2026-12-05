#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""race_cr_triad_15 · CAN-班章06 F0商检保温三项未齐 · 双会话抢盖签竞速。

切口：F0累计 / 商检抽样 / 保温试验三项缺一项（默认缺保温试验）的罐头批
CAN-班章06，被两个独立会话（双 worker / 双 HTTP 会话）在同一窗口并发抢盖
出库合格单签章。必须：

  * 两端都被三项齐套门拒下（错误点名缺项）；
  * 已签发列对该批 0 增长 —— 不得双落；
  * 每次抢签在 cert_issue_ledger 登记 blocked/shadow，批级占用锁仅一行。

两种跑法：

  # 1) 服务层双线程（默认，无需起服务，独立临时库）
  python scripts/race_cr_triad_15.py --mode service

  # 2) 真 HTTP 双会话（先起后端，再让脚本自行 bootstrap 夹具并并发抢签）
  CANRETORT_DATA=/tmp/f15_race_http /tmp/f15venv/bin/python -m backend.main &
  python scripts/race_cr_triad_15.py --mode http --base-url http://127.0.0.1:13915 --bootstrap

每次运行向 scripts/race_cr_triad_15_registry.jsonl 追加一条并发登记，
并把详细报告写到 --report（默认数据目录内）。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
REGISTRY = SCRIPT_DIR / "race_cr_triad_15_registry.jsonl"

BATCH = "CAN-班章06"
CERT_NO = "CERT-班章06"
MISSING_WORD = "保温"


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _append_registry(record: dict) -> None:
    try:
        with REGISTRY.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _write_report(path: Path, report: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")


# ---------------------------------------------------------------------------
# 模式一：服务层双线程（同进程两个「会话」，各自走 cert_svc 签章门）
# ---------------------------------------------------------------------------
def run_service(data_dir: Path, workers: int) -> dict:
    os.environ["CANRETORT_DATA"] = str(data_dir)
    sys.path.insert(0, str(REPO_ROOT / "backend"))

    from db import connect, ensure_db, now_iso  # noqa: E402
    from auth import ensure_users  # noqa: E402
    from seed import seed_data  # noqa: E402
    from services import cert_svc  # noqa: E402

    ensure_db()
    ensure_users()
    seed_data()

    ts = now_iso()
    with connect() as conn:
        # 幂等：同库重跑先清掉本批旧竞速痕迹
        conn.execute("DELETE FROM cert_issue_ledger WHERE batch_no=?", (BATCH,))
        conn.execute("DELETE FROM cert_issue_lock WHERE batch_no=?", (BATCH,))
        conn.execute("DELETE FROM cert_issue_archive WHERE batch_no=?", (BATCH,))
        conn.execute("DELETE FROM out_cert WHERE cert_no=?", (CERT_NO,))
        conn.execute("DELETE FROM hold_incubation WHERE batch_no=?", (BATCH,))
        conn.execute("DELETE FROM qc_inspection WHERE batch_no=?", (BATCH,))
        conn.execute("DELETE FROM f0_total WHERE batch_no=?", (BATCH,))
        conn.execute("DELETE FROM cool_depress WHERE batch_no=?", (BATCH,))
        conn.execute("DELETE FROM retort_curve WHERE batch_no=?", (BATCH,))
        conn.execute("DELETE FROM vent_seal WHERE batch_no=?", (BATCH,))
        conn.execute("DELETE FROM can_batch WHERE batch_no=?", (BATCH,))
        conn.execute(
            "INSERT INTO can_batch(batch_no, sku, qty, status, note, actor, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (BATCH, "班章罐头", 600, "齐套", "race_cr_triad_15 夹具", "race", ts, ts),
        )
        chain = [
            ("vent_seal", "vent_no", "VT-" + BATCH, 1.8, "正式排气", "seal_bar"),
            ("retort_curve", "curve_no", "CV-" + BATCH, 121.0, "已闭档", "target_c"),
            ("f0_total", "f0_no", "F0-" + BATCH, 15.6, "已达标", "f0_min"),
            ("cool_depress", "cool_no", "CL-" + BATCH, 0.12, "已稳温", "psi_end"),
            ("qc_inspection", "insp_no", "QC-" + BATCH, 12.0, "已过", "sample_n"),
        ]
        for table, no_col, no_val, metric, status, metric_col in chain:
            conn.execute(
                f"INSERT INTO {table}({no_col}, batch_no, {metric_col}, status, note, actor, created_at, updated_at)"
                f" VALUES (?,?,?,?,?,?,?,?)",
                (no_val, BATCH, metric, status, "race fixture", "race", ts, ts),
            )
        # 刻意不插 hold_incubation —— 三项缺保温。
        cur = conn.execute(
            "INSERT INTO out_cert(cert_no, batch_no, f0_ref, status, note, actor, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?)",
            (CERT_NO, BATCH, "F0-" + BATCH, "草稿", "race_cr_triad_15 合格单条", "race", ts, ts),
        )
        cert_id = int(cur.lastrowid)
        conn.commit()

    barrier = threading.Barrier(workers)
    outcomes: list[dict] = [{} for _ in range(workers)]

    def worker(i: int) -> None:
        actor = f"race-session-{i}"
        barrier.wait()
        t0 = time.monotonic()
        try:
            item = cert_svc.update_status(cert_id, "已签发", actor)
            outcomes[i] = {
                "session": actor,
                "ok": True,
                "status": item.get("status"),
                "elapsed_ms": round((time.monotonic() - t0) * 1000, 2),
            }
        except Exception as exc:  # 门拒下是预期结局
            outcomes[i] = {
                "session": actor,
                "ok": False,
                "error": str(exc),
                "missing": getattr(exc, "missing", []),
                "elapsed_ms": round((time.monotonic() - t0) * 1000, 2),
            }

    threads = [threading.Thread(target=worker, args=(i,), name=f"race-triad-{i}") for i in range(workers)]
    started = time.monotonic()
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    wall_ms = round((time.monotonic() - started) * 1000, 2)

    with connect() as conn:
        issued_count = int(
            conn.execute(
                "SELECT COUNT(*) c FROM out_cert WHERE batch_no=? AND status='已签发'", (BATCH,)
            ).fetchone()["c"]
        )
        cert_row = dict(conn.execute("SELECT * FROM out_cert WHERE id=?", (cert_id,)).fetchone())
        blocked_ledger = int(
            conn.execute(
                "SELECT COUNT(*) c FROM cert_issue_ledger WHERE batch_no=? AND result='blocked' AND track='shadow'",
                (BATCH,),
            ).fetchone()["c"]
        )
        issued_ledger = int(
            conn.execute(
                "SELECT COUNT(*) c FROM cert_issue_ledger WHERE batch_no=? AND result='issued' AND track='active'",
                (BATCH,),
            ).fetchone()["c"]
        )
        lock_rows = [dict(r) for r in conn.execute("SELECT * FROM cert_issue_lock WHERE batch_no=?", (BATCH,)).fetchall()]
        archive_count = int(
            conn.execute("SELECT COUNT(*) c FROM cert_issue_archive WHERE batch_no=?", (BATCH,)).fetchone()["c"]
        )

    both_rejected = all((not o["ok"]) and MISSING_WORD in o.get("error", "") for o in outcomes)
    no_double = issued_count == 0 and issued_ledger == 0
    registered = blocked_ledger == workers and len(lock_rows) == 1 and lock_rows[0]["state"] == "occupied"
    passed = both_rejected and no_double and registered and cert_row["status"] == "草稿"

    return {
        "script": "race_cr_triad_15",
        "at": _now(),
        "mode": "service",
        "batch_no": BATCH,
        "workers": workers,
        "wall_ms": wall_ms,
        "outcomes": outcomes,
        "observations": {
            "issued_cert_count": issued_count,
            "issued_ledger_count": issued_ledger,
            "blocked_ledger_count": blocked_ledger,
            "archive_count": archive_count,
            "lock_rows": lock_rows,
            "cert_status": cert_row["status"],
            "reject_reason": cert_row.get("reject_reason"),
            "reject_count": cert_row.get("reject_count"),
        },
        "checks": {
            "both_sessions_rejected_with_missing_word": both_rejected,
            "no_double_landing": no_double,
            "ledger_and_lock_registered": registered,
            "cert_remains_draft": cert_row["status"] == "草稿",
        },
        "verdict": "PASS" if passed else "FAIL",
    }


# ---------------------------------------------------------------------------
# 模式二：真 HTTP 双会话（两个独立登录 token 并发 POST 签章口）
# ---------------------------------------------------------------------------
def _http_json(method: str, url: str, token: str | None = None, body: dict | None = None):
    data = None
    headers = {"Content-Type": "application/json"}
    if token:
        headers["X-Canretort-Token"] = token
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(raw)
        except json.JSONDecodeError:
            return exc.code, {"error": raw}


def _http_login(base: str, username: str, password: str) -> str:
    status, data = _http_json("POST", base + "/api/login", body={"username": username, "password": password})
    if status != 200 or not data.get("token"):
        raise RuntimeError(f"登录失败 {username}: HTTP {status} {data}")
    return data["token"]


def _http_bootstrap(base: str, admin_token: str) -> int:
    """经 API 铺 CAN-班章06 缺保温夹具（幂等：已存在则复用最新合格单）。"""
    def post(slug: str, payload: dict) -> None:
        status, data = _http_json("POST", f"{base}/api/{slug}", admin_token, payload)
        if status not in (200,):
            raise RuntimeError(f"bootstrap {slug} 失败 HTTP {status}: {data}")

    post("cans", {"batch_no": BATCH, "sku": "班章罐头", "qty": 600, "status": "齐套"})
    post("vents", {"vent_no": "VT-" + BATCH, "batch_no": BATCH, "seal_bar": 1.8, "status": "正式排气"})
    post("curves", {"curve_no": "CV-" + BATCH, "batch_no": BATCH, "target_c": 121.0, "status": "已闭档"})
    post("fzeros", {"f0_no": "F0-" + BATCH, "batch_no": BATCH, "f0_min": 15.6, "status": "已达标"})
    post("cools", {"cool_no": "CL-" + BATCH, "batch_no": BATCH, "psi_end": 0.12, "status": "已稳温"})
    post("inspections", {"insp_no": "QC-" + BATCH, "batch_no": BATCH, "sample_n": 12, "status": "已过"})
    post("certificates", {
        "cert_no": CERT_NO, "batch_no": BATCH, "f0_ref": "F0-" + BATCH,
        "status": "草稿", "note": "race_cr_triad_15 合格单条",
    })
    status, data = _http_json("GET", f"{base}/api/certificates", admin_token)
    items = [it for it in data.get("items", []) if it.get("cert_no") == CERT_NO]
    if not items:
        raise RuntimeError("bootstrap 后找不到合格单 " + CERT_NO)
    return int(max(items, key=lambda it: int(it["id"]))["id"])


def run_http(base: str, workers: int, bootstrap: bool) -> dict:
    admin = _http_login(base, "dispatcher", "canretort")
    cert_id = _http_bootstrap(base, admin) if bootstrap else None
    if cert_id is None:
        status, data = _http_json("GET", f"{base}/api/certificates", admin)
        items = [it for it in data.get("items", []) if it.get("cert_no") == CERT_NO]
        if not items:
            raise RuntimeError(f"服务器上找不到 {CERT_NO}，请加 --bootstrap 或先播种")
        cert_id = int(max(items, key=lambda it: int(it["id"]))["id"])

    # 每个会话独立登录，拿到各自 token（双会话）。
    tokens = [_http_login(base, "dispatcher", "canretort") for _ in range(workers)]
    barrier = threading.Barrier(workers)
    outcomes: list[dict] = [{} for _ in range(workers)]

    def worker(i: int) -> None:
        barrier.wait()
        t0 = time.monotonic()
        status, data = _http_json(
            "POST", f"{base}/api/certificates/{cert_id}/status", tokens[i], {"status": "已签发"}
        )
        outcomes[i] = {
            "session": f"http-session-{i}",
            "http_status": status,
            "ok": status == 200,
            "error": data.get("error") if status != 200 else None,
            "missing": data.get("missing") or [],
            "item_status": (data.get("item") or {}).get("status"),
            "elapsed_ms": round((time.monotonic() - t0) * 1000, 2),
        }

    threads = [threading.Thread(target=worker, args=(i,), name=f"race-http-{i}") for i in range(workers)]
    started = time.monotonic()
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    wall_ms = round((time.monotonic() - started) * 1000, 2)

    status, certs = _http_json("GET", f"{base}/api/certificates", admin)
    batch_certs = [it for it in certs.get("items", []) if it.get("batch_no") == BATCH]
    issued = [it for it in batch_certs if it.get("status") == "已签发"]
    target = next((it for it in batch_certs if int(it["id"]) == cert_id), None)
    tstatus, triad = _http_json("GET", f"{base}/api/gate/triad?batch_no=" + urllib.parse.quote(BATCH), admin)

    both_rejected = all(
        (not o["ok"]) and o["http_status"] == 400 and MISSING_WORD in (o.get("error") or "")
        for o in outcomes
    )
    no_double = len(issued) == 0
    triad_closed = tstatus == 200 and triad.get("complete") is False and "incu" in triad.get("missing", [])
    cert_draft = bool(target and target.get("status") == "草稿" and MISSING_WORD in (target.get("reject_reason") or ""))

    passed = both_rejected and no_double and triad_closed and cert_draft

    return {
        "script": "race_cr_triad_15",
        "at": _now(),
        "mode": "http",
        "base_url": base,
        "batch_no": BATCH,
        "cert_id": cert_id,
        "workers": workers,
        "wall_ms": wall_ms,
        "outcomes": outcomes,
        "observations": {
            "batch_cert_count": len(batch_certs),
            "issued_count": len(issued),
            "target_cert": target,
            "triad": triad,
        },
        "checks": {
            "both_sessions_rejected_400_with_missing_word": both_rejected,
            "no_double_landing": no_double,
            "triad_still_incomplete": triad_closed,
            "reject_reason_on_cert": cert_draft,
        },
        "verdict": "PASS" if passed else "FAIL",
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="race_cr_triad_15 双会话抢签 CAN-班章06")
    parser.add_argument("--mode", choices=["service", "http"], default="service")
    parser.add_argument("--data-dir", default=os.environ.get("CANRETORT_DATA") or "/tmp/race_cr_triad_15_data")
    parser.add_argument("--base-url", default="http://127.0.0.1:13814")
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--bootstrap", action="store_true", help="http 模式下经 API 播种缺保温夹具")
    parser.add_argument("--report", default="")
    args = parser.parse_args(argv)

    if args.mode == "service":
        report = run_service(Path(args.data_dir), args.workers)
        report_path = Path(args.report) if args.report else Path(args.data_dir) / "race_cr_triad_15_report.json"
    else:
        report = run_http(args.base_url.rstrip("/"), args.workers, args.bootstrap)
        report_path = Path(args.report) if args.report else Path("/tmp/race_cr_triad_15_report.json")

    _write_report(report_path, report)
    _append_registry(
        {
            "at": report["at"],
            "mode": report["mode"],
            "batch_no": report["batch_no"],
            "verdict": report["verdict"],
            "workers": report["workers"],
            "report": str(report_path),
            "checks": report["checks"],
        }
    )

    print(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"\n[race_cr_triad_15] 报告已写入 {report_path}；登记追加至 {REGISTRY}")
    print(f"[race_cr_triad_15] 裁决：{report['verdict']}")
    return 0 if report["verdict"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
