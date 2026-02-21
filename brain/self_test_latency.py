from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any, Dict

import requests


def _report(payload: Dict[str, Any]) -> int:
    status = payload.get("status_code")
    if status is not None:
        print(f"HTTP: {status}")

    if payload.get("error"):
        print(f"Error: {payload.get('error')}")
        if payload.get("trace"):
            print("Trace:", json.dumps(payload.get("trace"), indent=2, sort_keys=True))
        return 1

    selection = payload.get("selection") or {}
    print(
        "Selection:",
        f"mode={selection.get('mode')} template={selection.get('template_id')} confidence={selection.get('confidence')}",
    )
    if selection.get("llm_error"):
        print(f"Selection error: {selection.get('llm_error')}")

    trace = payload.get("trace") or {}
    print(f"Request ID: {trace.get('request_id')}")
    print(f"Total (ms): {trace.get('total_ms')}")

    timing = payload.get("timing_ms") or {}
    if timing:
        print("\nLatency Breakdown (ms):")
        for name, value in sorted(timing.items(), key=lambda kv: kv[1], reverse=True):
            print(f"- {name}: {value}")

    print("\nClaim:", payload.get("claim"))
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Run latency self-test against /ask")
    parser.add_argument(
        "--question",
        default="how many namespace we have?",
        help="Question to test. Defaults to the known slow-path question.",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=float(os.getenv("SELF_TEST_TIMEOUT", "30")),
        help="HTTP timeout seconds (default 30)",
    )
    parser.add_argument(
        "--url",
        default=f"http://localhost:{os.getenv('BRAIN_PORT', '7007')}/ask",
        help="Ask endpoint URL",
    )
    args = parser.parse_args()

    try:
        resp = requests.post(args.url, params={"debug": 1}, json={"q": args.question}, timeout=args.timeout)
        payload = resp.json()
        payload["status_code"] = resp.status_code
    except requests.exceptions.Timeout:
        print(f"Error: timed out after {args.timeout}s calling {args.url}")
        print("Hint: increase --timeout and inspect /ask?debug=1")
        raise SystemExit(2)
    except Exception as exc:
        print(f"Error: request failed: {exc}")
        raise SystemExit(2)

    raise SystemExit(_report(payload))


if __name__ == "__main__":
    main()
