"""Regression tests for the modular RAG façade and lifecycle."""
from unittest.mock import AsyncMock, Mock

import pytest

from api.rag_engine import PGVectorStore, RAGEngine, Retriever


@pytest.mark.asyncio
async def test_facade_health_uses_injected_llm_client():
    engine = object.__new__(RAGEngine)
    engine.llm_client = Mock()
    engine.llm_client.check_health = AsyncMock(return_value=True)
    assert await engine.check_llama_health() is True
    engine.llm_client.check_health.assert_awaited_once()


@pytest.mark.asyncio
async def test_facade_close_closes_injected_client_only():
    engine = object.__new__(RAGEngine)
    engine.llm_client = Mock()
    engine.llm_client.close = AsyncMock()
    await engine.close()
    engine.llm_client.close.assert_awaited_once()


def test_pgvectorstore_is_exported_from_real_package():
    assert PGVectorStore.__module__ == "api.rag_engine"


@pytest.mark.asyncio
async def test_retriever_preserves_explicit_zero_threshold(monkeypatch):
    class Embeddings:
        def encode_single(self, query):
            return [0.0] * 1024

    class Reranker:
        def __init__(self):
            self.documents = None

        def rerank(self, query, documents):
            self.documents = documents
            return [0.9]

    reranker = Reranker()
    retriever = Retriever(Embeddings(), reranker=reranker)
    seen = {}

    async def fake_search(query_vec, top_k, threshold, query_text, lexical_variant):
        seen["threshold"] = threshold
        return [{"text": "chunk content", "metadata": {}, "score": 0.1}]

    monkeypatch.setattr(retriever, "_search", fake_search)
    result = await retriever.retrieve(
        "query", top_k=1, threshold=0.0, use_reranker=True
    )
    assert seen["threshold"] == 0.0
    assert reranker.documents == ["chunk content"]
    assert result[0]["rerank_score"] == 0.9


@pytest.mark.asyncio
async def test_lifespan_shutdown_closes_db_even_if_rag_close_fails(monkeypatch):
    from api import main

    rag = Mock()
    rag.initialize = AsyncMock()
    rag.close = AsyncMock(side_effect=RuntimeError("close failure"))
    monkeypatch.setattr(main, "init_db", AsyncMock())
    monkeypatch.setattr(main, "get_rag_engine_dep", lambda: rag)
    monkeypatch.setattr(main, "_drain_bg_tasks", AsyncMock())
    close_db = AsyncMock()
    monkeypatch.setattr(main, "close_db", close_db)

    with pytest.raises(RuntimeError, match="close failure"):
        async with main.lifespan(main.app):
            pass
    close_db.assert_awaited_once()


@pytest.mark.asyncio
async def test_health_endpoint_calls_real_facade_health_methods():
    from api import main

    rag = Mock()
    rag.check_db_health = AsyncMock()
    rag.check_llama_health = AsyncMock(return_value=True)
    rag.check_embeddings_health = AsyncMock(return_value=True)
    rag.check_reranker_health = AsyncMock(return_value=None)
    from fastapi import Response
    response = await main.health_check(Response(), rag)
    assert response.status == "healthy"
    rag.check_db_health.assert_awaited_once()
    rag.check_llama_health.assert_awaited_once()


def test_get_vector_store_imports_compatibility_adapter():
    from api.dependencies import get_vector_store
    from api.rag_engine import PGVectorStore

    store = get_vector_store()
    assert isinstance(store, PGVectorStore)
