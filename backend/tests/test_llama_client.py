"""Contrat LlamaCppClient — le client LLM canonique (ADR-002/ADR-003).

`LLAMA_SERVER_URL` désigne l'unique llama-server du service systemd
`prof-ai-engineer-llama` (Qwen2.5-7B-Instruct-Q6_K). Ces tests prouvent le contrat
`LLMClient` contre un transport HTTP simulé — même discipline que
`TestSeamReelOllama` : vrai client, vrai générateur, seul le réseau est faux.

Le schéma **guide** la génération (response_format json_schema), il ne la
garantit pas : la validation déterministe reste faite par l'appelant sur le
modèle Pydantic (D1). Un fournisseur en échec est un `StructuredOutputError`,
jamais un texte vide.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from api.protocols import StructuredOutputError
from api.rag_engine import Generator
from api.schemas import STRUCTURED_OUTPUT_SCHEMA, LayaPayload

CHARGE = json.dumps(
    {
        "declined": False,
        "claims": [
            {
                "text": "Le pare-feu inspecte les flux HTTP.",
                "chunk_id": "a25dc1b5ed7c7800#0",
                "quote": "inspecte les flux HTTP",
            }
        ],
    }
)

CONTEXTE = (
    "[Source 1 — guide_securite.md — a25dc1b5ed7c7800#0]\n"
    "Le pare-feu inspecte les flux HTTP en profondeur.\n"
)


def _client_llama(capture: dict, *, contenu: str = CHARGE, echec: bool = False):
    """LlamaCppClient réel, transport simulé. `echec` fait échouer le serveur."""
    from api.dependencies import LlamaCppClient

    class _Réponse:
        def raise_for_status(self):
            if echec:
                raise RuntimeError("HTTP 500 simulé")
            return None

        def json(self):
            return {"choices": [{"message": {"content": contenu}}]}

    class _ClientHTTP:
        async def post(self, url, json=None, timeout=None):
            capture["url"] = url
            capture["json"] = json
            capture["timeout"] = timeout
            return _Réponse()

        async def get(self, url):
            capture["get_url"] = url
            return _Réponse()

        async def aclose(self):
            return None

    client = LlamaCppClient(
        "http://llama-host:8081", "Qwen2.5-7B-Instruct-Q6_K", {"temperature": 0.0}
    )
    client._client = _ClientHTTP()
    return client


# ── generate : chat libre ──────────────────────────────────────────────────────


class TestGenerate:
    async def test_genere_via_v1_chat_completions(self):
        """La génération passe par l'API OpenAI-compatible de llama-server."""
        capture: dict = {}
        client = _client_llama(capture)

        texte = await client.generate(prompt="Explique les réseaux", system="Tu es un professeur")

        assert texte == CHARGE
        assert capture["url"] == "http://llama-host:8081/v1/chat/completions"
        messages = capture["json"]["messages"]
        assert [m["role"] for m in messages] == ["system", "user"]
        assert messages[0]["content"] == "Tu es un professeur"
        assert messages[1]["content"] == "Explique les réseaux"
        assert capture["json"]["stream"] is False

    async def test_echec_generation_rend_message_derreur(self):
        """Un serveur muet rend une erreur lisible, pas une exception (parité Ollama)."""
        capture: dict = {}
        client = _client_llama(capture, echec=True)

        texte = await client.generate(prompt="q", system="s")

        assert texte.startswith("Erreur lors de la génération")


# ── generate_structured : sortie contrainte par schéma (D1) ──────────────────


class TestGenerateStructured:
    async def test_porte_le_schema_json_et_rend_le_texte_brut(self):
        """Le contrat STRUCTURED_OUTPUT_SCHEMA voyage en response_format json_schema."""
        capture: dict = {}
        client = _client_llama(capture, contenu=CHARGE)

        texte = await client.generate_structured(
            prompt="Que fait le pare-feu ?", system="s", schema=STRUCTURED_OUTPUT_SCHEMA
        )

        assert texte == CHARGE
        rf = capture["json"]["response_format"]
        assert rf["type"] == "json_schema"
        assert rf["json_schema"]["schema"] == STRUCTURED_OUTPUT_SCHEMA
        assert capture["json"]["temperature"] == 0.0
        assert capture["url"] == "http://llama-host:8081/v1/chat/completions"

    async def test_timeout_explicite_transmis(self):
        """Le timeout de l'appelant prime sur celui du client."""
        capture: dict = {}
        client = _client_llama(capture)

        await client.generate_structured(
            prompt="q", system="s", schema=STRUCTURED_OUTPUT_SCHEMA, timeout=42.0
        )

        assert capture["timeout"] == 42.0

    async def test_echec_leve_structured_output_error(self):
        """Fail-closed : un fournisseur en échec ne rend jamais de texte."""
        capture: dict = {}
        client = _client_llama(capture, echec=True)

        with pytest.raises(StructuredOutputError):
            await client.generate_structured(
                prompt="q", system="s", schema=STRUCTURED_OUTPUT_SCHEMA
            )


# ── check_health : sonde du service systemd ───────────────────────────────────


class TestSante:
    async def test_sonde_interroge_health(self):
        capture: dict = {}
        client = _client_llama(capture)

        assert await client.check_health() is True
        assert capture["get_url"] == "http://llama-host:8081/health"

    async def test_serveur_muet_rend_false(self):
        client = _client_llama({}, echec=True)

        class _Muet:
            async def get(self, url):
                raise RuntimeError("connexion refusée")

        client._client = _Muet()
        assert await client.check_health() is False


# ── Seam réel : LlamaCppClient → Generator (D1) ────────────────────────────────


class TestSeamReelLlama:
    async def test_aller_retour_client_reel_vers_generateur(self):
        """Vrai client, vrai générateur : seul le transport HTTP est simulé."""
        capture: dict = {}
        client = _client_llama(capture)

        generateur = Generator(client)
        payload = await generateur.generate_claims(
            query="Que fait le pare-feu ?", context=CONTEXTE
        )

        assert isinstance(payload, LayaPayload)
        assert payload.claims[0].chunk_id == "a25dc1b5ed7c7800#0"
        assert capture["json"]["response_format"]["json_schema"]["schema"] == (
            STRUCTURED_OUTPUT_SCHEMA
        )


# ── Embeddings llama-server (ADR-006 §3 — unification) ────────────────────────


def _embeddings_llama(capture: dict, *, dims: int = 1024, batch_size: int = 4):
    """LlamaCppEmbeddings réel, transport simulé — forme observée sur le serveur
    réel : [{index: i, embedding: [[1024 floats normés]]}] (imbrication propre
    au build GGUF, mesurée : norme 1.0, dimensions 1024)."""
    import numpy as np

    from api.dependencies import LlamaCppEmbeddings

    class _Réponse:
        def __init__(self, inputs):
            self._inputs = inputs

        def raise_for_status(self):
            return None

        def json(self):
            return [
                {"index": i, "embedding": [[0.01] * dims]}
                for i in range(len(self._inputs))
            ]

    class _ClientHTTP:
        def __init__(self):
            self.appels = 0

        def post(self, url, json=None):
            capture.setdefault("appels", 0)
            capture["appels"] += 1
            capture["url"] = url
            capture["inputs"] = json["input"]
            return _Réponse(json["input"])

        def get(self, url):
            return _Réponse([])

        def close(self):
            return None

    client = LlamaCppEmbeddings("http://llama-host:8082", batch_size=batch_size)
    client._client = _ClientHTTP()
    client._np = np
    return client


class TestLlamaCppEmbeddings:
    def test_encode_rend_une_matrice_normalisee(self):
        """La forme imbriquée llama-server devient une matrice (n, 1024)."""
        import numpy as np

        capture: dict = {}
        client = _embeddings_llama(capture)

        vecs = client.encode(["alpha", "beta"])

        assert isinstance(vecs, np.ndarray)
        assert vecs.shape == (2, 1024)
        assert capture["url"] == "http://llama-host:8082/embedding"
        assert capture["inputs"] == ["alpha", "beta"]

    def test_encode_decoupe_par_batch_size(self):
        """5 textes, batch 2 → 3 requêtes, une seule matrice résultat."""
        capture: dict = {}
        client = _embeddings_llama(capture, batch_size=2)

        vecs = client.encode(["t1", "t2", "t3", "t4", "t5"])

        assert capture["appels"] == 3
        assert vecs.shape == (5, 1024)

    def test_encode_single_rend_un_vecteur(self):
        capture: dict = {}
        client = _embeddings_llama(capture)

        v = client.encode_single("solo")

        assert v.shape == (1024,)

    def test_dimension_erronee_est_refusee(self):
        """Fail-closed : un serveur qui rend 768 dimensions est une panne, pas un vecteur."""
        capture: dict = {}
        client = _embeddings_llama(capture, dims=768)

        with pytest.raises(ValueError):
            client.encode(["alpha"])

    def test_lot_vide_refuse(self):
        client = _embeddings_llama({})
        with pytest.raises(ValueError):
            client.encode([])


class TestInstructionRequeteQwen3:
    """G6-T02 : Qwen3-Embedding exige une instruction documentée côté REQUÊTE
    uniquement (le corpus s'embarque nu). `encode_single` est le chemin requête
    du Retriever ; `encode` (lot) est le chemin corpus de l'Indexer."""

    def test_encode_single_ajoute_linstruction_documentee(self):
        capture: dict = {}
        client = _embeddings_llama(capture)
        client.query_instruction = (
            "Given a web search query, retrieve relevant passages that answer the query"
        )

        v = client.encode_single("Comment GraphRAG génère-t-il les résumés ?")

        assert capture["inputs"] == [
            "Instruct: Given a web search query, retrieve relevant passages "
            "that answer the query\nQuery: Comment GraphRAG génère-t-il les résumés ?"
        ]
        assert v.shape == (1024,)

    def test_encode_corpus_reste_nu(self):
        """L'instruction ne doit JAMAIS contaminer les embeddings de corpus."""
        capture: dict = {}
        client = _embeddings_llama(capture)
        client.query_instruction = "ne doit pas apparaître"

        client.encode(["chunk de cours", "autre chunk"])

        assert capture["inputs"] == ["chunk de cours", "autre chunk"]

    def test_sans_instruction_comportement_inchange(self):
        """bge-m3 (aucune instruction) : encode_single reste nu."""
        capture: dict = {}
        client = _embeddings_llama(capture)
        client.query_instruction = None

        client.encode_single("question nue")

        assert capture["inputs"] == ["question nue"]


class TestLlamaCppReranker:
    """Étape 4 (G3) : reranker via llama-server :8083 --rerank.

    Le serveur reçoit {query, documents, top_n} et rend des
    relevance_score ordonnés par pertinence décroissante.
    """

    def _reranker(self, capture: dict):
        from api.dependencies import LlamaCppReranker

        class _Réponse:
            def raise_for_status(self):
                return None

            def json(self):
                return {
                    "results": [
                        {"index": i, "relevance_score": s}
                        for i, s in enumerate(capture["scores_envoyés"], start=0)
                    ]
                }

        class _ClientHTTP:
            def post(self, url, json=None):
                capture["url"] = url
                capture["json"] = json
                capture.setdefault("scores_envoyés", [0.9, 0.5, 0.7])
                return _Réponse()

            def close(self):
                return None

        client = LlamaCppReranker("http://llama-host:8083")
        client._client = _ClientHTTP()
        return client

    def test_rerank_rend_les_scores_dans_l_ordre(self):
        """Le client POST /rerank et rend les scores ordonnés par pertinence."""
        capture: dict = {}
        client = self._reranker(capture)

        scores = client.rerank(
            "Comment GraphRAG génère les résumés ?",
            ["chunk sur les communautés", "chunk hors-sujet", "chunk intermédiaire"],
        )

        assert capture["url"] == "http://llama-host:8083/rerank"
        assert capture["json"]["query"] == "Comment GraphRAG génère les résumés ?"
        assert len(capture["json"]["documents"]) == 3
        assert len(scores) == 3
        assert scores == [0.9, 0.5, 0.7]

    def test_rerank_échec_rend_liste_vide_fail_closed(self):
        """Serveur muet → liste vide (pas de faux scores)."""
        from api.dependencies import LlamaCppReranker

        class _Muet:
            def post(self, url, json=None):
                raise RuntimeError("connexion refusée")

            def close(self):
                return None

        client = LlamaCppReranker("http://llama-host:8083")
        client._client = _Muet()
        scores = client.rerank("q", ["d1", "d2"])
        assert scores == []


class TestUsineEmbeddings:
    def test_get_embedding_provider_est_llama_cpp(self):
        """L'usine câble llama-server :8082 (ADR-006 §3), pas sentence-transformers."""
        from api import dependencies
        from api.config import get_settings

        provider = dependencies.get_embedding_provider()

        assert isinstance(provider, dependencies.LlamaCppEmbeddings)
        assert provider.url == get_settings().LLAMA_EMBEDDINGS_URL


class TestUsineReranker:
    def test_get_reranker_desactive_par_defaut(self, monkeypatch):
        """Opt-in : service :8083 absent par défaut -> reranker None (off explicite)."""
        from api import dependencies

        monkeypatch.setenv("RERANKER_ENABLED", "false")
        dependencies.get_reranker.cache_clear() if hasattr(dependencies.get_reranker, "cache_clear") else None
        # get_reranker lit settings cache; s'assurer que le défaut est off
        from api.config import Settings
        s = Settings(DATABASE_URL="postgresql://u:p@h:5432/d", RERANKER_ENABLED=False)
        monkeypatch.setattr(dependencies, "get_settings_cached", lambda: s)

        client = dependencies.get_reranker()
        assert client is None

    def test_get_reranker_active_retourne_client(self, monkeypatch):
        """Quand explicitement activé, l'usine câble le reranker :8083 (ADR-006 §3)."""
        from api import dependencies
        from api.config import Settings

        s = Settings(DATABASE_URL="postgresql://u:p@h:5432/d", RERANKER_ENABLED=True)
        monkeypatch.setattr(dependencies, "get_settings_cached", lambda: s)

        client = dependencies.get_reranker()
        assert isinstance(client, dependencies.LlamaCppReranker)
        assert client.url == s.LLAMA_RERANKER_URL

    def test_get_rag_engine_transmet_le_reranker(self, monkeypatch):
        """Le moteur reçoit la valeur du reranker (None=off explicite, ou client)."""
        from api import dependencies

        captured = {}
        reel = dependencies.get_rag_engine.__wrapped__  # contourne lru_cache

        class _Sentinelle:
            def __init__(self, **kw):
                captured.update(kw)

        monkeypatch.setattr(dependencies, "RAGEngine", _Sentinelle)

        reel()
        assert "reranker" in captured
        # Par défaut RERANKER_ENABLED=false => None (off explicite, pas d'appel réseau).
        assert captured["reranker"] is None

class TestUsineCanonique:
    def test_get_llm_client_est_llama_cpp(self):
        """L'usine câble llama.cpp (LLAMA_SERVER_URL), pas Ollama (ADR-002)."""
        from api.config import get_settings
        from api.dependencies import LlamaCppClient, get_llm_client

        client = get_llm_client()

        assert isinstance(client, LlamaCppClient)
        assert client.url == get_settings().LLAMA_SERVER_URL
        assert client.model == get_settings().LLAMA_MODEL

    def test_health_response_expose_le_champ_llama(self):
        """Le contrat /health nomme llama.cpp, pas Ollama (jamais de provenance inventée)."""
        from api.schemas import HealthResponse

        champs = HealthResponse.model_fields
        assert "llama" in champs
        assert "ollama" not in champs

    def test_get_rag_engine_est_un_singleton(self, monkeypatch):
        """Un moteur partagé, pas un moteur froid par requête (découverte E2E).

        L'ancienne factory construisait un RAGEngine par appel — le lifespan
        échauffait une instance que personne n'utilisait, chaque requête
        repartait avec un pool None (« database: NoneType » au /health réel)
        et le warm-up aurait rechargé l'embedding à chaque construction.
        """
        from api import dependencies
        from api.dependencies import LlamaCppClient

        monkeypatch.setattr(dependencies, "get_embedding_provider", lambda: object())
        monkeypatch.setattr(
            dependencies, "get_llm_client", lambda: LlamaCppClient("http://x", "m", {})
        )
        vider = getattr(dependencies.get_rag_engine, "cache_clear", None)

        e1 = dependencies.get_rag_engine()
        e2 = dependencies.get_rag_engine()
        try:
            assert e1 is e2, "la factory doit renvoyer LE moteur partagé"
            assert isinstance(e1.llm_client, LlamaCppClient), (
                "les dépendances réelles doivent être résolues (pas des marqueurs Depends)"
            )
        finally:
            if vider is not None:
                vider()

    def test_le_moteur_porte_le_nom_llama(self, monkeypatch):
        """Traçabilité : le moteur doit porter le nom du modèle servi (audit P1 —
        « qwen3:14b » était enregistré alors que le service sert
        Qwen2.5-7B-Instruct-Q6_K)."""
        from api import dependencies
        from api.config import get_settings

        monkeypatch.setattr(dependencies, "get_embedding_provider", lambda: object())
        monkeypatch.setattr(dependencies, "get_llm_client", lambda: object())
        vider = getattr(dependencies.get_rag_engine, "cache_clear", None)
        if vider is not None:
            vider()
        try:
            moteur = dependencies.get_rag_engine()
            assert moteur.model_name == get_settings().LLAMA_MODEL
        finally:
            if vider is not None:
                vider()

    def test_persist_utilise_le_nom_llama(self):
        """La persistance /chat nomme le vrai modèle — jamais de fausse provenance."""
        from api import main as module_main

        source = Path(module_main.__file__).read_text(encoding="utf-8")
        assert "model_name=settings.LLAMA_MODEL" in source
        assert "model_name=settings.OLLAMA_MODEL" not in source
