"""Check that the LangSmith key in the environment works, without printing it.

    set -a; source .env; set +a
    python -m eval.check_langsmith

Tries the configured endpoint, then the US, EU and APAC endpoints, and says which one accepts the key.
Sends nothing but one read request (list one project).
"""

from __future__ import annotations

import os
import re
import sys

import httpx

US = "https://api.smith.langchain.com"
EU = "https://eu.api.smith.langchain.com"
APAC = "https://apac.api.smith.langchain.com"


def main() -> int:
    key = os.environ.get("LANGSMITH_API_KEY", "").strip()
    if not key:
        print("LANGSMITH_API_KEY is empty. Paste it into .env, then: set -a; source .env; set +a")
        return 1
    print(f"key: {len(key)} chars, starts {key[:8]}…, format ok: {bool(re.fullmatch(r'lsv2_(pt|sk)_[0-9a-f]{32}_[0-9a-f]{10}', key))}")
    configured = os.environ.get("LANGSMITH_ENDPOINT", US).rstrip("/")
    ok = None
    for base in dict.fromkeys([configured, US, EU, APAC]):
        try:
            r = httpx.get(f"{base}/api/v1/sessions", params={"limit": 1}, headers={"x-api-key": key}, timeout=15)
            status = r.status_code
        except httpx.HTTPError as e:
            print(f"{base}: network error ({type(e).__name__})")
            continue
        verdict = {200: "ACCEPTED", 401: "invalid token", 403: "forbidden (key not valid here)"}.get(status, f"HTTP {status}")
        print(f"{base}: {verdict}")
        if status == 200 and ok is None:
            ok = base
    if ok is None:
        print("No endpoint accepts this key. Create a new key in LangSmith and use the copy button.")
        return 1
    if ok != configured:
        print(f"Set LANGSMITH_ENDPOINT={ok} in .env")
        return 1
    print(f"OK. Traces will go to project '{os.environ.get('LANGSMITH_PROJECT', 'default')}'.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
