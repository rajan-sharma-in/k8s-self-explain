from __future__ import annotations

try:  # pragma: no cover
    import requests
except ImportError:  # pragma: no cover
    requests = None

from ..config import settings


def generate_answer(question: str, evidence: list[dict]) -> str | None:
    """
    Use LLM endpoint (Ollama chat API) to synthesize an answer.
    Returns None on failure.
    """
    if not settings.llm_endpoint or requests is None:
        return None

    # Build a compact evidence string
    snippets = [f"{ev.get('kind','?')} {ev.get('name','?')} ({ev.get('namespace','?')}): {ev.get('snippet','')}" for ev in evidence[:8]]
    context = "\n".join(snippets)

    prompt = (
        "You are a Kubernetes SRE assistant. "
        "Summarize the cluster answer concisely using the evidence. "
        "If uncertain, say you are unsure.\n\n"
        f"Question: {question}\nEvidence:\n{context}"
    )
    payload = {
        "model": settings.llm_model,
        "messages": [
            {"role": "system", "content": "Be concise, factual, and cite key resources."},
            {"role": "user", "content": prompt},
        ],
        "stream": False,
    }
    try:
        resp = requests.post(f"{settings.llm_endpoint}/api/chat", json=payload, timeout=8)
        resp.raise_for_status()
        data = resp.json()
        msg = data.get("message", {}).get("content")
        return msg
    except Exception:
        return None
