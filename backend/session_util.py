# -*- coding: utf-8 -*-
from __future__ import annotations

from aiohttp import web

from auth import user_of

COOKIE = "canretort_session"


def current_user(request: web.Request) -> dict | None:
    token = request.cookies.get(COOKIE) or request.headers.get("X-Canretort-Token")
    return user_of(token)


def require_login(request: web.Request) -> dict:
    u = current_user(request)
    if not u:
        raise web.HTTPUnauthorized(text='{"error":"未登录"}', content_type="application/json")
    return u


def require_write(request: web.Request) -> dict:
    u = require_login(request)
    if u.get("role") != "dispatcher":
        raise web.HTTPForbidden(text='{"error":"只读账号不能写库"}', content_type="application/json")
    return u