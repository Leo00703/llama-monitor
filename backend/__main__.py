"""Config-aware panel launcher: ``python -m backend``.

The tray uses the same TLS settings; this entry point keeps direct source
launches from silently ignoring them.
"""

from __future__ import annotations

import uvicorn

from .config import load_config


def main() -> None:
    config = load_config()
    cert = config.panel.tls_cert.strip()
    key = config.panel.tls_key.strip()
    if bool(cert) != bool(key):
        raise RuntimeError("panel TLS certificate and key must be configured together")
    ssl_kwargs = {}
    if cert:
        ssl_kwargs = {
            "ssl_certfile": cert,
            "ssl_keyfile": key,
        }
    uvicorn.run(
        "backend.main:app",
        host=config.panel.host or "127.0.0.1",
        port=config.panel.port,
        **ssl_kwargs,
    )


if __name__ == "__main__":
    main()
