"""
Dependency Injection Container for Prof IA Engineer v6.1.

Wires concrete implementations to protocols.
Now delegates to specialised modules for concrete implementations.
"""

from __future__ import annotations

from functools import lru_cache
from typing import TYPE_CHECKING

from fastapi import Depends

from .config import get_settings
from .document_components import (
    AudioVideoExtractor,
    DefaultChunker,
    DocxExtractor,
    PDFExtractor,
    PptxExtractor,
    TextExtractor,
    WhisperTranscriber,
    XlsxExtractor,
)
from .embedding_clients import LlamaCppEmbeddings, LlamaCppReranker, get_bge_m3_tokenizer
from .laya.router import LayaRouter
from .llm_clients import LlamaCppClient, OllamaLLMClient
from .protocols import (
    Chunker,
    DocumentExtractor,
    EmbeddingProvider,
    LLMClient,
    StructuredOutputError,
    Transcriber,
    VectorStore,
)
from .rag_engine import Indexer, RAGEngine, Retriever

if TYPE_CHECKING:
    from .document_processor import DocumentProcessor

# Réexports historiques : `from api.dependencies import LlamaCppClient`, etc.
__all__ = [
    "AudioVideoExtractor", "Chunker", "DefaultChunker", "DocumentExtractor", "DocxExtractor",
    "EmbeddingProvider", "Indexer", "LLMClient", "LayaRouter", "LlamaCppClient",
    "LlamaCppEmbeddings", "LlamaCppReranker", "OllamaLLMClient", "PDFExtractor",
    "PptxExtractor", "RAGEngine", "Retriever", "StructuredOutputError", "TextExtractor",
    "Transcriber", "VectorStore", "WhisperTranscriber", "XlsxExtractor", "get_bge_m3_tokenizer",
    "get_chunker", "get_document_processor", "get_embedding_provider", "get_extractors",
    "get_laya_router", "get_llm_client", "get_rag_engine", "get_reranker",
    "get_settings_cached", "get_transcriber", "get_vector_store",
]

# ── Cached settings ──────────────────────────────────────────────────────────

@lru_cache
def get_settings_cached():
    return get_settings()

# ── Reranker ───────────────────────────────────────────────────────────────

def get_reranker() -> LlamaCppReranker | None:
    """Reranker canonique : llama-server :8083 (opt-in, désactivé par défaut)."""
    settings = get_settings_cached()
    if not settings.RERANKER_ENABLED:
        return None
    return LlamaCppReranker(settings.LLAMA_RERANKER_URL)


# ── Embedding provider ─────────────────────────────────────────────────────

def get_embedding_provider() -> EmbeddingProvider:
    """Embeddings canoniques : llama-server :8082 (ADR-006 §3)."""
    settings = get_settings_cached()
    return LlamaCppEmbeddings(
        settings.LLAMA_EMBEDDINGS_URL,
        batch_size=settings.EMBEDDING_BATCH_SIZE,
        query_instruction=settings.LLAMA_EMBEDDINGS_QUERY_INSTRUCTION,
    )


# ── LLM client ─────────────────────────────────────────────────────────────

def get_llm_client() -> LLMClient:
    """Client LLM canonique : llama.cpp hôte (ADR-002/003)."""
    settings = get_settings_cached()
    options = {
        "temperature": settings.GENERATION_TEMPERATURE,
        "top_p": settings.GENERATION_TOP_P,
        "top_k": settings.GENERATION_TOP_K,
        "num_predict": settings.GENERATION_NUM_PREDICT,
        "num_ctx": settings.GENERATION_NUM_CTX,
        "num_thread": settings.GENERATION_NUM_THREAD,
        "num_gpu": settings.GENERATION_NUM_GPU,
        "f16_kv": settings.GENERATION_F16_KV,
    }
    return LlamaCppClient(settings.LLAMA_SERVER_URL, settings.LLAMA_MODEL, options)


# ── RAG Engine (singleton) ───────────────────────────────────────────────────

@lru_cache
def get_rag_engine() -> RAGEngine:
    """RAGEngine partagé (singleton).

    Une seule construction : le lifespan échauffe cette instance (pool +
    embedding) et chaque requête la réutilise via Depends.
    """
    settings = get_settings_cached()
    return RAGEngine(
        db_url=settings.DATABASE_URL,
        embedding_provider=get_embedding_provider(),
        llm_client=get_llm_client(),
        model_name=settings.LLAMA_MODEL,
        reranker=get_reranker(),
    )


# ── Laya router ─────────────────────────────────────────────────────────────

def get_laya_router() -> LayaRouter:
    """Routeur Laya — Planification de récupération (G3/G4)."""
    from .laya.router import get_laya_router as _get_laya_router
    return _get_laya_router()


# ── Vector store ─────────────────────────────────────────────────────────────

def get_vector_store(
    embedding_provider: EmbeddingProvider = None,
) -> VectorStore:
    from .rag_engine import PGVectorStore
    settings = get_settings_cached()
    if embedding_provider is None:
        embedding_provider = get_embedding_provider()
    return PGVectorStore(settings.DATABASE_URL, embedding_provider)


# ── Chunker ─────────────────────────────────────────────────────────────────

def get_chunker() -> Chunker:
    settings = get_settings_cached()
    return DefaultChunker(settings.CHUNK_SIZE, settings.CHUNK_OVERLAP)


# ── Transcriber ─────────────────────────────────────────────────────────────

def get_transcriber() -> Transcriber:
    return WhisperTranscriber()


# ── Extractors ─────────────────────────────────────────────────────────────

def get_extractors(transcriber: Transcriber = Depends(get_transcriber)) -> list[DocumentExtractor]:
    return [
        PDFExtractor(),
        TextExtractor(),
        DocxExtractor(),
        PptxExtractor(),
        XlsxExtractor(),
        AudioVideoExtractor(transcriber),
    ]


# ── Document processor ─────────────────────────────────────────────────────

def get_document_processor(
    chunker: Chunker = Depends(get_chunker),
    extractors: list[DocumentExtractor] = Depends(get_extractors),
    transcriber: Transcriber = Depends(get_transcriber),
) -> DocumentProcessor:
    from .document_processor import DocumentProcessor
    settings = get_settings_cached()
    return DocumentProcessor(
        upload_dir=settings.UPLOAD_DIR,
        extractors=extractors,
        chunker=chunker,
        transcriber=transcriber,
    )
