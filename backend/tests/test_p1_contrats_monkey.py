"""Monkey Testing Phase 2.5.1.5.1 — adversarial, graines fixes, hors ligne.

Données synthétiques et doubles uniquement : aucun serveur LLM, modèle Whisper,
tokenizer ni PostgreSQL réel.
"""

import asyncio
import io
import random
import sys
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from fastapi import HTTPException, UploadFile

from api import main
from api.llm_clients import LlamaCppClient, OllamaLLMClient
from api.protocols import (
    GenerationError,
    NoIndexableContentError,
    TranscriptionError,
    has_indexable_content,
)
from api.rag_engine import Generator
from tests.test_p1_contrats_ghost import (
    BaseMemoire,
    _client_llm,
    _indexer,
    _processeur,
    _whisper,
)

SEED = 25151
ALPHABET = "abcé à ç œ ß 日本 🚀 ()[]{}<>!&|'\"\\;,.-_/@?=%# \t\r\n\x00\x07\ufeff\u200b$"
BLANCS = " \t\r\n\x00\x07\ufeff\u200b\u00a0\u2028"


def _chaine(alea, alphabet=ALPHABET, longueur=60):
    return "".join(alea.choice(alphabet) for _ in range(alea.randint(0, longueur)))


# ── Génération ──────────────────────────────────────────────────────────────


def _json_aleatoire(alea, profondeur=0):
    feuilles = [None, True, 0, -1.5, "", "  ", "ok", _chaine(alea)]
    if profondeur > 2 or alea.random() < 0.4:
        return alea.choice(feuilles)
    if alea.random() < 0.5:
        return [_json_aleatoire(alea, profondeur + 1) for _ in range(alea.randint(0, 3))]
    cles = ["choices", "message", "content", "response", "x"]
    return {alea.choice(cles): _json_aleatoire(alea, profondeur + 1) for _ in range(3)}


@pytest.mark.parametrize("classe", [LlamaCppClient, OllamaLLMClient])
async def test_enveloppes_aleatoires_texte_utile_ou_erreur_typee(classe):
    alea = random.Random(SEED)
    for _ in range(1000):
        client = _client_llm(classe, charge=_json_aleatoire(alea))
        try:
            texte = await client.generate("q", "s")
        except GenerationError:
            continue
        assert isinstance(texte, str) and texte.strip()


@pytest.mark.parametrize("code", [400, 401, 404, 408, 429, 500, 502, 503, 504])
async def test_statuts_http_tous_typés(code):
    requete = MagicMock()
    erreur = httpx.HTTPStatusError(
        "statut", request=requete, response=MagicMock(status_code=code)
    )
    client = _client_llm(LlamaCppClient, leve=erreur)
    with pytest.raises(GenerationError):
        await client.generate("q", "s")


async def test_erreurs_repetees_puis_retour_du_service():
    bonne = MagicMock()
    bonne.json.return_value = {"choices": [{"message": {"content": "de retour"}}]}
    pannes = [httpx.RemoteProtocolError("coupé")] + [httpx.ConnectError("arrêté")] * 200
    client = LlamaCppClient("http://127.0.0.1:9", "m", {})
    client._client = MagicMock(post=AsyncMock(side_effect=[*pannes, bonne]))
    for _ in pannes:
        with pytest.raises(GenerationError):
            await Generator(client).generate("q", "ctx")
    assert await Generator(client).generate("q", "ctx") == "de retour"


async def test_annulation_non_convertie_en_erreur():
    client = _client_llm(LlamaCppClient, leve=asyncio.CancelledError())
    with pytest.raises(asyncio.CancelledError):
        await client.generate("q", "s")


# ── Upload et fichiers ──────────────────────────────────────────────────────

NOMS = [
    "a.txt", "A.TXT", "é 🚀.md", "../../etc/passwd.txt", "..\\..\\win.txt", "/abs/olu.txt",
    "nom;rm -rf $HOME.txt", "a%2F..%2Fb.txt", "x" * 300 + ".txt", "nul\x00.txt",
    "a.txt.exe", ".txt", "sansextension", "", "script.sh", "a.pdf.txt",
]
CONTENUS = [b"", b"   ", b"\xef\xbb\xbf", b"contenu", b"\xff\xfe\x00binaire", b"x" * 100_000]


async def test_uploads_aleatoires_invariant_fichiers_et_index(tmp_path):
    """Après chaque tentative : un fichier par succès, rien d'autre."""
    alea = random.Random(SEED)
    racine = tmp_path / "uploads"
    voisin = tmp_path / "voisin.txt"
    voisin.write_text("intact")
    proc = _processeur(racine)
    (racine / "preexistant.txt").write_text("intact")
    base = BaseMemoire()
    attendus = {"preexistant.txt"}
    succes = 0
    for _ in range(600):
        base.panne_insertion = ConnectionError("pg") if alea.random() < 0.2 else None
        fichier = UploadFile(
            file=io.BytesIO(alea.choice(CONTENUS)), filename=alea.choice(NOMS)
        )
        try:
            reponse = await main.upload_document(
                file=fichier, rag=_indexer(base), proc=proc, _=None
            )
        except HTTPException as exc:
            assert exc.status_code in (400, 422, 500)
        else:
            succes += 1
            ecrites = [ligne for ligne in base.lignes if ligne[0] == reponse["file_id"]]
            assert reponse["status"] == "indexed"
            assert reponse["chunks_created"] == len(ecrites) >= 1
            attendus.add(next(racine.glob(f"{reponse['file_id']}.*")).name)
        assert {p.name for p in racine.iterdir()} == attendus
    assert succes > 50
    assert voisin.read_text() == "intact"
    assert sorted(p.name for p in tmp_path.iterdir()) == ["uploads", "voisin.txt"]


async def test_uploads_concurrents_de_meme_nom(tmp_path):
    base = BaseMemoire()
    proc = _processeur(tmp_path)

    async def un(i):
        fichier = UploadFile(file=io.BytesIO(f"doc {i}".encode()), filename="meme.txt")
        indexer = _indexer(base)
        if i % 2:
            indexer = MagicMock(index_chunks=AsyncMock(side_effect=RuntimeError("panne")))
        try:
            await main.upload_document(file=fichier, rag=indexer, proc=proc, _=None)
        except HTTPException:
            return False
        return True

    resultats = await asyncio.gather(*(un(i) for i in range(100)))
    assert sum(resultats) == 50
    assert sorted(p.read_bytes() for p in tmp_path.iterdir()) == sorted(
        f"doc {i}".encode() for i in range(0, 100, 2)
    )


async def test_fichier_volumineux_sous_et_au_dessus_du_plafond(tmp_path):
    proc = _processeur(tmp_path)
    proc._max_upload_bytes = 20 * 1024 * 1024
    gros = UploadFile(file=io.BytesIO(b"a" * proc._max_upload_bytes), filename="g.txt")
    base = BaseMemoire()
    await main.upload_document(file=gros, rag=_indexer(base), proc=proc, _=None)
    trop = UploadFile(file=io.BytesIO(b"a" * (proc._max_upload_bytes + 1)), filename="t.txt")
    with pytest.raises(HTTPException) as info:
        await main.upload_document(file=trop, rag=_indexer(base), proc=proc, _=None)
    assert info.value.status_code == 413
    assert len(list(tmp_path.iterdir())) == 1


# ── Transcription ───────────────────────────────────────────────────────────


def test_contenu_indexable_coherent_avec_les_blancs():
    alea = random.Random(SEED)
    for _ in range(2000):
        assert not has_indexable_content(_chaine(alea, BLANCS))
        assert has_indexable_content(_chaine(alea, BLANCS) + "é" + _chaine(alea, BLANCS))


async def test_resultats_de_transcription_aleatoires(tmp_path, monkeypatch):
    alea = random.Random(SEED)
    fichier = tmp_path / "a.mp3"
    fichier.write_bytes(b"audio")
    proc = _processeur(tmp_path)
    for _ in range(300):
        texte = alea.choice(
            [None, 3, b"x", "", _chaine(alea, BLANCS), "Échec : " + _chaine(alea), _chaine(alea)]
        )
        _whisper(monkeypatch, tmp_path, resultat={"text": texte})
        try:
            chunks = await proc.process_document(str(fichier), "a.mp3")
        except TranscriptionError:
            assert not isinstance(texte, str)
            continue
        attendu = [texte] if has_indexable_content(texte) else []
        assert [c["text"] for c in chunks] == attendu


async def test_modele_absent_cent_fois_de_suite(tmp_path, monkeypatch):
    (tmp_path / "a.mp4").write_bytes(b"video")
    monkeypatch.setitem(sys.modules, "torch", MagicMock())
    monkeypatch.setitem(sys.modules, "whisper", None)
    base = BaseMemoire()
    proc = _processeur(tmp_path)
    for _ in range(100):
        stats = await proc.index_directory(str(tmp_path), _indexer(base))
        assert (stats["processed"], stats["failed"]) == (0, 1)
    assert base.lignes == []


# ── Réindexation ────────────────────────────────────────────────────────────


async def test_sequences_aleatoires_contre_un_modele():
    alea = random.Random(SEED)
    base = BaseMemoire()
    indexer = _indexer(base)
    modele: dict[str, list[str]] = {}
    for i in range(1500):
        doc = f"doc{alea.randint(0, 4)}"
        action = alea.choice(["remplacer", "vide", "blanc", "panne", "supprimer", "repeter"])
        base.panne_insertion = None
        if action in ("remplacer", "repeter"):
            textes = modele.get(doc) if action == "repeter" else None
            textes = textes or [f"v{i}-{n}" for n in range(alea.randint(1, 4))]
            chunks = [{"text": t} for t in textes]
            assert await indexer.index_chunks(chunks, doc, doc) == len(textes)
            modele[doc] = textes
        elif action in ("vide", "blanc"):
            chunks = [] if action == "vide" else [{"text": _chaine(alea, BLANCS)}]
            with pytest.raises(NoIndexableContentError):
                await indexer.index_chunks(chunks, doc, doc)
        elif action == "panne":
            base.panne_insertion = RuntimeError("transaction")
            with pytest.raises(RuntimeError):
                await indexer.index_chunks([{"text": "perdu"}], doc, doc)
        else:
            await base.fetch("DELETE", doc)
            modele.pop(doc, None)
        observe: dict[str, list[str]] = {}
        for ligne in base.lignes:
            observe.setdefault(ligne[0], []).append(ligne[3])
        assert observe == modele
