from __future__ import annotations

import argparse
import sys
import os

try:
    import requests
except Exception:  # pragma: no cover
    requests = None

from .config import settings


def call_brain(question: str, timeout: float = 10.0, debug: bool = False):
    if requests is None:
        return {"error": "requests dependency is not installed", "status_code": None}
    url = f"http://localhost:{settings.brain_port}/ask"
    try:
        params = {"debug": 1} if debug else None
        resp = requests.post(url, json={"q": question}, timeout=timeout, params=params)
    except requests.exceptions.Timeout:
        return {
            "error": f"request timed out after {timeout}s",
            "status_code": None,
            "url": url,
            "timed_out": True,
            "suggestion": "Try /ask?debug=1 and increase timeout (--timeout 20).",
        }
    except Exception as exc:
        return {"error": f"request failed: {exc}", "status_code": None, "url": url}

    try:
        data = resp.json()
    except Exception:
        data = {"raw": resp.text}
    data["status_code"] = resp.status_code
    if resp.status_code >= 400 and "error" not in data:
        data["error"] = data.get("detail") or f"http {resp.status_code}"
    return data


def main():
    parser = argparse.ArgumentParser(description="Ask the brain via HTTP")
    parser.add_argument("question", nargs="?", help="Question to ask")
    parser.add_argument(
        "--timeout",
        type=float,
        default=float(os.getenv("ASK_TIMEOUT", "10")),
        help="HTTP timeout in seconds (default: 10; override via ASK_TIMEOUT)",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Print timing breakdown from API response.",
    )
    args = parser.parse_args()
    if not args.question:
        print("Usage: python -m brain.ask_cli \"<question>\"", file=sys.stderr)
        raise SystemExit(1)
    result = call_brain(args.question, timeout=args.timeout, debug=args.debug)
    if result.get("error"):
        print(f"Error: {result.get('error')}")
        if result.get("url"):
            print(f"URL: {result.get('url')}")
        if result.get("timed_out"):
            print(f"Timeout: {args.timeout}s")
            print("Hint: call /ask?debug=1 or rerun with --timeout 20")
        if result.get("suggestion"):
            print(f"Suggestion: {result.get('suggestion')}")
    if result.get("status_code") is not None:
        print(f"HTTP: {result.get('status_code')}")
    selection = result.get("selection") or {}
    if selection:
        mode = selection.get("mode", "")
        template_id = selection.get("template_id", "")
        conf = selection.get("confidence", 0.0)
        print(f"Selection: mode={mode} template={template_id} confidence={conf}")
        if selection.get("input_type"):
            print(f"Selection input_type: {selection.get('input_type')}")
        if selection.get("derived_intent"):
            print(f"Selection derived_intent: {selection.get('derived_intent')}")
        if selection.get("reason"):
            print(f"Selection reason: {selection.get('reason')}")
        if selection.get("llm_error"):
            print(f"Selection error: {selection.get('llm_error')}")
        missing_inputs = selection.get("missing_inputs") or []
        if missing_inputs:
            print("Selection missing inputs:", ", ".join(str(x) for x in missing_inputs))
    if args.debug:
        cls = result.get("input_classification") or {}
        if cls:
            print("Input classification:", cls.get("input_type"))
        nq = result.get("normalized_query") or {}
        if nq:
            print("Normalized intent:", nq.get("intent") or nq.get("canonical_intent"))
            if nq.get("confidence") is not None:
                print("Normalizer confidence:", nq.get("confidence"))
        timing = result.get("timing_ms") or {}
        if timing:
            print("\nTiming (ms):")
            for k, v in sorted(timing.items(), key=lambda kv: kv[1], reverse=True):
                print(f"- {k}: {v}")
        trace = result.get("trace") or {}
        if trace:
            print(f"Trace: request_id={trace.get('request_id')} total_ms={trace.get('total_ms')}")
    print(f"Claim: {result.get('claim', '')}")
    if args.debug and result.get("answer_data") is not None:
        print("Answer data:", result.get("answer_data"))
    print(f"Lane: {result.get('lane', '')}")
    print("\nMissing context:")
    for m in result.get("missing", []):
        print(f"- {m}")
    print("\nVerify commands:")
    for c in result.get("verify_commands", []):
        print(f"- {c}")
    print("\nEvidence IDs:", [e.get("evidence_id") for e in result.get("evidence", [])])


if __name__ == "__main__":
    main()
