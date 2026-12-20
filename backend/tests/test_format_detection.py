"""G4-T01 — vérification de format par octets + contrat de compatibilité.

Périmètre strict : le CONTRAT (vocabulaire fermé, table de compatibilité) et le
DÉTECTEUR. Aucun câblage d'ingestion, aucun changement de `gate.py`, aucune
fixture OKF, aucun document créé.

Principe non négociable : le détecteur ne dit jamais « ceci est du Markdown ».
Il dit `detected = text` ; c'est le contrat qui déclare `markdown` compatible
avec `text`. La distinction vient de la DÉCLARATION, jamais d'une prétendue
détection binaire.

`format_verified` est un booléen. La distinction « non vérifiable » / « réfuté »
est portée par `detected_format` (None) et `reason` — pas par un troisième état.
L'absence de preuve dans les métadonnées est une décision d'écriture (T03), pas
un état de cet objet.

Tous les tests sont déterministes : aucun réseau, aucune base, aucun LLM, aucun
fichier de fixture versionné (tout est construit dans `tmp_path`).
"""
from __future__ import annotations

import zipfile

import pytest

from api.document_format import FormatEvidence, verify
from api.schemas import (
    FORMAT_COMPATIBILITY,
    DocumentFormat,
    LayaContextSegment,
    compatible,
)

HEAD_PDF = b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n"
TEXTE_UTF8 = "Un rapport de sécurité.\nUne seconde ligne.\n"


# ── Fabriques de fichiers (aucune fixture versionnée) ─────────────────────────

def _ecrire(tmp_path, nom: str, donnees: bytes) -> str:
    chemin = tmp_path / nom
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_bytes(donnees)
    return str(chemin)


def _zip(tmp_path, nom: str, parties: dict[str, bytes]) -> str:
    chemin = tmp_path / nom
    with zipfile.ZipFile(chemin, "w") as archive:
        for nom_partie, contenu in parties.items():
            archive.writestr(nom_partie, contenu)
    return str(chemin)


CONTENU_DOCX = {
    "[Content_Types].xml": b"<?xml version='1.0'?><Types/>",
    "word/document.xml": b"<?xml version='1.0'?><document>bonjour</document>",
}
CONTENU_PPTX = {
    "[Content_Types].xml": b"<?xml version='1.0'?><Types/>",
    "ppt/presentation.xml": b"<?xml version='1.0'?><presentation/>",
}
CONTENU_XLSX = {
    "[Content_Types].xml": b"<?xml version='1.0'?><Types/>",
    "xl/workbook.xml": b"<?xml version='1.0'?><workbook/>",
}

FRONTMATTER_MD = (
    "---\ntype: concept\nformat: markdown\n---\n\n"
    "# Titre\n\nUn paragraphe sans structure particulière.\n"
)


# ── Le contrat : vocabulaire fermé + table de compatibilité ──────────────────

class TestContratDeCompatibilite:
    def test_vocabulaire_ferme_quatre_valeurs(self):
        assert {m.value for m in DocumentFormat} == {"markdown", "text", "pdf", "docx"}

    def test_table_canonique_est_exacte(self):
        assert dict(FORMAT_COMPATIBILITY) == {
            "markdown": "text",
            "text": "text",
            "pdf": "pdf",
            "docx": "docx",
        }

    def test_les_cles_de_la_table_sont_le_vocabulaire_entier(self):
        assert set(FORMAT_COMPATIBILITY) == {m.value for m in DocumentFormat}

    def test_table_non_mutable(self):
        with pytest.raises(TypeError):
            FORMAT_COMPATIBILITY["html"] = "text"  # type: ignore[index]

    @pytest.mark.parametrize(
        ("declare", "detecte", "attendu"),
        [
            ("markdown", "text", True),
            ("text", "text", True),
            ("pdf", "pdf", True),
            ("docx", "docx", True),
            ("markdown", "pdf", False),
            ("pdf", "text", False),
            ("pdf", "markdown", False),
            ("docx", "text", False),
            ("text", "markdown", False),
        ],
    )
    def test_compatibilite(self, declare, detecte, attendu):
        assert compatible(declare, detecte) is attendu

    @pytest.mark.parametrize(
        ("declare", "detecte"),
        [
            (None, "text"),
            ("text", None),
            (None, None),
            ("", "text"),
            ("text", ""),
            ("html", "text"),      # hors vocabulaire
            ("text", "html"),
            ("unknown", "unknown"),
            ("MARKDOWN", "text"),  # insensible à la casse et aux espaces
            (" markdown ", " text "),
        ],
    )
    def test_valeur_inconnue_est_fail_closed(self, declare, detecte):
        """Aucune compatibilité implicite : hors vocabulaire ⇒ refus."""
        assert compatible(declare, detecte) is False

    def test_accepte_les_membres_de_l_enum(self):
        assert compatible(DocumentFormat.MARKDOWN, DocumentFormat.TEXT) is True
        assert compatible(DocumentFormat.PDF, DocumentFormat.TEXT) is False


# ── Le détecteur : format établi sur les octets ───────────────────────────────

class TestDetectionParOctets:
    def test_pdf_reconnu(self, tmp_path):
        preuve = verify(_ecrire(tmp_path, "rapport.pdf", HEAD_PDF))
        assert preuve.detected_format is DocumentFormat.PDF

    def test_texte_utf8_reconnu(self, tmp_path):
        preuve = verify(_ecrire(tmp_path, "notes.txt", TEXTE_UTF8.encode("utf-8")))
        assert preuve.detected_format is DocumentFormat.TEXT

    def test_docx_reconnu_par_sa_partie(self, tmp_path):
        preuve = verify(_zip(tmp_path, "doc.docx", CONTENU_DOCX))
        assert preuve.detected_format is DocumentFormat.DOCX

    def test_magic_gagne_sur_utf8(self, tmp_path):
        """Un PDF est un fichier valide en UTF-8 : le magic doit primer.

        L'ordre de détection n'est pas décoratif, il est normatif.
        """
        chemin = _ecrire(tmp_path, "piege.pdf", HEAD_PDF + "texte accentué\n".encode())
        assert verify(chemin).detected_format is DocumentFormat.PDF

    def test_pptx_hors_vocabulaire_nest_pas_docx(self, tmp_path):
        """Frontière de vocabulaire : un PPTX ne doit JAMAIS être `docx`."""
        preuve = verify(_zip(tmp_path, "diapo.pptx", CONTENU_PPTX))
        assert preuve.detected_format is None
        assert preuve.reason

    def test_xlsx_hors_vocabulaire(self, tmp_path):
        assert verify(_zip(tmp_path, "table.xlsx", CONTENU_XLSX)).detected_format is None

    def test_zip_sans_partie_ooxml_connue(self, tmp_path):
        chemin = _zip(tmp_path, "archive.zip", {"lisezmoi.txt": b"rien a voir"})
        preuve = verify(chemin)
        assert preuve.detected_format is None
        assert preuve.reason

    def test_binaire_non_utf8_non_rattache(self, tmp_path):
        """Aucun repli `errors="replace"` : ce qui ne décode pas n'est pas du texte."""
        chemin = _ecrire(tmp_path, "photo.jpg", b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\xff\xfe")
        preuve = verify(chemin)
        assert preuve.detected_format is None

    def test_texte_avec_nul_rejete(self, tmp_path):
        """Un fichier UTF-16 se décode « en UTF-8 » mais contient des NUL : rejet."""
        chemin = _ecrire(tmp_path, "utf16.txt", "texte".encode("utf-16-le"))
        assert verify(chemin).detected_format is None

    def test_fichier_vide_non_rattache(self, tmp_path):
        assert verify(_ecrire(tmp_path, "vide.txt", b"")).detected_format is None

    def test_pdf_tronque_sans_magic_vaut_du_texte(self, tmp_path):
        """Sans signature, un PDF tronqué est indiscernable d'un texte.

        Le détecteur ne prétend pas deviner une intention : il constate des
        octets. C'est la comparaison avec la DÉCLARATION qui attrape la
        contradiction (un `pdf` déclaré contre `text` établi ⇒ non vérifié).
        """
        chemin = _ecrire(tmp_path, "troque.pdf", b"%PD")
        preuve = verify(chemin, expected=DocumentFormat.PDF)
        assert preuve.detected_format is DocumentFormat.TEXT
        assert preuve.format_verified is False


# ── Le détecteur ne fabrique jamais `markdown` ───────────────────────────────

class TestPasDeMarkdownFabrique:
    def test_frontmatter_ne_produit_pas_markdown(self, tmp_path):
        """Un frontmatter est une DÉCLARATION, jamais une détection binaire."""
        preuve = verify(_ecrire(tmp_path, "note.md", FRONTMATTER_MD.encode("utf-8")))
        assert preuve.detected_format is DocumentFormat.TEXT
        assert preuve.detected_format is not DocumentFormat.MARKDOWN

    def test_titres_sans_frontmatter_ne_produisent_pas_markdown(self, tmp_path):
        corps = "# Titre\n\n## Section\n\nCorps avec des titres.\n"
        assert verify(_ecrire(tmp_path, "titres.md", corps.encode())).detected_format is (
            DocumentFormat.TEXT
        )

    def test_markdown_s_etablit_via_la_compatibilite_du_contrat(self, tmp_path):
        """C'est le contrat, pas le détecteur, qui valide markdown → text."""
        chemin = _ecrire(tmp_path, "note.md", FRONTMATTER_MD.encode("utf-8"))
        detecte = verify(chemin).detected_format
        declare = "markdown"
        assert detecte is DocumentFormat.TEXT
        assert compatible(declare, detecte) is True


# ── `format_verified` : booléen, jamais None ─────────────────────────────────

class TestFormatVerifiedBooleen:
    def test_type_booleen_strict(self, tmp_path):
        for nom, donnees in [
            ("a.pdf", HEAD_PDF),
            ("b.txt", TEXTE_UTF8.encode()),
            ("c.docx", None),
        ]:
            if donnees is None:
                continue
            preuve = verify(_ecrire(tmp_path, nom, donnees))
            assert isinstance(preuve.format_verified, bool)
            assert preuve.format_verified is False  # sans expected : rien à corroborer

    def test_pdf_sans_expected_non_verifie(self, tmp_path):
        """XZ : un format détecté sans déclaration n'est PAS vérifié."""
        preuve = verify(_ecrire(tmp_path, "rapport.pdf", HEAD_PDF))
        assert preuve.detected_format is DocumentFormat.PDF
        assert preuve.format_verified is False

    def test_declaration_compatible_verifie(self, tmp_path):
        preuve = verify(
            _ecrire(tmp_path, "rapport.pdf", HEAD_PDF), expected=DocumentFormat.PDF
        )
        assert preuve.format_verified is True

    def test_declaration_incompatible_refute(self, tmp_path):
        preuve = verify(
            _ecrire(tmp_path, "rapport.pdf", HEAD_PDF), expected=DocumentFormat.TEXT
        )
        assert preuve.detected_format is DocumentFormat.PDF
        assert preuve.format_verified is False
        assert preuve.reason

    def test_texte_declare_markdown_verifie_par_compatibilite(self, tmp_path):
        preuve = verify(
            _ecrire(tmp_path, "note.md", FRONTMATTER_MD.encode("utf-8")),
            expected=DocumentFormat.MARKDOWN,
        )
        assert preuve.detected_format is DocumentFormat.TEXT
        assert preuve.format_verified is True

    def test_declaration_hors_vocabulaire_refuse(self, tmp_path):
        """`html` n'est pas dans le vocabulaire : refus, jamais de repli."""
        preuve = verify(_ecrire(tmp_path, "page.html", b"<html></html>"))
        assert preuve.detected_format is DocumentFormat.TEXT
        assert compatible("html", preuve.detected_format) is False

    def test_octets_non_rattaches_restent_non_verifies(self, tmp_path):
        chemin = _zip(tmp_path, "diapo.pptx", CONTENU_PPTX)
        preuve = verify(chemin, expected=DocumentFormat.DOCX)
        assert preuve.detected_format is None
        assert preuve.format_verified is False

    def test_non_verifiable_et_refute_sont_differenciables(self, tmp_path):
        """XZ : la nuance passe par `detected_format` + `reason`, pas par un 3e état.

        - non vérifiable : rien à corroborer, ou octets non rattachables ;
        - réfuté        : une déclaration existe et ne correspond pas.
        """
        non_verifiable = verify(_ecrire(tmp_path, "a.pdf", HEAD_PDF))
        refute = verify(_ecrire(tmp_path, "b.pdf", HEAD_PDF), expected=DocumentFormat.TEXT)
        assert non_verifiable.detected_format is DocumentFormat.PDF
        assert non_verifiable.format_verified is False
        assert refute.detected_format is DocumentFormat.PDF
        assert refute.format_verified is False
        assert non_verifiable.reason != refute.reason


# ── Le détecteur ignore totalement le nom de fichier ─────────────────────────

class TestIndependanceDuNomDeFichier:
    def test_memes_octets_memes_preuves_quels_que_soient_les_noms(self, tmp_path):
        """`file_type` n'est ni entrée ni sortie : seul le contenu compte."""
        donnees = FRONTMATTER_MD.encode("utf-8")
        a = verify(_ecrire(tmp_path, "note.md", donnees))
        b = verify(_ecrire(tmp_path / "sous", "copie.txt", donnees))
        c = verify(_ecrire(tmp_path / "autre", "exporte.pdf", donnees))
        assert (a.detected_format, a.format_verified) == (b.detected_format, b.format_verified)
        assert (a.detected_format, a.format_verified) == (c.detected_format, c.format_verified)

    def test_signature_sans_file_type(self):
        import inspect

        parametres = inspect.signature(verify).parameters
        assert "file_type" not in parametres
        assert set(parametres) == {"path", "expected"}

    def test_module_ne_reference_pas_file_type(self):
        """Aucune dépendance au vocabulaire de `SUPPORTED_FORMATS`.

        L'AST est inspecté plutôt que le texte brut : la prose du module *parle*
        de `file_type` pour expliquer qu'elle l'ignore, et un grep naïf
        confondrait la documentation avec une dépendance.
        """
        import ast
        import inspect

        from api import document_format

        arbre = ast.parse(inspect.getsource(document_format))
        docstrings = {
            ast.get_docstring(noeud, clean=False)
            for noeud in ast.walk(arbre)
            if isinstance(
                noeud, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
            )
        }
        utilises: set[str] = set()
        for noeud in ast.walk(arbre):
            if isinstance(noeud, ast.Name):
                utilises.add(noeud.id)
            elif isinstance(noeud, ast.Attribute):
                utilises.add(noeud.attr)
            elif isinstance(noeud, ast.arg):
                utilises.add(noeud.arg)
            elif isinstance(noeud, (ast.Import, ast.ImportFrom)):
                utilises.add(getattr(noeud, "module", None) or noeud.names[0].name)
            elif (
                isinstance(noeud, ast.Constant)
                and isinstance(noeud.value, str)
                and noeud.value not in docstrings
            ):
                utilises.add(noeud.value)
        assert not {u for u in utilises if "file_type" in u or "SUPPORTED_FORMATS" in u}


# ── Le contrat expose bien le champ transporté ───────────────────────────────

class TestChampDetectedFormatSurSegment:
    def test_detected_format_present_et_optionnel(self):
        segment = LayaContextSegment(chunk_id="a25dc1b5ed7c7800#0", text="x")
        assert segment.detected_format is None
        segment = LayaContextSegment(
            chunk_id="a25dc1b5ed7c7800#0", text="x", detected_format="text"
        )
        assert segment.detected_format == "text"

    def test_format_evidence_est_un_objet_de_contrat_du_producer(self):
        preuve = FormatEvidence()
        assert preuve.detected_format is None
        assert preuve.format_verified is False
        assert preuve.reason is None
