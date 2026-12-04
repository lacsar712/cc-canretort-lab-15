# -*- coding: utf-8 -*-
from __future__ import annotations
import hashlib
import secrets
from typing import Any
from db import connect, ensure_db

SESSIONS: dict[str, dict[str, Any]] = {}


def _hash(pw: str) -> str:
    return hashlib.sha256(("canretort|" + pw).encode("utf-8")).hexdigest()


def ensure_users() -> None:
    ensure_db()
    with connect() as conn:
        n = conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()["c"]
        if n:
            return
        rows = [
            ("dispatcher", _hash("canretort"), "dispatcher"),
            ("observer", _hash("canretort"), "observer"),
        ]
        conn.executemany("INSERT INTO users(username, password, role) VALUES (?,?,?)", rows)
        conn.commit()


def login(username: str, password: str) -> str | None:
    ensure_users()
    with connect() as conn:
        u = conn.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()
    if not u or u["password"] != _hash(password):
        return None
    token = secrets.token_hex(16)
    SESSIONS[token] = {"username": u["username"], "role": u["role"]}
    return token


def user_of(token: str | None) -> dict[str, Any] | None:
    if not token:
        return None
    return SESSIONS.get(token)
