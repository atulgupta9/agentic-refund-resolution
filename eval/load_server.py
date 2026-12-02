"""O3-03: serve the real backend for the Locust load test, with all 1,800 returns pre-seeded.

There is no case-creation endpoint yet (intake C2 is not built), so this reuses the eval harness:
the mock enterprise API runs in-process on a free port, the real clients and case graph are wired
with dependency overrides, and every row of returns.csv is seeded into the in-memory case store
(case id = return id, e.g. RET-0001). The app is then served by uvicorn (one worker).

The API key comes from the LOAD_API_KEY env var (also read by eval/locustfile.py). If it is not set,
a random key is generated and the server prints only that it generated one: in that case use
--key-file to write it somewhere the load generator can read. Keys are never printed.

LangSmith tracing is forced off here, so load traffic never reaches the real project.

Run from the repo root:
    LOAD_API_KEY=... python -m eval.load_server --port 18765
"""

from __future__ import annotations

import os

# Before any app import: app.main builds a module-level app from the environment at import time.
os.environ["LANGSMITH_TRACING"] = "false"
os.environ.pop("LANGCHAIN_TRACING_V2", None)
os.environ.pop("LANGSMITH_API_KEY", None)
os.environ.pop("DATABASE_URL", None)

import argparse  # noqa: E402
import secrets  # noqa: E402
import sys  # noqa: E402
from pathlib import Path  # noqa: E402

import uvicorn  # noqa: E402

from eval.harness import Harness, load_full_set  # noqa: E402


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=18765)
    ap.add_argument("--key-file", type=Path, default=None, help="write a generated key here (mode 600)")
    args = ap.parse_args(argv)

    key = os.environ.get("LOAD_API_KEY", "").strip()
    if not key:
        key = secrets.token_urlsafe(24)
        if args.key_file:
            args.key_file.write_text(key)
            args.key_file.chmod(0o600)
            print(f"generated a random API key and wrote it to {args.key_file}", flush=True)
        else:
            print("LOAD_API_KEY not set: generated a random key (not printed); pass --key-file to share it", flush=True)

    cases = load_full_set()
    with Harness(api_key=key) as h:
        for ec in cases:
            h.seed(ec)
        print(f"load server ready: http://{args.host}:{args.port} ({len(cases)} cases seeded, mock API in-process)", flush=True)
        uvicorn.run(h._app, host=args.host, port=args.port, workers=1, access_log=False, log_level="warning")


if __name__ == "__main__":
    sys.exit(main())
