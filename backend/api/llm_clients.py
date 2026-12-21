"""
Clients LLM — Implémentations concrètes du protocole LLMClient.

Deux fournisseurs sont disponibles :
- LlamaCppClient : le client canonique (llama-server :8081, ADR-002/003).
- OllamaLLMClient : legacy, conservé pour compatibilité descendante.
"""

from __future__ import annotations

from .protocols import (
    GenerationError,
    GenerationTimeoutError,
    GenerationUnavailableError,
    InvalidGenerationResponseError,
)


def _generation_error(exc: Exception) -> GenerationError:
    """Traduit une panne fournisseur en erreur typée (cause chaînée par l'appelant)."""
    import httpx

    detail = f"fournisseur LLM en échec : {type(exc).__name__}: {exc}"
    if isinstance(exc, (httpx.TimeoutException, TimeoutError)):
        return GenerationTimeoutError(detail)
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        if status in (408, 504):
            return GenerationTimeoutError(detail)
        if status >= 500:
            return GenerationUnavailableError(detail)
        return InvalidGenerationResponseError(detail)
    if isinstance(exc, (httpx.TransportError, ConnectionError)):
        return GenerationUnavailableError(detail)
    if isinstance(exc, (ValueError, KeyError, IndexError, TypeError, AttributeError)):
        return InvalidGenerationResponseError(detail)
    return GenerationError(detail)


def _require_text(content: object) -> str:
    """Une réponse vide ou non textuelle n'est pas une génération réussie."""
    if not isinstance(content, str) or not content.strip():
        raise InvalidGenerationResponseError("réponse du fournisseur vide ou non textuelle")
    return content


class LlamaCppClient:
    """Client LLM via llama-server (API OpenAI-compatible)."""

    def __init__(self, url: str, model: str, options: dict):
        self.url = url
        self.model = model
        self.options = options
        import httpx
        self._client = httpx.AsyncClient(timeout=180.0)

    async def generate(self, prompt: str, system: str) -> str:
        try:
            response = await self._client.post(
                f"{self.url}/v1/chat/completions",
                json={
                    "model": self.model,
                    "messages": [
                        {"role": "system", "content": system},
                        {"role": "user", "content": prompt},
                    ],
                    "stream": False,
                },
            )
            response.raise_for_status()
            content = response.json()["choices"][0]["message"]["content"]
        except Exception as exc:
            raise _generation_error(exc) from exc
        return _require_text(content)

    async def generate_structured(
        self,
        prompt: str,
        system: str,
        schema: dict,
        *,
        options: dict | None = None,
        timeout: float | None = None,
    ) -> str:
        """Sortie contrainte par schéma JSON via response_format."""
        body_options = options if options is not None else self.options
        body = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt},
            ],
            "stream": False,
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "prof_ai_engineer_payload",
                    "schema": schema,
                    "strict": True,
                },
            },
        }
        for cle in ("temperature", "top_p", "top_k"):
            if cle in body_options:
                body[cle] = body_options[cle]
        if "num_predict" in body_options:
            body["max_tokens"] = body_options["num_predict"]
        try:
            resp = await self._client.post(
                f"{self.url}/v1/chat/completions",
                json=body,
                timeout=timeout or 180.0,
            )
            resp.raise_for_status()
            content = resp.json()["choices"][0]["message"]["content"]
        except Exception as exc:
            raise _generation_error(exc) from exc
        return _require_text(content)

    async def check_health(self) -> bool:
        try:
            r = await self._client.get(f"{self.url}/health")
            r.raise_for_status()
            return True
        except Exception:
            return False

    async def close(self):
        await self._client.aclose()


class OllamaLLMClient:
    """Ollama implementation of LLMClient protocol (legacy, conservé)."""

    def __init__(self, host: str, model: str, options: dict):
        self.host = host
        self.model = model
        self.options = options
        import httpx
        self._client = httpx.AsyncClient(timeout=180.0)

    async def generate(self, prompt: str, system: str) -> str:
        try:
            response = await self._client.post(
                f"{self.host}/api/generate",
                json={
                    "model": self.model,
                    "prompt": prompt,
                    "system": system,
                    "stream": False,
                    "options": self.options,
                },
            )
            response.raise_for_status()
            content = response.json().get("response")
        except Exception as exc:
            raise _generation_error(exc) from exc
        return _require_text(content)

    async def generate_structured(
        self,
        prompt: str,
        system: str,
        schema: dict,
        *,
        options: dict | None = None,
        timeout: float | None = None,
    ) -> str:
        body_options = options if options is not None else self.options
        payload = {
            "model": self.model,
            "prompt": prompt,
            "system": system,
            "stream": False,
            "format": schema,
            "options": body_options,
        }
        try:
            resp = await self._client.post(
                f"{self.host}/api/generate",
                json=payload,
                timeout=timeout or 180.0,
            )
            resp.raise_for_status()
            content = resp.json().get("response")
        except Exception as exc:
            raise _generation_error(exc) from exc
        return _require_text(content)

    async def check_health(self) -> bool:
        try:
            r = await self._client.get(f"{self.host}/api/tags")
            r.raise_for_status()
            return True
        except Exception:
            return False

    async def close(self):
        await self._client.aclose()
