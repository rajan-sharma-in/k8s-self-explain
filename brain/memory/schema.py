from __future__ import annotations

from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field


class MemoryDocType(str, Enum):
    RESOURCE_SNAPSHOT = "ResourceSnapshot"
    EVENT = "Event"
    LOG_SNIPPET = "LogSnippet"
    DIAGNOSIS = "Diagnosis"
    USER_NOTE = "UserNote"


class MemoryDoc(BaseModel):
    model_config = ConfigDict(extra="forbid")

    doc_id: str
    doc_type: MemoryDocType
    kind: Optional[str] = None
    namespace: Optional[str] = None
    name: Optional[str] = None
    ts: int
    cluster_context: str
    run_id: str
    labels: Dict[str, str] = Field(default_factory=dict)
    annotations: Dict[str, str] = Field(default_factory=dict)
    owner_refs: List[str] = Field(default_factory=list)
    text: str
    fingerprint: str
    source: str
    tags: List[str] = Field(default_factory=list)


class MemoryHit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    doc_id: str
    score: float
    ts: int
    kind: Optional[str] = None
    namespace: Optional[str] = None
    name: Optional[str] = None
    doc_type: Optional[str] = None
    text: str = ""
    tags: List[str] = Field(default_factory=list)
    source: Optional[str] = None
    payload: Dict[str, Any] = Field(default_factory=dict)


class MemoryStatus(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool
    ready: bool
    embeddings_provider: str
    qdrant_url: str
    collection: str
    expected_dim: int
    actual_dim: Optional[int] = None
    qdrant_reachable: bool = False
    collection_exists: bool = False
    allow_dim_mismatch: bool = False
    error: Optional[str] = None
    recommendations: List[str] = Field(default_factory=list)

