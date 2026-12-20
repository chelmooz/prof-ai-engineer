"""D1 — sortie structurée du générateur.

Le générateur doit produire EXACTEMENT le contrat que le Quality Gate consomme :
`LayaPayload`. Aucun contrat parallèle n'est inventé ici.

Règles non négociables de ce module de tests :

- aucune conversion heuristique : du texte libre ne doit JAMAIS devenir une claim ;
- aucune provenance inventée : un `chunk_id` est recopié ou absent, jamais fabriqué ;
- fail-closed : toute sortie non conforme lève `StructuredOutputError`, sans Retry.

La garde-fou du tokenizer mocké de `conftest.py` n'est pas nécessaire ici : aucun
chunker n'est appelé, donc le tokenizer n'intervient pas.
"""
from __future__ import annotations

import json

import pytest

from api.protocols import StructuredOutputError
from api.rag_engine import Generator
from api.schemas import (
    STRUCTURED_OUTPUT_SCHEMA,
    LayaClaim,
    LayaPayload,
)

CONTEXTE = (
    "[Source 1 — guide_securite.md — a25dc1b5ed7c7800#0]\n"
    "Le pare-feu inspecte les flux HTTP en profondeur.\n"
)


# ── Fakes ─────────────────────────────────────────────────────────────────────

class _ClientFauxTexte:
    """Client qui renvoie toujours la même chaîne brute, sans jamais valider."""

    def __init__(self, reponse: str):
        self.reponse = reponse
        self.appels: list[tuple[str, str]] = []
        self.appels_structures: list[tuple[str, str]] = []

    async def generate(self, prompt: str, system: str) -> str:
        self.appels.append((prompt, system))
        return self.reponse

    async def generate_structured(self, prompt, system, schema, **kwargs):
        self.appels_structures.append((prompt, system))
        return self.reponse


class _ClientFauxStructuré:
    """Client qui suit l'interface structurée en restituant une charge utile."""

    def __init__(self, charge: str):
        self.charge = charge
        self.schema_recu = None
        self.prompt_recu = None
        self.system_recu = None

    async def generate_structured(self, prompt, system, schema, **kwargs):
        self.prompt_recu, self.system_recu, self.schema_recu = prompt, system, schema
        return self.charge

    async def generate(self, prompt: str, system: str) -> str:
        return self.charge


def _generateur(client) -> Generator:
    return Generator(client)


async def _generer(réponse: str) -> LayaPayload:
    generateur = _generateur(_ClientFauxTexte(réponse))
    return await generateur.generate_claims(query="Que fait le pare-feu ?", context=CONTEXTE)


# ── 1-4 : charges utiles valides ─────────────────────────────────────────────

class TestChargesValides:
    async def test_declined(self):
        payload = await _generer(json.dumps({"declined": True, "claims": []}))
        assert payload.declined is True
        assert payload.claims == []

    async def test_declined_implicite_equivalent(self):
        """Le contrat n'impose pas la présence explicite de `declined`."""
        payload = await _generer(json.dumps({"claims": []}))
        assert payload.declined is False

    async def test_une_claim(self):
        charge = {
            "declined": False,
            "claims": [
                {
                    "text": "Le pare-feu inspecte les flux HTTP.",
                    "chunk_id": "a25dc1b5ed7c7800#0",
                    "quote": "inspecte les flux HTTP",
                }
            ],
        }
        payload = await _generer(json.dumps(charge))
        assert len(payload.claims) == 1
        assert payload.claims[0].chunk_id == "a25dc1b5ed7c7800#0"
        assert payload.claims[0].quote == "inspecte les flux HTTP"

    async def test_plusieurs_claims(self):
        charge = {
            "declined": False,
            "claims": [
                {"text": "A", "chunk_id": "a25dc1b5ed7c7800#0", "quote": "pare-feu"},
                {"text": "B", "chunk_id": "a25dc1b5ed7c7800#1", "quote": "journal"},
            ],
        }
        payload = await _generer(json.dumps(charge))
        assert [c.chunk_id for c in payload.claims] == [
            "a25dc1b5ed7c7800#0",
            "a25dc1b5ed7c7800#1",
        ]

    async def test_chunk_id_reproduit_tel_quel(self):
        """La valeur vient du modèle qui la recopie ; D1 ne la retouche pas."""
        identifiant = "a25dc1b5ed7c7800#7"
        charge = {
            "declined": False,
            "claims": [{"text": "x", "chunk_id": identifiant, "quote": "q"}],
        }
        payload = await _generer(json.dumps(charge))
        assert payload.claims[0].chunk_id == identifiant

    async def test_quote_absente_autorisee_par_le_contrat(self):
        """`quote` est optionnel côté contrat ; C4 traitera l'absence."""
        charge = {
            "declined": False,
            "claims": [{"text": "x", "chunk_id": "a25dc1b5ed7c7800#0"}],
        }
        payload = await _generer(json.dumps(charge))
        assert payload.claims[0].quote is None


# ── 5-9 : sorties non conformes, fail-closed ──────────────────────────────────

class TestSortiesNonConformes:
    @pytest.mark.parametrize(
        "charge",
        [
            "{pas du json",
            "",
            "   ",
            "Voici ma réponse : le pare-feu inspecte les flux.",
            "[1, 2, 3]",
            "null",
            "42",
        ],
        ids=["invalide", "vide", "blanc", "prose", "liste", "nul", "nombre"],
    )
    async def test_json_invalide(self, charge):
        with pytest.raises(StructuredOutputError):
            await _generer(charge)

    @pytest.mark.parametrize(
        "charge",
        [
            '{"declined": false, "claims": [{"chunk_id": "a#0", "quote": "q"}]}',
            '{"declined": false, "claims": [{"text": "x", "quote": "q"}]}',
        ],
        ids=["sans-text", "sans-chunk_id"],
    )
    async def test_champ_obligatoire_absent(self, charge):
        with pytest.raises(StructuredOutputError):
            await _generer(charge)

    @pytest.mark.parametrize(
        "charge",
        [
            '{"declined": false, "claims": "pas une liste"}',
            '{"declined": false, "claims": {"text": "x"}}',
            '{"declined": false, "claims": ["une chaîne"]}',
            '{"declined": [], "claims": []}',
        ],
        ids=["claims-chaine", "claims-objet", "claim-chaine", "declined-liste"],
    )
    async def test_mauvais_type(self, charge):
        with pytest.raises(StructuredOutputError):
            await _generer(charge)

    async def test_claim_sans_chunk_id(self):
        charge = {
            "declined": False,
            "claims": [{"text": "Le pare-feu inspecte.", "quote": "pare-feu"}],
        }
        with pytest.raises(StructuredOutputError):
            await _generer(json.dumps(charge))

    @pytest.mark.parametrize(
        "charge",
        [
            '{"declined": false, "claims": [], "score": 0.9}',
            '{"declined": false, "claims": [], "confidence_level": "high"}',
        ],
        ids=["score", "confidence_level"],
    )
    async def test_structure_inconnue(self, charge):
        with pytest.raises(StructuredOutputError):
            await _generer(charge)

    async def test_champ_inconnu_dans_une_claim(self):
        charge = {
            "declined": False,
            "claims": [{"text": "x", "chunk_id": "a#0", "verifie": True}],
        }
        with pytest.raises(StructuredOutputError):
            await _generer(json.dumps(charge))


# ── 10 : aucune conversion heuristique ────────────────────────────────────────

class TestPasDeConversionHeuristique:
    @pytest.mark.parametrize(
        "texte_libre",
        [
            "Le pare-feu inspecte les flux HTTP en profondeur.",
            "D'après le guide (Source : guide_securite.md), le pare-feu inspecte les flux.",
            "Je ne trouve pas cette information dans les documents disponibles.",
            "[Source 1] Le pare-feu inspecte les flux HTTP.",
            "1. Le pare-feu inspecte les flux\n2. Il journalise",
        ],
    )
    async def test_texte_libre_jamais_converti(self, texte_libre):
        with pytest.raises(StructuredOutputError):
            await _generer(texte_libre)

    async def test_aucune_claim_fabrique(self):
        """Échec = exception, et le retour n'est jamais un payload partiel."""
        generateur = _generateur(_ClientFauxTexte("Le pare-feu inspecte les flux."))
        with pytest.raises(StructuredOutputError):
            await generateur.generate_claims(query="q", context=CONTEXTE)


# ── 11 : fournisseur non conforme ─────────────────────────────────────────────

class TestFournisseurNonConforme:
    async def test_client_qui_leve(self):
        class _ClientEnPanne:
            async def generate_structured(self, prompt, system, schema, **kwargs):
                raise RuntimeError("fournisseur indisponible")

            async def generate(self, prompt, system) -> str:
                return ""

        generateur = Generator(_ClientEnPanne())
        with pytest.raises(StructuredOutputError):
            await generateur.generate_claims(query="q", context=CONTEXTE)

    async def test_aucun_retry(self):
        """Un appel, un seul : l'échec ne relance rien."""
        appels = 0

        class _ClientCompte:
            async def generate_structured(self, prompt, system, schema, **kwargs):
                nonlocal appels
                appels += 1
                return "{invalide"

            async def generate(self, prompt, system) -> str:
                return ""

        generateur = Generator(_ClientCompte())
        with pytest.raises(StructuredOutputError):
            await generateur.generate_claims(query="q", context=CONTEXTE)
        assert appels == 1


# ── 12 : non-régression du générateur existant ───────────────────────────────

class TestNonRegressionGenerateurExistant:
    async def test_generate_reste_du_texte_libre(self):
        client = _ClientFauxTexte("Réponse en prose.")
        generateur = _generateur(client)
        resultat = await generateur.generate(query="q", context=CONTEXTE)
        assert resultat == "Réponse en prose."
        assert isinstance(resultat, str)

    async def test_generate_inaltere_par_generate_claims(self):
        """Les deux chemins coexistent : rien n'est redirigé de l'un vers l'autre."""
        client = _ClientFauxTexte(json.dumps({"declined": False, "claims": []}))
        generateur = _generateur(client)
        await generateur.generate(query="q", context=CONTEXTE)
        await generateur.generate_claims(query="q", context=CONTEXTE)
        assert len(client.appels) == 1
        assert len(client.appels_structures) == 1


# ── Contrat canonique : un seul, cohérent avec les schémas ───────────────────

class TestContratCanonique:
    def test_schema_reflete_les_champs_du_payload(self):
        assert set(STRUCTURED_OUTPUT_SCHEMA["properties"]) == set(LayaPayload.model_fields)

    def test_schema_reflete_les_champs_de_une_claim(self):
        item = STRUCTURED_OUTPUT_SCHEMA["properties"]["claims"]["items"]
        assert set(item["properties"]) == set(LayaClaim.model_fields)

    def test_obligatoires_du_schema_egal_aux_champs_obligatoires(self):
        item = STRUCTURED_OUTPUT_SCHEMA["properties"]["claims"]["items"]
        requis_modele = {n for n, f in LayaClaim.model_fields.items() if f.is_required()}
        assert set(item["required"]) == requis_modele
        assert requis_modele == {"text", "chunk_id"}, "chunk_id reste obligatoire"

    def test_schema_interdit_les_champs_inconnus_comme_le_modele(self):
        assert STRUCTURED_OUTPUT_SCHEMA["additionalProperties"] is False
        item = STRUCTURED_OUTPUT_SCHEMA["properties"]["claims"]["items"]
        assert item["additionalProperties"] is False

    async def test_le_client_recoit_le_schema(self):
        client = _ClientFauxStructuré(json.dumps({"declined": False, "claims": []}))
        generateur = _generateur(client)
        await generateur.generate_claims(query="q", context=CONTEXTE)
        assert client.schema_recu == STRUCTURED_OUTPUT_SCHEMA

    async def test_le_prompt_demande_le_chunk_id_et_renonce(self):
        client = _ClientFauxStructuré(json.dumps({"declined": False, "claims": []}))
        generateur = _generateur(client)
        await generateur.generate_claims(query="q", context=CONTEXTE)
        system = client.system_recu.lower()
        assert "chunk_id" in system
        assert "declined" in system
        assert "verbatim" in system or "mot pour mot" in system


# ── Intégration du seam réel : OllamaLLMClient → Generator ───────────────────

class TestSeamReelOllama:
    async def test_aller_retour_client_reel_vers_generateur(self, monkeypatch):
        """Vrai client, vrai générateur : seul le transport HTTP est simulé."""
        from api.dependencies import OllamaLLMClient

        charge = json.dumps(
            {
                "declined": False,
                "claims": [
                    {
                        "text": "Le pare-feu inspecte les flux HTTP.",
                        "chunk_id": "a25dc1b5ed7c7800#0",
                        "quote": "inspecte les flux HTTP",
                    }
                ],
            }
        )
        corps_capturé = {}

        class _Réponse:
            def raise_for_status(self):
                return None

            def json(self):
                return {"response": charge}

        class _ClientHTTP:
            async def post(self, url, json=None, timeout=None):
                corps_capturé["url"] = url
                corps_capturé["json"] = json
                return _Réponse()

            async def aclose(self):
                return None

        client = OllamaLLMClient("http://ollama:11434", "qwen3:14b", {"temperature": 0.0})
        client._client = _ClientHTTP()

        generateur = Generator(client)
        payload = await generateur.generate_claims(query="Que fait le pare-feu ?", context=CONTEXTE)

        assert isinstance(payload, LayaPayload)
        assert payload.claims[0].chunk_id == "a25dc1b5ed7c7800#0"
        # la requête porte bien le contrat structuré
        assert corps_capturé["json"]["format"] == STRUCTURED_OUTPUT_SCHEMA
        assert corps_capturé["json"]["stream"] is False

    async def test_reponse_non_conforme_du_client_reel(self):
        from api.dependencies import OllamaLLMClient

        class _RéponseVide:
            def raise_for_status(self):
                return None

            def json(self):
                return {"response": "Le pare-feu inspecte les flux."}

        class _ClientHTTP:
            async def post(self, url, json=None, timeout=None):
                return _RéponseVide()

            async def aclose(self):
                return None

        client = OllamaLLMClient("http://ollama:11434", "qwen3:14b", {})
        client._client = _ClientHTTP()
        with pytest.raises(StructuredOutputError):
            await Generator(client).generate_claims(query="q", context=CONTEXTE)
