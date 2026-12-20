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

import pytest
import pytest_asyncio

# Marqueur pour que -m "not integration" fonctionne dans la CI
pytestmark = pytest.mark.integration

# ═══════════════════════════════════════════════════════════════════════════════
# TESTS D'INTÉGRATION — Nécessite PostgreSQL (docker-compose up postgres)
# ══════════════════════════════════════════════════════════════════════════════


@pytest.fixture
def db_url():
    """URL de connexion PostgreSQL de test."""
    return os.getenv(
        "TEST_DATABASE_URL",
        "postgresql://user:user@localhost:5432/prof_ai_engineer_v5"
    )


@pytest.fixture
def base_url():
    """Base URL for API calls (configurable via env)."""
    return os.getenv("TEST_API_BASE_URL", "http://localhost:8001")


@pytest.fixture
def api_token():
    """Token API pour les tests E2E (configurable via env)."""
    return os.getenv("TEST_API_TOKEN", "test-token")


@pytest_asyncio.fixture
async def pool(db_url):
    """Crée un pool de test vers PostgreSQL de test (codecs + schéma initialisés)."""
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

    try:
        from api.database import ensure_extensions

        # Base fraîche de l'image pgvector : le type vector n'existe pas
        # encore — un pool sans ce bootstrap échoue à sa propre création.
        await ensure_extensions(db_url)
        pool = await asyncpg.create_pool(
            db_url, min_size=1, max_size=2, command_timeout=10, init=_init
        )
    except Exception as e:
        pytest.skip(f"PostgreSQL non disponible : {e}")

    # 1) Connectivité : on skip uniquement si la base est absente / injoignable.
    try:
        async with pool.acquire() as conn:
            await conn.fetchval("SELECT 1")
    except Exception as e:
        await pool.close()
        pytest.skip(f"PostgreSQL non disponible : {e}")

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
        """
        import asyncpg as apg

        try:
            admin = await apg.connect(db_url)
        except Exception as e:
            pytest.skip(f"PostgreSQL non disponible : {e}")
        try:
            await admin.execute("DROP DATABASE IF EXISTS prof_ai_engineer_bootstrap_e2e WITH (FORCE)")
            await admin.execute("CREATE DATABASE prof_ai_engineer_bootstrap_e2e")
        finally:
            await admin.close()

        base_fraiche = db_url.rsplit("/", 1)[0] + "/prof_ai_engineer_bootstrap_e2e"
        monkeypatch.setattr("api.database.settings.DATABASE_URL", base_fraiche)

        from api.database import _create_pool

        pool = await _create_pool()  # doit bootstraper, jamais lever ValueError
        try:
            async with pool.acquire() as conn:
                nb = await conn.fetchval(
                    "SELECT COUNT(*) FROM pg_extension WHERE extname = 'vector';"
                )
            assert nb == 1, "le bootstrap n'a pas créé l'extension vector"
        finally:
            await pool.close()
            admin = await apg.connect(db_url)
            try:
                await admin.execute("DROP DATABASE IF EXISTS prof_ai_engineer_bootstrap_e2e WITH (FORCE)")
            finally:
                await admin.close()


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

        **Base ÉPHÉMÈRE dédiée (2026-10-10)** : la première version droppait
        la colonne sur la base PARTAGÉE — chaque run de suite complète avec
        services vivants détruisait silencieusement toutes les embeddings
        de production (142 lignes retrouvées à embedding NULL). Un test de
        soin ne doit jamais blesser le patient réel.
        """
        import asyncpg as apg

        try:
            admin = await apg.connect(db_url)
        except Exception as e:
            pytest.skip(f"PostgreSQL non disponible : {e}")
        try:
            await admin.execute("DROP DATABASE IF EXISTS prof_ai_engineer_heal_e2e WITH (FORCE)")
            await admin.execute("CREATE DATABASE prof_ai_engineer_heal_e2e")
        finally:
            await admin.close()

        base_fraiche = db_url.rsplit("/", 1)[0] + "/prof_ai_engineer_heal_e2e"
        monkeypatch.setattr("api.database.settings.DATABASE_URL", base_fraiche)

        from api.database import _create_pool, _create_rag_chunks_table

        pool = await _create_pool()  # extensions bootstrappées sur base vierge
        try:
            async with pool.acquire() as conn:
                await _create_rag_chunks_table(conn)  # schéma initial
                await conn.execute("ALTER TABLE rag_chunks DROP COLUMN embedding")
                await _create_rag_chunks_table(conn)  # soin attendu

                nb = await conn.fetchval("""
                      SELECT COUNT(*) FROM pg_attribute
                      WHERE attrelid = 'rag_chunks'::regclass
                        AND attname = 'embedding';
                  """)
                assert nb == 1, "la colonne embedding n'a pas été restaurée"
        finally:
            await pool.close()
            admin = await apg.connect(db_url)
            try:
                await admin.execute("DROP DATABASE IF EXISTS prof_ai_engineer_heal_e2e WITH (FORCE)")
            finally:
                await admin.close()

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

    @pytest.mark.asyncio
    async def test_requete_hybride_rrf_respecte_seuil_et_contenu(self, pool):
        """Régression G3 : la requête hybride s'exécute sur PG réel.

        Règle approuvée : denses filtrés par le seuil cosinus, aucun contenu
        NULL. v1.5 : plus de filtre métier. Lecture seule.
        """
        from api.rag_engine import Retriever

        async with pool.acquire() as conn:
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
        async with pool.acquire() as conn:
            # Insérer un chunk de test
            fake_vec = [0.0] * 1024
            fake_vec[0] = 1.0  # Vecteur non-nul

            await conn.execute("""
                INSERT INTO rag_chunks (file_id, filename, chunk_index, content, metadata, embedding)
                VALUES ($1, $2, $3, $4, $5, $6::vector)
                ON CONFLICT ON CONSTRAINT rag_chunks_file_chunk_unique DO NOTHING;
            """, "test_file_integration", "test.pdf", 0, "Contenu test", {}, fake_vec)

            # Réinsérer le même chunk — ne doit pas créer de doublon
            await conn.execute("""
                INSERT INTO rag_chunks (file_id, filename, chunk_index, content, metadata, embedding)
                VALUES ($1, $2, $3, $4, $5, $6::vector)
                ON CONFLICT ON CONSTRAINT rag_chunks_file_chunk_unique DO NOTHING;
            """, "test_file_integration", "test.pdf", 0, "Contenu test MODIFIÉ", {}, fake_vec)

            # Vérifier qu'il n'y a qu'un seul chunk pour ce file_id/chunk_index
            count = await conn.fetchval("""
                SELECT COUNT(*) FROM rag_chunks
                WHERE file_id = $1 AND chunk_index = $2;
            """, "test_file_integration", 0)

            # Nettoyer
            await conn.execute(
                "DELETE FROM rag_chunks WHERE file_id = $1;",
                "test_file_integration"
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
                            pytest.skip("PostgreSQL non disponible")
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
    async def test_upload_index_query(self, api_token, base_url):
        """Upload d'un fichier texte → indexation → query → chunks_retrieved > 0."""
        import socket
        from urllib.parse import urlparse

        parsed = urlparse(base_url)
        host = parsed.hostname or "localhost"
        port = parsed.port or 8001
        try:
            with socket.create_connection((host, port), timeout=3):
                pass
        except OSError:
            pytest.skip(
                f"Backend E2E non disponible sur {base_url} — test ignoré "
                f"(aucun serveur démarré en CI)"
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

            # 2. Upload
            files = {"file": ("test_integration.txt", content.encode(), "text/plain")}
            r = await client.post(
                f"{base_url}/documents/upload",
                files=files,
                headers=headers,
            )
            assert r.status_code == 200, f"Upload échoué : {r.text}"
            file_id = r.json().get("file_id")
            assert file_id, "file_id absent de la réponse upload"

            # 3. Query
            r = await client.post(
                f"{base_url}/chat",
                json={
                    "query": "Qu'est-ce que TCP/IP ?",
                    "session_id": "test_integration",
                },
                headers=headers,
            )
            assert r.status_code == 200, f"Chat échoué : {r.text}"
            data = r.json()
            assert data.get("chunks_retrieved", 0) > 0, \
                "Aucun chunk retrouvé — indexation ou retrieve() défaillant"

            # 4. Cleanup
            if file_id:
                await client.delete(f"{base_url}/documents/{file_id}", headers=headers)
