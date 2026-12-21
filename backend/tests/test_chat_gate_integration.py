"""G5-T09 — le Quality Gate est branché sur le chemin actif `/chat`.

Chaîne désormais réelle :

    retrieval → to_laya_segment → contexte (avec chunk_id) → generate_claims
             → laya.gate.evaluate → ChatResponse (verdict, confiance, refus)

Ce que ces tests verrouillent :

- une réponse documentaire ne peut plus être produite par le chemin texte libre ;
- un refus n'affiche jamais le texte non vérifié du générateur ;
- le contexte montré au modèle et le contexte vérifié par le Gate sont le MÊME
  objet — pas deux constructions qui pourraient diverger.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from api.laya.gate import evaluate
from api.main import _build_context, _build_sources, chat
from api.protocols import StructuredOutputError
from api.rag_engine import Retriever
from api.schemas import (
    LAYA_REFUSAL_MESSAGE,
    ChatRequest,
    ChatSource,
    ClaimStatus,
    ConfidenceLevel,
    GateReason,
    LayaVerdict,
)

SOURCE_ID = "a25dc1b5ed7c780059d19e35e346ecf738e7350365521cf263bb64573c9e32e5"
TEXTE = "Le pare-feu applicatif inspecte les flux HTTP en profondeur."


# ── Fabriques ─────────────────────────────────────────────────────────────────

def _chunk(chunk_id=f"{SOURCE_ID[:16]}#0", *, declare="markdown", verified=True,
           text=TEXTE, source="guide_securite.md"):
    """Chunk de retrieval conforme au contrat G3/G4."""
    metadata = {
        "source": source,
        "source_id": SOURCE_ID,
        "chunk_id": chunk_id,
        "detected_format": "text",
    }
    if declare is not None:
        metadata["declared_format"] = declare
    if verified is not None:
        metadata["format_verified"] = verified
    return {"text": text, "metadata": metadata, "score": 0.91, "rank": 1}


class _RagComplet:
    """Double de RAGEngine : aucun modele, aucun reseau, aucun DB."""

    def __init__(self, chunks, payload=None, erreur=None):
        self._chunks = chunks
        self._payload = payload
        self._erreur = erreur
        self.generate_claims_calls = 0
        self.generate_structure_appele = False
        # La generation texte libre n'a plus a exister sur le chemin conforme.
        self.generate = None
        self.texte_libre = "REPONSE LIBRE INTERDITE"

    async def retrieve(self, query, top_k=5, threshold=0.72):
        return list(self._chunks)

    async def generate_claims(self, query, context=None):
        self.generate_claims_calls += 1
        self.generate_structure_appele = True
        if self._erreur is not None:
            raise self._erreur
        return self._payload

async def _appeler(rag):
    return await chat(ChatRequest(query="Que fait le pare-feu ?"), rag, None)


# ── 1. Chemin conforme : réponse autorisée ────────────────────────────────────

class TestCheminConforme:
    @pytest.fixture
    def charge(self):
        return json.dumps(
            {
                "declined": False,
                "claims": [
                    {
                        "text": "Le pare-feu inspecte les flux HTTP.",
                        "chunk_id": f"{SOURCE_ID[:16]}#0",
                        "quote": "inspecte les flux HTTP",
                    }
                ],
            }
        )

    async def test_reponse_autorisee_avec_verdict(self, charge):
        from api.schemas import LayaPayload

        chunk = _chunk()
        payload = LayaPayload.model_validate(json.loads(charge))
        rag = _RagComplet([chunk], payload=payload)

        reponse = await _appeler(rag)

        assert reponse.verdict is LayaVerdict.ANSWER
        assert reponse.confidence_level is ConfidenceLevel.HIGH
        assert reponse.reason is GateReason.ALL_CLAIMS_PROVEN
        assert reponse.claims[0].status is ClaimStatus.PROVEN
        assert "pare-feu" in reponse.response
        assert reponse.response != rag.texte_libre

    async def test_le_chemin_texte_libre_n_est_plus_utilise(self, charge):
        from api.schemas import LayaPayload

        rag = _RagComplet([_chunk()], payload=LayaPayload.model_validate(json.loads(charge)))
        await _appeler(rag)
        assert rag.generate_claims_calls == 1
        assert rag.generate is None, "aucune generation documentaire en texte libre"

    async def test_sources_exposent_la_provenance(self, charge):
        from api.schemas import LayaPayload

        rag = _RagComplet([_chunk()], payload=LayaPayload.model_validate(json.loads(charge)))
        reponse = await _appeler(rag)
        source = reponse.sources[0]
        assert isinstance(source, ChatSource)
        assert source.chunk_id == f"{SOURCE_ID[:16]}#0"
        assert source.source_id == SOURCE_ID
        assert source.verified is True, "la source soutient une affirmation prouvée"

    async def test_champs_historiques_conerves(self, charge):
        from api.schemas import LayaPayload

        rag = _RagComplet([_chunk()], payload=LayaPayload.model_validate(json.loads(charge)))
        reponse = await _appeler(rag)
        donnees = reponse.model_dump(mode="json")
        assert donnees["session_id"]
        assert donnees["chunks_retrieved"] == 1
        assert "response_time_ms" in donnees
        assert donnees["rag_used"] is True


# ── 2-4. Rejets : fail-closed ────────────────────────────────────────────────

class TestCheminsRejetes:
    async def test_generation_structurée_refuse_avec_contrat_declined(self):
        """Contexte vide + modèle qui renonce : `declined`, pas une réponse vide."""
        from api.schemas import LayaPayload

        rag = _RagComplet([], payload=LayaPayload(declined=True, claims=[]))
        reponse = await _appeler(rag)
        assert reponse.verdict is LayaVerdict.REFUSE
        assert reponse.confidence_level is ConfidenceLevel.LOW
        assert reponse.reason is GateReason.DECLINED
        assert reponse.response == LAYA_REFUSAL_MESSAGE

    async def test_echec_de_generation_prime_sur_contexte(self):
        """Sans contexte exploitable : court-circuit (pas d'appel LLM), refus declined.

        Le modele ne doit jamais etre appele sans preuve ; une erreur de generation
        ne peut donc pas primer sur l absence de contexte.
        """
        rag = _RagComplet([], payload=None, erreur=StructuredOutputError("rien"))
        reponse = await _appeler(rag)
        assert reponse.verdict is LayaVerdict.REFUSE
        assert reponse.reason is GateReason.DECLINED
        assert reponse.response == LAYA_REFUSAL_MESSAGE
        assert rag.generate_claims_calls == 0

    async def test_chunk_sans_chunk_id_n_entre_pas_dans_le_gate(self):
        """Un chunk sans identité est non conforme : il n'est ni cité ni vérifié."""
        from api.schemas import LayaPayload

        chunk_sans_id = {
            "text": TEXTE, "metadata": {"source": "vieux.pdf"},
            "score": 0.5, "rank": 1,
        }
        rag = _RagComplet(
            [chunk_sans_id], payload=LayaPayload(declined=False, claims=[])
        )
        reponse = await _appeler(rag)
        assert reponse.verdict is LayaVerdict.REFUSE
        assert reponse.sources == [], "aucune source non traçable n'est présentée"

    async def test_incompatibilite_declare_detecte_refuse(self):
        """C3 échoue : un `pdf` déclaré sur des octets de texte ne passe pas."""
        from api.schemas import LayaPayload

        chunk = _chunk(declare="pdf", verified=False)
        payload = LayaPayload(
            claims=[
                {
                    "text": "Le pare-feu inspecte les flux HTTP.",
                    "chunk_id": f"{SOURCE_ID[:16]}#0",
                    "quote": "inspecte les flux HTTP",
                }
            ]
        )
        charge = LayaPayload.model_validate(payload)
        reponse = await _appeler(_RagComplet([chunk], payload=charge))
        assert reponse.verdict is LayaVerdict.REFUSE
        assert reponse.reason is GateReason.CLAIM_UNPROVEN
        assert reponse.confidence_level is ConfidenceLevel.LOW
        assert reponse.response == LAYA_REFUSAL_MESSAGE

    async def test_declined_par_le_modele(self):
        from api.schemas import LayaPayload

        chunk = _chunk()
        reponse = await _appeler(
            _RagComplet([chunk], payload=LayaPayload(declined=True, claims=[]))
        )
        assert reponse.verdict is LayaVerdict.REFUSE
        assert reponse.reason is GateReason.DECLINED
        assert reponse.response == LAYA_REFUSAL_MESSAGE

    async def test_generation_structuree_impossible(self):
        """Échec de génération structurée : refus, jamais de texte libre en repli."""
        chunk = _chunk()
        rag = _RagComplet([chunk], erreur=StructuredOutputError("sortie non conforme"))
        reponse = await _appeler(rag)
        assert reponse.verdict is LayaVerdict.REFUSE
        assert reponse.confidence_level is ConfidenceLevel.LOW
        assert reponse.reason is GateReason.GATE_FAILURE
        assert reponse.response == LAYA_REFUSAL_MESSAGE
        assert reponse.response != rag.texte_libre

    async def test_une_claim_non_prouvee_refuse_le_tout(self):
        """D3 : une seule claim `unproven` fait tomber la réponse entière."""
        from api.schemas import LayaPayload

        chunks = [_chunk(), _chunk(chunk_id=f"{SOURCE_ID[:16]}#1", text="Autre passage.")]
        payload = LayaPayload.model_validate(
            {
                "declined": False,
                "claims": [
                    {"text": "A", "chunk_id": f"{SOURCE_ID[:16]}#0", "quote": "pare-feu"},
                    {"text": "B", "chunk_id": "chunk-inexistant#0", "quote": "inventé"},
                ],
            }
        )
        reponse = await _appeler(_RagComplet(chunks, payload=payload))
        assert reponse.verdict is LayaVerdict.REFUSE
        assert reponse.reason is GateReason.CLAIM_UNPROVEN
        assert reponse.response == LAYA_REFUSAL_MESSAGE


# ── 5-6. Le Gate reste le seul juge, et le contexte est le même objet ─────────

class TestIntegriteDuChemin:
    def test_le_contexte_expose_le_chunk_id_au_modele(self):
        segment = Retriever.to_laya_segment(_chunk())
        rag_used, contexte = _build_context([segment])
        assert rag_used is True
        assert segment.chunk_id in contexte
        assert segment.source in contexte
        assert contexte.startswith("[Source 1 — ")

    def test_syntaxe_du_marqueur_identique_a_celle_attendue_par_d1(self):
        """Le prompt D1 annonce `[Source n — <source> — <chunk_id>]`.

        Si les deux divergeaient, le modèle recopierait un identifiant extrait
        d'une syntaxe qui n'existe pas dans le contexte qu'il reçoit.
        """
        segment = Retriever.to_laya_segment(_chunk())
        _, contexte = _build_context([segment])
        attendu = f"[Source 1 — {segment.source} — {segment.chunk_id}]"
        assert attendu in contexte

    def test_contexte_vide_si_aucun_segment(self):
        rag_used, contexte = _build_context([])
        assert rag_used is False
        assert contexte is None

    def test_le_contexte_du_gate_est_le_contexte_du_modele(self):
        """Un seul et même segment alimente le marqueur et le contrôle C1."""
        from api.schemas import LayaPayload

        chunk = _chunk()
        segment = Retriever.to_laya_segment(chunk)
        _, contexte = _build_context([segment])
        verdict = evaluate(
            LayaPayload.model_validate(
                {
                    "declined": False,
                    "claims": [
                        {"text": "x", "chunk_id": segment.chunk_id, "quote": "pare-feu"}
                    ],
                }
            ),
            [segment],
        )
        assert segment.chunk_id in contexte
        assert any(
            c.id.value == "C1" and c.passed for c in verdict.checks
        ), "le chunk cité est bien celui montré au modèle"

    def test_sources_non_citees_ne_sont_pas_verifiees(self):
        """`verified` = la source soutient au moins une affirmation PROVEN."""
        from api.schemas import LayaPayload

        segment = Retriever.to_laya_segment(_chunk())
        # aucune claim : aucune source citée, donc rien n'est vérifié
        verdict = evaluate(LayaPayload(declined=False, claims=[]), [segment])
        sources = _build_sources([_chunk()], [segment], verdict)
        assert sources[0].verified is None

    def test_une_source_tradecitee_est_non_verifiee(self):
        from api.schemas import LayaPayload

        segment = Retriever.to_laya_segment(_chunk())
        verdict = evaluate(
            LayaPayload.model_validate(
                {
                    "declined": False,
                    "claims": [
                        {"text": "x", "chunk_id": segment.chunk_id, "quote": ""}
                    ],
                }
            ),
            [segment],
        )
        sources = _build_sources([_chunk()], [segment], verdict)
        assert sources[0].verified is False, "citée mais non prouvée"


# ── Le Gate n'a reçu aucun nouveau pouvoir ───────────────────────────────────

class TestGateInchange:
    def test_purete_du_gate(self):
        from pathlib import Path

        source = (Path(__file__).parent.parent / "api" / "laya" / "gate.py").read_text(
            encoding="utf-8"
        )
        for interdit in ("httpx", "asyncpg", "requests", "urlopen", "socket"):
            assert interdit not in source

    def test_le_chat_appelle_bien_le_gate(self):
        """Preuve que l'orchestration passe par la fonction publique du Gate."""
        import api.main as main

        assert hasattr(main, "evaluate_raw"), "le chemin actif doit importer le Gate"
        source = Path(main.__file__).read_text(encoding="utf-8")
        assert "from .laya.gate import evaluate_raw" in source
        assert "verdict = evaluate_raw(" in source
