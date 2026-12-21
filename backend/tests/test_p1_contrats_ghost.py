"""Ghost TDD Phase 2.5.1.5.1 — contrats d'ingestion et de génération (P1-01 à P1-05).

Écrit AVANT correction : les classes d'erreur sont résolues par nom, afin qu'un
rouge soit un échec de comportement et non une erreur d'import.
Aucun modèle, serveur LLM, tokenizer ni PostgreSQL réel n'est requis.
"""

import asyncio
import copy
import io
import sys
from contextlib import asynccontextmanager
from unittest.mock import AsyncMock, MagicMock

import httpx
import numpy as np
import pytest
from fastapi import HTTPException, UploadFile

from api import main, protocols
from api.document_components import (
    AudioVideoExtractor,
    DocxExtractor,
    TextExtractor,
    WhisperTranscriber,
)
from api.document_processor import DocumentProcessor, _file_id_for
from api.llm_clients import LlamaCppClient, OllamaLLMClient
from api.rag_engine import Generator, Indexer
from api.schemas import ChatRequest, LayaPayload


def _erreur(nom: str) -> type[BaseException]:
    class _AbsenteError(Exception):
        pass

    return getattr(protocols, nom, _AbsenteError)


# ── Doubles ─────────────────────────────────────────────────────────────────


class Chunker:
    """Un chunk par document non blanc : déterministe, sans tokenizer."""

    def chunk(self, text, source, file_type):
        if not text.strip():
            return []
        return [{"text": text, "metadata": {"source": source}}]


class Embeddings:
    def encode(self, texts):
        return np.ones((len(texts), 1024), dtype=np.float32)


class BaseMemoire:
    """Pool factice avec transaction annulable, pour observer les lignes écrites."""

    def __init__(self):
        self.lignes: list[tuple] = []
        self.panne_insertion: BaseException | None = None

    @asynccontextmanager
    async def acquire(self):
        yield self

    @asynccontextmanager
    async def transaction(self):
        avant = copy.deepcopy(self.lignes)
        try:
            yield
        except BaseException:
            self.lignes = avant
            raise

    async def execute(self, sql, *args):
        if sql.startswith("DELETE"):
            self.lignes = [ligne for ligne in self.lignes if ligne[0] != args[0]]

    async def executemany(self, sql, records):
        if self.panne_insertion:
            raise self.panne_insertion
        self.lignes.extend(records)

    async def fetch(self, sql, *args):
        supprimees = [ligne for ligne in self.lignes if ligne[0] == args[0]]
        await self.execute("DELETE", *args)
        return supprimees


def _indexer(base: BaseMemoire) -> Indexer:
    indexer = Indexer(Embeddings())
    indexer.attach_pool(base)
    return indexer


def _processeur(tmp_path, transcripteur=None, extracteurs=None) -> DocumentProcessor:
    extracteurs = extracteurs or [
        TextExtractor(),
        DocxExtractor(),
        AudioVideoExtractor(transcripteur or WhisperTranscriber()),
    ]
    return DocumentProcessor(
        upload_dir=str(tmp_path), extractors=extracteurs, chunker=Chunker()
    )


async def _televerser(proc, rag, nom: str, contenu: bytes):
    fichier = UploadFile(file=io.BytesIO(contenu), filename=nom)
    return await main.upload_document(file=fichier, rag=rag, proc=proc, _=None)


async def _televersement_refuse(proc, rag, nom, contenu) -> HTTPException:
    with pytest.raises(HTTPException) as info:
        await _televerser(proc, rag, nom, contenu)
    return info.value


def _code(exc: HTTPException) -> str | None:
    return exc.detail.get("code") if isinstance(exc.detail, dict) else None


def _whisper(monkeypatch, tmp_path, *, resultat=None, panne=None, audio_invalide=False):
    """Installe un faux module whisper et un faux fichier modèle local."""
    modele = tmp_path.parent / f"{tmp_path.name}-modele.pt"
    modele.write_bytes(b"x")
    monkeypatch.setenv("WHISPER_MODEL_PATH", str(modele))
    torch = MagicMock()
    torch.cuda.is_available.return_value = False
    whisper = MagicMock()
    if audio_invalide:
        whisper.load_audio.side_effect = RuntimeError("Failed to load audio")
    moteur = whisper.load_model.return_value
    if panne:
        moteur.transcribe.side_effect = panne
    else:
        moteur.transcribe.return_value = resultat
    monkeypatch.setitem(sys.modules, "torch", torch)
    monkeypatch.setitem(sys.modules, "whisper", whisper)


# ═══ P1-01 — une erreur de génération n'est jamais une réponse ═══════════════


def _client_llm(classe, *, leve=None, charge=None):
    client = classe("http://127.0.0.1:9", "modele", {})
    if leve:
        client._client = MagicMock(post=AsyncMock(side_effect=leve))
    else:
        reponse = MagicMock()
        reponse.json.return_value = charge
        client._client = MagicMock(post=AsyncMock(return_value=reponse))
    return client


PANNES = [
    (httpx.ReadTimeout("lent"), "GenerationTimeoutError"),
    (TimeoutError(), "GenerationTimeoutError"),
    (httpx.ConnectError("refusé"), "GenerationUnavailableError"),
    (httpx.RemoteProtocolError("arrêt en cours"), "GenerationUnavailableError"),
    (RuntimeError("inattendu"), "GenerationError"),
]


@pytest.mark.parametrize("classe", [LlamaCppClient, OllamaLLMClient])
@pytest.mark.parametrize("panne,attendu", PANNES)
async def test_p101_generate_leve_une_erreur_typee(classe, panne, attendu):
    with pytest.raises(_erreur(attendu)):
        await _client_llm(classe, leve=panne).generate("q", "s")


@pytest.mark.parametrize("panne,attendu", PANNES)
async def test_p101_generate_structured_distingue_les_pannes(panne, attendu):
    with pytest.raises(_erreur(attendu)):
        await _client_llm(LlamaCppClient, leve=panne).generate_structured("q", "s", {})


@pytest.mark.parametrize(
    "classe,charge",
    [
        (LlamaCppClient, {"choices": [{"message": {"content": ""}}]}),
        (LlamaCppClient, {"choices": [{"message": {"content": " \n "}}]}),
        (LlamaCppClient, {"choices": [{"message": {"content": None}}]}),
        (LlamaCppClient, {"choices": []}),
        (OllamaLLMClient, {}),
        (OllamaLLMClient, {"response": ""}),
    ],
)
async def test_p101_reponse_vide_ou_invalide_est_une_erreur(classe, charge):
    with pytest.raises(_erreur("InvalidGenerationResponseError")):
        await _client_llm(classe, charge=charge).generate("q", "s")


async def test_p101_reponse_valide_inchangee():
    client = _client_llm(
        LlamaCppClient, charge={"choices": [{"message": {"content": "Réponse."}}]}
    )
    assert await Generator(client).generate("q", "ctx") == "Réponse."


@pytest.mark.parametrize("vide", ["", "   ", None])
async def test_p101_generator_refuse_une_reponse_vide(vide):
    client = MagicMock(generate=AsyncMock(return_value=vide))
    with pytest.raises(_erreur("InvalidGenerationResponseError")):
        await Generator(client).generate("q", "ctx")


SEGMENT = {
    "text": "Le pare-feu filtre les paquets.",
    "metadata": {"source": "a.md", "chunk_id": "abc#0", "source_id": "a" * 64},
    "score": 0.9,
    "rank": 1,
}


async def _chat(monkeypatch, client_llm):
    persistance = AsyncMock()
    monkeypatch.setattr(main, "_persist_conversation", persistance)
    monkeypatch.setattr(main.settings, "AUTO_EVALUATE", False)
    rag = MagicMock()
    rag.retrieve = AsyncMock(return_value=[dict(SEGMENT)])
    rag.generate_claims = Generator(client_llm).generate_claims
    reponse = await main.chat(request=ChatRequest(query="pare-feu ?"), rag=rag, _=None)
    return reponse, persistance


@pytest.mark.parametrize(
    "panne,statut",
    [
        (httpx.ReadTimeout("lent"), 504),
        (httpx.ConnectError("refusé"), 503),
        (httpx.RemoteProtocolError("arrêt"), 503),
        (RuntimeError("secret interne"), 502),
    ],
)
async def test_p101_api_chat_ne_presente_pas_une_panne_comme_reponse(monkeypatch, panne, statut):
    with pytest.raises(HTTPException) as info:
        await _chat(monkeypatch, _client_llm(LlamaCppClient, leve=panne))
    assert info.value.status_code == statut
    assert "secret" not in str(info.value.detail)
    main._persist_conversation.assert_not_called()


async def test_p101_api_chat_reponse_fournisseur_vide(monkeypatch):
    client = _client_llm(LlamaCppClient, charge={"choices": [{"message": {"content": ""}}]})
    with pytest.raises(HTTPException) as info:
        await _chat(monkeypatch, client)
    assert info.value.status_code == 502


async def test_p101_api_chat_refus_explicite_du_modele_reste_200(monkeypatch):
    charge = LayaPayload(declined=True, claims=[]).model_dump_json()
    client = _client_llm(LlamaCppClient, charge={"choices": [{"message": {"content": charge}}]})
    reponse, _ = await _chat(monkeypatch, client)
    assert reponse.verdict.value == "refuse"


# ═══ P1-02 — aucun fichier orphelin ═════════════════════════════════════════


@pytest.mark.parametrize(
    "panne", [RuntimeError("embedding"), ConnectionError("pg"), OSError("disque")]
)
async def test_p102_echec_indexation_supprime_le_fichier(tmp_path, panne):
    etranger = tmp_path / "etranger.txt"
    etranger.write_text("ne pas toucher")
    rag = MagicMock(index_chunks=AsyncMock(side_effect=panne))
    erreur = await _televersement_refuse(_processeur(tmp_path), rag, "a.txt", b"contenu")
    assert erreur.status_code == 500
    assert list(tmp_path.iterdir()) == [etranger]


async def test_p102_echec_extraction_supprime_le_fichier(tmp_path):
    extracteur = MagicMock(supported_extensions={".txt"})
    extracteur.extract.side_effect = RuntimeError("extraction")
    proc = _processeur(tmp_path, extracteurs=[extracteur])
    await _televersement_refuse(proc, MagicMock(), "a.txt", b"contenu")
    assert list(tmp_path.iterdir()) == []


async def test_p102_annulation_pendant_indexation_supprime_le_fichier(tmp_path):
    rag = MagicMock(index_chunks=AsyncMock(side_effect=asyncio.CancelledError()))
    with pytest.raises(asyncio.CancelledError):
        await _televerser(_processeur(tmp_path), rag, "a.txt", b"contenu")
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("panne", [OSError("disque plein"), asyncio.CancelledError()])
async def test_p102_interruption_pendant_ecriture(tmp_path, panne):
    flux = MagicMock(filename="a.txt")
    flux.read = AsyncMock(side_effect=[b"debut", panne])
    with pytest.raises(type(panne)):
        await _processeur(tmp_path).save_file(flux, "identifiant")
    assert list(tmp_path.iterdir()) == []


async def test_p102_fichier_preexistant_ni_ecrase_ni_supprime(tmp_path):
    cible = tmp_path / "identifiant.txt"
    cible.write_bytes(b"d'un autre")
    fichier = UploadFile(file=io.BytesIO(b"nouveau"), filename="a.txt")
    with pytest.raises(FileExistsError):
        await _processeur(tmp_path).save_file(fichier, "identifiant")
    assert cible.read_bytes() == b"d'un autre"


async def test_p102_succes_conserve_le_fichier(tmp_path):
    base = BaseMemoire()
    reponse = await _televerser(_processeur(tmp_path), _indexer(base), "a.txt", b"contenu")
    assert [f.read_bytes() for f in tmp_path.iterdir()] == [b"contenu"]
    assert reponse["status"] == "indexed"
    assert reponse["chunks_created"] == len(base.lignes) == 1


# ═══ P1-03 — zéro chunk n'est jamais « indexed » ═════════════════════════════


@pytest.mark.parametrize("contenu", [b"", b"  \n\t ", b"\xef\xbb\xbf", b"\x00\x00"])
async def test_p103_document_vide(tmp_path, contenu):
    base = BaseMemoire()
    erreur = await _televersement_refuse(
        _processeur(tmp_path), _indexer(base), "vide.txt", contenu
    )
    assert (erreur.status_code, _code(erreur)) == (422, "no_indexable_content")
    assert base.lignes == []
    assert list(tmp_path.iterdir()) == []


async def test_p103_indexer_qui_n_ecrit_rien(tmp_path):
    rag = MagicMock(index_chunks=AsyncMock(return_value=0))
    erreur = await _televersement_refuse(_processeur(tmp_path), rag, "a.txt", b"contenu")
    assert _code(erreur) == "no_indexable_content"


async def test_p103_panne_d_extraction_distincte_du_vide(tmp_path, monkeypatch):
    docx = MagicMock()
    docx.Document.side_effect = ValueError("archive corrompue")
    monkeypatch.setitem(sys.modules, "docx", docx)
    erreur = await _televersement_refuse(
        _processeur(tmp_path), _indexer(BaseMemoire()), "a.docx", b"pas un docx"
    )
    assert (erreur.status_code, _code(erreur)) == (422, "extraction_failed")


async def test_p103_repertoire_un_fichier_vide_n_est_pas_un_succes(tmp_path):
    (tmp_path / "vide.txt").write_bytes(b"")
    (tmp_path / "plein.txt").write_text("contenu")
    base = BaseMemoire()
    stats = await _processeur(tmp_path).index_directory(str(tmp_path), _indexer(base))
    assert (stats["processed"], stats["failed"], stats["total_chunks"]) == (1, 1, 1)


# ═══ P1-04 — un échec de transcription n'est jamais un contenu ═══════════════


@pytest.mark.parametrize(
    "scenario,attendu",
    [
        ("whisper_absent", "TranscriptionUnavailableError"),
        ("modele_absent", "TranscriptionUnavailableError"),
        ("audio_invalide", "InvalidAudioError"),
        ("panne", "TranscriptionError"),
        ("resultat_invalide", "TranscriptionError"),
    ],
)
def test_p104_transcripteur_leve(tmp_path, monkeypatch, scenario, attendu):
    _whisper(
        monkeypatch,
        tmp_path,
        resultat={} if scenario == "resultat_invalide" else {"text": "x"},
        panne=RuntimeError("gpu") if scenario == "panne" else None,
        audio_invalide=scenario == "audio_invalide",
    )
    if scenario == "whisper_absent":
        monkeypatch.setitem(sys.modules, "whisper", None)
    if scenario == "modele_absent":
        monkeypatch.setenv("WHISPER_MODEL_PATH", "")
    with pytest.raises(_erreur(attendu)):
        WhisperTranscriber().transcribe("a.mp3")


@pytest.mark.parametrize("texte", ["", "   "])
async def test_p104_transcription_reussie_mais_vide(tmp_path, monkeypatch, texte):
    _whisper(monkeypatch, tmp_path, resultat={"text": texte})
    assert WhisperTranscriber().transcribe("a.mp3") == texte
    erreur = await _televersement_refuse(
        _processeur(tmp_path), _indexer(BaseMemoire()), "a.mp3", b"audio"
    )
    assert _code(erreur) == "no_indexable_content"


@pytest.mark.parametrize(
    "scenario,statut,code",
    [
        ("whisper_absent", 503, "transcription_unavailable"),
        ("audio_invalide", 422, "invalid_audio"),
        ("panne", 500, "transcription_failed"),
    ],
)
async def test_p104_echec_n_est_jamais_indexe(tmp_path, monkeypatch, scenario, statut, code):
    _whisper(
        monkeypatch,
        tmp_path,
        resultat={"text": "x"},
        panne=RuntimeError("gpu") if scenario == "panne" else None,
        audio_invalide=scenario == "audio_invalide",
    )
    if scenario == "whisper_absent":
        monkeypatch.setitem(sys.modules, "whisper", None)
    base = BaseMemoire()
    erreur = await _televersement_refuse(
        _processeur(tmp_path), _indexer(base), "a.mp3", b"audio"
    )
    assert base.lignes == []
    assert (erreur.status_code, _code(erreur)) == (statut, code)
    assert list(tmp_path.iterdir()) == []


async def test_p104_transcription_valide_indexee(tmp_path, monkeypatch):
    _whisper(monkeypatch, tmp_path, resultat={"text": "Le routage OSPF — « ça » marche 🚀"})
    base = BaseMemoire()
    await _televerser(_processeur(tmp_path), _indexer(base), "a.wav", b"audio")
    assert base.lignes[0][3] == "Le routage OSPF — « ça » marche 🚀"


# ═══ P1-05 — une réindexation sans contenu ne détruit rien ═══════════════════


async def _avec_ancien_index(fichier_id="doc"):
    base = BaseMemoire()
    await _indexer(base).index_chunks([{"text": "ancien"}], fichier_id, "a.txt")
    return base


@pytest.mark.parametrize("chunks", [[], [{"text": ""}], [{"text": " \n"}]])
async def test_p105_reindexation_vide_rejetee_explicitement(chunks):
    base = await _avec_ancien_index()
    with pytest.raises(_erreur("NoIndexableContentError")):
        await _indexer(base).index_chunks(chunks, "doc", "a.txt")
    assert [ligne[3] for ligne in base.lignes] == ["ancien"]


@pytest.mark.parametrize("scenario", ["extraction_vide", "transcription_echouee"])
async def test_p105_repertoire_preserve_l_ancien_index(tmp_path, monkeypatch, scenario):
    nom = "a.txt" if scenario == "extraction_vide" else "a.mp3"
    fichier = tmp_path / nom
    fichier.write_bytes(b"" if scenario == "extraction_vide" else b"audio")
    base = await _avec_ancien_index(_file_id_for(fichier))
    monkeypatch.setitem(sys.modules, "torch", MagicMock())
    monkeypatch.setitem(sys.modules, "whisper", None)
    stats = await _processeur(tmp_path).index_directory(str(tmp_path), _indexer(base))
    assert [ligne[3] for ligne in base.lignes] == ["ancien"]
    assert (stats["processed"], stats["failed"]) == (0, 1)
    assert fichier.exists()


async def test_p105_remplacement_reussi():
    base = await _avec_ancien_index()
    assert await _indexer(base).index_chunks([{"text": "neuf"}], "doc", "a.txt") == 1
    assert [ligne[3] for ligne in base.lignes] == ["neuf"]


async def test_p105_echec_transactionnel_preserve_l_ancien_index():
    base = await _avec_ancien_index()
    base.panne_insertion = ConnectionError("coupure")
    with pytest.raises(ConnectionError):
        await _indexer(base).index_chunks([{"text": "neuf"}], "doc", "a.txt")
    assert [ligne[3] for ligne in base.lignes] == ["ancien"]


async def test_p105_suppression_explicite(monkeypatch, tmp_path):
    base = await _avec_ancien_index()
    monkeypatch.setattr(main, "get_db", AsyncMock(return_value=base))
    monkeypatch.setattr(main.settings, "UPLOAD_DIR", str(tmp_path))
    reponse = await main.delete_document(file_id="doc", _=None)
    assert reponse["chunks_deleted"] == 1
    assert base.lignes == []
