"""
Tests d'intégration — Prof IA Engineer v6.0
==================================
Tests avec PostgreSQL réel (nécessite docker-compose up postgres).

Lancer :
  pytest backend/tests/test_integration.py -v -m integration
"""
import asyncio
import json
import os
import random
import uuid

import numpy as np
import pytest
import pytest_asyncio

from api.database_safety import (
    create_campaign_database,
    database_url_for_name,
    drop_campaign_database,
    inspect_database_identity,
    validate_test_database_url,
)

# Marqueur pour que -m "not integration" fonctionne dans la CI
pytestmark = pytest.mark.integration

# ═══════════════════════════════════════════════════════════════════════════════
# TESTS D'INTÉGRATION — Nécessite PostgreSQL (docker-compose up postgres)
# ══════════════════════════════════════════════════════════════════════════════


@pytest.fixture
def db_url():
    """Sans opt-in : skip. Opt-in actif : toute anomalie est un échec."""
    if os.getenv("TEST_DATABASE_ALLOW_MUTATION") != "1":
        pytest.skip("TEST_DATABASE_ALLOW_MUTATION=1 absent — intégration PostgreSQL désactivée")
    url = os.getenv("TEST_DATABASE_URL")
    try:
        validate_test_database_url(url, require_mutation_opt_in=True)
    except ValueError as exc:
        pytest.fail(f"Instance PostgreSQL de test non autorisée : {exc}")
    if not os.getenv("TEST_DATABASE_SYSTEM_IDENTIFIER"):
        pytest.fail("TEST_DATABASE_SYSTEM_IDENTIFIER absent — instance jetable non attestée")
    return url


@pytest_asyncio.fixture
async def campaign_db_url(db_url):
    """Base dédiée à UN test ; aucune écriture dans la base admin préexistante."""
    name = f"prof_ai_engineer_test_{uuid.uuid4().hex[:12]}"
    ownership = await create_campaign_database(db_url, name)
    campaign_url = database_url_for_name(db_url, name)
    try:
        yield campaign_url
    finally:
        await drop_campaign_database(db_url, name, ownership)


@pytest.fixture
def base_url():
    """Base URL for API calls (configurable via env)."""
    return os.getenv("TEST_API_BASE_URL", "http://localhost:8001")


@pytest.fixture
def api_token():
    """Token API pour les tests E2E (configurable via env)."""
    return os.getenv("TEST_API_TOKEN", "test-token")


@pytest_asyncio.fixture
async def pool(campaign_db_url):
    """Crée un pool dans une base de campagne possédée par ce test."""
    import asyncpg
    try:
        from pgvector.asyncpg import register_vector
    except ImportError:
        register_vector = None

    async def _init(conn):
        if register_vector is not None:
            await register_vector(conn)
        await conn.set_type_codec(
            "jsonb", schema="pg_catalog",
            encoder=json.dumps, decoder=json.loads, format="text",
        )

    # Vérification en lecture seule de l'identité effective avant tout DDL.
    try:
        identity_conn = await asyncpg.connect(campaign_db_url, timeout=3)
    except Exception as exc:
        pytest.fail(f"PostgreSQL local non disponible : {type(exc).__name__}: {exc}")
    try:
        target = validate_test_database_url(campaign_db_url, require_mutation_opt_in=True)
        await inspect_database_identity(
            identity_conn,
            expected_database=target.database,
            expected_port=int(os.environ["TEST_DATABASE_SERVER_PORT"])
            if os.getenv("TEST_DATABASE_SERVER_PORT") else None,
        )
    finally:
        await identity_conn.close()

    from api.database import ensure_extensions

    # DDL uniquement après validation locale, opt-in explicite et identité PG16.
    await ensure_extensions(campaign_db_url)
    try:
        pool = await asyncpg.create_pool(
            campaign_db_url, min_size=1, max_size=2, command_timeout=10, init=_init
        )
    except Exception as exc:
        pytest.fail(f"Création du pool PostgreSQL impossible : {type(exc).__name__}: {exc}")

    # 1) Connectivité : on skip uniquement si la base est absente / injoignable.
    try:
        async with pool.acquire() as conn:
            await conn.fetchval("SELECT 1")
    except Exception as e:
        await pool.close()
        pytest.fail(f"PostgreSQL non disponible : {e}")

    # 2) Init schéma : une vraie erreur DOIT faire échouer le test (pas de skip),
    #    sinon un bug de schéma passerait inaperçu (faux vert).
    try:
        from api.database import (
            _create_extensions,
            _create_indexes,
            _create_tables,
        )
        async with pool.acquire() as conn:
            await _create_extensions(conn)
            await _create_tables(conn)
            await _create_indexes(conn)
    except Exception:
        await pool.close()
        raise

    yield pool
    await pool.close()


class TestBootstrapExtensions:
    """E2E réel (2026-10-09) : le pool doit bootstraper les extensions.

    Découverte de la machine de dev : sur une base fraîche de l'image
    pgvector/pgvector:pg16, le type public.vector n'existe pas avant
    CREATE EXTENSION — register_vector échouait donc À LA CRÉATION DU POOL
    (ValueError: unknown type), le démarrage s'effondrait, et le skip de la
    fixture masquait le bug depuis toujours. Un pool doit savoir amener sa
    propre base à jour, idempotemment.
    """

    @pytest.mark.asyncio
    async def test_pool_sur_base_fraiche_cree_les_extensions(self, db_url, monkeypatch):
        """Base fraîche réelle : base ÉPHÉMÈRE dédiée, jamais la base partagée.

        La première version de ce test droppait l'extension sur la base
        partagée — le CASCADE emportait rag_chunks et ruinait les tests
        suivants. Une base éphémère est plus fidèle au scénario réel
        (conteneur pgvector frais, premier démarrage) et hermétique.

        La base éphémère reçoit un nom unique pour éviter toute collision
        avec une base préexistante. Seule la base créée par ce test est
        supprimée à la fin.
        """
        ephemeral_name = f"prof_ai_engineer_bootstrap_e2e_{uuid.uuid4().hex[:12]}"
        try:
            ownership = await create_campaign_database(db_url, ephemeral_name)
        except Exception as exc:
            pytest.fail(f"Création sécurisée de la base de campagne impossible : {exc}")

        base_fraiche = database_url_for_name(db_url, ephemeral_name)
        monkeypatch.setattr("api.database.settings.DATABASE_URL", base_fraiche)
        from api.database import _create_pool

        pool = None
        try:
            pool = await _create_pool()
            async with pool.acquire() as conn:
                nb = await conn.fetchval(
                    "SELECT COUNT(*) FROM pg_extension WHERE extname = 'vector';"
                )
            assert nb == 1, "le bootstrap n'a pas créé l'extension vector"
        finally:
            if pool is not None:
                await pool.close()
            await drop_campaign_database(db_url, ephemeral_name, ownership)


class TestDatabaseIntegration:
    """Tests avec PostgreSQL réel."""

    @pytest.mark.asyncio
    async def test_extension_vector(self, pool):
        """pgvector doit être installé."""
        async with pool.acquire() as conn:
            result = await conn.fetchval(
                "SELECT COUNT(*) FROM pg_extension WHERE extname = 'vector';"
            )
        assert result == 1, "Extension pgvector non installée"

    @pytest.mark.asyncio
    async def test_table_rag_chunks_existe(self, pool):
        """La table rag_chunks doit exister avec la bonne structure."""
        async with pool.acquire() as conn:
            result = await conn.fetchval("""
                SELECT COUNT(*) FROM information_schema.tables
                WHERE table_name = 'rag_chunks';
            """)
        assert result == 1, "Table rag_chunks absente"

    @pytest.mark.asyncio
    async def test_contrainte_unique_existe(self, pool):
        """La contrainte UNIQUE doit exister pour que ON CONFLICT fonctionne."""
        async with pool.acquire() as conn:
            result = await conn.fetchval("""
                SELECT COUNT(*) FROM information_schema.table_constraints
                WHERE constraint_name = 'rag_chunks_file_chunk_unique'
                  AND table_name = 'rag_chunks';
            """)
        assert result == 1, "Contrainte UNIQUE rag_chunks_file_chunk_unique absente"

    @pytest.mark.asyncio
    async def test_index_hnsw_existe(self, pool):
        """L'index HNSW doit être présent."""
        async with pool.acquire() as conn:
            result = await conn.fetchval("""
                  SELECT COUNT(*) FROM pg_indexes
                  WHERE indexname = 'idx_rag_embedding_hnsw';
              """)
        assert result == 1, "Index HNSW absent"

    @pytest.mark.asyncio
    async def test_schema_se_repare_si_colonne_embedding_absente(self, db_url, monkeypatch):
        """E2E 2026-10-09 : un schéma à moitié cassé doit être guéri, pas wedgé.

        Un DROP EXTENSION vector CASCADE ne droppait pas la table mais sa
        COLONNE embedding (dépendance au type) : CREATE TABLE IF NOT EXISTS
        devenait no-op, le démarrage plantait pour toujours sur l'index.

        **Base ÉPHÉMÈRE dédiée** : un nom unique est utilisé pour éviter toute
        collision avec une base préexistante. Seule la base créée par ce test
        est supprimée à la fin.
        """
        ephemeral_name = f"prof_ai_engineer_heal_e2e_{uuid.uuid4().hex[:12]}"
        try:
            ownership = await create_campaign_database(db_url, ephemeral_name)
        except Exception as exc:
            pytest.fail(f"Création sécurisée de la base de campagne impossible : {exc}")

        base_fraiche = database_url_for_name(db_url, ephemeral_name)
        monkeypatch.setattr("api.database.settings.DATABASE_URL", base_fraiche)
        from api.database import _create_pool, _create_rag_chunks_table

        pool = None
        try:
            pool = await _create_pool()
            async with pool.acquire() as conn:
                await _create_rag_chunks_table(conn)
                await conn.execute("ALTER TABLE rag_chunks DROP COLUMN embedding")
                await _create_rag_chunks_table(conn)
                nb = await conn.fetchval("""
                    SELECT COUNT(*) FROM pg_attribute
                    WHERE attrelid = 'rag_chunks'::regclass
                      AND attname = 'embedding';
                """)
                assert nb == 1, "la colonne embedding n'a pas été restaurée"
        finally:
            if pool is not None:
                await pool.close()
            await drop_campaign_database(db_url, ephemeral_name, ownership)

    @pytest.mark.asyncio
    async def test_colonne_tsv_et_index_gin_existent(self, pool):
        """Étape 4 (G3) : le lexicale FTS exige un tsvector + un index GIN.

        La colonne est générée (to_tsvector 'simple' — multilingue sans
        stemming anglais qui casserait le français) et idempotente : un
        demi-schéma (colonne droppée) doit se soigner comme embedding.
        """
        async with pool.acquire() as conn:
            nb_col = await conn.fetchval("""
                  SELECT COUNT(*) FROM information_schema.columns
                  WHERE table_name = 'rag_chunks'
                    AND column_name = 'content_tsv';
              """)
            nb_idx = await conn.fetchval("""
                  SELECT COUNT(*) FROM pg_indexes
                  WHERE indexname = 'idx_rag_content_tsv';
              """)
            assert nb_col == 1, "colonne content_tsv absente"
            assert nb_idx == 1, "index GIN idx_rag_content_tsv absent"

    @staticmethod
    async def _vec_reel(conn):
        """Embedding réel de la base (lecture seule) pour piloter le SQL hybride."""
        import numpy as np

        t = await conn.fetchval("SELECT embedding::text FROM rag_chunks LIMIT 1")
        return np.array(
            [float(x) for x in str(t).strip("[]").split(",")], dtype=np.float32
        )

    @staticmethod
    async def _seed_graph_rag_chunk(conn):
        """Chaque test hybride crée ses propres données dans sa base éphémère."""
        vector = [0.0] * 1024
        vector[0] = 1.0
        await conn.execute(
            """
            INSERT INTO rag_chunks
                (file_id, filename, chunk_index, content, metadata, embedding)
            VALUES ($1, $2, 0, $3, $4, $5::vector)
            """,
            f"graphrag-{uuid.uuid4().hex}",
            "synthetic-graphrag.txt",
            "GraphRAG synthetic fixture for isolated hybrid retrieval",
            {"chunk_id": f"graphrag-{uuid.uuid4().hex}", "source": "synthetic"},
            vector,
        )

    @pytest.mark.asyncio
    async def test_requete_hybride_rrf_respecte_seuil_et_contenu(self, pool):
        """Régression G3 : la requête hybride s'exécute sur PG réel.

        Règle approuvée : denses filtrés par le seuil cosinus, aucun contenu
        NULL. v1.5 : plus de filtre métier. Lecture seule.
        """
        from api.rag_engine import Retriever

        async with pool.acquire() as conn:
            await self._seed_graph_rag_chunk(conn)
            vec = await self._vec_reel(conn)

            sql, params = Retriever._build_retrieve_sql(
                vec, top_k=5, threshold=0.72,
                query_text="GraphRAG",
            )
            rows = await conn.fetch(sql, *params)
            assert rows, "aucune ligne retournée"
            for r in rows:
                assert r["content"], "content vide/NULL"
                assert r["metadata"] is not None
                if r["score"] is not None:
                    assert float(r["score"]) >= 0.72, (
                        "dense sous le seuil 0.72 retourné"
                    )

    @pytest.mark.asyncio
    async def test_requetes_hybrides_conservent_lexicaux_seuls(self, pool):
        """Seuil > 1.0 : tous les denses sont filtrés → ne survivent que les
        correspondances exclusivement lexicales (score NULL) avec leur
        contenu et leurs métadonnées — preuve que le FULL OUTER JOIN ne
        perd plus la source lexicale. Lecture seule.
        """
        from api.rag_engine import Retriever

        async with pool.acquire() as conn:
            await self._seed_graph_rag_chunk(conn)
            vec = await self._vec_reel(conn)
            n_lex = await conn.fetchval("""
                SELECT COUNT(*) FROM rag_chunks
                WHERE content_tsv @@ plainto_tsquery('simple', 'GraphRAG')
            """)
            assert n_lex > 0, "aucun chunk ne matche lexicalement GraphRAG"

            sql, params = Retriever._build_retrieve_sql(
                vec, top_k=5, threshold=1.000001,
                query_text="GraphRAG",
            )
            rows = await conn.fetch(sql, *params)
            assert rows, "les résultats lexicaux ont disparu"
            for r in rows:
                assert r["score"] is None, (
                    "un dense a survécu au seuil 1.000001"
                )
                assert r["content"], "contenu lexicale perdu"
                assert r["metadata"] is not None

    @pytest.mark.asyncio
    async def test_insert_et_dedoublonnage(self, pool):
        """ON CONFLICT DO NOTHING doit dédoublonner les réindexations."""
        file_id = f"dedup-{uuid.uuid4().hex}"
        async with pool.acquire() as conn:
            # Insérer un chunk de test dans la base dédiée à cette campagne.
            fake_vec = [0.0] * 1024
            fake_vec[0] = 1.0  # Vecteur non-nul

            await conn.execute("""
                INSERT INTO rag_chunks (file_id, filename, chunk_index, content, metadata, embedding)
                VALUES ($1, $2, $3, $4, $5, $6::vector)
                ON CONFLICT ON CONSTRAINT rag_chunks_file_chunk_unique DO NOTHING;
            """, file_id, "test.pdf", 0, "Contenu test", {}, fake_vec)

            # Réinsérer le même chunk — ne doit pas créer de doublon
            await conn.execute("""
                INSERT INTO rag_chunks (file_id, filename, chunk_index, content, metadata, embedding)
                VALUES ($1, $2, $3, $4, $5, $6::vector)
                ON CONFLICT ON CONSTRAINT rag_chunks_file_chunk_unique DO NOTHING;
            """, file_id, "test.pdf", 0, "Contenu test MODIFIÉ", {}, fake_vec)

            # Vérifier qu'il n'y a qu'un seul chunk pour ce file_id/chunk_index
            count = await conn.fetchval("""
                SELECT COUNT(*) FROM rag_chunks
                WHERE file_id = $1 AND chunk_index = $2;
            """, file_id, 0)

            # Nettoyer
            await conn.execute(
                "DELETE FROM rag_chunks WHERE file_id = $1;",
                file_id
            )

        assert count == 1, "ON CONFLICT DO NOTHING n'a pas dédoublonné correctement"

    @pytest.mark.asyncio
    async def test_pool_partage_get_db(self, db_url):
        """get_db() doit retourner le même pool à chaque appel."""
        import asyncpg as apg

        # Simuler deux appels concurrents à get_db()
        _pool_ref = [None]
        _lock = asyncio.Lock()

        async def fake_get_db():
            if _pool_ref[0] is None:
                async with _lock:
                    if _pool_ref[0] is None:
                        try:
                            _pool_ref[0] = await apg.create_pool(
                                db_url, min_size=1, max_size=2
                            )
                        except Exception:
                            pytest.fail("PostgreSQL non disponible")
            return _pool_ref[0]

        # Appels concurrents — doivent tous retourner le même objet
        results = await asyncio.gather(
            fake_get_db(), fake_get_db(), fake_get_db()
        )
        assert all(r is results[0] for r in results), "Pool non-singleton"

        if _pool_ref[0]:
            await _pool_ref[0].close()


class TestEndToEnd:
    """Test complet Upload → Index → Query (nécessite docker-compose up)."""

    @pytest.mark.asyncio
    async def test_indexer_postgresql_retriever_round_trip(self, pool):
        """Round trip réel : Indexer → PostgreSQL/pgvector → Retriever."""
        import numpy as np

        from api.rag_engine.indexer import Indexer
        from api.rag_engine.retriever import Retriever

        class DeterministicEmbeddingProvider:
            def encode(self, texts):
                vectors = np.zeros((len(texts), 1024), dtype=np.float32)
                vectors[:, 0] = 1.0
                return vectors

            def encode_single(self, text):
                vector = np.zeros(1024, dtype=np.float32)
                vector[0] = 1.0
                return vector

        provider = DeterministicEmbeddingProvider()
        file_id = f"rtoc-{uuid.uuid4().hex}"
        chunk_id = f"{file_id}-chunk-0"
        content = "rtoc synthetic zebra quantum retrieval round trip"
        indexer = Indexer(provider)
        indexer.attach_pool(pool)
        retriever = Retriever(provider)
        retriever.attach_pool(pool)
        try:
            await indexer.index_chunks(
                [{"text": content, "metadata": {"chunk_id": chunk_id, "source_id": file_id}}],
                file_id=file_id,
                filename="rtoc-round-trip.txt",
            )
            async with pool.acquire() as conn:
                persisted = await conn.fetchrow(
                    "SELECT content, metadata, vector_dims(embedding) AS dimensions "
                    "FROM rag_chunks WHERE file_id = $1 AND chunk_index = 0",
                    file_id,
                )
            assert persisted is not None, "Indexer n'a pas persisté le chunk"
            assert persisted["content"] == content
            assert persisted["metadata"]["chunk_id"] == chunk_id
            assert persisted["dimensions"] == 1024

            results = await retriever.retrieve(
                "unrelated query with no lexical overlap",
                top_k=5,
                threshold=0.0,
                lexical_variant="AND",
                use_reranker=False,
            )
            match = next((item for item in results if item["text"] == content), None)
            assert match is not None, "Retriever n'a pas retrouvé le chunk indexé"
            assert match["metadata"]["chunk_id"] == chunk_id
        finally:
            async with pool.acquire() as conn:
                await conn.execute("DELETE FROM rag_chunks WHERE file_id = $1", file_id)

    @pytest.mark.asyncio
    async def test_upload_index_query(self, api_token, base_url):
        """Upload d'un fichier texte → indexation → query → chunks_retrieved > 0."""
        import socket
        from urllib.parse import urlparse

        parsed = urlparse(base_url)
        host = parsed.hostname or ""
        if host not in {"localhost", "127.0.0.1", "::1"}:
            pytest.fail("TEST_API_BASE_URL doit viser explicitement loopback")
        if os.getenv("TEST_API_ALLOW_MUTATION") != "1":
            pytest.skip("TEST_API_ALLOW_MUTATION=1 absent — E2E API mutante désactivée")
        expected_campaign = os.getenv("TEST_API_DATABASE_CAMPAIGN")
        if not expected_campaign:
            pytest.fail(
                "TEST_API_DATABASE_CAMPAIGN absent — nom exact de la base campagne requis"
            )
        port = parsed.port or 8001
        try:
            with socket.create_connection((host, port), timeout=3):
                pass
        except OSError:
            pytest.fail(
                f"Backend E2E non disponible sur {base_url} "
                f"(opt-in actif : serveur attendu)"
            )

        import httpx

        content = (
            "Le protocole TCP/IP est la base des communications réseau. "
            "Il définit comment les données sont découpées en paquets et transmises. "
            "Le modèle OSI comporte 7 couches. La couche 4 est la couche transport. "
            "TSSR signifie Technicien Supérieur Systèmes et Réseaux."
        )

        headers = {"Authorization": f"Bearer {api_token}"}

        async with httpx.AsyncClient(timeout=60.0) as client:
            # 1. Health check
            r = await client.get(f"{base_url}/health")
            assert r.status_code == 200, f"Backend non disponible : {r.status_code}"
            assert r.headers.get("X-Test-Database-Campaign") == expected_campaign, (
                "Le serveur E2E n'atteste pas la base de campagne attendue"
            )

            file_id = None
            try:
                # 2. Upload avec nom unique pour éviter toute collision.
                files = {
                    "file": (
                        f"test_integration_{uuid.uuid4().hex}.txt",
                        content.encode(),
                        "text/plain",
                    )
                }
                r = await client.post(
                    f"{base_url}/documents/upload",
                    files=files,
                    headers=headers,
                )
                assert r.status_code == 200, f"Upload échoué : {r.text}"
                file_id = r.json().get("file_id")
                assert file_id, "file_id absent de la réponse upload"

                # 3. Query avec session isolée.
                r = await client.post(
                    f"{base_url}/chat",
                    json={
                        "query": "Qu'est-ce que TCP/IP ?",
                        "session_id": f"test_integration_{uuid.uuid4().hex}",
                    },
                    headers=headers,
                )
                assert r.status_code == 200, f"Chat échoué : {r.text}"
                data = r.json()
                assert data.get("chunks_retrieved", 0) > 0, (
                    "Aucun chunk retrouvé — indexation ou retrieve() défaillant"
                )
            finally:
                # Nettoyage même si /chat ou une assertion échoue.
                if file_id:
                    cleanup = await client.delete(
                        f"{base_url}/documents/{file_id}", headers=headers
                    )
                    assert cleanup.status_code in {200, 204, 404}, (
                        f"Nettoyage E2E échoué : {cleanup.status_code}"
                    )


# ── Phase 2.5.1.5 : recherche lexicale/hybride et réindexation sur PG réel ──


def _vecteur(cosinus: float):
    """Vecteur unitaire 1024-d dont le cosinus avec e0 vaut ``cosinus``."""
    v = np.zeros(1024, dtype=np.float32)
    v[0] = cosinus
    v[1] = np.sqrt(max(0.0, 1.0 - cosinus * cosinus))
    return v


class _EmbeddingsFixes:
    """Embeddings déterministes : plomberie uniquement, aucune sémantique."""

    def __init__(self, cosinus_par_texte=None):
        self.cosinus = cosinus_par_texte or {}

    def encode(self, texts):
        return np.stack([_vecteur(self.cosinus.get(t, 0.1)) for t in texts])

    def encode_single(self, text):
        return _vecteur(1.0)


def _retriever(pool, embeddings=None):
    from api.rag_engine import Retriever

    retriever = Retriever(embeddings or _EmbeddingsFixes())
    retriever.attach_pool(pool)
    return retriever


async def _indexer(pool, textes_cosinus, file_id="doc"):
    from api.rag_engine import Indexer

    indexer = Indexer(_EmbeddingsFixes(textes_cosinus))
    indexer.attach_pool(pool)
    chunks = [{"text": t, "metadata": {}} for t in textes_cosinus]
    return await indexer.index_chunks(chunks, file_id, f"{file_id}.txt")


_REQUETES_N01 = [
    "Compare TCP et UDP !", "réseau <-> ( TCP", "réseau informatique",
    "sécurité réseau", "TCP/IP et UDP", "L'architecture de l'API", "é", "",
    "     ", "?!... ;; &|!", "\"guillemets\" 'simples' « français »", "((( TCP )",
    "Ünïcödé 日本語 🚀", "a & b | !c : *", "'; DROP TABLE rag_chunks; --",
    "nul\x00octet", "surrogate \ud800 isolé", "http://h.test/a?b=1&c=2 port",
    "tcp " * 20000, " ".join(f"mot{i}" for i in range(20000)),
]


class TestRechercheLexicale:
    @pytest.mark.parametrize("variant", ["AND", "OR"])
    async def test_n01_aucune_requete_utilisateur_ne_leve(self, pool, variant):
        await _indexer(pool, {"Le réseau TCP et le protocole UDP.": 0.9})
        retriever = _retriever(pool)
        for requete in _REQUETES_N01:
            resultats = await retriever.retrieve(requete, lexical_variant=variant)
            assert isinstance(resultats, list), repr(requete[:40])
            if not requete.strip():
                assert resultats == []

    async def test_n01_variante_or_reste_un_ou(self, pool):
        await _indexer(pool, {"uniquement udp": 0.1})
        resultats = await _retriever(pool).retrieve(
            "Compare TCP et UDP !", threshold=0.99, lexical_variant="OR"
        )
        assert [r["text"] for r in resultats] == ["uniquement udp"]


class TestRechercheHybride:
    CORPUS = {
        "dense seul voisin": 0.95,
        "zebre hybride": 0.90,
        "zebre lexical sous le seuil": 0.20,
        "dense sous le seuil": 0.30,
    }

    async def _chercher(self, pool, **kw):
        await _indexer(pool, self.CORPUS)
        return {
            r["text"]: r
            for r in await _retriever(pool).retrieve("zebre", top_k=10, **kw)
        }

    async def test_n03_lexical_sous_le_seuil_conserve(self, pool):
        r = await self._chercher(pool, threshold=0.6)
        assert set(r) == {
            "dense seul voisin", "zebre hybride", "zebre lexical sous le seuil",
        }
        assert "lexical_rank" not in r["dense seul voisin"]
        assert r["zebre hybride"]["dense_rank"] and r["zebre hybride"]["lexical_rank"]
        lexical = r["zebre lexical sous le seuil"]
        assert lexical["score"] == 0.0 and "dense_rank" not in lexical

    async def test_seuil_zero_garde_tous_les_denses(self, pool):
        assert set(await self._chercher(pool, threshold=0.0)) == set(self.CORPUS)

    async def test_seuil_par_defaut(self, pool):
        assert "dense sous le seuil" not in await self._chercher(pool)

    async def test_seuil_maximal_ne_garde_que_le_lexical(self, pool):
        r = await self._chercher(pool, threshold=1.000001)
        assert set(r) == {"zebre hybride", "zebre lexical sous le seuil"}

    async def test_embedding_null_et_vecteur_nul(self, pool):
        async with pool.acquire() as conn:
            await conn.execute(
                "INSERT INTO rag_chunks (file_id, filename, chunk_index, content) "
                "VALUES ('n','n',0,'zebre sans embedding'), ('n','n',1,'autre')"
            )
            await conn.execute(
                "INSERT INTO rag_chunks (file_id, filename, chunk_index, content, embedding) "
                "VALUES ('z','z',0,'vecteur nul', $1)", np.zeros(1024),
            )
            await conn.execute("SET enable_indexscan = off")
        resultats = await _retriever(pool).retrieve("zebre", threshold=0.0)
        assert [r["text"] for r in resultats] == ["zebre sans embedding"]
        assert resultats[0]["score"] == 0.0

    async def test_aucun_resultat_et_ordre_deterministe(self, pool):
        retriever = _retriever(pool)
        assert await retriever.retrieve("zebre") == []
        await _indexer(pool, {f"zebre {i}": 0.8 for i in range(8)})
        ordres = [
            [r["text"] for r in await retriever.retrieve("zebre")] for _ in range(5)
        ]
        assert all(o == ordres[0] for o in ordres)


class TestReindexation:
    async def _contenus(self, pool):
        async with pool.acquire() as conn:
            return [
                r["content"] for r in await conn.fetch(
                    "SELECT content FROM rag_chunks WHERE file_id='doc' ORDER BY chunk_index"
                )
            ]

    async def test_n08_meme_contenu(self, pool):
        await _indexer(pool, {"a": 0.5, "b": 0.5})
        assert await _indexer(pool, {"a": 0.5, "b": 0.5}) == 2
        assert await self._contenus(pool) == ["a", "b"]

    async def test_n08_contenu_different_remplace(self, pool):
        await _indexer(pool, {"a": 0.5, "b": 0.5, "c": 0.5})
        assert await _indexer(pool, {"neuf": 0.5}) == 1
        assert await self._contenus(pool) == ["neuf"]

    async def test_n08_echec_a_mi_parcours_rollback(self, pool):
        await _indexer(pool, {"ancien": 0.5})
        with pytest.raises(Exception):  # noqa: B017 — erreur PG sur l'octet NUL
            await _indexer(pool, {"neuf": 0.5, "invalide\x00": 0.5})
        assert await self._contenus(pool) == ["ancien"]

    async def test_n08_concurrence_meme_file_id(self, pool):
        await asyncio.gather(*(_indexer(pool, {f"v{i}": 0.5, "x": 0.5}) for i in range(5)))
        assert len(await self._contenus(pool)) == 2


async def test_monkey_requetes_aleatoires_sur_pg_reel(pool):
    """Seed fixe : 600 requêtes hostiles, deux variantes, aucune erreur SQL."""
    alea = random.Random(2515)
    alphabet = "abé 日🚀 ()<->!&|:*'\"\\;.,/@?=%\t\n\x00\ud800$"
    await _indexer(pool, {"réseau TCP (a&b) l'API": 0.9})
    retriever = _retriever(pool)
    for _ in range(300):
        requete = "".join(alea.choice(alphabet) for _ in range(alea.randint(0, 80)))
        for variant in ("AND", "OR"):
            await retriever.retrieve(requete, lexical_variant=variant)
