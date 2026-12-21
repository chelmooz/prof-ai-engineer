"""
Phase 2.5.1.1 — Monkey & Ghost Tests for RAG Core
==================================================

Tests synthétiques et ghost (dépendances externes mockées) pour vérifier
le RAG Core sans base de données PostgreSQL ni services externes.

Conformément à la règle d'honnêteté : aucun mock ne remplace un composant
interne que le test est censé vérifier. Les mocks sont réservés aux
dépendances externes (embedding provider, client LLM, pool DB).
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import numpy as np
import pytest

# ============================================================================
# GHOST TESTS — Dépendances externes mockées (embedding provider, LLM client)
# ============================================================================


class _FakeEmbeddingProvider:
    """Fournisseur d'embeddings fantôme — respecte le contrat EmbeddingProvider."""

    DIMENSION = 1024
    batch_size = 4

    def __init__(self, fail_on_encode: bool = False, dim: int = 1024):
        self.fail_on_encode = fail_on_encode
        self.dim = dim
        self.encode_calls = 0
        self.encode_single_calls = 0

    def encode(self, texts: list[str]) -> np.ndarray:
        self.encode_calls += 1
        if self.fail_on_encode:
            raise RuntimeError("fournisseur d'embeddings indisponible")
        if not texts:
            raise ValueError("lot vide — rien à embarquer")
        return np.array([[0.1] * self.dim for _ in texts], dtype=np.float32)

    def encode_single(self, text: str) -> np.ndarray:
        self.encode_single_calls += 1
        if self.fail_on_encode:
            raise RuntimeError("fournisseur d'embeddings indisponible")
        return np.array([0.1] * self.dim, dtype=np.float32)


class _FakeLLMClient:
    """Client LLM fantôme — respecte le contrat LLMClient."""

    def __init__(self, response: str = '{"declined": true, "claims": []}', fail: bool = False):
        self.response = response
        self.fail = fail
        self.generate_calls = 0
        self.generate_structured_calls = 0

    async def generate(self, prompt: str, system: str) -> str:
        self.generate_calls += 1
        if self.fail:
            raise RuntimeError("LLM client indisponible")
        return self.response

    async def generate_structured(self, prompt, system, schema, **kwargs) -> str:
        self.generate_structured_calls += 1
        if self.fail:
            raise RuntimeError("LLM client indisponible")
        return self.response

    async def check_health(self) -> bool:
        return not self.fail


# ============================================================================
# MONKEY TESTS — Embeddings (Indexer._validate_embeddings)
# ============================================================================


class TestMonkeyEmbeddings:
    """Campagne de tests synthétiques sur la validation d'embeddings."""

    @pytest.mark.parametrize(
        ("embeddings", "expected_exc", "expected_match"),
        [
            # Tableau None
            (None, ValueError, "embeddings None"),
            # Tableau vide
            (np.array([]).reshape(0, 0), ValueError, "embeddings vides"),
            # Tableau 1D (pas 2D)
            (np.array([0.1] * 1024), ValueError, "2D"),
            # Dimension 1023
            (np.zeros((2, 1023)), ValueError, "1023"),
            # Dimension 1024 (valide)
            (np.zeros((2, 1024)), None, None),
            # Dimension 1025
            (np.zeros((2, 1025)), ValueError, "1025"),
            # NaN dans une ligne
            (np.array([[0.1] * 1024, [np.nan] * 1024]), RuntimeError, "non finis"),
            # +Inf dans une ligne
            (np.array([[0.1] * 1024, [np.inf] * 1024]), RuntimeError, "non finis"),
            # -Inf dans une ligne
            (np.array([[0.1] * 1024, [-np.inf] * 1024]), RuntimeError, "non finis"),
            # NaN dans un seul composant d'une ligne
            (
                np.array([[0.1] * 1023 + [np.nan], [0.2] * 1024]),
                RuntimeError,
                "non finis",
            ),
            # Toutes les lignes valides
            (np.array([[0.1] * 1024, [0.2] * 1024]), None, None),
            # Valeurs extrêmes mais finies
            (np.array([[1e308] * 1024, [-1e308] * 1024]), None, None),
        ],
    )
    def test_validate_embeddings_monkey(
        self, embeddings, expected_exc, expected_match
    ):
        from api.rag_engine import Indexer

        if expected_exc is None:
            Indexer._validate_embeddings(embeddings, "test.pdf")
        else:
            with pytest.raises(expected_exc, match=expected_match):
                Indexer._validate_embeddings(embeddings, "test.pdf")

    def test_validate_embeddings_cardinality_mismatch(self):
        """zip(strict=True) lève ValueError sur cardinalité incohérente."""
        from api.rag_engine import Indexer

        chunks = [{"text": "a", "metadata": {}}, {"text": "b", "metadata": {}}]
        embeddings = np.zeros((1, 1024))  # 1 embedding pour 2 chunks

        with pytest.raises(ValueError, match="shorter|longer"):
            Indexer._build_index_records(chunks, embeddings, "f1", "f.pdf")


# ============================================================================
# MONKEY TESTS — Chunks (Indexer._build_index_records)
# ============================================================================


class TestMonkeyChunks:
    """Campagne de tests synthétiques sur les chunks."""

    def test_liste_vide(self):
        from api.rag_engine import Indexer

        records = Indexer._build_index_records(
            [], np.array([]).reshape(0, 1024), "f1", "f.pdf"
        )
        assert records == []

    def test_chunk_sans_metadata(self):
        from api.rag_engine import Indexer

        chunks = [{"text": "contenu"}]
        embeddings = np.zeros((1, 1024))
        records = Indexer._build_index_records(chunks, embeddings, "f1", "f.pdf")
        assert records[0][4]["source"] == "f.pdf"
        assert records[0][4]["chunking_method"] == "unknown"

    def test_chunk_metadata_complexe(self):
        from api.rag_engine import Indexer

        chunks = [
            {
                "text": "texte",
                "metadata": {
                    "source_id": "abc123",
                    "chunk_id": "abc123#0",
                    "chunking_method": "test",
                    "declared_format": "text",
                },
            }
        ]
        embeddings = np.zeros((1, 1024))
        records = Indexer._build_index_records(chunks, embeddings, "f1", "f.pdf")
        meta = records[0][4]
        assert meta["source_id"] == "abc123"
        assert meta["chunk_id"] == "abc123#0"
        assert meta["chunking_method"] == "test"
        assert meta["declared_format"] == "text"

    def test_unicode_contenu(self):
        from api.rag_engine import Indexer

        chunks = [{"text": "Texte avec émojis 🚀 et accents éàù", "metadata": {}}]
        embeddings = np.zeros((1, 1024))
        records = Indexer._build_index_records(chunks, embeddings, "f1", "f.pdf")
        assert records[0][3] == "Texte avec émojis 🚀 et accents éàù"

    def test_doublons_chunks(self):
        """Deux chunks identiques produisent deux records distincts (dedup géré par ON CONFLICT au niveau SQL)."""
        from api.rag_engine import Indexer

        chunks = [
            {"text": "même texte", "metadata": {}},
            {"text": "même texte", "metadata": {}},
        ]
        embeddings = np.zeros((2, 1024))
        records = Indexer._build_index_records(chunks, embeddings, "f1", "f.pdf")
        assert len(records) == 2
        assert records[0][2] == 0
        assert records[1][2] == 1


# ============================================================================
# MONKEY TESTS — Pool lifecycle (Indexer sans pool)
# ============================================================================


class TestMonkeyPool:
    """Tests du cycle de vie du pool (absence, fermeture, erreurs)."""

    @pytest.mark.asyncio
    async def test_indexer_sans_pool_raise_runtime_error(self):
        from api.rag_engine import Indexer

        indexer = Indexer(_FakeEmbeddingProvider())

        # index_chunks
        with pytest.raises(RuntimeError, match="non initialisé"):
            await indexer.index_chunks(
                [{"text": "test", "metadata": {}}], "f1", "f.pdf"
            )

        # get_collection_stats
        with pytest.raises(RuntimeError, match="non initialisé"):
            await indexer.get_collection_stats()

        # reset_collection
        with pytest.raises(RuntimeError, match="non initialisé"):
            await indexer.reset_collection()

        # check_db_health
        with pytest.raises(RuntimeError, match="non initialisé"):
            await indexer.check_db_health()

        # Aucun AttributeError obscur ne doit apparaître
        assert indexer._pool is None

    @pytest.mark.asyncio
    async def test_indexer_attach_pool_definit_le_pool(self):
        from api.rag_engine import Indexer

        indexer = Indexer(_FakeEmbeddingProvider())
        fake_pool = SimpleNamespace(acquire=AsyncMock())
        indexer.attach_pool(fake_pool)
        assert indexer._pool is fake_pool

    @pytest.mark.asyncio
    async def test_retriever_sans_pool_raise_runtime_error(self):
        from api.rag_engine import Retriever

        retriever = Retriever(_FakeEmbeddingProvider())

        with pytest.raises(RuntimeError, match="non initialisé"):
            await retriever.check_db_health()

        with pytest.raises(RuntimeError, match="non initialisé"):
            await retriever._search(np.zeros(1024), 5, 0.72)

        assert retriever._pool is None

    @pytest.mark.asyncio
    async def test_retriever_attach_pool_definit_le_pool(self):
        from api.rag_engine import Retriever

        retriever = Retriever(_FakeEmbeddingProvider())
        fake_pool = SimpleNamespace(acquire=AsyncMock())
        retriever.attach_pool(fake_pool)
        assert retriever._pool is fake_pool


# ============================================================================
# GHOST TESTS — Generator avec client LLM mocké
# ============================================================================


class TestGhostGenerator:
    """Tests du Generator avec dépendance LLM mockée (ghost testing)."""

    @pytest.mark.asyncio
    async def test_generate_claims_declined_true(self):
        client = _FakeLLMClient(response='{"declined": true, "claims": []}')
        from api.rag_engine import Generator

        gen = Generator(client)
        payload = await gen.generate_claims("query", "context")
        assert payload.declined is True
        assert payload.claims == []
        assert client.generate_structured_calls == 1

    @pytest.mark.asyncio
    async def test_generate_claims_declined_absent(self):
        """declined absent → False (contrat assoupli)."""
        client = _FakeLLMClient(response='{"claims": []}')
        from api.rag_engine import Generator

        gen = Generator(client)
        payload = await gen.generate_claims("query", "context")
        assert payload.declined is False
        assert payload.claims == []

    @pytest.mark.asyncio
    async def test_generate_claims_une_claim(self):
        client = _FakeLLMClient(
            response=json.dumps(
                {
                    "declined": False,
                    "claims": [
                        {
                            "text": "Le pare-feu inspecte.",
                            "chunk_id": "abc123#0",
                            "quote": "pare-feu",
                        }
                    ],
                }
            )
        )
        from api.rag_engine import Generator

        gen = Generator(client)
        payload = await gen.generate_claims("query", "context")
        assert payload.declined is False
        assert len(payload.claims) == 1
        assert payload.claims[0].chunk_id == "abc123#0"
        assert payload.claims[0].quote == "pare-feu"

    @pytest.mark.asyncio
    async def test_generate_claims_json_invalide(self):
        client = _FakeLLMClient(response="{pas du json")
        from api.protocols import StructuredOutputError
        from api.rag_engine import Generator

        gen = Generator(client)
        with pytest.raises(StructuredOutputError):
            await gen.generate_claims("query", "context")

    @pytest.mark.asyncio
    async def test_generate_claims_fournisseur_indisponible(self):
        client = _FakeLLMClient(response="", fail=True)
        from api.protocols import StructuredOutputError
        from api.rag_engine import Generator

        gen = Generator(client)
        with pytest.raises(StructuredOutputError):
            await gen.generate_claims("query", "context")

    @pytest.mark.asyncio
    async def test_generate_texte_libre(self):
        client = _FakeLLMClient(response="Réponse en prose.")
        from api.rag_engine import Generator

        gen = Generator(client)
        result = await gen.generate("query", "context")
        assert result == "Réponse en prose."
        assert isinstance(result, str)


# ============================================================================
# GHOST TESTS — RAGEngine façade avec dépendances mockées
# ============================================================================


class TestGhostRAGEngine:
    """Tests de RAGEngine avec dépendances externes mockées."""

    @pytest.mark.asyncio
    async def test_rag_engine_initialize_sans_db(self):
        """RAGEngine.initialize() appelle get_db() — ghost test sans DB réelle."""
        from api.rag_engine import RAGEngine

        engine = RAGEngine(
            db_url="postgresql://test:test@localhost:5432/test",
            embedding_provider=_FakeEmbeddingProvider(),
            llm_client=_FakeLLMClient(),
        )

        # get_db est importé localement dans initialize() depuis .database
        # On le mock au niveau du module database
        with patch("api.database.get_db", new=AsyncMock(return_value=SimpleNamespace())):
            await engine.initialize()
            assert engine._pool is not None
            assert engine._retriever._pool is engine._pool
            assert engine._indexer._pool is engine._pool

    def test_rag_engine_delegation_indexer(self):
        from api.rag_engine import RAGEngine

        engine = RAGEngine(
            db_url="postgresql://test:test@localhost:5432/test",
            embedding_provider=_FakeEmbeddingProvider(),
            llm_client=_FakeLLMClient(),
        )
        assert engine._indexer is not None
        assert engine._retriever is not None
        assert engine._generator is not None


# ============================================================================
# GHOST TESTS — evalue_raw (contrat de sortie structurée)
# ============================================================================


class TestGhostEvaluateRaw:
    """Tests de evaluate_raw (C6) avec entrées synthétiques."""

    @pytest.mark.asyncio
    async def test_evaluate_raw_declined_absent(self):
        from api.rag_engine import evaluate_raw

        data = evaluate_raw('{"claims": []}')
        assert data.get("declined", False) is False
        assert data["claims"] == []

    @pytest.mark.asyncio
    async def test_evaluate_raw_declined_false_claims_vide(self):
        from api.rag_engine import evaluate_raw

        data = evaluate_raw('{"declined": false, "claims": []}')
        assert data["declined"] is False
        assert data["claims"] == []

    @pytest.mark.asyncio
    async def test_evaluate_raw_declined_true(self):
        from api.rag_engine import evaluate_raw

        data = evaluate_raw('{"declined": true, "claims": []}')
        assert data["declined"] is True

    @pytest.mark.asyncio
    async def test_evaluate_raw_entree_vide(self):
        from api.protocols import StructuredOutputError
        from api.rag_engine import evaluate_raw

        with pytest.raises(StructuredOutputError):
            evaluate_raw("")

    @pytest.mark.asyncio
    async def test_evaluate_raw_json_invalide(self):
        from api.protocols import StructuredOutputError
        from api.rag_engine import evaluate_raw

        with pytest.raises(StructuredOutputError):
            evaluate_raw("{pas du json")

    @pytest.mark.asyncio
    async def test_evaluate_raw_claim_sans_chunk_id(self):
        from api.protocols import StructuredOutputError
        from api.rag_engine import evaluate_raw

        with pytest.raises(StructuredOutputError):
            evaluate_raw('{"declined": false, "claims": [{"text": "x"}]}')

    @pytest.mark.asyncio
    async def test_evaluate_raw_champ_inconnu(self):
        from api.protocols import StructuredOutputError
        from api.rag_engine import evaluate_raw

        with pytest.raises(StructuredOutputError):
            evaluate_raw('{"declined": false, "claims": [], "score": 0.9}')


# ============================================================================
# MONKEY TESTS — Import et dépendances
# ============================================================================


class TestMonkeyImports:
    """Vérification des imports historiques et du DI container."""

    def test_import_indexer(self):
        from api.rag_engine import Indexer

        assert Indexer is not None

    def test_import_retriever(self):
        from api.rag_engine import Retriever

        assert Retriever is not None

    def test_import_generator(self):
        from api.rag_engine import Generator

        assert Generator is not None

    def test_import_rag_engine(self):
        from api.rag_engine import RAGEngine

        assert RAGEngine is not None

    def test_import_get_rag_engine(self):
        from api.dependencies import get_rag_engine

        assert get_rag_engine is not None

    def test_get_rag_engine_singleton(self):
        """get_rag_engine() doit renvoyer la même instance (singleton via @lru_cache)."""
        from api import dependencies

        # Vider le cache avant le test
        dependencies.get_rag_engine.cache_clear()

        # Monkeypatch les fournisseurs pour éviter les connexions réelles
        with patch.object(
            dependencies, "get_embedding_provider", return_value=_FakeEmbeddingProvider()
        ), patch.object(
            dependencies, "get_llm_client", return_value=_FakeLLMClient()
        ), patch.object(
            dependencies, "get_reranker", return_value=None
        ), patch.object(
            dependencies, "get_settings_cached",
            return_value=SimpleNamespace(DATABASE_URL="postgresql://test:test@localhost:5432/test", LLAMA_MODEL="test")
        ):
            e1 = dependencies.get_rag_engine()
            e2 = dependencies.get_rag_engine()
            assert e1 is e2, "get_rag_engine doit être un singleton"

        dependencies.get_rag_engine.cache_clear()

    def test_get_rag_engine_has_wrapped(self):
        """get_rag_engine doit avoir __wrapped__ (décoré par @lru_cache)."""
        from api import dependencies

        assert hasattr(dependencies.get_rag_engine, "__wrapped__"), (
            "get_rag_engine doit être décoré par @lru_cache pour exposer __wrapped__"
        )
        assert hasattr(dependencies.get_rag_engine, "cache_clear"), (
            "get_rag_engine doit exposer cache_clear pour les tests"
        )


# ============================================================================
# MONKEY TESTS — Indexer / Retriever cohérence (provenance)
# ============================================================================


class TestMonkeyProvenance:
    """Vérification que la provenance survit au round trip Indexer → Retriever."""

    def test_build_index_records_preserve_provenance(self):
        from api.rag_engine import Indexer

        chunks = [
            {
                "text": "chunk un",
                "metadata": {
                    "source_id": "sha256abc",
                    "chunk_id": "sha256ab#0",
                    "chunking_method": "test",
                    "declared_format": "text",
                    "format_verified": True,
                },
            }
        ]
        embeddings = np.zeros((1, 1024))
        records = Indexer._build_index_records(chunks, embeddings, "file_123", "guide.pdf")

        meta = records[0][4]
        assert meta["source_id"] == "sha256abc"
        assert meta["chunk_id"] == "sha256ab#0"
        assert meta["chunking_method"] == "test"
        assert meta["declared_format"] == "text"
        assert meta["format_verified"] is True
        assert meta["source"] == "guide.pdf"

    def test_row_to_chunk_preserve_metadata(self):
        from api.rag_engine.retriever import _row_to_chunk

        row = {
            "content": "texte du chunk",
            "metadata": {"source_id": "abc", "chunk_id": "abc#0"},
            "file_id": "f1",
            "filename": "f.pdf",
            "score": 0.9,
        }
        chunk = _row_to_chunk(row, 0)
        assert chunk["text"] == "texte du chunk"
        assert chunk["metadata"]["source_id"] == "abc"
        assert chunk["metadata"]["chunk_id"] == "abc#0"
        assert chunk["score"] == 0.9
        assert chunk["rank"] == 1

    def test_to_laya_segment_sans_chunk_id_retourne_none(self):
        from api.rag_engine import Retriever

        chunk = {"text": "x", "metadata": {"source": "f.pdf"}, "score": 0.5}
        segment = Retriever.to_laya_segment(chunk)
        assert segment is None

    def test_to_laya_segment_avec_chunk_id(self):
        from api.rag_engine import Retriever

        chunk = {
            "text": "x",
            "metadata": {
                "chunk_id": "abc#0",
                "source": "f.pdf",
                "source_id": "abc",
                "declared_format": "text",
                "format_verified": True,
                "detected_format": "text",
            },
            "score": 0.5,
        }
        segment = Retriever.to_laya_segment(chunk)
        assert segment is not None
        assert segment.chunk_id == "abc#0"
        assert segment.source_id == "abc"


# ============================================================================
# SQL CONTRACT — Vérification statique du contrat d'insertion
# ============================================================================


class TestSQLContract:
    """Vérification statique du contrat SQL de l'Indexer."""

    def test_insert_sql_contract(self):
        from pathlib import Path

        source = Path("api/rag_engine/indexer.py").read_text(encoding="utf-8")
        assert "INSERT INTO rag_chunks" in source
        assert "DELETE FROM rag_chunks WHERE file_id = $1" in source
        assert "conn.transaction()" in source
        assert "$6::vector" in source
        assert "executemany" in source

    def test_database_schema_vector_1024(self):
        from pathlib import Path

        source = Path("api/database.py").read_text(encoding="utf-8")
        assert "embedding   vector(1024)" in source
        assert "CONSTRAINT rag_chunks_file_chunk_unique" in source
        assert "UNIQUE (file_id, chunk_index)" in source

    def test_provider_dimension_match(self):
        from api.embedding_clients import LlamaCppEmbeddings

        assert LlamaCppEmbeddings.DIMENSION == 1024

    def test_indexer_dimension_constant(self):
        from api.rag_engine.indexer import EXPECTED_EMBEDDING_DIM

        assert EXPECTED_EMBEDDING_DIM == 1024
