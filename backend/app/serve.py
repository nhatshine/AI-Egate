"""Supported demo launcher: secure logging is active before importing the ASGI app."""
import argparse
import logging
import logging.config

import uvicorn

from app.core.logging import LOGGING_CONFIG


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    logging.config.dictConfig(LOGGING_CONFIG)
    try:
        uvicorn.run("app.main:app", host=args.host, port=args.port,
                    log_config=LOGGING_CONFIG, access_log=False)
    except Exception:
        logging.getLogger("uvicorn.error").exception("technical_error")
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
