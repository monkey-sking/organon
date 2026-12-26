"""Core data models for Dendrite leaves and lateral synapses."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional


@dataclass
class LeafNode:
    """A single addressable unit on any branch of the cortical tree."""

    uri: str
    branch: str
    title: str
    summary: str
    path: Optional[str] = None
    start_line: Optional[int] = None
    end_line: Optional[int] = None
    tags: List[str] = field(default_factory=list)
    status: str = "active"
    superseded_by: Optional[str] = None


@dataclass
class SynapseEdge:
    """A lateral connection linking two leaves across branches."""

    source_uri: str
    target_uri: str
    kind: str  # "innate" | "hebbian" | "explicit" | "antibody"
    weight: float
    coactivations: int = 0
    reason: str = ""
    distinct_sessions: int = 0
    relation: str = ""  # "" | "supersedes" | "contradicts" | "corroborates" | "extends"
