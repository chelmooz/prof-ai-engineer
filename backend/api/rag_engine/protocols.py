"""Protocols (Interfaces) for RAG Engine."""

from api.protocols import EmbeddingProvider, LLMClient, StructuredOutputError

__all__ = ["EmbeddingProvider", "LLMClient", "StructuredOutputError"]
