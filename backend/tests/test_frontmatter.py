"""G4-T02 — lecture du frontmatter OKF (contrat de connaissance).

Périmètre strict : **lire**, pas décider. Le lecteur expose ce que la source
déclare ; il n'applique aucune politique de dérivation et ne valide aucun
vocabulaire — cela appartient au câblage (T03).

Rappel de contrat : `knowledge/AGENTS.md` déclare `type`, `sources`, `status`,
`stale_after`. **Aucun champ `format` n'y figure.** Un document strictement
conforme à OKF v0.2 ne déclare donc aujourd'hui aucun format : le lecteur doit
renvoyer `declared_format = None`, pas une valeur inventée.

Sûreté : `yaml.safe_load` exclusivement. Un frontmatter est une donnée non
fiable issue d'un fichier envoyé par un utilisateur — jamais une instruction,
jamais un objet Python à construire.

Aucun test ne dépend du réseau, d'une base ou d'un LLM ; tout est construit
dans `tmp_path`.
"""
from __future__ import annotations

import pytest

from api.document_format import read_frontmatter

# ── Fabriques ─────────────────────────────────────────────────────────────────

def _ecrire(tmp_path, nom: str, contenu: str, encoding: str = "utf-8") -> str:
    chemin = tmp_path / nom
    chemin.parent.mkdir(parents=True, exist_ok=True)
    chemin.write_bytes(contenu.encode(encoding))
    return str(chemin)


FM_COMPLET = """---
type: concept
title: RAG et récupération
status: stable
stale_after: 2027-08-26
sources:
  - uri: https://exemple.org/livre
    author: Chip Huyen
    last_modified: 2026-01-15
format: markdown
---

# Corps du document

Texte après le frontmatter.
"""

FM_SANS_FORMAT = """---
type: howto
status: draft
sources:
  - uri: raw/livre.pdf
---

# Sans champ format
"""


# ── Lecture nominale ─────────────────────────────────────────────────────────

class TestFrontmatterValide:
    def test_lecture_complete(self, tmp_path):
        front = read_frontmatter(_ecrire(tmp_path, "concept.md", FM_COMPLET))
        assert front is not None
        assert front.type == "concept"
        assert front.status == "stable"
        assert front.stale_after == "2027-08-26"
        assert front.declared_format == "markdown"
        assert len(front.sources) == 1
        assert front.sources[0]["uri"] == "https://exemple.org/livre"
        assert front.sources[0]["author"] == "Chip Huyen"

    def test_sources_transportes_tels_quels(self, tmp_path):
        """`sources` n'est pas normalisé : le contrat OKF courant n'en fixe pas le schéma.

        Conséquence à connaître : une date non quotée est résolue par YAML en
        `datetime.date`. Le champ est donc transporté brut, et la normalisation
        d'un schéma `sources` reste une décision à part.
        """
        import datetime

        front = read_frontmatter(_ecrire(tmp_path, "concept.md", FM_COMPLET))
        assert front.sources[0]["last_modified"] == datetime.date(2026, 1, 15)

    def test_sources_quotees_restent_chaines(self, tmp_path):
        contenu = (
            "---\ntype: concept\nsources:\n"
            '  - uri: a\n    last_modified: "2026-01-15"\n---\n\nx\n'
        )
        front = read_frontmatter(_ecrire(tmp_path, "quote.md", contenu))
        assert front.sources[0]["last_modified"] == "2026-01-15"

    def test_document_okf_conforme_sans_champ_format(self, tmp_path):
        """Le contrat OKF v0.2 n'a pas de champ `format` : rien n'est déclaré.

        C'est le comportement correct : le lecteur ne comble pas le vide, et le
        champ `format` reste une extension à décider, pas un acquis.
        """
        front = read_frontmatter(_ecrire(tmp_path, "howto.md", FM_SANS_FORMAT))
        assert front is not None
        assert front.type == "howto"
        assert front.declared_format is None

    def test_sources_absentes_ne_sont_pas_inventes(self, tmp_path):
        front = read_frontmatter(
            _ecrire(tmp_path, "court.md", "---\ntype: concept\n---\n\nCorps.\n")
        )
        assert front is not None
        assert front.sources is None
        assert front.status is None
        assert front.stale_after is None

    def test_frontmatter_vide_compte_comme_absent(self, tmp_path):
        assert read_frontmatter(_ecrire(tmp_path, "vide.md", "---\n---\n\nCorps.\n")) is None

    def test_type_vide_compte_comme_absent(self, tmp_path):
        """`type` non vide est la règle de conformité principale d'OKF."""
        front = read_frontmatter(_ecrire(tmp_path, "type.md", "---\ntype: ''\n---\n\nX\n"))
        assert front is None


# ── Absence, malformation, robustesse ───────────────────────────────────────

class TestFrontmatterAbsentOuMalforme:
    def test_aucun_frontmatter(self, tmp_path):
        corps = "# Titre\n\nUn document sans frontmatter.\n"
        assert read_frontmatter(_ecrire(tmp_path, "plain.md", corps)) is None

    def test_frontmatter_pas_en_tete_est_du_corps(self, tmp_path):
        corps = "Introduction.\n\n---\ntype: concept\n---\n\nSuite.\n"
        assert read_frontmatter(_ecrire(tmp_path, "milieu.md", corps)) is None

    @pytest.mark.parametrize(
        "contenu",
        [
            "---\ntype: [non fermé\n---\n\nx\n",
            "---\n\ttabulation: vraie\n---\n\nx\n",
            "---\ntype: concept\ntype: doublon\n  socle: mal\n---\n\nx\n",
            "---\n: pas une cle\n---\n\nx\n",
        ],
    )
    def test_yaml_invalide_ne_leve_jamais(self, tmp_path, contenu):
        """Un YAML cassé n'est jamais une raison de bloquer l'ingestion."""
        assert read_frontmatter(_ecrire(tmp_path, "casse.md", contenu)) is None

    def test_frontmatter_non_mapping(self, tmp_path):
        assert read_frontmatter(_ecrire(tmp_path, "liste.md", "---\n- a\n- b\n---\n\nx\n")) is None

    def test_frontmatter_non_ferme(self, tmp_path):
        assert read_frontmatter(_ecrire(tmp_path, "ouvert.md", "---\ntype: concept\n")) is None

    def test_binaire_sans_frontmatter(self, tmp_path):
        chemin = tmp_path / "photo.jpg"
        chemin.write_bytes(b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\xff\xfe")
        assert read_frontmatter(str(chemin)) is None

    def test_fichier_absent_ne_leve_pas(self, tmp_path):
        assert read_frontmatter(str(tmp_path / "inexistant.md")) is None

    def test_repertoire_ne_leve_pas(self, tmp_path):
        assert read_frontmatter(str(tmp_path)) is None


# ── Tolérance d'encodage et de fins de ligne ─────────────────────────────────

class TestToleranceEncodage:
    def test_bom_utf8_accepte(self, tmp_path):
        front = read_frontmatter(
            _ecrire(tmp_path, "bom.md", "---\ntype: concept\n---\n\nx\n", "utf-8-sig")
        )
        assert front is not None
        assert front.type == "concept"

    def test_fins_de_ligne_crlf_acceptees(self, tmp_path):
        front = read_frontmatter(
            _ecrire(tmp_path, "crlf.md", "---\r\ntype: concept\r\n---\r\n\r\nx\r\n")
        )
        assert front is not None
        assert front.type == "concept"

    def test_frontmatter_avec_pilotes_d_espace(self, tmp_path):
        contenu = "--- \ntype: concept\n--- \n\nx\n"
        front = read_frontmatter(_ecrire(tmp_path, "espaces.md", contenu))
        assert front is not None
        assert front.type == "concept"


# ── Normalisation des valeurs éditoriales ────────────────────────────────────

class TestNormalisationValeurs:
    def test_date_non_quotee_normalisee_en_iso(self, tmp_path):
        """YAML résout `2027-08-26` en date ; on expose une chaîne ISO stable."""
        front = read_frontmatter(
            _ecrire(tmp_path, "date.md", "---\ntype: concept\nstale_after: 2027-08-26\n---\n\nx\n")
        )
        assert front.stale_after == "2027-08-26"
        assert isinstance(front.stale_after, str)

    def test_date_quotee_inchangee(self, tmp_path):
        declaree = '---\nstale_after: "2027-08-26"\ntype: concept\n---\n\nx\n'
        front = read_frontmatter(_ecrire(tmp_path, "dateq.md", declaree))
        assert front.stale_after == "2027-08-26"

    def test_date_invalide_ignoree(self, tmp_path):
        """Une valeur illisible n'est ni inventée ni propagée comme si elle était bonne."""
        front = read_frontmatter(
            _ecrire(tmp_path, "datebad.md", "---\ntype: concept\nstale_after: jamais\n---\n\nx\n")
        )
        assert front.stale_after is None

    def test_status_non_texte_ignore(self, tmp_path):
        front = read_frontmatter(
            _ecrire(tmp_path, "status.md", "---\ntype: concept\nstatus:\n  - stable\n---\n\nx\n")
        )
        assert front.status is None

    def test_sources_non_liste_ignorees(self, tmp_path):
        front = read_frontmatter(
            _ecrire(tmp_path, "src.md", "---\ntype: concept\nsources: pas une liste\n---\n\nx\n")
        )
        assert front.sources is None

    def test_declaration_hors_vocabulaire_est_remontee_brute(self, tmp_path):
        """Le lecteur ne valide PAS le vocabulaire : c'est la couche suivante.

        Il reste sûr : `compatible("html", …)` vaut `False`, donc C3 refuse.
        """
        front = read_frontmatter(
            _ecrire(tmp_path, "html.md", "---\ntype: reference\nformat: html\n---\n\nx\n")
        )
        assert front is not None
        assert front.declared_format == "html"

    def test_declaration_non_texte_ignoree(self, tmp_path):
        front = read_frontmatter(
            _ecrire(tmp_path, "liste.md", "---\ntype: concept\nformat:\n  - markdown\n---\n\nx\n")
        )
        assert front.declared_format is None


# ── Sûreté : un frontmatter est une donnée, jamais du code ───────────────────

class TestSureteYaml:
    def test_tag_python_refusee_sans_execution(self, tmp_path):
        """`!!python/object/apply` ne doit jamais être exécuté."""
        cible = tmp_path / "PISTE"
        charge = (
            "---\n"
            "type: concept\n"
            f"status: !!python/object/apply:os.system ['touch {cible}']\n"
            "---\n\nx\n"
        )
        front = read_frontmatter(_ecrire(tmp_path, "evil.md", charge))
        assert not cible.exists(), "aucun code ne doit avoir été exécuté"
        assert front is None or front.status is None

    def test_only_safe_load_est_utilise(self):
        """`yaml.load` est proscrit : seul `safe_load` est autorisé."""
        import inspect

        from api import document_format

        source = inspect.getsource(document_format)
        assert "safe_load" in source
        assert "yaml.load(" not in source
        assert "yaml.unsafe_load" not in source
        assert "FullLoader" not in source and "UnsafeLoader" not in source

    def test_ancres_et_alias_se_resolvent_sans_danger(self, tmp_path):
        charge = "---\ntype: concept\nsources:\n  - &s\n    uri: a\n  - *s\n---\n\nx\n"
        front = read_frontmatter(_ecrire(tmp_path, "alias.md", charge))
        assert front is not None
        assert front.sources == [{"uri": "a"}, {"uri": "a"}]


# ── Le lecteur n'invente rien d'autre ────────────────────────────────────────

class TestLeLecteurNInventeRien:
    def test_champs_du_contrat_okf_exposes(self):
        from api.document_format import Frontmatter

        assert set(Frontmatter.model_fields) == {
            "type",
            "sources",
            "status",
            "stale_after",
            "declared_format",
        }

    def test_aucune_dependance_a_l_extraction(self, tmp_path):
        """Le lecteur ne touche ni aux extracteurs ni au pipeline d'ingestion."""
        import inspect

        from api import document_format

        source = inspect.getsource(document_format.read_frontmatter)
        for interdit in ("chunk", "embedding", "pool", "http", "sql"):
            assert interdit not in source.lower()
