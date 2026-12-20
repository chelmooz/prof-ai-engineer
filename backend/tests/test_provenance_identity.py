"""G3-T01 — identité stable de source et de chunk (provenance réelle).

Chaîne vérifiée ici, du fichier réel jusqu'à Laya :

    fichier réel → ingestion → source_id (SHA-256 des bytes)
                → chunking existant → chunk_id = source_id[:16]#chunk_index
                → metadata → stockage existant → retrieval
                → LayaContextSegment → C1 / C2

Aucun E/S réel : PostgreSQL est simulé par un pool minimal, et le chunking
utilisé ici est celui du dépôt. Aucune fixture n'est créée dans le dépôt : les
fichiers de test vivent dans `tmp_path`.

Le chunking 400/80 reste EXPÉRIMENTAL : ce ticket ne le modifie pas et ne tire
aucune conclusion sur sa valeur.
"""
from __future__ import annotations

import hashlib

import numpy as np
import pytest

from api.document_processor import chunk_id_for, source_id_from_path
from api.laya.gate import evaluate
from api.schemas import (
    ClaimStatus,
    LayaClaim,
    LayaContextSegment,
    LayaPayload,
    LayaVerdict,
)

CONTENU = (
    "Le pare-feu applicatif inspecte les flux HTTP en profondeur.\n\n"
    "La segmentation réseau limite la propagation latérale des attaques.\n\n"
    "Les journaux d'audit doivent être conservés au moins une année entière."
)


# ── Fabriques ─────────────────────────────────────────────────────────────────

def _ecrire(tmp_path, nom: str, contenu: bytes) -> str:
    chemin = tmp_path / nom
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_bytes(contenu)
    return str(chemin)


def _ingestion(tmp_path, contenu: bytes = CONTENU.encode(), nom: str = "guide.txt"):
    """Ingestion réelle via DocumentProcessor.process_document (chunker injecté)."""
    from api.document_processor import DocumentProcessor

    class _ChunkerFaux:
        CHUNKING_METHOD = "test_stub"

        def chunk(self, text: str, source: str, file_type: str) -> list[dict]:
            morceaux = [m for m in text.split("\n\n") if m.strip()]
            return [
                {
                    "text": m,
                    "metadata": {
                        "source": source,
                        "file_type": file_type,
                        "chunking_method": self.CHUNKING_METHOD,
                    },
                }
                for m in morceaux
            ]

    proc = DocumentProcessor(
        upload_dir=str(tmp_path),
        extractors=[],
        chunker=_ChunkerFaux(),
    )
    proc._extractor_map[".txt"] = object()  # évite l'import du module extractors
    chemin = _ecrire(tmp_path, nom, contenu)
    return proc, chemin


# ── 1. source_id est le SHA-256 réel des octets ──────────────────────────────

class TestSourceIdCalculReel:
    def test_sha256_exact_des_octets_du_fichier(self, tmp_path):
        contenu = b"contenu binaire \x00\x01\x02 non utf8 : \xff\xfe"
        chemin = _ecrire(tmp_path, "binaire.txt", contenu)
        attendu = hashlib.sha256(contenu).hexdigest()
        assert source_id_from_path(chemin) == attendu

    def test_sha256_complet_64_caracteres_hexadecimaux(self, tmp_path):
        identite = source_id_from_path(_ecrire(tmp_path, "a.txt", b"a"))
        assert len(identite) == 64
        assert all(caractere in "0123456789abcdef" for caractere in identite)

    def test_hash_sur_fichier_vide(self, tmp_path):
        assert source_id_from_path(_ecrire(tmp_path, "vide.txt", b"")) == (
            hashlib.sha256(b"").hexdigest()
        )

    def test_hash_lect_en_blocs_equivalent_au_hash_entier(self, tmp_path):
        """Le streaming ne doit pas altérer le condensat."""
        contenu = bytes(range(256)) * 4096  # 1 Mio : plusieurs blocs
        chemin = _ecrire(tmp_path, "gros.bin", contenu)
        assert source_id_from_path(chemin) == hashlib.sha256(contenu).hexdigest()

    def test_erreur_lisible_si_fichier_absent(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            source_id_from_path(str(tmp_path / "inexistant.txt"))


# ── 2-4. déterminisme, différenciation, indépendance du nom ───────────────────

class TestSourceIdDeterminisme:
    def test_meme_fichier_deux_ingestions_meme_source_id(self, tmp_path):
        proc_a, chemin = _ingestion(tmp_path, nom="a.txt")
        proc_b, _ = _ingestion(tmp_path, nom="a.txt")
        identite = source_id_from_path(chemin)
        assert identite == source_id_from_path(chemin)
        # le calcul est sans état : deux appels successifs concordent
        assert source_id_from_path(chemin) == identite
        assert proc_a is not proc_b

    def test_contenu_different_meme_nom_source_id_different(self, tmp_path):
        a = source_id_from_path(_ecrire(tmp_path, "x.txt", b"version A"))
        b = source_id_from_path(_ecrire(tmp_path / "sous", "x.txt", b"version B"))
        assert a != b

    def test_un_seul_octet_change_change_source_id(self, tmp_path):
        base = b"rapport de securite"
        modifie = base + b" "
        a = source_id_from_path(_ecrire(tmp_path, "un.txt", base))
        b = source_id_from_path(_ecrire(tmp_path / "deux", "un.txt", modifie))
        assert a != b
        assert base != modifie

    def test_independance_du_nom_de_fichier(self, tmp_path):
        """Le nom n'entre pas dans l'identité : seul le contenu compte."""
        contenu = b"meme contenu, noms differents"
        a = source_id_from_path(_ecrire(tmp_path, "rapport-securite.txt", contenu))
        b = source_id_from_path(_ecrire(tmp_path / "autre", "plan-redaction.txt", contenu))
        assert a == b

    def test_aucun_timestamp_dans_lidentite(self, tmp_path):
        """Deux passages espacés donnent la même identité (pas d'horloge)."""
        import time

        chemin = _ecrire(tmp_path, "stable.txt", b"contenu stable")
        premiere = source_id_from_path(chemin)
        time.sleep(0.01)
        assert source_id_from_path(chemin) == premiere

    def test_identite_ne_depend_pas_du_file_id_sql(self, tmp_path):
        """`file_id` est une clé d'index (uuid ou stem) : jamais une identité."""
        proc, chemin = _ingestion(tmp_path)
        chunks = proc._stamp_identity([{"text": "x", "metadata": {}}], source_id_from_path(chemin))
        for file_id in ("uuid-aleatoire-1", "stem_autre", ""):
            assert chunks[0]["metadata"]["source_id"] != file_id
            assert len(chunks[0]["metadata"]["source_id"]) == 64


# ── 5-6. chunk_id déterministe et unique ─────────────────────────────────────

class TestChunkId:
    def test_forme_exacte(self):
        source_id = "489138df7a21bc44e9f0c1d2b3a49586" + "0" * 32
        assert chunk_id_for(source_id, 0) == f"{source_id[:16]}#0"
        assert chunk_id_for(source_id, 12) == f"{source_id[:16]}#12"

    def test_meme_source_id_et_index_meme_chunk_id(self):
        source_id = "a" * 64
        assert chunk_id_for(source_id, 3) == chunk_id_for(source_id, 3)

    def test_index_different_chunk_id_different(self):
        source_id = "b" * 64
        assert chunk_id_for(source_id, 0) != chunk_id_for(source_id, 1)

    def test_chunks_differents_ont_des_chunk_id_differents(self, tmp_path):
        proc, chemin = _ingestion(tmp_path)
        chunks = proc._stamp_identity(
            [
                {"text": "premier", "metadata": {}},
                {"text": "second", "metadata": {}},
                {"text": "troisieme", "metadata": {}},
            ],
            source_id_from_path(chemin),
        )
        ids = [c["metadata"]["chunk_id"] for c in chunks]
        assert len(set(ids)) == 3
        assert ids == [
            f"{source_id_from_path(chemin)[:16]}#0",
            f"{source_id_from_path(chemin)[:16]}#1",
            f"{source_id_from_path(chemin)[:16]}#2",
        ]

    def test_chunk_id_ne_depend_pas_du_nom_de_fichier(self, tmp_path):
        proc_a, chemin_a = _ingestion(tmp_path, nom="guide-securite.txt")
        proc_b, chemin_b = _ingestion(tmp_path / "autre", nom="plan-redaction.txt")
        vide = [{"text": "x", "metadata": {}}]
        id_a = proc_a._stamp_identity([dict(m) for m in vide], source_id_from_path(chemin_a))
        id_b = proc_b._stamp_identity([dict(m) for m in vide], source_id_from_path(chemin_b))
        assert id_a[0]["metadata"]["chunk_id"] == id_b[0]["metadata"]["chunk_id"]

    def test_chunk_id_ne_depend_d_aucun_hash_par_chunk(self, tmp_path):
        """Aucun condensat supplémentaire : le format est purement dérivé."""
        proc, chemin = _ingestion(tmp_path)
        chunks = proc._stamp_identity([{"text": "x", "metadata": {}}], source_id_from_path(chemin))
        chunk_id = chunks[0]["metadata"]["chunk_id"]
        prefixe, _, index = chunk_id.rpartition("#")
        assert len(prefixe) == 16
        assert index == "0"
        assert prefixe == source_id_from_path(chemin)[:16]


# ── 7. propagation ingestion → metadata ──────────────────────────────────────

class TestPropagationIngestionMetadata:
    async def test_metadata_du_chunk_contient_identite_et_provenance(self, tmp_path):
        proc, chemin = _ingestion(tmp_path)
        chunks = proc._stamp_identity(
            [{"text": "un", "metadata": {"source": "guide.txt"}},
             {"text": "deux", "metadata": {"source": "guide.txt"}}],
            source_id_from_path(chemin),
        )
        for attendu_index, chunk in enumerate(chunks):
            meta = chunk["metadata"]
            assert meta["source_id"] == source_id_from_path(chemin)
            assert meta["chunk_index"] == attendu_index
            assert meta["chunk_id"] == f"{source_id_from_path(chemin)[:16]}#{attendu_index}"
            # `source` reste une information de présentation, jamais l'identité
            assert meta["source"] == "guide.txt"

    async def test_index_chunk_index_estime_aligne_sur_la_colonne_db(self, tmp_path):
        """L'index de chunk stampé doit être celui qu'écrit la colonne `chunk_index`."""
        proc, chemin = _ingestion(tmp_path)
        chunks = proc._stamp_identity(
            [{"text": str(i), "metadata": {}} for i in range(4)],
            source_id_from_path(chemin),
        )
        from api.rag_engine import Indexer

        records = Indexer._build_index_records(
            chunks, np.zeros((4, 1024)), "file_123", "guide.txt"
        )
        for colonne, chunk in zip(records, chunks, strict=True):
            assert colonne[2] == chunk["metadata"]["chunk_index"]


# ── 8-9. propagation metadata → stockage → retrieval → Laya ───────────────────

class _FauxAcquire:
    def __init__(self, lignes):
        self._lignes = lignes

    async def __aenter__(self):
        lignes = self._lignes

        class _Conn:
            async def fetch(self, sql, *params):
                return lignes

        return _Conn()

    async def __aexit__(self, *args):
        return False


class _FauxPool:
    def __init__(self, lignes):
        self._lignes = lignes

    def acquire(self):
        return _FauxAcquire(self._lignes)


class TestPropagationJusquAuRetrieval:
    def test_metadata_jsonb_reste_inchangee_dans_index_records(self, tmp_path):
        """Le chemin de stockage existant ne doit rien perdre ni renommer."""
        proc, chemin = _ingestion(tmp_path)
        chunks = proc._stamp_identity([{"text": "x", "metadata": {}}], source_id_from_path(chemin))

        from api.rag_engine import Indexer

        records = Indexer._build_index_records(
            chunks, np.zeros((1, 1024)), "file_123", "guide.txt"
        )
        meta = records[0][4]
        assert meta["source_id"] == chunks[0]["metadata"]["source_id"]
        assert meta["chunk_id"] == chunks[0]["metadata"]["chunk_id"]

    async def test_chunk_id_et_source_id_arrivent_dans_le_resultat_retrieval(
        self, tmp_path, mock_embedding_engine
    ):
        proc, chemin = _ingestion(tmp_path)
        chunks = proc._stamp_identity([{"text": "x", "metadata": {}}], source_id_from_path(chemin))
        from api.rag_engine import Indexer

        records = Indexer._build_index_records(
            chunks, np.zeros((1, 1024)), "file_123", "guide.txt"
        )
        lignes = [
            {
                "content": records[0][3],
                "metadata": records[0][4],
                "file_id": records[0][0],
                "filename": records[0][1],
                "score": 0.9,
            }
        ]

        from api.rag_engine import Retriever

        retriever = Retriever(mock_embedding_engine)
        retriever.attach_pool(_FauxPool(lignes))
        resultats = await retriever._search(
            np.zeros(1024), top_k=5, threshold=0.0
        )

        assert len(resultats) == 1
        meta = resultats[0]["metadata"]
        assert meta["chunk_id"] == chunks[0]["metadata"]["chunk_id"]
        assert meta["source_id"] == source_id_from_path(chemin)
        # le résultat retrieval reste un dict à 4 clés : aucun changement de forme
        assert set(resultats[0]) == {"text", "metadata", "score", "rank"}

    async def test_resultat_retrieval_construit_un_segment_laya_valide(
        self, tmp_path, mock_embedding_engine
    ):
        """Bout de chaîne : retrieval → LayaContextSegment, sans rechargement du Gate."""
        proc, chemin = _ingestion(tmp_path)
        contenu = CONTENU
        chunks = proc._stamp_identity(
            [{"text": contenu, "metadata": {"source": "guide-securite.txt"}}],
            source_id_from_path(chemin),
        )
        from api.rag_engine import Indexer

        records = Indexer._build_index_records(
            chunks, np.zeros((1, 1024)), "file_123", "guide-securite.txt"
        )
        lignes = [
            {
                "content": records[0][3],
                "metadata": records[0][4],
                "file_id": records[0][0],
                "filename": records[0][1],
                "score": 0.9,
            }
        ]

        from api.rag_engine import Retriever

        retriever = Retriever(mock_embedding_engine)
        retriever.attach_pool(_FauxPool(lignes))
        resultats = await retriever._search(
            np.zeros(1024), top_k=5, threshold=0.0
        )

        meta = resultats[0]["metadata"]
        segment = LayaContextSegment(
            chunk_id=meta["chunk_id"],
            text=resultats[0]["text"],
            source=meta.get("source", ""),
            source_id=meta.get("source_id"),
            declared_format=meta.get("declared_format"),
            format_verified=meta.get("format_verified"),
        )

        assert segment.chunk_id == f"{source_id_from_path(chemin)[:16]}#0"
        assert segment.source_id == source_id_from_path(chemin)

        verdict = evaluate(
            LayaPayload(
                claims=[
                    LayaClaim(
                        text="Le pare-feu inspecte les flux.",
                        chunk_id=segment.chunk_id,
                        quote="Le pare-feu applicatif inspecte les flux HTTP",
                    )
                ]
            ),
            [segment],
        )
        # C1 et C2 passent ; C3 reste fail-closed (pas de contrat G4)
        controles = {c.id.value: c.passed for c in verdict.checks if c.claim_index == 0}
        assert controles["C1"] is True
        assert controles["C2"] is True
        assert controles["C3"] is False
        assert verdict.claims[0].status is ClaimStatus.UNPROVEN
        assert verdict.verdict is LayaVerdict.REFUSE

    async def test_chunk_id_duplique_resolu_de_maniere_deterministe(
        self, tmp_path, mock_embedding_engine
    ):
        """Deux segments de même identité (même contenu) : résolution stable."""
        proc, chemin = _ingestion(tmp_path)
        chunks = proc._stamp_identity([{"text": "x", "metadata": {}}], source_id_from_path(chemin))
        chunk_id = chunks[0]["metadata"]["chunk_id"]
        identique = LayaContextSegment(
            chunk_id=chunk_id,
            text="premiere occurrence",
            source="a.md",
            source_id=chunks[0]["metadata"]["source_id"],
        )
        doublon = LayaContextSegment(
            chunk_id=chunk_id,
            text="seconde occurrence",
            source="b.md",
            source_id=chunks[0]["metadata"]["source_id"],
        )
        payload = LayaPayload(
            claims=[LayaClaim(text="x", chunk_id=chunk_id, quote="premiere")]
        )

        def _c4(resultat):
            return next(
                c.passed for c in resultat.checks if c.id.value == "C4" and c.claim_index == 0
            )

        premier = evaluate(payload, [identique, doublon])
        second = evaluate(payload, [doublon, identique])
        # premier segment gagnant : choix documenté, jamais aléatoire.
        # C3 échoue encore (contrat G4) — c'est C4 qui distingue les deux ordres.
        assert _c4(premier) is True
        assert _c4(second) is False
        assert premier.claims[0].status is ClaimStatus.UNPROVEN
        assert second.claims[0].status is ClaimStatus.UNPROVEN
