"""Run the M1 perception service."""

from __future__ import annotations

import os

import uvicorn

from .config import load_config
from .server import create_app


def main() -> None:
    config = load_config()
    host = os.getenv("PERCEPTION_HOST", "127.0.0.1")
    port = int(os.getenv("PERCEPTION_PORT", "8001"))
    app = create_app(config=config)
    uvicorn.run(app, host=host, port=port)


if __name__ == "__main__":
    main()
