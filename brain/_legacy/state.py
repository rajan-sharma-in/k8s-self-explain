from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Dict


class StateStore:
    """
    Simple JSON state to track ConfigMap hashes between ingests.
    Supports per-namespace records for cluster-wide ingestion.
    Schema:
    {
        "<namespace>": {
            "<configmap_name>": {"hash": "...", "data": {...}}
        }
    }
    Backwards compatible with legacy flat schema {name: {...}} for single-namespace runs.
    """

    def __init__(self, path: Path):
        self.path = path
        self.data = self._load()

    def _load(self) -> Dict[str, dict]:
        if not self.path.exists():
            return {}
        try:
            return json.loads(self.path.read_text())
        except Exception:
            return {}

    def save(self):
        self.path.write_text(json.dumps(self.data, indent=2))

    @staticmethod
    def hash_configmap(cm) -> str:
        payload = json.dumps(cm.data or {}, sort_keys=True)
        return hashlib.sha256(payload.encode()).hexdigest()

    def _ns_bucket(self, namespace: str) -> Dict[str, dict]:
        """
        Get or create the namespace bucket. For legacy flat schema, migrate on first write.
        """
        if self._is_legacy():
            # migrate legacy flat schema into default namespace bucket
            self.data = {namespace: self.data}
        bucket = self.data.setdefault(namespace, {})
        return bucket

    def _is_legacy(self) -> bool:
        # legacy shape: values are dicts with "hash" key, not nested by namespace
        return self.data and all(isinstance(v, dict) and "hash" in v for v in self.data.values())

    def record_configmap(self, namespace: str, name: str, hash_value: str, data: dict):
        bucket = self._ns_bucket(namespace)
        bucket[name] = {"hash": hash_value, "data": data}

    def get_previous(self, namespace: str, name: str):
        if self._is_legacy():
            return self.data.get(name)
        return self.data.get(namespace, {}).get(name)
