"""Shared graph + checkpointer runtime, isolated to ease testing."""
from __future__ import annotations

from functools import lru_cache

from app.checkpoint import DynamoDBSaver
from app.graph import build_graph


@lru_cache(maxsize=1)
def get_saver() -> DynamoDBSaver:
    return DynamoDBSaver()


@lru_cache(maxsize=1)
def get_graph():
    return build_graph(get_saver())
