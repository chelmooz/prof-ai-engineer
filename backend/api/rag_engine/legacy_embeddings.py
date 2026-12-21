"""
legacy_embeddings — Provider d'embeddings en legacy (G6-T01-B).

Isolé : plus utilisé par le chemin actif (llama-server :8082),
conservé pour la compatibilité et les comparaisons G6-T01-B.
"""

from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

# sentence-transformers n'est plus dans l'image active (ADR-006 §3).
# Cette classe lèvera ImportError si elle est instanciée en conteneur.
try:
    import torch  # noqa: F401 — sonde : l'absence de torch doit désactiver le fournisseur
    from sentence_transformers import SentenceTransformer  # type: ignore[assignment]

    _HAS_TORCH_SENTENCE_TRANSFORMERS = True
except ImportError:  # pragma: no cover – torch absent dans l'image container
    _HAS_TORCH_SENTENCE_TRANSFORMERS = False  # type: ignore[assignment]

__all__ = ["LocalEmbeddingProvider"]


class LocalEmbeddingProvider:
    """
    Implémentation locale de EmbeddingProvider utilisant SentenceTransformer.

    LEGACY — hors chemin actif : les embeddings sont servis par llama-server
    :8082 (LlamaCppEmbeddings, dependencies.get_embedding_provider). Conservé
    pour les comparaisons G6-T01-B. Exige torch + sentence-transformers, qui ne
    sont plus dans l'image : l'instancier dans le conteneur lève ImportError.
    """

    # Calibré pour 24 CUs RDNA2 (64) ; mis à l'échelle si 40 CU débloqués.
    # EMBEDDING_BATCH_SIZE (.env) reste la valeur d'autorité si définie.
    BATCH_SIZE = 64
    MODEL_NAME = "BAAI/bge-m3"  # 1024 dims — remplace paraphrase-multilingual-mpnet (768d, obsolète)

    def __init__(self, model_name: str = MODEL_NAME):
        if not _HAS_TORCH_SENTENCE_TRANSFORMERS:
            raise ImportError(
                "LocalEmbeddingProvider nécessite torch et sentence-transformers. "
                "Ces dépendances ont été retirées du chemin actif (ADR-006 §3)."
            )
        import torch

        device = torch.device("cuda:0" if torch.cuda.is_available() else "cpu")
        logger.info(f"📦 Chargement modèle d'embeddings en legacy → {model_name}")
        self.model = SentenceTransformer(model_name, device=str(device))

        if device.type != "cpu":
            # FIX W4 : half() EN PREMIER — le modèle est fp16 avant la compilation
            self.model = self.model.half()
            logger.info("🔢 Modèle converti en fp16 (−50 % VRAM GDDR6)")

            # torch.compile : fusionne les kernels RDNA2, réduit l'overhead Python
            # Appliqué APRÈS half() pour que le graphe compilé soit fp16
            try:
                logger.info("⚡ Compilation torch.compile (mode=reduce-overhead)...")
                self.model = torch.compile(self.model, mode="reduce-overhead")
                logger.info("✅ torch.compile réussi")
            except Exception as e:
                logger.warning(f"⚠️  torch.compile échoué : {e} — mode standard")

        logger.info("✅ LocalEmbeddingProvider prêt (legacy)")

    def encode(self, texts: list[str]) -> Any:
        """Encode une liste de textes en vecteurs normalisés."""
        import torch

        with torch.inference_mode():
            vecs = self.model.encode(
                texts,
                batch_size=self.BATCH_SIZE,
                normalize_embeddings=True,
                convert_to_numpy=False,
                convert_to_tensor=True,
                show_progress_bar=False,
            )
        return vecs.cpu().float().numpy()

    def encode_single(self, text: str) -> Any:
        """Encode un seul texte en vecteur normalisé."""
        return self.encode([text])[0]
