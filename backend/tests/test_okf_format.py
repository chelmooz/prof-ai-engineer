"""G4-T03 — câblage d'ingestion : déclaration OKF × preuve d'octets.

Ce ticket relie deux faits qui ne se répondent qu'ici :

- la **déclaration** documentaire (`format:` dans le frontmatter, contrat OKF
  v0.2 de Prof IA Engineer — décision XZ), qui n'est jamais déduite de l'extension ni
  d'un `mimeType` ;
- la **preuve** technique (`detected_format` / `format_verified`), produite par
  le détecteur d'octets.

Règle d'écriture, appliquée strictement :

| donnée | écrite quand |
|---|---|
| `detected_format` | les octets se rattachent à un format du vocabulaire |
| `declared_format` | déclaration **explicite** ET valeur du vocabulaire fermé |
| `format_verified` | une déclaration existe (corroborée ou réfutée) |

Absence de preuve ≠ `false` : sans déclaration, **aucune** clé de format n'est
écrite. L'ingestion n'est jamais bloquée par un document illisible ou non
déclaré ; c'est C3 qui refuse ensuite, pas l'ingestion qui échoue.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from api.document_format import declared_format_of, read_frontmatter
from api.laya.gate import evaluate
from api.schemas import DocumentFormat, LayaClaim, LayaPayload, LayaVerdict

RACINE = Path(__file__).resolve().parents[2]
CONTRAT_OKF = RACINE / "knowledge" / "AGENTS.md"

FM_DECLARE_MD = """---
type: concept
format: markdown
okf_version: 0.2
status: stable
stale_after: 2027-08-26
sources:
  - uri: raw/livre.pdf
    author: Chip Huyen
---

# Un concept

Le corps explique l'idée.
"""

FM_SANS_FORMAT = """---
type: concept
okf_version: 0.2
status: draft
sources:
  - uri: raw/livre.pdf
---

# Sans déclaration de format
"""

FM_FORMAT_INCONNU = """---
type: concept
format: html
---

# Format hors vocabulaire
"""

FM_MIME = """---
type: concept
mimeType: text/markdown
---

# Un mimeType n'est pas une déclaration
"""


# ── Fabriques ─────────────────────────────────────────────────────────────────

class _ExtracteurFaux:
    """Extracteur minimal : retourne le texte brut, sans dépendance lourde."""

    def __init__(self, texte: str):
        self._texte = texte

    def extract(self, file_path: str) -> str:
        return self._texte


class _ChunkerFaux:
    CHUNKING_METHOD = "test_stub"

    def __init__(self, morceaux: list[str]):
        self._morceaux = morceaux

    def chunk(self, text: str, source: str, file_type: str) -> list[dict]:
        return [
            {
                "text": morceau,
                "metadata": {
                    "source": source,
                    "file_type": file_type,
                    "chunking_method": self.CHUNKING_METHOD,
                },
            }
            for morceau in self._morceaux
        ]


def _ingestion(tmp_path, nom: str, contenu: str, morceaux: list[str] | None = None):
    """Ingestion réelle via process_document, avec stubs d'extraction/chunking."""
    from api.document_processor import DocumentProcessor

    chemin = tmp_path / nom
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_text(contenu, encoding="utf-8")

    proc = DocumentProcessor(
        upload_dir=str(tmp_path),
        extractors=[],
        chunker=_ChunkerFaux(morceaux or ["corps du document"]),
    )
    proc._extractor_map[Path(nom).suffix] = _ExtracteurFaux("corps du document")
    return proc, str(chemin)


async def _chunks(tmp_path, nom, contenu, morceaux=None):
    proc, chemin = _ingestion(tmp_path, nom, contenu, morceaux)
    return await proc.process_document(chemin, nom), chemin


# ── Le contrat documentaire declare `format` ─────────────────────────────────

class TestContratDocumentaireOkf:
    @pytest.mark.skipif(not CONTRAT_OKF.is_file(), reason="contrat OKF absent de l'image")
    def test_le_contrat_okf_declare_le_champ_format(self):
        contenu = CONTRAT_OKF.read_text(encoding="utf-8")
        assert "format:" in contenu, "le contrat OKF doit documenter `format:`"
        assert "format: markdown" in contenu, "l'exemple doit montrer `format: markdown`"
        assert "okf_version" in contenu

    @pytest.mark.skipif(not CONTRAT_OKF.is_file(), reason="contrat OKF absent de l'image")
    def test_extension_nest_jamais_declare(self):
        """Le contrat ne doit pas笔者 proposer l'extension comme déclaration."""
        contenu = CONTRAT_OKF.read_text(encoding="utf-8").lower()
        for interdit in ("mime-type comme format", "extension comme format"):
            assert interdit not in contenu


# ── Le champ `format` est explicite et fermé ─────────────────────────────────

class TestDeclarationExplicite:
    def test_format_valide_accepte(self, tmp_path):
        front = read_frontmatter(
            _ingestion(tmp_path, "a.md", FM_DECLARE_MD)[1]
        )
        assert front is not None
        assert declared_format_of(front) == "markdown"

    def test_valeur_du_vocabulaire_closed_acceptee(self, tmp_path):
        for valeur in ("markdown", "text", "pdf", "docx"):
            front = read_frontmatter(
                _ingestion(tmp_path, "v.md", f"---\ntype: c\nformat: {valeur}\n---\n\nx\n")[1]
            )
            assert declared_format_of(front) == valeur

    def test_valeur_hors_vocabulaire_refusee(self, tmp_path):
        front = read_frontmatter(
            _ingestion(tmp_path, "h.md", FM_FORMAT_INCONNU)[1]
        )
        assert front is not None
        assert front.declared_format == "html"  # le lecteur rapporte brut…
        assert declared_format_of(front) is None  # …la validation refuse

    @pytest.mark.parametrize("valeur", ["Markdown", "MARKDOWN", "md", "text/markdown", "okf/0.2"])
    def test_pas_de_conversion_de_graphie(self, tmp_path, valeur):
        """Fail-closed : aucune normalisation tolérée, aucune conversion de mime."""
        front = read_frontmatter(
            _ingestion(tmp_path, "g.md", f"---\ntype: c\nformat: {valeur}\n---\n\nx\n")[1]
        )
        assert declared_format_of(front) is None

    def test_espace_de_tete_normalise_par_yaml_lui_meme(self, tmp_path):
        """L'espace de tête est de la syntaxe YAML, pas de la valeur.

        `format:  markdown` est analysé comme la valeur `markdown` par le
        parseur lui-même : la donnée vue par le lecteur est déjà canonique. La
        striccité porte sur la casse et les alias, pas sur la grammaire YAML.
        """
        front = read_frontmatter(
            _ingestion(tmp_path, "esp.md", "---\ntype: c\nformat:   markdown\n---\n\nx\n")[1]
        )
        assert declared_format_of(front) == "markdown"

    def test_mimetype_nest_pas_une_declaration(self, tmp_path):
        front = read_frontmatter(_ingestion(tmp_path, "m.md", FM_MIME)[1])
        assert front is not None
        assert declared_format_of(front) is None

    def test_absence_de_frontmatter(self, tmp_path):
        assert declared_format_of(read_frontmatter("inexistant.md")) is None
        assert declared_format_of(None) is None


# ── Câblage : ce que l'ingestion écrit réellement ────────────────────────────

class TestCablageIngestion:
    async def test_document_okf_declarant_markdown(self, tmp_path):
        chunks, chemin = await _chunks(tmp_path, "concept.md", FM_DECLARE_MD)
        meta = chunks[0]["metadata"]
        assert meta["declared_format"] == "markdown"
        assert meta["detected_format"] == "text"
        assert meta["format_verified"] is True
        # l'identité G3-T01 est intacte
        assert len(meta["source_id"]) == 64
        assert meta["chunk_id"] == f"{meta['source_id'][:16]}#0"

    async def test_okf_sans_format_n_ecrit_aucune_declaration(self, tmp_path):
        chunks, _ = await _chunks(tmp_path, "howto.md", FM_SANS_FORMAT)
        meta = chunks[0]["metadata"]
        assert "declared_format" not in meta
        assert "format_verified" not in meta
        # la mesure d'octets, elle, existe : ce n'est pas une preuve de déclaration
        assert meta["detected_format"] == "text"

    async def test_format_hors_vocabulaire_n_ecrit_rien(self, tmp_path):
        chunks, _ = await _chunks(tmp_path, "x.md", FM_FORMAT_INCONNU)
        meta = chunks[0]["metadata"]
        assert "declared_format" not in meta
        assert "format_verified" not in meta

    async def test_contradiction_est_tracee_pas_dissimulee(self, tmp_path):
        """Un `pdf` déclaré sur des octets qui sont du texte : réfutation écrite."""
        contenu = "---\ntype: reference\nformat: pdf\n---\n\nx\n"
        chunks, _ = await _chunks(tmp_path, "faux.pdf", contenu)
        meta = chunks[0]["metadata"]
        assert meta["declared_format"] == "pdf"
        assert meta["detected_format"] == "text"
        assert meta["format_verified"] is False

    async def test_ingestion_nest_jamais_bloquee(self, tmp_path):
        """Un document illisible reste indexable : c'est C3 qui refuse."""
        chunks, _ = await _chunks(tmp_path, "binaire.pdf", "du texte quelconque")
        assert len(chunks) == 1
        meta = chunks[0]["metadata"]
        assert meta["detected_format"] == "text"
        assert "declared_format" not in meta

    async def test_extension_jamais_utilisee_comme_declaration(self, tmp_path):
        """Un `.pdf` contenant du Markdown déclaré reste déclaré `markdown`."""
        contenu = "---\ntype: concept\nformat: markdown\n---\n\nx\n"
        chunks, _ = await _chunks(tmp_path, "annexe.pdf", contenu)
        meta = chunks[0]["metadata"]
        assert meta["declared_format"] == "markdown"
        assert meta["detected_format"] == "text"
        assert meta["format_verified"] is True
        # et l'inverse : un `.md` sans déclaration ne déclare rien
        chunks2, _ = await _chunks(tmp_path, "autre.md", "# titre\n\ncorps\n")
        assert "declared_format" not in chunks2[0]["metadata"]

    async def test_tous_les_chunks_heritent_de_la_meme_declaration(self, tmp_path):
        morceaux = ["premier", "second", "troisieme"]
        chunks, _ = await _chunks(tmp_path, "doc.md", FM_DECLARE_MD, morceaux)
        assert len(chunks) == 3
        for index, chunk in enumerate(chunks):
            assert chunk["metadata"]["declared_format"] == "markdown"
            assert chunk["metadata"]["format_verified"] is True
            assert chunk["metadata"]["chunk_index"] == index

    async def test_octets_non_rattaches_n_ecrivent_pas_de_format(self, tmp_path):
        """Binaire : aucune mesure, donc aucune clé — surtout pas `false`."""
        proc, chemin = _ingestion(tmp_path, "binaire.txt", "ignore")
        Path(chemin).write_bytes(b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\xff\xfe")
        chunks = await proc.process_document(chemin, "binaire.txt")
        meta = chunks[0]["metadata"]
        assert "detected_format" not in meta
        assert "format_verified" not in meta
        assert "declared_format" not in meta


# ── Les données produites suffisent à C3 ─────────────────────────────────────

class TestDonneesPourC3:
    async def test_okf_avec_format_peut_atteindre_c3_au_green(self, tmp_path):
        """Cas demandé par XZ : format déclaré + preuve d'octets ⇒ C3 passe.

        Note : la comparaison explicite `compatible()` dans le Gate est T04.
        Ici, C3 passe déjà parce que la déclaration existe et est corroborée.
        """
        chunks, chemin = await _chunks(tmp_path, "concept.md", FM_DECLARE_MD)
        meta = chunks[0]["metadata"]
        segment_meta = meta
        from api.schemas import LayaContextSegment

        segment = LayaContextSegment(
            chunk_id=segment_meta["chunk_id"],
            text=chunks[0]["text"],
            source=segment_meta["source"],
            source_id=segment_meta["source_id"],
            declared_format=segment_meta["declared_format"],
            format_verified=segment_meta["format_verified"],
            detected_format=segment_meta["detected_format"],
        )
        verdict = evaluate(
            LayaPayload(
                claims=[LayaClaim(text="x", chunk_id=segment.chunk_id, quote="corps du document")]
            ),
            [segment],
        )
        controles = {c.id.value: c.passed for c in verdict.checks if c.claim_index == 0}
        assert controles["C1"] is True
        assert controles["C2"] is True
        assert controles["C3"] is True
        assert verdict.verdict is LayaVerdict.ANSWER
        assert verdict.confidence_level.value == "high"

    async def test_okf_sans_format_refuse(self, tmp_path):
        """Cas de rétrocompatibilité : conforme mais sans déclaration ⇒ refus."""
        chunks, _ = await _chunks(tmp_path, "howto.md", FM_SANS_FORMAT)
        meta = chunks[0]["metadata"]
        from api.schemas import LayaContextSegment

        segment = LayaContextSegment(
            chunk_id=meta["chunk_id"],
            text=chunks[0]["text"],
            source=meta["source"],
            source_id=meta["source_id"],
        )
        verdict = evaluate(
            LayaPayload(
                claims=[LayaClaim(text="x", chunk_id=segment.chunk_id, quote="corps du document")]
            ),
            [segment],
        )
        controles = {c.id.value: c.passed for c in verdict.checks if c.claim_index == 0}
        assert controles["C3"] is False
        assert verdict.verdict is LayaVerdict.REFUSE
        assert verdict.confidence_level.value == "low"


# ── Le vocabulaire reste fermé, la table reste versionnée ───────────────────

class TestVocabulaireRestantFerme:
    def test_valeurs_du_vocabulaire(self):
        assert {m.value for m in DocumentFormat} == {"markdown", "text", "pdf", "docx"}

    def test_table_de_compatibilite_inchangee(self):
        from api.schemas import FORMAT_COMPATIBILITY

        assert dict(FORMAT_COMPATIBILITY) == {
            "markdown": "text",
            "text": "text",
            "pdf": "pdf",
            "docx": "docx",
        }
