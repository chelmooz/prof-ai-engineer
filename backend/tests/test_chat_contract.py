"""D2 — contrat HTTP de `/chat` quand le Quality Gate tranche.

Ce ticket définit un CONTRAT, pas un câblage : `/chat` reste inchangé et le
Quality Gate n'est pas appelé. Les champs du verdict sont donc **facultatifs** —
une réponse sans Gate reste valide — et G5-T09 les remplira.

Décisions structurantes, toutes ancrées dans l'audit du dépôt :

- **HTTP 200, refus dans le corps.** Le client affiche, pour tout rejet,
  « Erreur de connexion au serveur » : un
  4xx afficherait un message factuellement faux. Et `/chat` répond déjà 200
  quand le RAG ne renvoie rien — un refus est une évaluation réussie, pas une
  panne.
- **Un refus n'affiche jamais le texte du modèle.** Le contrat l'interdit
  explicitement, et un validateur le rend impossible à contourner par un
  futures câblage.
- **`confidence_level` est l'enum, jamais un flottant** (ADR-004 §4).
- **Aucun contrat parallèle** : les échos de claims réutilisent le modèle du
  Gate, `LayaClaimReport`.
"""
from __future__ import annotations

from typing import get_args, get_origin

import pytest
from pydantic import ValidationError

from api.schemas import (
    LAYA_REFUSAL_MESSAGE,
    ChatResponse,
    ChatSource,
    ClaimStatus,
    ConfidenceLevel,
    GateReason,
    LayaClaimReport,
    LayaVerdict,
)


def _sources_legacy() -> list[dict]:
    return [{"rank": 1, "text": "extrait", "score": 0.91, "source": "guide.md"}]


# ── 1. Compatibilité : le chemin actuel reste valide ──────────────────────────

class TestCompatibiliteAscendante:
    def test_reponse_sans_gate_reste_valide(self):
        reponse = ChatResponse(
            response="Réponse en prose, sans contrôle qualité.",
            sources=_sources_legacy(),
            session_id="s1",
            rag_used=True,
            chunks_retrieved=3,
            response_time_ms=42,
        )
        assert reponse.verdict is None
        assert reponse.confidence_level is None
        assert reponse.reason is None
        assert reponse.claims is None

    def test_sources_historiques_accepted(self):
        reponse = ChatResponse(
            response="x", sources=_sources_legacy(), session_id="s", rag_used=True,
            chunks_retrieved=1, response_time_ms=1,
        )
        assert reponse.sources[0].rank == 1
        assert reponse.sources[0].chunk_id is None
        assert reponse.sources[0].source_id is None
        assert reponse.sources[0].verified is None

    def test_aucun_champ_verdict_obligatoire(self):
        assert ChatResponse.model_fields["verdict"].default is None
        assert ChatResponse.model_fields["confidence_level"].default is None
        assert ChatResponse.model_fields["reason"].default is None


# ── 2. Acceptation ───────────────────────────────────────────────────────────

class TestReponseAcceptee:
    def test_verdict_answer(self):
        reponse = ChatResponse(
            response="Le pare-feu inspecte les flux HTTP.",
            sources=[
                {
                    "rank": 1, "text": "extrait", "score": 0.91, "source": "guide.md",
                    "chunk_id": "a25dc1b5ed7c7800#0",
                    "source_id": "a" * 64,
                    "verified": True,
                }
            ],
            session_id="s1", rag_used=True, chunks_retrieved=1, response_time_ms=10,
            verdict=LayaVerdict.ANSWER,
            confidence_level=ConfidenceLevel.HIGH,
            reason=GateReason.ALL_CLAIMS_PROVEN,
            claims=[
                LayaClaimReport(
                    claim_index=0,
                    status=ClaimStatus.PROVEN,
                    chunk_id="a25dc1b5ed7c7800#0",
                    quote="inspecte les flux HTTP",
                    text="Le pare-feu inspecte les flux HTTP.",
                )
            ],
        )
        assert reponse.verdict is LayaVerdict.ANSWER
        assert reponse.confidence_level is ConfidenceLevel.HIGH
        assert reponse.reason is GateReason.ALL_CLAIMS_PROVEN
        assert reponse.claims[0].status is ClaimStatus.PROVEN
        assert reponse.sources[0].verified is True

    def test_sources_conservent_la_provenance(self):
        source = ChatSource(rank=1, text="t", score=0.5, source="s.md",
                            chunk_id="a25dc1b5ed7c7800#0", source_id="a" * 64)
        assert source.chunk_id.startswith("a25dc1b5")
        assert len(source.source_id) == 64

    def test_reponse_accepted_non_vide(self):
        with pytest.raises(ValidationError):
            ChatResponse(
                response="", sources=[], session_id="s", rag_used=True,
                chunks_retrieved=0, response_time_ms=1,
                verdict=LayaVerdict.ANSWER,
            )


# ── 3. Rejet : fail-closed dans le contrat ───────────────────────────────────

class TestReponseRejetee:
    def test_refus_avec_le_message_defini(self):
        reponse = ChatResponse(
            response=LAYA_REFUSAL_MESSAGE,
            sources=[],
            session_id="s1", rag_used=True, chunks_retrieved=3, response_time_ms=12,
            verdict=LayaVerdict.REFUSE,
            confidence_level=ConfidenceLevel.LOW,
            reason=GateReason.CLAIM_UNPROVEN,
        )
        assert reponse.verdict is LayaVerdict.REFUSE
        assert reponse.confidence_level is ConfidenceLevel.LOW
        assert reponse.reason is GateReason.CLAIM_UNPROVEN

    @pytest.mark.parametrize(
        ("raison", "confiance"),
        [
            (GateReason.DECLINED, ConfidenceLevel.LOW),
            (GateReason.CONTEXT_INSUFFICIENT, ConfidenceLevel.LOW),
            (GateReason.NO_CLAIMS, ConfidenceLevel.LOW),
            (GateReason.CLAIM_UNPROVEN, ConfidenceLevel.LOW),
            (GateReason.GATE_FAILURE, ConfidenceLevel.LOW),
        ],
    )
    def test_toutes_les_raisons_de_refus(self, raison, confiance):
        reponse = ChatResponse(
            response=LAYA_REFUSAL_MESSAGE, sources=[], session_id="s", rag_used=True,
            chunks_retrieved=0, response_time_ms=1,
            verdict=LayaVerdict.REFUSE, confidence_level=confiance, reason=raison,
        )
        assert reponse.reason is raison

    def test_le_texte_du_modele_est_interdit_lors_d_un_refus(self):
        """Le cœur du fail-closed : on ne peut pas afficher une réponse non vérifiée."""
        with pytest.raises(ValidationError):
            ChatResponse(
                response="Le pare-feu inspecte les flux HTTP, selon le guide.",
                sources=[], session_id="s", rag_used=True,
                chunks_retrieved=1, response_time_ms=1,
                verdict=LayaVerdict.REFUSE,
                confidence_level=ConfidenceLevel.LOW,
                reason=GateReason.CLAIM_UNPROVEN,
            )

    def test_le_message_de_refus_est_explicite_sur_l_absence_de_preuve(self):
        lower = LAYA_REFUSAL_MESSAGE.lower()
        assert "vérifiable" in lower or "vérifi" in lower
        assert len(LAYA_REFUSAL_MESSAGE) > 30, "un refus doit s'expliquer, pas être vide"


# ── 4-5. Contraintes de forme ────────────────────────────────────────────────

class TestContraintesDeForme:
    @pytest.mark.parametrize("valeur", ["0.96", "HIGH", "certain", 0.96, None])
    def test_confidence_hors_enum_refusee(self, valeur):
        with pytest.raises(ValidationError):
            ChatResponse(
                response=LAYA_REFUSAL_MESSAGE, sources=[], session_id="s",
                rag_used=True, chunks_retrieved=0, response_time_ms=1,
                verdict=LayaVerdict.REFUSE, confidence_level=valeur,
                reason=GateReason.DECLINED,
            )

    def test_confiance_vide_implique_un_refus(self):
        """`low` implique refuse : le contrat ne doit pas permettre l'inverse."""
        with pytest.raises(ValidationError):
            ChatResponse(
                response=LAYA_REFUSAL_MESSAGE, sources=[], session_id="s",
                rag_used=True, chunks_retrieved=0, response_time_ms=1,
                verdict=LayaVerdict.REFUSE,
                confidence_level=ConfidenceLevel.HIGH,
                reason=GateReason.DECLINED,
            )

    def test_reason_est_un_enum_ferme(self):
        with pytest.raises(ValidationError):
            ChatResponse(
                response=LAYA_REFUSAL_MESSAGE, sources=[], session_id="s",
                rag_used=True, chunks_retrieved=0, response_time_ms=1,
                verdict=LayaVerdict.REFUSE, confidence_level=ConfidenceLevel.LOW,
                reason="les citations sont douteuses",
            )

    def test_aucun_score_flottant_de_confiance(self):
        flottants = {
            nom for nom, champ in ChatResponse.model_fields.items()
            if champ.annotation is float
        }
        assert flottants == set(), "aucun flottant ne doit porter la confiance"

    def test_verdict_est_reconnu_seulement(self):
        for valeur in ("answer", "refuse"):
            ChatResponse(
                response="x", sources=[], session_id="s", rag_used=True,
                chunks_retrieved=0, response_time_ms=1,
                verdict=valeur, confidence_level=ConfidenceLevel.HIGH,
                reason=GateReason.ALL_CLAIMS_PROVEN,
            ) if valeur == "answer" else ChatResponse(
                response=LAYA_REFUSAL_MESSAGE, sources=[], session_id="s",
                rag_used=True, chunks_retrieved=0, response_time_ms=1,
                verdict=valeur, confidence_level=ConfidenceLevel.LOW,
                reason=GateReason.DECLINED,
            )
        with pytest.raises(ValidationError):
            ChatResponse(
                response="x", sources=[], session_id="s", rag_used=True,
                chunks_retrieved=0, response_time_ms=1, verdict="partiel",
            )


# ── 6-7. Sources et échos de claims ──────────────────────────────────────────

class TestSourcesEtEchoDeClaims:
    def test_sources_vides_autorisees_lors_d_un_refus(self):
        reponse = ChatResponse(
            response=LAYA_REFUSAL_MESSAGE, sources=[], session_id="s", rag_used=True,
            chunks_retrieved=0, response_time_ms=1,
            verdict=LayaVerdict.REFUSE, confidence_level=ConfidenceLevel.LOW,
            reason=GateReason.CONTEXT_INSUFFICIENT,
        )
        assert reponse.sources == []

    def test_sources_heritees_du_pas_a_pas_existent(self):
        """Le contrat ne duplique pas la provenance : elle vient des chunks."""
        reponse = ChatResponse(
            response="x", sources=_sources_legacy(), session_id="s", rag_used=True,
            chunks_retrieved=1, response_time_ms=1,
        )
        assert reponse.sources[0].source == "guide.md"
        assert reponse.sources[0].verified is None

    def test_echo_de_claims_avec_statuts_melanges(self):
        reponse = ChatResponse(
            response="x", sources=[], session_id="s", rag_used=True,
            chunks_retrieved=2, response_time_ms=1,
            verdict=LayaVerdict.ANSWER, confidence_level=ConfidenceLevel.MEDIUM,
            reason=GateReason.PARTIAL_TRACEABILITY,
            claims=[
                LayaClaimReport(claim_index=0, status=ClaimStatus.PROVEN,
                                chunk_id="a#0", quote="q", text="A"),
                LayaClaimReport(claim_index=1, status=ClaimStatus.TRACED,
                                chunk_id="a#1", quote="", text="B"),
            ],
        )
        assert [c.status for c in reponse.claims] == [
            ClaimStatus.PROVEN, ClaimStatus.TRACED
        ]

    def test_reponse_serialisee_expose_le_verdict(self):
        reponse = ChatResponse(
            response=LAYA_REFUSAL_MESSAGE, sources=[], session_id="s", rag_used=True,
            chunks_retrieved=0, response_time_ms=1,
            verdict=LayaVerdict.REFUSE, confidence_level=ConfidenceLevel.LOW,
            reason=GateReason.DECLINED,
        )
        donnees = reponse.model_dump(mode="json")
        assert donnees["verdict"] == "refuse"
        assert donnees["confidence_level"] == "low"
        assert donnees["reason"] == "declined"
        # les clés historiques restent présentes : le client n'est pas cassé
        assert {"response", "sources", "session_id", "rag_used",
                "chunks_retrieved", "response_time_ms"} <= set(donnees)


# ── 8-9. Un seul contrat : cohérence avec le Gate ────────────────────────────

class TestCoherenceAvecLeGate:
    def test_les_champs_du_verdict_existent_cote_gate(self):
        from api.laya.gate import GATE_VERSION
        from api.schemas import LayaResult

        for nom in ("verdict", "confidence_level", "reason"):
            assert nom in ChatResponse.model_fields, f"{nom} absent du contrat HTTP"
            assert nom in LayaResult.model_fields, f"{nom} absent du résultat du Gate"
        # `gate_version` reste interne au Gate : utile en journal, inutile à l'API
        assert "gate_version" in LayaResult.model_fields
        assert "gate_version" not in ChatResponse.model_fields
        assert isinstance(GATE_VERSION, str) and GATE_VERSION

    def test_les_echo_de_claims_ne_sont_pas_dupliques(self):
        """Un seul modèle pour les claims : celui du Gate."""
        assert ChatResponse.model_fields["claims"].annotation is not None
        from api.schemas import LayaResult

        annotation_http = ChatResponse.model_fields["claims"].annotation
        annotation_gate = LayaResult.model_fields["claims"].annotation

        # le contrat HTTP rend la liste facultative, le Gate la fournit toujours :
        # on désemballe l'Optional avant de comparer le type de l'élément
        elements_http = get_args(annotation_http)[0]
        assert get_origin(elements_http) is list
        assert get_args(elements_http)[0] is get_args(annotation_gate)[0]
        assert get_args(elements_http)[0] is LayaClaimReport

    def test_aucune_champ_failure_kind_expose(self):
        """Le Gate distingue les pannes C6 ; le contrat HTTP, non.

        `reason=gate_failure` suffit à l'utilisateur et à l'opérateur. Le détail
        technique reste dans le résultat du Gate, disponible pour les journaux.
        """
        assert "failure_kind" not in ChatResponse.model_fields
        assert GateReason.GATE_FAILURE.value == "gate_failure"
