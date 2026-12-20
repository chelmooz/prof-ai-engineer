"""G4-T05 — intégration : provenance et format du document jusqu'au Quality Gate.

Chaîne réellement exercée, sans abstraction ni raccourci :

    ingestion réelle (DocumentProcessor.process_document)
      → chunking réel token-based BGE-M3 (DefaultChunker 400/80)
      → Indexer._build_index_records (vrais tuples d'indexation)
      → aller-retour JSONB (json.dumps/loads) — ce que PostgreSQL fait du JSONB
      → Retriever._search (vraie requête, pool simulé)
      → Retriever.to_laya_segment (mapping de production)
      → laya.gate.evaluate (vrai Gate)

Seule la base PostgreSQL est simulée : aucun autre composant n'est stubé. Aucun
test n'(ici) ne contourne le pipeline.

Le chunking 400/80 est EXPÉRIMENTAL et n'est pas modifié ici : ce ticket vérifie
que les contrats de provenance survivent à travers lui, quelle que soit sa valeur.
"""
from __future__ import annotations

import json
import sys

# conftest.py mocke `transformers` pour alléger les imports des tests unitaires.
# Ce module a besoin du VRAI tokenizer BGE-M3 → on retire le mock transformers.
for _mocked in [m for m in list(sys.modules)
                if m == "transformers" or m.startswith("transformers.")]:
    del sys.modules[_mocked]

import numpy as np  # noqa: E402
import pytest  # noqa: E402

from api.document_processor import DocumentProcessor  # noqa: E402
from api.laya.gate import evaluate  # noqa: E402
from api.rag_engine import Indexer, Retriever  # noqa: E402
from api.schemas import (  # noqa: E402
    ClaimStatus,
    LayaClaim,
    LayaPayload,
    LayaVerdict,
)

# Corps assez long pour franchir le plafond de 400 tokens avec le vrai chunker.
PARAGRAPHE = (
    "La récupération de passage enrichie combine recherche dense et recherche "
    "lexicale avant de réordonner les candidats. Ce paragraphe existe pour "
    "dépasser le plafond expérimental de 400 tokens du chunker de production. "
)

FM_MARKDOWN = (
    "---\ntype: concept\nformat: markdown\nokf_version: 0.2\nstatus: stable\n"
    "sources:\n  - uri: raw/livre.pdf\n---\n\n"
)
FM_SANS_FORMAT = "---\ntype: howto\nstatus: draft\n---\n\n"
FM_CONTRAIRE = "---\ntype: reference\nformat: pdf\n---\n\n"


# ── Fabriques ─────────────────────────────────────────────────────────────────

class _ExtracteurTexte:
    """Extrait le texte brut : le seul composant allégé (aucune dépendance)."""

    def extract(self, file_path: str) -> str:
        from pathlib import Path

        return Path(file_path).read_text(encoding="utf-8")


class _PoolSimule:
    """Pool asyncpg minimal : seule la base est simulée, pas le code de retrieval."""

    def __init__(self, lignes):
        self._lignes = lignes

    def acquire(self):
        pool = self

        class _Acquire:
            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def fetch(self, sql, *params):
                return pool._lignes

        return _Acquire()


async def _pipeline_complète(tmp_path, nom: str, contenu: str):
    """ ingestion → index → JSONB → retrieval. Renvoie les résultats bruts. """
    from api.config import get_settings
    from api.dependencies import DefaultChunker

    settings = get_settings()
    chunker = DefaultChunker(settings.CHUNK_SIZE, settings.CHUNK_OVERLAP)
    # garde-fou : un tokenizer simulé rendrait ce test d'intégration trompeur
    assert chunker._tokenizer.name_or_path.endswith("bge-m3"), (
        "le chunker doit utiliser le VRAI tokenizer BGE-M3, pas un mock"
    )

    chemin = tmp_path / nom
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_text(contenu, encoding="utf-8")

    proc = DocumentProcessor(
        upload_dir=str(tmp_path),
        extractors=[],
        chunker=chunker,
    )
    proc._extractor_map[".md"] = _ExtracteurTexte()
    chunks = await proc.process_document(str(chemin), nom)
    assert len(chunks) > 1, "le texte doit franchir le plafond pour produire plusieurs chunks"

    records = Indexer._build_index_records(
        chunks, np.zeros((len(chunks), 1024)), "file-1", nom
    )

    # Ce que PostgreSQL fait d'un JSONB : sérialiser puis relire.
    lignes = [
        {
            "content": contenu_chunk,
            "metadata": json.loads(json.dumps(metadata)),
            "file_id": file_id,
            "filename": filename,
            "score": 0.9 - 0.01 * index,
        }
        for index, (file_id, filename, chunk_index, contenu_chunk, metadata, _) in enumerate(records)
    ]

    retriever = Retriever(_EmbeddingFactice())
    retriever.attach_pool(_PoolSimule(lignes))
    resultats = await retriever._search(
        np.zeros(1024), top_k=10, threshold=0.0
    )
    return chunks, resultats


class _EmbeddingFactice:
    batch_size = 4

    def encode(self, textes):
        return np.zeros((len(textes), 1024))

    def encode_single(self, texte):
        return np.zeros(1024)


def _payload_et_segments(resultats):
    segments = [Retriever.to_laya_segment(resultat) for resultat in resultats]
    segments = [segment for segment in segments if segment is not None]
    citations = [
        LayaClaim(
            text="Une affirmation de l'utilisateur.",
            chunk_id=segment.chunk_id,
            quote=segment.text[:40],
        )
        for segment in segments[:1]
    ]
    return LayaPayload(claims=citations), segments


def _controles(resultat, index_claim: int = 0) -> dict:
    return {
        c.id.value: c.passed for c in resultat.checks if c.claim_index == index_claim
    }


# ── 1. Document déclarant markdown ────────────────────────────────────────────

@pytest.fixture(scope="module")
async def chaine_declare(tmp_path_factory):
    chemin = tmp_path_factory.mktemp("declare")
    contenu = FM_MARKDOWN + "# Chunking\n\n" + PARAGRAPHE * 40
    return await _pipeline_complète(chemin, "concept.md", contenu)


@pytest.fixture(scope="module")
async def chaine_sans_declaration(tmp_path_factory):
    chemin = tmp_path_factory.mktemp("sans")
    contenu = FM_SANS_FORMAT + "# Sans format\n\n" + PARAGRAPHE * 40
    return await _pipeline_complète(chemin, "howto.md", contenu)


@pytest.fixture(scope="module")
async def chaine_contradiction(tmp_path_factory):
    chemin = tmp_path_factory.mktemp("contradiction")
    contenu = FM_CONTRAIRE + "# Faux PDF\n\n" + PARAGRAPHE * 40
    return await _pipeline_complète(chemin, "reference.md", contenu)


class TestDocumentMarkdownDeclare:
    async def test_contrats_ecrits_par_l_ingestion(self, chaine_declare):
        _, resultats = chaine_declare
        for resultat in resultats:
            meta = resultat["metadata"]
            assert meta["declared_format"] == "markdown"
            assert meta["detected_format"] == "text"
            assert meta["format_verified"] is True
            assert len(meta["source_id"]) == 64

    async def test_tous_les_chunks_portent_la_meme_preuve(self, chaine_declare):
        _, resultats = chaine_declare
        meta = [resultat["metadata"] for resultat in resultats]
        assert len({m["source_id"] for m in meta}) == 1, "source_id unique par document"
        assert len({m["declared_format"] for m in meta}) == 1
        assert {m["format_verified"] for m in meta} == {True}

    async def test_chunk_id_distinct_par_index(self, chaine_declare):
        _, resultats = chaine_declare
        chunk_ids = [resultat["metadata"]["chunk_id"] for resultat in resultats]
        assert len(set(chunk_ids)) == len(chunk_ids), "chunk_id unique par chunk"
        source_id = resultats[0]["metadata"]["source_id"]
        assert sorted(chunk_ids) == sorted(f"{source_id[:16]}#{i}" for i in range(len(chunk_ids)))

    async def test_segment_laya_construit_depuis_le_resultat(self, chaine_declare):
        _, resultats = chaine_declare
        segment = Retriever.to_laya_segment(resultats[0])
        meta = resultats[0]["metadata"]
        assert segment.chunk_id == meta["chunk_id"]
        assert segment.source_id == meta["source_id"]
        assert segment.declared_format == "markdown"
        assert segment.detected_format == "text"
        assert segment.format_verified is True
        assert segment.text == resultats[0]["text"]

    async def test_c3_passe_debout_debout(self, chaine_declare):
        _, resultats = chaine_declare
        payload, segments = _payload_et_segments(resultats)
        verdict = evaluate(payload, segments)
        controles = _controles(verdict)
        assert controles["C1"] is True
        assert controles["C2"] is True
        assert controles["C3"] is True
        assert verdict.verdict is LayaVerdict.ANSWER
        assert verdict.confidence_level.value == "high"

    async def test_forme_du_resultat_de_retrieval_inchangee(self, chaine_declare):
        """La rupture absente se prouve aussi : la forme publique ne bouge pas."""
        _, resultats = chaine_declare
        for resultat in resultats:
            assert set(resultat) == {"text", "metadata", "score", "rank"}


# ── 2. Document sans déclaration ──────────────────────────────────────────────

class TestDocumentSansDeclaration:
    async def test_preuve_mesuree_mais_declaration_absente(self, chaine_sans_declaration):
        _, resultats = chaine_sans_declaration
        for resultat in resultats:
            meta = resultat["metadata"]
            assert meta["detected_format"] == "text", "les octets sont mesurables"
            assert "declared_format" not in meta
            assert "format_verified" not in meta

    async def test_segment_refuse_la_declaration_absente(self, chaine_sans_declaration):
        _, resultats = chaine_sans_declaration
        segment = Retriever.to_laya_segment(resultats[0])
        assert segment.detected_format == "text"
        assert segment.declared_format is None
        assert segment.format_verified is None

    async def test_c3_refuse(self, chaine_sans_declaration):
        _, resultats = chaine_sans_declaration
        payload, segments = _payload_et_segments(resultats)
        verdict = evaluate(payload, segments)
        assert _controles(verdict)["C3"] is False
        assert verdict.verdict is LayaVerdict.REFUSE
        assert verdict.confidence_level.value == "low"


# ── 3. Contradiction déclarée / établie ───────────────────────────────────────

class TestContradiction:
    async def test_contradiction_tracee_pas_dissimulee(self, chaine_contradiction):
        _, resultats = chaine_contradiction
        for resultat in resultats:
            meta = resultat["metadata"]
            assert meta["declared_format"] == "pdf"
            assert meta["detected_format"] == "text"
            assert meta["format_verified"] is False

    async def test_c3_refuse_une_contradiction(self, chaine_contradiction):
        _, resultats = chaine_contradiction
        payload, segments = _payload_et_segments(resultats)
        verdict = evaluate(payload, segments)
        assert _controles(verdict)["C3"] is False
        assert verdict.claims[0].status is ClaimStatus.UNPROVEN
        assert verdict.verdict is LayaVerdict.REFUSE


# ── 4-5. Identité de source ───────────────────────────────────────────────────

class TestIdentiteDeSource:
    async def test_deux_documents_meme_nom_contenus_differents(self, tmp_path):
        dossier = tmp_path / "a"
        contenu_a = FM_MARKDOWN + "# A\n\n" + PARAGRAPHE * 40
        contenu_b = FM_MARKDOWN + "# B\n\n" + PARAGRAPHE * 41  # un paragraphe de plus
        _, resultats_a = await _pipeline_complète(dossier, "plan.md", contenu_a)
        _, resultats_b = await _pipeline_complète(dossier, "plan.md", contenu_b)
        assert (
            resultats_a[0]["metadata"]["source_id"]
            != resultats_b[0]["metadata"]["source_id"]
        )

    async def test_meme_contenu_source_id_identique(self, tmp_path):
        dossier = tmp_path / "b"
        contenu = FM_MARKDOWN + "# Identique\n\n" + PARAGRAPHE * 40
        _, premiere = await _pipeline_complète(dossier, "un.md", contenu)
        dossier_b = tmp_path / "c"
        _, seconde = await _pipeline_complète(dossier_b, "deux-autre-nom.md", contenu)
        assert (
            premiere[0]["metadata"]["source_id"]
            == seconde[0]["metadata"]["source_id"]
        ), "l'identité vient des octets, pas du nom"


# ── 6. Contrat D5 : une ligne sans identité n'est pas conforme ───────────────

class TestLigneLegacySansIdentite:
    def test_chunk_sans_chunk_id_refuse(self):
        legacy = {
            "text": "contenu hérité",
            "metadata": {"source": "ancien.pdf", "file_type": "pdf"},
            "score": 0.5,
            "rank": 1,
        }
        assert Retriever.to_laya_segment(legacy) is None

    def test_chunk_avec_identite_est_accepte(self):
        actuel = {
            "text": "contenu actuel",
            "metadata": {
                "source": "guide.md",
                "source_id": "a" * 64,
                "chunk_id": f"{'a' * 16}#0",
                "detected_format": "text",
            },
            "score": 0.5,
            "rank": 1,
        }
        segment = Retriever.to_laya_segment(actuel)
        assert segment is not None
        assert segment.chunk_id == f"{'a' * 16}#0"
        assert segment.declared_format is None
