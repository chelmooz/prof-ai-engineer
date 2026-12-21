"""Ghost TDD Phase 2.5.1.5 — comportement observable des défauts N-02 à N-14."""

import dataclasses
import inspect
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from api import database_safety, main
from api.rag_engine import PGVectorStore, RAGEngine, Retriever


def _rag(**etats):
    """Façade factice : une valeur bool est retournée, une exception est levée."""
    rag = MagicMock()
    valeurs = {"db": None, "llama": True, "embeddings": True, "reranker": None} | etats
    for nom, valeur in valeurs.items():
        kw = {"side_effect": valeur} if isinstance(valeur, BaseException) else {"return_value": valeur}
        setattr(rag, f"check_{nom}_health", AsyncMock(**kw))
    return rag


@pytest.mark.parametrize(
    "etats,statut,code",
    [
        ({}, "healthy", 200),
        ({"reranker": False}, "degraded", 200),
        ({"llama": False}, "unavailable", 503),
        ({"llama": TimeoutError()}, "unavailable", 503),
        ({"llama": ConnectionError("refusé")}, "unavailable", 503),
        ({"llama": AttributeError("client absent")}, "unavailable", 503),
        ({"llama": RuntimeError("inattendu")}, "unavailable", 503),
        ({"embeddings": False}, "unavailable", 503),
        ({"db": RuntimeError("base")}, "unavailable", 503),
    ],
)
def test_n02_health_reflete_les_dependances(etats, statut, code):
    main.app.dependency_overrides[main.get_rag_engine_dep] = lambda: _rag(**etats)
    try:
        reponse = TestClient(main.app).get("/health")
    finally:
        main.app.dependency_overrides.clear()
    assert (reponse.status_code, reponse.json()["status"]) == (code, statut)


async def test_n06_store_ne_ferme_pas_le_pool_partage():
    pool = AsyncMock()
    premier, second = (PGVectorStore("postgresql://x/y", MagicMock()) for _ in range(2))
    premier._pool = second._pool = pool
    with patch("api.database.close_db", new=AsyncMock()) as close_db:
        await premier.close()
        await premier.close()
    close_db.assert_not_awaited()
    pool.close.assert_not_awaited()
    assert second._pool is pool


def _engine(llm, embeddings, reranker):
    return RAGEngine("postgresql://x/y", embeddings, llm, reranker=reranker)


async def test_n07_tous_les_clients_fermes_meme_si_un_echoue():
    llm, embeddings, reranker = AsyncMock(), MagicMock(), MagicMock()
    llm.close.side_effect = RuntimeError("fermeture llm")
    with pytest.raises(RuntimeError, match="fermeture llm"):
        await _engine(llm, embeddings, reranker).close()
    embeddings.close.assert_called_once()
    reranker.close.assert_called_once()


async def test_n07_fermeture_repetee_sans_double_close():
    llm, embeddings = AsyncMock(), MagicMock()
    engine = _engine(llm, embeddings, None)
    await engine.close()
    await engine.close()
    llm.close.assert_awaited_once()
    embeddings.close.assert_called_once()


@pytest.mark.parametrize("echec", ["startup", "fermeture", "les deux", "service"])
async def test_rag2_lifespan_libere_tout(echec):
    rag = AsyncMock()
    if echec in ("startup", "les deux"):
        rag.initialize.side_effect = ValueError("startup")
    if echec in ("fermeture", "les deux"):
        rag.close.side_effect = RuntimeError("fermeture")
    usine = MagicMock(return_value=rag)
    with (
        patch.object(main, "get_rag_engine_dep", usine),
        patch.object(main, "init_db", AsyncMock()),
        patch.object(main, "close_db", AsyncMock()) as close_db,
    ):
        try:
            async with main.lifespan(main.app):
                if echec == "service":
                    raise KeyError("service")
        except Exception as exc:
            attendu = {"startup": ValueError, "les deux": ValueError, "service": KeyError}
            assert isinstance(exc, attendu.get(echec, RuntimeError))
    rag.close.assert_awaited_once()
    close_db.assert_awaited_once()
    usine.cache_clear.assert_called_once()


async def test_n09_recu_copie_refuse():
    recu = database_safety.CampaignDatabaseOwnership(
        "x_test_0123456789ab", 1, "postgres", {}, database_safety._CAMPAIGN_OWNERSHIP_TOKEN
    )
    for faux in (recu, dataclasses.replace(recu, database_oid=2)):
        with pytest.raises(RuntimeError, match="propriété de campagne"):
            await database_safety.drop_campaign_database(
                "postgresql://u:p@127.0.0.1/admin_test", recu.database_name, faux
            )


def test_n13_import_de_la_facade_non_masque():
    import api.rag_engine

    assert "except ImportError" not in inspect.getsource(api.rag_engine)


def test_n14_une_seule_implementation():
    from api.rag_engine import indexer

    assert indexer.Indexer._validate_embeddings is indexer._validate_embeddings
    assert indexer.Indexer._build_index_records is indexer._build_index_records


@pytest.mark.parametrize(
    "seuil,requete,attendu",
    [(None, "Comment marche le réseau ?", 0.60), (None, "how does it work", 0.72),
     (0.0, "le la les", 0.0), (0.4, "x", 0.4)],
)
def test_rag7_seuils(seuil, requete, attendu):
    assert Retriever(MagicMock()).get_threshold_for_query(requete, seuil) == attendu


async def _retrieve_avec_reranker(reranker, lignes):
    retriever = Retriever(MagicMock(), reranker=reranker)
    retriever._search = AsyncMock(return_value=lignes)
    return await retriever.retrieve("q")


def _lignes():
    return [{"text": t, "metadata": {}, "score": 0.9} for t in ("a", "b", "c")]


async def test_rag6_scores_du_reranker_reassocies_par_index():
    """llama-server renvoie les résultats triés par pertinence, avec leur index."""
    from api.embedding_clients import LlamaCppReranker

    client = LlamaCppReranker("http://127.0.0.1:1")
    reponse = MagicMock()
    reponse.json.return_value = {"results": [
        {"index": 2, "relevance_score": 9.0}, {"index": 0, "relevance_score": 5.0},
        {"index": 1, "relevance_score": 1.0},
    ]}
    client._client = MagicMock(post=MagicMock(return_value=reponse))
    assert [r["text"] for r in await _retrieve_avec_reranker(client, _lignes())] == ["c", "a", "b"]


@pytest.mark.parametrize("comportement", [{"side_effect": OSError()}, {"return_value": [1.0]},
                                          {"return_value": []}])
async def test_rag_reranker_defaillant_conserve_l_ordre(comportement):
    reranker = MagicMock(rerank=MagicMock(**comportement))
    assert [r["text"] for r in await _retrieve_avec_reranker(reranker, _lignes())] == ["a", "b", "c"]
    assert await _retrieve_avec_reranker(reranker, []) == []


def test_lan_pas_de_repli_huggingface_par_defaut():
    from api.config import Settings

    assert Settings.model_fields["BGE_M3_ALLOW_HF_FALLBACK"].default is False


def test_lan_tokenizer_absent_repond_503_explicite(monkeypatch, tmp_path):
    from api.embedding_clients import TokenizerIndisponibleError

    def absent():
        raise TokenizerIndisponibleError("tokenizer local absent")

    main.app.dependency_overrides[main.get_rag_engine_dep] = lambda: MagicMock()
    main.app.dependency_overrides[main.get_doc_processor_dep] = absent
    try:
        reponse = TestClient(main.app).post(
            "/documents/upload",
            files={"file": ("a.txt", b"x")},
            headers={"Authorization": f"Bearer {main.settings.API_TOKEN}"},
        )
    finally:
        main.app.dependency_overrides.clear()
    assert reponse.status_code == 503
    assert "tokenizer local absent" in reponse.json()["detail"]


def test_n08_identite_des_fichiers_d_un_repertoire(tmp_path):
    """Deux fichiers de même radical ne doivent pas se remplacer l'un l'autre."""
    from api.document_processor import _file_id_for

    assert _file_id_for(tmp_path / "a.txt") != _file_id_for(tmp_path / "a.md")
    assert _file_id_for(tmp_path / "a.txt") == _file_id_for(tmp_path / "a.txt")
    televerse = "d4501be4-2e1c-4eb6-be9f-77da8abfac84"
    assert _file_id_for(tmp_path / f"{televerse}.pdf") == televerse


def test_lan_whisper_sans_modele_local_ne_telecharge_rien(monkeypatch):
    import sys

    from api.document_components import WhisperTranscriber
    from api.protocols import TranscriptionUnavailableError

    whisper = MagicMock()
    monkeypatch.setitem(sys.modules, "whisper", whisper)
    monkeypatch.setitem(sys.modules, "torch", MagicMock())
    monkeypatch.delenv("WHISPER_MODEL_PATH", raising=False)
    with pytest.raises(TranscriptionUnavailableError):
        WhisperTranscriber().transcribe("a.mp3")
    whisper.load_model.assert_not_called()
