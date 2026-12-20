"""G4-T01 — détection de format par les octets, et preuve de format.

Aucune ingestion ici : ce module répond à une seule question — *que permettent
d'établir les octets de ce fichier ?* — sans jamais consulter le nom du fichier.

Trois principes, tous testés :

1. **Le nom de fichier n'est ni entrée ni sortie.** Aucun `file_type`, aucune
   table d'extensions. Le pipeline en possède une (`SUPPORTED_FORMATS`) : c'est
   une catégorie d'ingestion, pas une identité de format, et ce module l'ignore
   délibérément.
2. **Aucun format n'est inventé.** Des octets qui ne se rattachent à rien du
   vocabulaire donnent `detected_format = None`, pas « du texte par défaut ».
   Aucun repli `errors="replace"` : ce qui ne décode pas en UTF-8 strict n'est
   pas du texte.
3. **`format_verified` est un booléen.** Il dit si une DÉCLARATION a été
   corroborée par les octets. Sans déclaration, rien n'est vérifié. La nuance
   entre « non vérifiable » et « réfuté » est portée par `detected_format`
   (`None`) et par `reason` — pas par un troisième état.

`detected_format` ne sera jamais `MARKDOWN` : aucun signal binaire ne dit
« Markdown ». C'est le contrat (`FORMAT_COMPATIBILITY`) qui déclare `markdown`
compatible avec `text`.
"""
from __future__ import annotations

import codecs
import zipfile
from datetime import date, datetime
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel

from .schemas import FORMAT_COMPATIBILITY, DocumentFormat, compatible

__all__ = [
    "FormatDeclaration",
    "FormatEvidence",
    "Frontmatter",
    "declared_format_of",
    "detect_format",
    "read_frontmatter",
    "verify",
]

_MAGIC_PDF = b"%PDF-"
_PARTIE_DOCX = "word/document.xml"
_TAILLE_BLOC = 1024 * 1024
_SONDE_MAGIC = 8
_DELIMITEUR_FRONTMATTER = "---"
_TAILLE_FRONTMAXTER = 64 * 1024


class FormatEvidence(BaseModel):
    """Preuve de format produite par le détecteur (côté producteur).

    `detected_format` : format établi sur les octets, `None` si rien n'est
    rattachable. `format_verified` : la déclaration a-t-elle été corroborée ?
    `reason` : motif technique, **non normatif** — jamais utilisé par le Gate.
    """

    detected_format: DocumentFormat | None = None
    format_verified: bool = False
    reason: str | None = None


class FormatDeclaration(BaseModel):
    """Ce que l'ingestion retient d'un fichier : déclaration croisée avec preuve.

    C'est le seul objet qui porte ces trois faits ensemble, et il est produit
    **une fois par fichier**, avant le chunking : le format est une propriété de
    la source, pas du fragment de texte.

    `None` signifie « rien à écrire », jamais « faux » : c'est ainsi qu'une
    absence de preuve reste distinguishable d'une preuve de contradiction.
    """

    declared_format: str | None = None
    detected_format: DocumentFormat | None = None
    format_verified: bool | None = None


class Frontmatter(BaseModel):
    """Ce que la source DÉCLARE, lu dans son frontmatter OKF.

    Le contrat OKF v0.2 de `knowledge/AGENTS.md` impose `type` non vide,
    `sources`, `status`, `stale_after`. Il ne définit **aucun** champ `format` :
    `declared_format` reste donc `None` pour un document strictement conforme.
    Ajouter ce champ au contrat est une décision éditoriale, pas une lecture.

    Ce modèle ne valide aucun vocabulaire et ne déduit aucun format : il
    rapporte. La politique appartient au câblage.

    `sources` est transporté **tel quel** : le contrat OKF courant n'en fixe pas
    le schéma, donc aucune forme n'est inventée ici. Une date non quotée y reste
    une `datetime.date` résolue par YAML — à savoir, pas à deviner.
    """

    type: str
    sources: list[Any] | None = None
    status: str | None = None
    stale_after: str | None = None
    declared_format: str | None = None


def _texte_debut(path: Path) -> str | None:
    """Début du fichier en UTF-8 strict, BOM retiré. `None` si illisible.

    Un frontmatter est un texte : un binaire n'en a pas, et il ne doit pas
    provoquer d'exception non plus.
    """
    try:
        with path.open("rb") as flux:
            brut = flux.read(_TAILLE_FRONTMAXTER)
    except OSError:
        return None
    try:
        texte = codecs.decode(brut, "utf-8-sig", errors="strict")
    except UnicodeDecodeError:
        return None
    return texte


def _extraire_bloc(texte: str) -> str | None:
    """Contenu entre le `---` d'ouverture et le `---` de fermeture, ou `None`."""
    lignes = texte.splitlines()
    if not lignes or lignes[0].strip() != _DELIMITEUR_FRONTMATTER:
        return None
    for index in range(1, len(lignes)):
        if lignes[index].strip() == _DELIMITEUR_FRONTMATTER:
            return "\n".join(lignes[1:index])
    return None


def _texte_ou_none(valeur: Any) -> str | None:
    return valeur if isinstance(valeur, str) and valeur.strip() else None


def _date_iso(valeur: Any) -> str | None:
    """Normalise en chaîne ISO. Une date illisible est ignorée, pas devinée."""
    if isinstance(valeur, (date, datetime)):
        return valeur.isoformat()
    if isinstance(valeur, str):
        try:
            return date.fromisoformat(valeur.strip()).isoformat()
        except ValueError:
            return None
    return None


def read_frontmatter(path: str | Path) -> Frontmatter | None:
    """Lit le frontmatter OKF d'un document. Ne lève jamais.

    Un frontmatter est une donnée non fiable : `yaml.safe_load` exclusivement,
    aucune construction d'objet. Un YAML invalide, un frontmatter absent, un
    fichier binaire ou illisible rendent tous `None` — jamais d'exception, car
    l'ingestion ne doit pas être bloquée par un document illisible.
    """
    bloc = _texte_debut(Path(path))
    if bloc is None:
        return None
    contenu = _extraire_bloc(bloc)
    if contenu is None or not contenu.strip():
        return None
    try:
        donnees = yaml.safe_load(contenu)
    except yaml.YAMLError:
        return None
    if not isinstance(donnees, dict) or not donnees:
        return None

    type_document = _texte_ou_none(donnees.get("type"))
    if type_document is None:
        # Règle de conformité principale d'OKF : sans `type`, ce n'est pas une
        # page de connaissance. Aucune donnée n'est alors exploitée.
        return None

    sources = donnees.get("sources")
    return Frontmatter(
        type=type_document,
        sources=list(sources) if isinstance(sources, list) else None,
        status=_texte_ou_none(donnees.get("status")),
        stale_after=_date_iso(donnees.get("stale_after")),
        declared_format=_texte_ou_none(donnees.get("format")),
    )


def declared_format_of(frontmatter: Frontmatter | None) -> str | None:
    """La déclaration de format, validée contre le vocabulaire fermé.

    `format` est une déclaration **explicite** du document (contrat OKF v0.2,
    décision XZ) — jamais une déduction depuis l'extension, un `mimeType` ou la
    présence d'un frontmatter.

    Fail-closed : une valeur absente, hors vocabulaire, ou mal orthographiée rend
    `None`. Aucune conversion, aucune normalisation : « Markdown », « md » et
    « text/markdown » sont trois valeurs inconnues, pas trois synonymes.
    """
    if frontmatter is None or frontmatter.declared_format is None:
        return None
    valeur = frontmatter.declared_format
    return valeur if valeur in FORMAT_COMPATIBILITY else None


def _tete(path: Path, taille: int = _SONDE_MAGIC) -> bytes:
    with path.open("rb") as flux:
        return flux.read(taille)


def _est_utf8_strict(path: Path) -> bool:
    """Décodage UTF-8 strict, en flux, sans jamais charger le fichier en mémoire.

    Un caractère NUL exclut le fichier : un texte UTF-16 se « décode » en UTF-8
    mais produit des NUL, et n'est pas du texte UTF-8.
    """
    decodeur = codecs.getincrementaldecoder("utf-8")(errors="strict")
    try:
        with path.open("rb") as flux:
            while bloc := flux.read(_TAILLE_BLOC):
                if b"\x00" in bloc:
                    return False
                decodeur.decode(bloc)
            decodeur.decode(b"", final=True)
    except UnicodeDecodeError:
        return False
    return True


def detect_format(path: str | Path) -> tuple[DocumentFormat | None, str]:
    """Format établi sur les octets, et le motif de cet établissement.

    L'ordre est normatif : magic PDF → archive OOXML → texte UTF-8 strict. Un PDF
    est par ailleurs un fichier UTF-8 valide ; sans cet ordre, il serait détecté
    comme du texte.
    """
    chemin = Path(path)
    if not chemin.is_file() or chemin.stat().st_size == 0:
        return None, "fichier vide ou illisible"

    if _tete(chemin).startswith(_MAGIC_PDF):
        return DocumentFormat.PDF, "signature PDF (%PDF-)"

    if zipfile.is_zipfile(chemin):
        with zipfile.ZipFile(chemin) as archive:
            parties = set(archive.namelist())
        if _PARTIE_DOCX in parties:
            return DocumentFormat.DOCX, f"archive OOXML contenant {_PARTIE_DOCX}"
        return None, "archive ZIP sans partie du vocabulaire G4"

    if _est_utf8_strict(chemin):
        return DocumentFormat.TEXT, "décodage UTF-8 strict"

    return None, "octets non rattachables à un format du vocabulaire G4"


def verify(
    path: str | Path,
    *,
    expected: DocumentFormat | str | None = None,
) -> FormatEvidence:
    """Établit le format des octets et corrobore éventuellement une déclaration.

    `expected` est la valeur DÉCLARÉE par la source. La corroboration passe par
    la table `FORMAT_COMPATIBILITY` : `markdown` déclaré contre `text` établi est
    vérifié, parce que le contrat le déclare compatible — pas parce que le
    détecteur aurait reconnu du Markdown.

    Sans `expected`, `format_verified` vaut `False` : un format détecté n'est pas
    un format vérifié.
    """
    detecte, motif = detect_format(path)
    if expected is None:
        return FormatEvidence(
            detected_format=detecte,
            format_verified=False,
            reason=f"{motif} ; aucune déclaration à corroborer",
        )
    if detecte is None:
        return FormatEvidence(
            detected_format=None,
            format_verified=False,
            reason=f"{motif} ; déclaration non corroborable",
        )
    if compatible(expected, detecte):
        return FormatEvidence(
            detected_format=detecte,
            format_verified=True,
            reason=f"{motif} ; compatible avec la déclaration",
        )
    return FormatEvidence(
        detected_format=detecte,
        format_verified=False,
        reason=f"{motif} ; déclaration incompatible avec les octets établis",
    )
