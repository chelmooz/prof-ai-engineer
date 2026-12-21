"""
Clients d'embeddings — Implémentations concrètes du protocole EmbeddingProvider.

Respecte les décisions ADR relatives à la pile d'inférence :
- LlamaCppEmbeddings : embeddings via llama-server :8082 (G6-T02).
- LocalEmbeddingProvider : legacy (torch + sentence-transformers), levée
  d'ImportError en conteneur (dépendances retirées).
- Tokenizer BGE-M3 : fichiers tokenizer uniquement, pas de poids, chargement
  local ou repli HF selon BGE_M3_ALLOW_HF_FALLBACK.
- LlamaCppReranker : reranker via llama-server :8083 (étape 4, G3).
"""

from __future__ import annotations

import logging

import numpy as np

logger = logging.getLogger(__name__)

__all__ = ["LlamaCppEmbeddings", "LlamaCppReranker", "get_bge_m3_tokenizer", "BGE_M3_NAME"]


BGE_M3_NAME = "BAAI/bge-m3"


# ── LlamaCppEmbeddings ──────────────────────────────────────────────────────

class LlamaCppEmbeddings:
    """Embeddings via llama-server dédié (ADR-006 §3)."""

    DIMENSION = 1024  # contrat rag_chunks — vector(1024)

    def __init__(
        self,
        url: str,
        batch_size: int = 4,
        query_instruction: str | None = None,
    ):
        self.url = url
        self.batch_size = batch_size
        self.query_instruction = query_instruction
        import httpx
        self._client = httpx.Client(timeout=180.0)

    def encode(self, texts: list[str]) -> np.ndarray:
        if not texts:
            raise ValueError("lot vide — rien à embarquer")
        lignes = []
        for debut in range(0, len(texts), self.batch_size):
            lot = texts[debut : debut + self.batch_size]
            resp = self._client.post(f"{self.url}/embedding", json={"input": lot})
            resp.raise_for_status()
            for élément in resp.json():
                vecteur = élément["embedding"][0]
                if len(vecteur) != self.DIMENSION:
                    raise ValueError(
                        f"embedding {len(vecteur)}-d — contrat {self.DIMENSION}-d violé"
                    )
                lignes.append(vecteur)
        return np.asarray(lignes, dtype=np.float32)

    def encode_single(self, text: str) -> np.ndarray:
        if self.query_instruction:
            return self.encode(
                [f"Instruct: {self.query_instruction}\nQuery: {text}"]
            )[0]
        return self.encode([text])[0]

    def check_health(self) -> bool:
        try:
            r = self._client.get(f"{self.url}/health", timeout=5.0)
            r.raise_for_status()
            return True
        except Exception:
            return False

    def close(self):
        self._client.close()


# ── LlamaCppReranker ───────────────────────────────────────────────────────

class LlamaCppReranker:
    """Reranker via llama-server --rerank (étape 4, ADR-006 §3)."""

    def __init__(self, url: str):
        self.url = url
        import httpx
        self._client = httpx.Client(timeout=180.0)

    def rerank(self, query: str, documents: list[str]) -> list[float]:
        try:
            resp = self._client.post(
                f"{self.url}/rerank",
                json={"query": query, "documents": documents, "top_n": len(documents)},
            )
            resp.raise_for_status()
            # llama-server trie par pertinence : réassocier chaque score par son index.
            scores: list[float | None] = [None] * len(documents)
            for position, item in enumerate(resp.json()["results"]):
                scores[item.get("index", position)] = item["relevance_score"]
            return [] if None in scores else scores
        except Exception as exc:
            logger.warning("rerank en échec : %s", exc)
            return []

    def check_health(self) -> bool:
        try:
            self._client.get(f"{self.url}/health", timeout=5.0).raise_for_status()
            return True
        except Exception:
            return False

    def close(self):
        self._client.close()


class TokenizerIndisponibleError(FileNotFoundError):
    """Tokenizer local absent et repli HuggingFace interdit."""


# ── Tokenizer BGE-M3 ────────────────────────────────────────────────────────

BGE_M3_TOKENIZER = "BAAI/bge-m3"


def get_bge_m3_tokenizer():
    """Charge le tokenizer BGE-M3 pour le chunking aligné (400/80 tokens).

    Réseau privé (A4) : si BGE_M3_TOKENIZER_PATH pointe vers un répertoire
    local, il est utilisé tel quel — aucun appel réseau. Sinon on retombe sur
    le dépôt HF, ce qui exige un accès Internet au premier démarrage.
    """
    import os

    from transformers import AutoTokenizer

    from .config import get_settings

    local_path = os.environ.get("BGE_M3_TOKENIZER_PATH")
    if not local_path:
        # Fallback sur les settings lorsque la variable d'environnement n'est pas définie.
        _settings = get_settings()
        local_path = _settings.BGE_M3_TOKENIZER_PATH
    if local_path and os.path.isfile(os.path.join(local_path, "tokenizer.json")):
        return AutoTokenizer.from_pretrained(local_path)

    raison = (
        f"tokenizer local incomplet ou absent dans {local_path} (tokenizer.json manquant)"
        if local_path
        else "BGE_M3_TOKENIZER_PATH vide"
    )
    settings = get_settings()
    if not settings.BGE_M3_ALLOW_HF_FALLBACK:
        raise TokenizerIndisponibleError(
            f"{raison}. Exécuter install.sh (phase 9) ou monter les fichiers tokenizer "
            f"(tokenizer.json, tokenizer_config.json, special_tokens_map.json) ; "
            "BGE_M3_ALLOW_HF_FALLBACK=false interdit le repli sur HuggingFace."
        )
    logger.warning(
        "tokenizer local incomplet ou absent — repli sur le dépôt HF « %s » (accès Internet requis).",
        BGE_M3_NAME,
    )
    return AutoTokenizer.from_pretrained(BGE_M3_NAME)
