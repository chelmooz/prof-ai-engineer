"""
Generator — Génération de réponses et prompts.

Responsabilité : générer la réponse finale via le LLM injecté (Ollama)
et construire les prompts système / complet (logique pure, testable).
"""

from __future__ import annotations

from ..config import get_settings
from ..protocols import (
    GenerationError,
    GenerationTimeoutError,
    InvalidGenerationResponseError,
    LLMClient,
    StructuredOutputError,
)
from ..schemas import STRUCTURED_OUTPUT_SCHEMA, LayaClaim, LayaPayload

__all__ = ["Generator"]


class Generator:
    """
    Génère la réponse finale via le LLM injecté (Ollama).

    DIP : LLMClient injecté (pas de httpx direct).
    Construit les prompts système / complet (logique pure, testable).
    """

    @staticmethod
    def _build_system_prompt(system_prompt: str = "") -> str:
        """Prompt système par défaut contient les éléments clés."""
        if system_prompt:
            return system_prompt
        return (
            "Tu es un assistant pédagogique spécialisé en cybersécurité et "
            "administration réseau (TSSR, AIS, DevOps). "
            "Réponds en français de manière structurée et pédagogique. "
            "Cite toujours tes sources entre parenthèses, exemple : (Source : nom_du_document). "
            "Utilise les sources fournies dans le contexte pour justifier tes réponses. "
            "Si l'information est absente du contexte, réponds : "
            "« Je ne trouve pas cette information dans les documents disponibles. »"
        )

    @staticmethod
    def _build_full_prompt(query: str, context: str | None = None) -> str:
        """Prompt complet inclut contexte et question."""
        if context:
            return (
                f"Contexte (sources documentaires) :\n{context}\n\n"
                f"Question : {query}"
            )
        return (
            f"Question : {query}\n\n"
            "Aucun document pertinent trouvé dans la base. "
            "Si tu ne peux pas répondre avec les documents disponibles, "
            "dis-le clairement sans inventer d'information."
        )

    @staticmethod
    def _build_claims_system_prompt() -> str:
        """Contrat de sortie structurée, énoncé au générateur (D1).

        Les règles qui comptent :

        - `chunk_id` doit être **recopié mot pour mot** depuis un marqueur
          `[Source n — <source> — <chunk_id>]` du CONTEXTE. S'il n'y a pas de
          marqueur, il n'y a pas de claim : ne jamais inventer d'identifiant.
        - `quote` est un extrait **verbatim** du texte du chunk cité.
        - Si l'information n'est pas dans le contexte, ou si aucune source ne
          permet de l'appuyer, répondre `declined: true` avec `claims: []`.
        - Répondre **uniquement** avec l'objet JSON demandé, sans texte autour.
        """
        return (
            "Tu es un assistant pédagogique spécialisé en cybersécurité et "
            "administration réseau (TSSR, AIS, DevOps).\n"
            "Tu réponds en français, et UNIQUEMENT par un objet JSON :\n"
            '{"declined": <bool>, "claims": [{"text": <string>, '
            '"chunk_id": <string>, "quote": <string>}]}\n'
            "Règles impératives :\n"
            "1. Chaque affirmation doit être Supportée par le CONTEXTE.\n"
            "2. `chunk_id` : recopie mot pour mot l'identifiant figurant dans le "
            "marqueur [Source n — <source> — <chunk_id>] du CONTEXTE. "
            "N'invente jamais un identifiant ; s'il n'y en a pas, tu declines.\n"
            "3. `quote` : extrait mot pour mot du texte du chunk cité.\n"
            "4. Si l'information est absente du contexte, ou si aucune source ne "
            "la soutient : \"declined\": true et \"claims\": [].\n"
            "5. Aucun texte en dehors de l'objet JSON."
        )

    def __init__(self, llm_client: LLMClient):
        self.llm_client = llm_client

    async def generate(
        self,
        query: str,
        context: str | None = None,
        system_prompt: str = "",
    ) -> str:
        """Générer une réponse via le client LLM injecté.

        Rend un texte non vide ou lève `GenerationError` : jamais de message
        d'erreur ni de chaîne vide à la place d'une réponse.
        """
        safe_system = self._build_system_prompt(system_prompt)
        full_prompt = self._build_full_prompt(query, context)
        try:
            reponse = await self.llm_client.generate(full_prompt, safe_system)
        except TimeoutError as exc:
            raise GenerationTimeoutError(f"génération expirée : {exc}") from exc
        if not isinstance(reponse, str) or not reponse.strip():
            raise InvalidGenerationResponseError("réponse vide ou non textuelle")
        return reponse

    async def generate_claims(
        self,
        query: str,
        context: str | None = None,
    ) -> LayaPayload:
        """Sortie structurée conforme au contrat du Quality Gate (D1).

        Utilise generate_structured avec le schéma JSON et le timeout de
        génération. Fail-closed : une sortie illisible, un champ manquant,
        un type faux, une structure inconnue ou une claim sans `chunk_id`
        lèvent StructuredOutputError.
        """
        system = self._build_claims_system_prompt()
        prompt = self._build_full_prompt(query, context)

        try:
            brut = await self.llm_client.generate_structured(
                prompt,
                system,
                STRUCTURED_OUTPUT_SCHEMA,
                timeout=get_settings().GENERATION_TIMEOUT_S,
            )
        except StructuredOutputError:
            raise
        except TimeoutError as exc:
            raise GenerationTimeoutError(f"génération expirée : {exc}") from exc
        except Exception as exc:
            raise GenerationError(f"génération structurée échouée : {exc}") from exc

        # validate via evaluate_raw pour C6
        from . import evaluate_raw

        data = evaluate_raw(brut)

        claims = []
        for item in data.get("claims", []):
            if not isinstance(item, dict):
                raise StructuredOutputError(
                    f"claim invalide : attendu un dict, reçu {type(item).__name__}"
                )
            chunk_id = item.get("chunk_id", "")
            text = item.get("text", "")
            quote = item.get("quote")
            try:
                claims.append(LayaClaim(text=text, chunk_id=chunk_id, quote=quote))
            except ValueError as exc:  # pydantic.ValidationError en hérite
                raise StructuredOutputError(f"claim non conforme : {exc}") from exc

        try:
            return LayaPayload(declined=data.get("declined", False), claims=claims)
        except ValueError as exc:
            raise StructuredOutputError(f"payload non conforme : {exc}") from exc
