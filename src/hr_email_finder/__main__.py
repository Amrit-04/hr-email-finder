"""CLI & `python -m hr_email_finder` entrypoint."""

from __future__ import annotations

import logging

import uvicorn

from hr_email_finder.app import create_app
from hr_email_finder.config import get_config


def main() -> None:
    cfg = get_config()
    logging.basicConfig(
        level=getattr(logging, cfg.log_level.upper(), logging.INFO),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    app = create_app(config=cfg)
    uvicorn.run(app, host=cfg.host, port=cfg.port, log_level=cfg.log_level.lower())


if __name__ == "__main__":
    main()
