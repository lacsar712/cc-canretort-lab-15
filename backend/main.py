# -*- coding: utf-8 -*-
from __future__ import annotations

import os

from aiohttp import web

from app_factory import create_app

PORT = int(os.environ.get("CANRETORT_PORT") or "13800")


def main() -> None:
    app = create_app()
    web.run_app(app, host="0.0.0.0", port=PORT)


if __name__ == "__main__":
    main()