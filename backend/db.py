# -*- coding: utf-8 -*-
from __future__ import annotations
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

DATA = Path(os.environ.get("CANRETORT_DATA") or "/data")
DB_PATH = DATA / "canretort.sqlite3"

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  username TEXT UNIQUE NOT NULL,
  password TEXT NOT NULL,
  role TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS can_batch(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  batch_no TEXT NOT NULL, sku TEXT NOT NULL, qty REAL NOT NULL,
  status TEXT NOT NULL, note TEXT, actor TEXT, created_at TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS vent_seal(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  vent_no TEXT NOT NULL, batch_no TEXT NOT NULL, seal_bar REAL NOT NULL,
  status TEXT NOT NULL, note TEXT, actor TEXT, created_at TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS retort_curve(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  curve_no TEXT NOT NULL, batch_no TEXT NOT NULL, target_c REAL NOT NULL,
  status TEXT NOT NULL, note TEXT, actor TEXT, created_at TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS f0_total(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  f0_no TEXT NOT NULL, batch_no TEXT NOT NULL, f0_min REAL NOT NULL,
  status TEXT NOT NULL, note TEXT, actor TEXT, created_at TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS cool_depress(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  cool_no TEXT NOT NULL, batch_no TEXT NOT NULL, psi_end REAL NOT NULL,
  status TEXT NOT NULL, note TEXT, actor TEXT, created_at TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS qc_inspection(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  insp_no TEXT NOT NULL, batch_no TEXT NOT NULL, sample_n REAL NOT NULL,
  status TEXT NOT NULL, note TEXT, actor TEXT, created_at TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS hold_incubation(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  incu_no TEXT NOT NULL, batch_no TEXT NOT NULL, hours_48 REAL NOT NULL,
  status TEXT NOT NULL, note TEXT, actor TEXT, created_at TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS out_cert(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  cert_no TEXT NOT NULL, batch_no TEXT NOT NULL, f0_ref TEXT NOT NULL,
  status TEXT NOT NULL, note TEXT, actor TEXT, created_at TEXT, updated_at TEXT,
  reject_reason TEXT NOT NULL DEFAULT '',
  reject_count INTEGER NOT NULL DEFAULT 0,
  sealed_at TEXT
);
CREATE TABLE IF NOT EXISTS cert_issue_lock(
  batch_no TEXT PRIMARY KEY,
  cert_id INTEGER,
  holder TEXT,
  state TEXT NOT NULL DEFAULT 'occupied',
  created_at TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS cert_issue_ledger(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  batch_no TEXT NOT NULL,
  cert_id INTEGER,
  cert_no TEXT,
  actor TEXT,
  action TEXT NOT NULL,
  result TEXT NOT NULL,
  track TEXT NOT NULL DEFAULT 'active',
  missing_json TEXT NOT NULL DEFAULT '[]',
  detail TEXT,
  created_at TEXT
);
CREATE TABLE IF NOT EXISTS cert_issue_archive(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  batch_no TEXT NOT NULL,
  cert_id INTEGER,
  cert_no TEXT,
  reason TEXT,
  missing_json TEXT NOT NULL DEFAULT '[]',
  archived_at TEXT
);
CREATE TABLE IF NOT EXISTS audit_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  table_name TEXT, row_id INTEGER, action TEXT, detail TEXT, actor TEXT, created_at TEXT
);
"""

# 旧库 out_cert 可能缺少 cr_f15 三项门相关列，启动时幂等补列。
_OUT_CERT_EXTRA_COLUMNS = {
    "reject_reason": "TEXT NOT NULL DEFAULT ''",
    "reject_count": "INTEGER NOT NULL DEFAULT 0",
    "sealed_at": "TEXT",
}


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def connect() -> sqlite3.Connection:
    DATA.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def ensure_db() -> None:
    with connect() as conn:
        conn.executescript(SCHEMA)
        existing = {r["name"] for r in conn.execute("PRAGMA table_info(out_cert)").fetchall()}
        for col, decl in _OUT_CERT_EXTRA_COLUMNS.items():
            if col not in existing:
                conn.execute(f"ALTER TABLE out_cert ADD COLUMN {col} {decl}")
        conn.commit()


def audit(table: str, row_id: int, action: str, detail: str, actor: str) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO audit_log(table_name, row_id, action, detail, actor, created_at) VALUES (?,?,?,?,?,?)",
            (table, row_id, action, detail, actor, now_iso()),
        )
        conn.commit()