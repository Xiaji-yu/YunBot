"""Embedding 客户端包。"""

from agentcore.embedding.client import (
    DIM_SOURCE_CONFIG,
    DIM_SOURCE_FALLBACK,
    DIM_SOURCE_PROBE,
    DIM_SOURCE_UNVERIFIED,
    EmbeddingClient,
    dim_is_verified,
    load_embedding_client_from_env,
)

__all__ = [
    "DIM_SOURCE_CONFIG",
    "DIM_SOURCE_FALLBACK",
    "DIM_SOURCE_PROBE",
    "DIM_SOURCE_UNVERIFIED",
    "EmbeddingClient",
    "dim_is_verified",
    "load_embedding_client_from_env",
]
