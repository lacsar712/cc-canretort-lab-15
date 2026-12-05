# -*- coding: utf-8 -*-
"""cr_f15 红灯复现套件共享夹具。

每个 q 文件通过 :func:`make_world` 拿到一个独立临时 SQLite 库与一套
重新导入的 backend 模块，避免同进程多文件共享 ``db.DB_PATH``。
"""
from __future__ import annotations

import os
import sys
import tempfile
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"

BUSINESS_TABLES = [
    "cert_issue_ledger",
    "cert_issue_lock",
    "cert_issue_archive",
    "out_cert",
    "hold_incubation",
    "qc_inspection",
    "cool_depress",
    "retort_curve",
    "f0_total",
    "vent_seal",
    "can_batch",
    "audit_log",
]


class World:
    def __init__(self, tag: str):
        self.tag = tag
        self.data_dir = Path(tempfile.mkdtemp(prefix=f"f15_{tag}_"))
        os.environ["CANRETORT_DATA"] = str(self.data_dir)
        # 让 db 模块按新的 CANRETORT_DATA 重新计算 DB_PATH
        for name in list(sys.modules):
            if name == "db" or name == "auth" or name == "seed" or name == "session_util" or name == "app_factory" or name.startswith("services"):
                del sys.modules[name]
        if str(BACKEND) not in sys.path:
            sys.path.insert(0, str(BACKEND))

        import db  # noqa: E402
        from auth import ensure_users  # noqa: E402
        from seed import seed_data  # noqa: E402
        from services import batch_gate, cert_svc, fzero_svc, incu_svc, insp_svc, can_svc  # noqa: E402

        self.db = db
        self.ensure_users = ensure_users
        self.seed_data = seed_data
        self.cert_svc = cert_svc
        self.batch_gate = batch_gate
        self.fzero_svc = fzero_svc
        self.insp_svc = insp_svc
        self.incu_svc = incu_svc
        self.can_svc = can_svc

        db.ensure_db()
        ensure_users()
        seed_data()

    # ---- 基础工具 -------------------------------------------------------
    def reset_business(self) -> None:
        with self.db.connect() as conn:
            existing = {
                r[0]
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            for table in BUSINESS_TABLES:
                if table in existing:
                    conn.execute(f"DELETE FROM {table}")
            conn.commit()
        self.seed_data()

    def scalar(self, sql: str, args: tuple = ()):
        with self.db.connect() as conn:
            return conn.execute(sql, args).fetchone()[0]

    def rows(self, sql: str, args: tuple = ()) -> list[dict]:
        with self.db.connect() as conn:
            return [dict(r) for r in conn.execute(sql, args).fetchall()]

    def count(self, table: str, where: str = "1=1", args: tuple = ()) -> int:
        return int(self.scalar(f"SELECT COUNT(*) FROM {table} WHERE {where}", args))

    # ---- CAN-班章06 三联夹具 -------------------------------------------
    def seed_banzhang(
        self,
        batch: str = "CAN-班章06",
        *,
        f0=None,
        insp=None,
        incu=None,
        cert_status: str = "草稿",
        cert_no: str = "CERT-班章06",
        actor: str = "fixture",
        sku: str = "班章罐头",
    ) -> dict:
        """沿主链铺 CAN-班章批。

        f0/insp/incu 传 None 表示该形态缺失（无记录）；
        传 ``(status, value)`` 表示落一条对应记录。
        默认三项中保温试验缺失（故事：F0商检保温缺一项）。
        """
        ts = self.db.now_iso()
        with self.db.connect() as conn:
            conn.execute(
                "INSERT INTO can_batch(batch_no, sku, qty, status, note, actor, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (batch, sku, 600, "齐套", "cr_f15 夹具", actor, ts, ts),
            )
            conn.execute(
                "INSERT INTO vent_seal(vent_no, batch_no, seal_bar, status, note, actor, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (f"VT-{batch}", batch, 1.8, "正式排气", "fixture", actor, ts, ts),
            )
            conn.execute(
                "INSERT INTO retort_curve(curve_no, batch_no, target_c, status, note, actor, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (f"CV-{batch}", batch, 121.0, "已闭档", "fixture", actor, ts, ts),
            )
            f0_ref = ""
            if f0 is not None:
                f0_status, f0_min = f0
                f0_ref = f"F0-{batch}"
                conn.execute(
                    "INSERT INTO f0_total(f0_no, batch_no, f0_min, status, note, actor, created_at, updated_at)"
                    " VALUES (?,?,?,?,?,?,?,?)",
                    (f0_ref, batch, float(f0_min), f0_status, "fixture", actor, ts, ts),
                )
            if insp is not None:
                insp_status, sample_n = insp
                conn.execute(
                    "INSERT INTO qc_inspection(insp_no, batch_no, sample_n, status, note, actor, created_at, updated_at)"
                    " VALUES (?,?,?,?,?,?,?,?)",
                    (f"QC-{batch}", batch, float(sample_n), insp_status, "fixture", actor, ts, ts),
                )
            if incu is not None:
                incu_status, hours = incu
                conn.execute(
                    "INSERT INTO hold_incubation(incu_no, batch_no, hours_48, status, note, actor, created_at, updated_at)"
                    " VALUES (?,?,?,?,?,?,?,?)",
                    (f"HB-{batch}", batch, float(hours), incu_status, "fixture", actor, ts, ts),
                )
            cur = conn.execute(
                "INSERT INTO out_cert(cert_no, batch_no, f0_ref, status, note, actor, created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (cert_no, batch, f0_ref, cert_status, "cr_f15 合格单条", actor, ts, ts),
            )
            cert_id = int(cur.lastrowid)
            conn.commit()
        return {"cert_id": cert_id, "cert_no": cert_no, "batch": batch}

    def get_cert(self, cert_no: str) -> dict:
        with self.db.connect() as conn:
            r = conn.execute("SELECT * FROM out_cert WHERE cert_no=?", (cert_no,)).fetchone()
        if not r:
            raise KeyError(cert_no)
        return dict(r)


def make_world(tag: str) -> World:
    return World(tag)


def exception_contains(exc: BaseException, *words: str) -> bool:
    text = str(exc)
    return all(w in text for w in words)
