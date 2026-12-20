"""Laya Quality Gate — cœur déterministe (G5-A).

Aucun E/S : ni base, ni HTTP, ni LLM, ni Ollama, ni llama.cpp, aucune passe de
génération supplémentaire, aucun RETRY. Voir ADR-005.

Contrôles appliqués à chaque claim (C1..C4) et au contexte (C5) :

| id | contrôle        | vérifie                                              |
|----|-----------------|------------------------------------------------------|
| C1 | citation_in_context | le `chunk_id` cité résout dans le contexte fourni |
| C2 | source_traceable   | le segment porte une identité de provenance (SHA-256) |
| C3 | declared_format    | le segment déclare un format ET il est vérifié   |
| C4 | verbatim_span      | la quote apparaît verbatim dans le texte du chunk |
| C5 | context_sufficient | le contexte contient au moins un segment exploitable |

Statuts : `proven` = C1∧C2∧C3∧C4 ; `traced` = C1∧C2∧C3∧¬C4 ;
`unproven` = ¬C1 ∨ ¬C2 ∨ ¬C3.

Ordre des règles (fail-closed, ADR-004 §3) : C6 → declined → ¬C5 → aucune claim
→ claim `unproven` → toutes `proven` → sinon. `confidence_level` est **calculé**
ici : `refuse` ⇒ `low`, `answer` ⇒ `high` si toutes les claims sont `proven`,
`medium` sinon.

C3 ne dispose d'aucune donnée aujourd'hui : le corpus OKF est vide et les champs
`declared_format` / `format_verified` sont fournis par le contrat G3/G4, à venir.
En son absence, C3 échoue — fail-closed, sans repli tolérant. `high` reste donc
inatteignable tant que ce contrat n'est pas livré. C'est l'état correct : une
information manquante ne doit pas disparaître en silence.

C6 capte l'incapacité du Gate à obtenir un payload conforme : sortie non
parsable, exception, timeout. L'absence d'évaluateur sémantique **n'est pas**
C6 : elle est normale en v1.4 (ADR-005 §3) et le Gate n'a aucune dépendance à un
évaluateur.
"""
from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from ..schemas import (
    CheckId,
    ClaimStatus,
    ConfidenceLevel,
    ControlName,
    FailureKind,
    GateReason,
    LayaCheck,
    LayaClaim,
    LayaClaimReport,
    LayaContextSegment,
    LayaPayload,
    LayaResult,
    LayaVerdict,
    compatible,
)

__all__ = [
    "GATE_VERSION",
    "evaluate",
    "evaluate_from",
    "evaluate_raw",
    "normalize",
]

GATE_VERSION = "laya-gate-v1"

# Identité de provenance : SHA-256 hexadécimal complet. Vérifier la FORME plutôt
# qu'une liste de sentinelles : aucune valeur interdite à maintenir, et une
# étiquette aussi astucieuse que "sha256:unknown" échoue quand même.
_CONTENT_IDENTITY = re.compile(r"\A[0-9a-fA-F]{64}\Z")


def _is_content_identity(value: str | None) -> bool:
    """Une identité de provenance est un condensat, pas une étiquette."""
    return bool(value) and _CONTENT_IDENTITY.match(value) is not None


def normalize(text: str) -> str:
    """Normalisation N : Unicode NFC, blancs consécutifs réduits à un espace.

    `str.split()` sans argument découpe sur tout blanc Unicode (espace,
    tabulation, saut de ligne, NBSP, espaces fins…) ; le join réintroduit un
    seul espace. Les blancs de bord sont donc eux aussi réduits, ce qui rend N
    idempotent et évite qu'une quote bordée d'espaces échoue pour une raison non
    sémantique.

    La casse est **conservée** : une quote qui diffère de la source par la casse
    ne correspond pas (C4 failed). Une citation reformulée est donc `traced`, pas
    `proven` — c'est mesurable sur golden set (G6), pas un seuil arbitraire ici.
    """
    return " ".join(unicodedata.normalize("NFC", text).split())


def _gate_failure(kind: FailureKind) -> LayaResult:
    """C6 : le Gate n'a pas pu statuer. Refus, jamais élévation."""
    return LayaResult(
        verdict=LayaVerdict.REFUSE,
        confidence_level=ConfidenceLevel.LOW,
        reason=GateReason.GATE_FAILURE,
        declined=False,
        gate_version=GATE_VERSION,
        checks=[
            LayaCheck(id=CheckId.C6, control=ControlName.GATE_FAILURE, passed=False)
        ],
        failure_kind=kind,
    )


def _context_is_usable(segments: Sequence[LayaContextSegment]) -> bool:
    """C5 : au moins un segment porteur de texte. Un contexte vide est un refus."""
    return any(normalize(segment.text) for segment in segments)


def _index_segments(segments: Sequence[LayaContextSegment]) -> dict[str, LayaContextSegment]:
    """Premier segment gagnant en cas de `chunk_id` dupliqué.

    Un doublon est un défaut du Context Builder, pas du Gate : le Gate ne le
    corrige pas silencieusement, il retient l'occurrence qui a été effectivement
    fournie en premier.
    """
    index: dict[str, LayaContextSegment] = {}
    for segment in segments:
        index.setdefault(segment.chunk_id, segment)
    return index


def _evaluate_claim(
    claim: LayaClaim,
    claim_index: int,
    index: dict[str, LayaContextSegment],
) -> tuple[ClaimStatus, list[LayaCheck]]:
    """C1, C2, C3, C4 pour une claim, dans cet ordre. Aucun raccourci :
    tous les contrôles sont évalués et tracés, même après un échec."""
    checks: list[LayaCheck] = []
    segment = index.get(claim.chunk_id)

    # C1 — la citation existe-t-elle dans le contexte fourni ?
    c1 = segment is not None and bool(normalize(segment.text))
    checks.append(
        LayaCheck(
            id=CheckId.C1,
            control=ControlName.CITATION_IN_CONTEXT,
            passed=c1,
            claim_index=claim_index,
            evidence_chunk_id=claim.chunk_id if segment is not None else None,
            evidence_source=segment.source if segment is not None else None,
        )
    )

    # C2 — la provenance est-elle réelle ?
    # La provenance est l'identité de contenu : le SHA-256 COMPLET des octets de
    # la source, posé à l'ingestion (G3-T01). Le nom de fichier n'est pas une
    # identité. C'est la FORME du condensat qui est vérifiée — 64 caractères
    # hexadécimaux — et non une liste de valeurs interdites : "unknown",
    # "sha256:unknown", "" ou None échouent sans exception à maintenir.
    # Absente ⇒ fail-closed.
    c2 = segment is not None and _is_content_identity(segment.source_id)
    checks.append(
        LayaCheck(
            id=CheckId.C2,
            control=ControlName.SOURCE_TRACEABLE,
            passed=c2,
            claim_index=claim_index,
            evidence_chunk_id=claim.chunk_id if segment is not None else None,
            # l'évidence de C2 est la provenance vérifiée, pas la localisation
            evidence_source=segment.source_id if segment is not None else None,
        )
    )

    # C3 — le format déclaré par la source est-il présent, corroboré, ET
    # compatible avec le format effectivement établi sur les octets ?
    # Données fournies par G4 (déclaration OKF `format:` + détecteur).
    # Le Gate ne fait ici qu'une ÉGALITÉ de table : aucune interprétation de
    # vocabulaire. La compatibilité `markdown → text` est une décision du
    # contrat (`FORMAT_COMPATIBILITY`), pas du contrôle. Une valeur inconnue,
    # absente, ou absente des deux côtés vaut `compatible(...) == False` :
    # l'absence de preuve échoue comme une contradiction.
    c3 = (
        segment is not None
        and bool(normalize(segment.declared_format or ""))
        and segment.format_verified is True
        and compatible(segment.declared_format, segment.detected_format)
    )
    checks.append(
        LayaCheck(
            id=CheckId.C3,
            control=ControlName.DECLARED_FORMAT,
            passed=c3,
            claim_index=claim_index,
            evidence_chunk_id=claim.chunk_id if segment is not None else None,
            evidence_source=segment.source if segment is not None else None,
        )
    )

    # C4 — la quote est-elle verbatim dans le texte du chunk cité ?
    quote = normalize(claim.quote or "")
    haystack = normalize(segment.text) if segment is not None else ""
    c4 = bool(quote) and bool(haystack) and quote in haystack
    checks.append(
        LayaCheck(
            id=CheckId.C4,
            control=ControlName.VERBATIM_SPAN,
            passed=c4,
            claim_index=claim_index,
            evidence_chunk_id=claim.chunk_id if segment is not None else None,
            evidence_source=segment.source if segment is not None else None,
        )
    )

    if c1 and c2 and c3:
        status = ClaimStatus.PROVEN if c4 else ClaimStatus.TRACED
    else:
        status = ClaimStatus.UNPROVEN
    return status, checks


def evaluate(
    payload: LayaPayload,
    segments: Sequence[LayaContextSegment],
) -> LayaResult:
    """Cœur déterministe du Quality Gate. Fonction pure.

    `payload` : sortie structurée du générateur. `segments` : contexte tel que
    fourni par le Context Builder. Les deux sont des objets déjà validés : le
    parsing et la classification C6 appartiennent à `evaluate_raw` / `evaluate_from`.
    """
    context_ok = _context_is_usable(segments)
    checks: list[LayaCheck] = [
        LayaCheck(
            id=CheckId.C5,
            control=ControlName.CONTEXT_SUFFICIENT,
            passed=context_ok,
        )
    ]

    index = _index_segments(segments)
    reports: list[LayaClaimReport] = []
    statuses: list[ClaimStatus] = []
    for claim_index, claim in enumerate(payload.claims):
        status, claim_checks = _evaluate_claim(claim, claim_index, index)
        checks.extend(claim_checks)
        statuses.append(status)
        reports.append(
            LayaClaimReport(
                claim_index=claim_index,
                status=status,
                chunk_id=claim.chunk_id,
                quote=claim.quote or "",
                text=claim.text,
            )
        )

    if payload.declined:
        verdict, confidence, reason = (
            LayaVerdict.REFUSE,
            ConfidenceLevel.LOW,
            GateReason.DECLINED,
        )
    elif not context_ok:
        verdict, confidence, reason = (
            LayaVerdict.REFUSE,
            ConfidenceLevel.LOW,
            GateReason.CONTEXT_INSUFFICIENT,
        )
    elif not reports:
        # Aucune affirmation à vérifier : une liste de claims vide ne prouve
        # rien. Fail-closed — un vide ne vaut pas `high` (ADR-004 §3).
        verdict, confidence, reason = (
            LayaVerdict.REFUSE,
            ConfidenceLevel.LOW,
            GateReason.NO_CLAIMS,
        )
    elif ClaimStatus.UNPROVEN in statuses:
        verdict, confidence, reason = (
            LayaVerdict.REFUSE,
            ConfidenceLevel.LOW,
            GateReason.CLAIM_UNPROVEN,
        )
    elif all(status is ClaimStatus.PROVEN for status in statuses):
        verdict, confidence, reason = (
            LayaVerdict.ANSWER,
            ConfidenceLevel.HIGH,
            GateReason.ALL_CLAIMS_PROVEN,
        )
    else:
        # Toutes `traced` ou `proven`, au moins une `traced`.
        verdict, confidence, reason = (
            LayaVerdict.ANSWER,
            ConfidenceLevel.MEDIUM,
            GateReason.PARTIAL_TRACEABILITY,
        )

    return LayaResult(
        verdict=verdict,
        confidence_level=confidence,
        reason=reason,
        declined=payload.declined,
        gate_version=GATE_VERSION,
        checks=checks,
        claims=reports,
        answer_text=_rebuild_answer(reports) if verdict is LayaVerdict.ANSWER else None,
    )


def _rebuild_answer(reports: Sequence[LayaClaimReport]) -> str:
    """Texte affiché = reconstruction depuis les claims. Aucun texte libre.

    Les claims refusées ne sont jamais affichées : un refus n'affiche rien.
    """
    return "\n\n".join(report.text for report in reports)


def evaluate_raw(
    raw: str | bytes | Mapping[str, Any],
    segments: Sequence[LayaContextSegment],
) -> LayaResult:
    """Wrapper C6 : valide l'entrée brute, sans Retry et sans appel sortant.

    Sortie non parsable, schéma non conforme ou type inattendu ⇒ C6
    `unparsable_output` (fail-closed). Un champ inattendu est traité comme une
    sortie non conforme : `LayaPayload` interdit les champs inconnus.
    """
    try:
        if isinstance(raw, (bytes, bytearray)):
            raw = raw.decode("utf-8")
        if isinstance(raw, str):
            data = json.loads(raw)
        elif isinstance(raw, Mapping):
            data = dict(raw)
        else:
            raise TypeError(f"payload de type {type(raw).__name__} non supporté")
        payload = LayaPayload.model_validate(data)
    except TimeoutError:
        return _gate_failure(FailureKind.TIMEOUT)
    except Exception:
        return _gate_failure(FailureKind.UNPARSABLE_OUTPUT)
    return evaluate(payload, segments)


def evaluate_from(
    load: Callable[[], str | bytes | Mapping[str, Any]],
    segments: Sequence[LayaContextSegment],
) -> LayaResult:
    """Wrapper C6 : reçoit la sortie brute d'un appelant, l'I/O reste chez lui.

    Le Gate n'appelle aucun service ; il encadre seulement la frontière où la
    sortie peut manquer (`load` lève) ou ne pas être conforme (`evaluate_raw`).
    `timeout` vient nécessairement de l'appelant : sans appel, il n'y a pas de
    délai à dépasser.
    """
    try:
        raw = load()
    except TimeoutError:
        return _gate_failure(FailureKind.TIMEOUT)
    except Exception:
        return _gate_failure(FailureKind.EXCEPTION)
    return evaluate_raw(raw, segments)
