"""
Schemas v6.0 — Prof IA Engineer (AMD BC-250)
====================================
Modèles Pydantic et dataclasses partagés.
"""
from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


@dataclass(slots=True)
class ConversationRecord:
    """Regroupe les données de conversation pour _persist_conversation (SRP)."""
    session_id: str
    query: str
    response: str
    context: str | None
    chunks: list[dict[str, Any]]
    rag_used: bool
    threshold: float
    elapsed_ms: int
    model_name: str = ""
    id: str = ""


class ChatRequest(BaseModel):
    """Requête /chat — bornes de la frontière HTTP, pas du moteur.

    `query` est strippée avant d'être mesurée : `"   "` n'est pas une question.
    `top_k` est borné au nombre de chunks qu'un 7B peut porter utilement ;
    `threshold` reste dans le domaine du cosinus ([0, 1]) — le `or` de main.py
    confondait `0.0` (tout accepter) et `None` (défaut serveur).
    """

    model_config = ConfigDict(str_strip_whitespace=True)

    query: str = Field(min_length=1, max_length=4000)
    # `conversations.session_id` est un VARCHAR(255) NOT NULL : une valeur plus
    # longue serait tronquée ou rejetée par PostgreSQL, une valeur vide ne
    # désigne aucune session.
    session_id: str | None = Field(default=None, min_length=1, max_length=255)
    top_k: int | None = Field(default=None, ge=1, le=50)
    threshold: float | None = Field(default=None, ge=0.0, le=1.0)


class FeedbackRequest(BaseModel):
    """Feedback humain sur une conversation (alimente response_evaluations).

    `conversation_id` est une colonne `UUID` avec clé étrangère : laisser passer
    une chaîne libre produisait une erreur asyncpg en 500 au lieu d'un refus net.
    """

    conversation_id: str
    human_rating: int | None = Field(default=None, ge=1, le=5)   # NULL si non noté
    human_feedback: str | None = Field(default=None, max_length=5000)
    is_golden: bool = False               # marque la réponse comme exemplaire

    @field_validator("conversation_id")
    @classmethod
    def _valider_uuid(cls, valeur: str) -> str:
        """Vérifie le format UUID sans changer le type transmis à asyncpg.

        La colonne est un `UUID` : une chaîne libre produisait une erreur asyncpg
        en 500. On garde `str` pour ne pas faire rippler le type jusqu'à
        `save_feedback` et `FeedbackResponse`, qui n'ont aucune raison de changer.
        """
        try:
            uuid.UUID(valeur)
        except (ValueError, AttributeError) as erreur:
            raise ValueError(f"conversation_id n'est pas un UUID : {valeur!r}") from erreur
        return valeur


class FeedbackResponse(BaseModel):
    status: str
    conversation_id: str
    is_golden: bool


class HealthResponse(BaseModel):
    status: str
    embeddings: str = "ok"
    reranker: str = "ok"
    version: str
    database: str
    llama: str
    gpu: str
    embedding_model: str


# ── Laya Quality Gate (G5-A — cœur déterministe) ──────────────────────────────
# Voir ADR-005. Ces schémas décrivent le CONTRAT du Gate, pas son câblage :
# aucun E/S ici. Le Gate pur est dans `api/laya/gate.py`.
#
# `confidence_level` est CALCULÉ par le Gate : il n'existe volontairement aucune
# voie pour qu'une valeur extérieure entre dans le calcul (aucun champ
# `confidence_level` sur LayaPayload ni sur LayaClaim).


class ConfidenceLevel(StrEnum):
    """Énumération de chaînes. Jamais un flottant (maître §3 règle 4, ADR-004 §4)."""

    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class LayaVerdict(StrEnum):
    ANSWER = "answer"
    REFUSE = "refuse"


class GateReason(StrEnum):
    """Décision machine : enum fermé, jamais une chaîne libre (ADR-005 §6)."""

    GATE_FAILURE = "gate_failure"
    DECLINED = "declined"
    CONTEXT_INSUFFICIENT = "context_insufficient"
    NO_CLAIMS = "no_claims"
    CLAIM_UNPROVEN = "claim_unproven"
    ALL_CLAIMS_PROVEN = "all_claims_proven"
    PARTIAL_TRACEABILITY = "partial_traceability"


class FailureKind(StrEnum):
    """Cause de C6. Distingue les pannes pour l'audit (aucune ne se masque)."""

    UNPARSABLE_OUTPUT = "unparsable_output"
    EXCEPTION = "exception"
    TIMEOUT = "timeout"


class ClaimStatus(StrEnum):
    PROVEN = "proven"
    TRACED = "traced"
    UNPROVEN = "unproven"


class CheckId(StrEnum):
    C1 = "C1"
    C2 = "C2"
    C3 = "C3"
    C4 = "C4"
    C5 = "C5"
    C6 = "C6"


class ControlName(StrEnum):
    CITATION_IN_CONTEXT = "citation_in_context"
    SOURCE_TRACEABLE = "source_traceable"
    DECLARED_FORMAT = "declared_format"
    VERBATIM_SPAN = "verbatim_span"
    CONTEXT_SUFFICIENT = "context_sufficient"
    GATE_FAILURE = "gate_failure"


class DocumentFormat(StrEnum):
    """Vocabulaire FERMÉ des formats documentaires (décision XZ D2).

    Quatre valeurs, volontairement en retrait du pipeline : `html` n'est pas
    supporté, et `pptx` / `xlsx` / `audio` / `video` restent ingérables mais sans
    valeur canonique — donc sans déclaration possible, donc C3 fail-closed. Une
    valeur hors de cet ensemble n'est jamais acceptée : pas de repli, pas de
    valeur par défaut.
    """

    MARKDOWN = "markdown"
    TEXT = "text"
    PDF = "pdf"
    DOCX = "docx"


# Table de compatibilité canonique : format DÉCLARÉ → format ÉTABLI sur les
# octets. Elle appartient au contrat G4, pas au détecteur ni au Gate : le
# détecteur ne dit jamais « ceci est du Markdown », il dit `detected = text`,
# et c'est ici que `markdown` est reconnu compatible avec `text`.
# Fermée, non mutable, sans compatibilité implicite. Versionnée avec le code.
FORMAT_COMPATIBILITY: Mapping[str, str] = MappingProxyType(
    {
        DocumentFormat.MARKDOWN.value: DocumentFormat.TEXT.value,
        DocumentFormat.TEXT.value: DocumentFormat.TEXT.value,
        DocumentFormat.PDF.value: DocumentFormat.PDF.value,
        DocumentFormat.DOCX.value: DocumentFormat.DOCX.value,
    }
)


def compatible(declared: str | None, detected: str | None) -> bool:
    """Le format déclaré est-il compatible avec le format établi ?

    Fail-closed : une entrée vide, hors vocabulaire, ou absente vaut `False`, et
    la comparaison est **exacte** — « MARKDOWN » n'est pas `markdown`, c'est une
    valeur inconnue. Tolérer une graphie non canonique reviendrait à accepter une
    déclaration qui n'est pas celle du vocabulaire. Aucune interprétation libre :
    la table ci-dessus est la seule source de vérité.
    """
    if not declared or not detected:
        return False
    attendu = FORMAT_COMPATIBILITY.get(declared)
    return attendu is not None and attendu == detected


class LayaClaim(BaseModel):
    """Une affirmation affichée, reliée à un chunk du contexte.

    `quote` est optionnel ET peut être vide : les deux cas produisent C4 failed
    (donc `traced` si C1-C3 passent). Ils sont distincts d'un `chunk_id`
    inconnu, qui produit C1 failed et donc `unproven`.

    `chunk_id` est **obligatoire** : une affirmation sans identifiant de chunk
    n'est pas vérifiable et n'a pas à exister.

    `extra="forbid"` : une clé inconnue signale une sortie non conforme au
    contrat — cohérent avec `LayaPayload` et avec le schéma fourni au
    générateur. Ignorer silencieusement une clé laisserait passer une sortie
    qui n'est pas celle du contrat.
    """

    model_config = ConfigDict(extra="forbid")

    text: str
    chunk_id: str
    quote: str | None = None


class LayaPayload(BaseModel):
    """Sortie structurée du générateur, seule entrée du Gate (hors contexte).

    `extra="forbid"` : à la frontière LLM, un champ inconnu signale une sortie
    non conforme au contrat — fail-closed, donc refus. Rien n'est deviné.
    """

    model_config = ConfigDict(extra="forbid")

    declined: bool = False
    claims: list[LayaClaim] = Field(default_factory=list)


class LayaContextSegment(BaseModel):
    """Un segment de contexte, tel que fourni par le Context Builder.

    `chunk_id` et `text` sont le minimum vérifiable.

    `source_id` est l'identité de provenance : SHA-256 **complet** des octets de
    la source, fourni par l'ingestion (G3-T01). C'est elle que C2 vérifie — le nom
    de fichier n'est pas une identité.

    `source` reste une information de présentation ou de localisation ; elle ne
    remplace pas `source_id`.

    `declared_format` et `format_verified` appartiennent au contrat G4 : tant
    qu'ils ne sont pas fournis, C3 échoue en fail-closed. Ils ne sont ni calculés
    ni suppléés par le Gate.

    `detected_format` est le format ÉTABLI sur les octets par l'ingestion. Il
    peut valoir `None` : des octets non rattachables à un format du vocabulaire
    ne sont pas « du texte par défaut ». C'est la table `FORMAT_COMPATIBILITY`
    qui décide si un format déclaré est compatible avec ce format établi.
    """

    chunk_id: str
    text: str
    source: str = ""
    source_id: str | None = None
    declared_format: str | None = None
    format_verified: bool | None = None
    detected_format: str | None = None


class LayaCheck(BaseModel):
    """Trace d'un contrôle : quoi, passé ou non, sur quelle preuve."""

    id: CheckId
    control: ControlName
    passed: bool
    claim_index: int | None = None
    evidence_chunk_id: str | None = None
    evidence_source: str | None = None


class LayaClaimReport(BaseModel):
    """Écho d'une claim pour permettre de recalculer le verdict à l'audit."""

    claim_index: int
    status: ClaimStatus
    chunk_id: str
    quote: str
    text: str


class LayaResult(BaseModel):
    """Verdict du Gate. `confidence_level` est calculé, jamais reçu.

    `answer_text` est reconstruit depuis les claims et n'existe que si le
    verdict est `answer` : aucun texte libre hors claims n'est affiché.
    """

    verdict: LayaVerdict
    confidence_level: ConfidenceLevel
    reason: GateReason
    declined: bool = False
    gate_version: str
    checks: list[LayaCheck] = Field(default_factory=list)
    claims: list[LayaClaimReport] = Field(default_factory=list)
    answer_text: str | None = None
    failure_kind: FailureKind | None = None


# ── D1 : sortie structurée du générateur ──────────────────────────────────────
# Le générateur doit produire EXACTEMENT le contrat que le Quality Gate consomme :
# `LayaPayload`. Il n'existe donc pas de second contrat — celui du fournisseur
# n'est qu'une projection de celui-ci, et un test vérifie que les deux restent
# d'accord (champs, obligatoires, champs inconnus interdits).
#
# Rappel important : ce schéma guide le fournisseur mais ne garantit rien à lui seul.
# `chunk_id` reste une chaîne libre côté modèle ; c'est C1, dans le Gate, qui
# refuse une provenance inventée. D1 ne fabrique jamais d'identifiant.

STRUCTURED_OUTPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "declined": {"type": "boolean"},
        "claims": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "text": {"type": "string"},
                    "chunk_id": {"type": "string"},
                    "quote": {"type": "string"},
                },
                "required": ["text", "chunk_id"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["declined", "claims"],
    "additionalProperties": False,
}


# ── D2 : contrat HTTP de `/chat` quand le Quality Gate tranche ────────────────
# Ce contrat décrit ce que l'API expose APRÈS une évaluation du Quality Gate.
# `/chat` n'est pas câblé : tous les champs du verdict sont facultatifs, donc la
# réponse actuelle — qui ignore le Gate — reste valide. G5-T09 les remplira.
#
# Décisions, ancrées dans l'audit du dépôt :
#
# - **HTTP 200, refus dans le corps.** Le client affiche pour tout rejet
#   « Erreur de connexion au serveur » ; un 4xx pour un refus de Gate
#   afficherait un message faux. `/chat` répond déjà 200 sans résultat RAG.
# - **Un refus n'affiche jamais le texte du modèle** : un validateur l'interdit.
# - **`confidence_level` est un enum**, jamais un flottant (ADR-004 §4), et
#   `low` implique toujours un refus.
# - **`failure_kind` n'est pas exposé** : `reason=gate_failure` suffit ; le
#   détail technique reste dans le résultat du Gate, pour les journaux.
# - **Aucun contrat parallèle** : les échos de claims réutilisent
#   `LayaClaimReport`, le modèle du Gate.

LAYA_REFUSAL_MESSAGE = (
    "Je ne peux pas fournir de réponse vérifiable à partir des documents "
    "disponibles. Aucune affirmation traçable n'a pu être établie, donc je "
    "m'abstiens plutôt que de citer une source non prouvée."
)


class ChatSource(BaseModel):
    """Une source affichée, avec l'identité qui permet de la vérifier.

    `chunk_id` et `source_id` sont facultatifs : une réponse produite sans Gate
    n'en porte pas. `verified` indique si la provenance documentaire de cette
    source a été corroborée — c'est le seul indicateur de confiance d'une
    source, et il ne vaut pas « le score de pertinence ».
    """

    rank: int
    text: str
    score: float
    source: str
    chunk_id: str | None = None
    source_id: str | None = None
    verified: bool | None = None


class ChatResponse(BaseModel):
    """Réponse de `POST /chat`.

    Les champs `verdict`, `confidence_level`, `reason` et `claims` décrivent le
    verdict du Quality Gate. Ils valent `None` tant que le Gate n'a pas été
    appliqué : ce qui est le cas aujourd'hui, et ne casse donc rien.

    Invariants garantis par le modèle :

    - un refus affiche exactement `LAYA_REFUSAL_MESSAGE`, jamais le texte du
      modèle — une réponse non vérifiée ne peut pas être présentée comme
      vérifiée ;
    - `confidence_level = low` implique `verdict = refuse` ;
    - une acceptation doit porter un texte.
    """

    response: str
    sources: list[ChatSource]
    session_id: str
    rag_used: bool
    chunks_retrieved: int
    response_time_ms: int
    conversation_id: str = ""

    # Verdict du Quality Gate — `None` quand le Gate n'a pas été appliqué.
    verdict: LayaVerdict | None = None
    confidence_level: ConfidenceLevel | None = None
    reason: GateReason | None = None
    claims: list[LayaClaimReport] | None = None

    @model_validator(mode="after")
    def _verifier_coherence_verdict(self) -> ChatResponse:
        if self.verdict is None:
            return self
        if self.verdict is LayaVerdict.REFUSE:
            if self.response != LAYA_REFUSAL_MESSAGE:
                raise ValueError(
                    "un refus doit afficher le message de refus défini, jamais "
                    "le texte non vérifié du générateur"
                )
            if self.confidence_level is not ConfidenceLevel.LOW:
                raise ValueError("un refus implique confidence_level = low")
        elif self.verdict is LayaVerdict.ANSWER and not self.response.strip():
            raise ValueError("une acceptation doit porter une réponse")
        return self
