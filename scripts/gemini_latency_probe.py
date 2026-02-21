#!/usr/bin/env python3
from __future__ import annotations

import argparse
import os
import statistics
import sys
import time

from google import genai
from google.genai import types


def _resolve_api_key(explicit_key: str | None) -> str:
    if explicit_key:
        return explicit_key
    for var in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "LLM_SELECTOR_API_KEY"):
        value = os.getenv(var, "").strip()
        if value:
            return value
    raise RuntimeError("No API key found. Set GEMINI_API_KEY (or pass --api-key).")


def run_probe(
    *,
    model: str,
    prompt: str,
    runs: int,
    api_key: str,
    thinking_budget: int | None,
) -> int:
    client = genai.Client(api_key=api_key)
    samples_ms: list[float] = []
    config = None
    if thinking_budget is not None:
        config = types.GenerateContentConfig(
            thinking_config=types.ThinkingConfig(thinking_budget=thinking_budget)
        )
    print(f"model={model} runs={runs} thinking_budget={thinking_budget}")
    for idx in range(1, runs + 1):
        started = time.perf_counter()
        try:
            response = client.models.generate_content(
                model=model,
                contents=prompt,
                config=config,
            )
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            samples_ms.append(elapsed_ms)
            text = (response.text or "").strip().replace("\n", " ")
            print(f"run={idx} ok latency_ms={elapsed_ms:.2f} text={text[:120]}")
        except Exception as exc:
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            print(f"run={idx} error latency_ms={elapsed_ms:.2f} error={exc}")

    if not samples_ms:
        print("no successful responses")
        return 1

    print(
        "summary "
        f"min_ms={min(samples_ms):.2f} "
        f"p50_ms={statistics.median(samples_ms):.2f} "
        f"max_ms={max(samples_ms):.2f} "
        f"avg_ms={statistics.mean(samples_ms):.2f}"
    )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Measure direct Gemini response time using google-genai SDK.")
    parser.add_argument("--model", default="gemini-2.5-flash")
    parser.add_argument("--prompt", default="Explain how AI works in a few words")
    parser.add_argument("--runs", type=int, default=3)
    parser.add_argument("--api-key", default=None)
    parser.add_argument("--thinking-budget", type=int, default=None)
    args = parser.parse_args()

    if args.runs < 1:
        print("--runs must be >= 1", file=sys.stderr)
        return 2

    api_key = _resolve_api_key(args.api_key)
    return run_probe(
        model=args.model,
        prompt=args.prompt,
        runs=args.runs,
        api_key=api_key,
        thinking_budget=args.thinking_budget,
    )


if __name__ == "__main__":
    raise SystemExit(main())
