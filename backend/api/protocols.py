"""
Protocols (Interfaces) for Prof IA Engineer v6.0 — Dependency Inversion.
Defines contracts without implementation details.
"""
import unicodedata
from typing import Protocol

from numpy.typing import NDArray


class EmbeddingProvider(Protocol):
    """Contract for embedding generation."""

    def encode(self, texts: list[str]) -> NDArray:
        """Encode a batch of texts to normalized vectors."""
        ...

    def encode_single(self, text: str) -> NDArray:
        """Encode a single text to a normalized vector."""
        ...

    @property
    def batch_size(self) -> int:
        """Batch size for vectorized encoding."""
        ...


class LLMClient(Protocol):
    """Contract for LLM text generation."""

    async def generate(self, prompt: str, system: str) -> str:
        """Generate a response from prompt + system prompt."""
        ...

    async def generate_structured(
        self,
        prompt: str,
        system: str,
        schema: dict,
        **kwargs,
    ) -> str:
        """Generate output constrained by a JSON schema (D1).

        Returns the raw provider text; validating it against the domain contract
        is the caller's job. Providers unable to honour the schema raise
        `StructuredOutputError` rather than degrading to free text.
        """
        ...

    async def check_health(self) -> bool:
        """Check if LLM service is available."""
        ...


class VectorStore(Protocol):
    """Contract for vector storage and retrieval."""

    async def initialize(self) -> None:
        """Initialize the store (create tables, indexes)."""
        ...

    async def retrieve(
        self,
        query_vector: NDArray,
        top_k: int,
        threshold: float,
    ) -> list[dict]:
        """Retrieve similar chunks."""
        ...

    async def index_chunks(
        self,
        chunks: list[dict[str, object]],
        file_id: str,
        filename: str,
    ) -> None:
        """Index chunks with embeddings."""
        ...

    async def get_stats(self) -> dict[str, object]:
        """Get collection statistics."""
        ...

    async def reset(self) -> None:
        """Reset collection (delete all)."""
        ...

    async def check_health(self) -> bool:
        """Check if vector store is healthy."""
        ...

    async def close(self) -> None:
        """Close connections."""
        ...


class DocumentExtractor(Protocol):
    """Contract for document text extraction."""

    @property
    def supported_extensions(self) -> set[str]:
        """File extensions this extractor handles."""
        ...

    def extract(self, file_path: str) -> str:
        """Extract text from a file."""
        ...


class Chunker(Protocol):
    """Contract for text chunking."""

    def chunk(self, text: str, source: str, file_type: str) -> list[dict]:
        """Split text into chunks with metadata."""
        ...


class Transcriber(Protocol):
    """Contract for audio/video transcription."""

    def transcribe(self, file_path: str) -> str:
        """Transcribe audio/video to text."""
        ...

    def unload(self) -> None:
        """Release model from memory."""
        ...


class StructuredOutputError(RuntimeError):
    """La sortie du fournisseur ne respecte pas le contrat structuré.

    Levée sans Retry et sans repli : une sortie non conforme ne doit jamais être
    réparée ni devinée. C'est au caller de décider ce qu'en faire — le câblage
    du Quality Gate est une décision distincte.
    """


# ── Contrat d'erreur de génération ──────────────────────────────────────────
#
# `StructuredOutputError` (nue) : le modèle a répondu, mais hors contrat — le
# Quality Gate tranche (refus, C6). Ses sous-classes `GenerationError` sont des
# pannes TECHNIQUES : elles ne deviennent jamais une réponse, `/chat` rend 5xx.


class GenerationError(StructuredOutputError):
    """La génération a échoué : aucune réponse n'existe."""


class GenerationTimeoutError(GenerationError):
    """Le fournisseur n'a pas répondu dans le délai."""


class GenerationUnavailableError(GenerationError):
    """Le service est injoignable, s'est interrompu ou répond 5xx."""


class InvalidGenerationResponseError(GenerationError):
    """Réponse vide, enveloppe illisible ou requête refusée par le fournisseur."""


# ── Contrat d'erreur d'ingestion ────────────────────────────────────────────


class IngestionError(Exception):
    """Ingestion impossible ; `code` est l'identifiant stable rendu par l'API."""

    code = "ingestion_failed"


class NoIndexableContentError(IngestionError, ValueError):
    """Le traitement a réussi mais n'a produit aucun contenu indexable."""

    code = "no_indexable_content"


class ExtractionError(IngestionError, RuntimeError):
    """L'extraction a échoué : on ignore ce que contient le document."""

    code = "extraction_failed"


class TranscriptionError(ExtractionError):
    """La transcription a échoué."""

    code = "transcription_failed"


class TranscriptionUnavailableError(TranscriptionError):
    """Whisper, son modèle local ou ffmpeg est absent ou inutilisable."""

    code = "transcription_unavailable"


class InvalidAudioError(TranscriptionError):
    """Le fichier ne peut pas être décodé en audio."""

    code = "invalid_audio"


def has_indexable_content(text: str) -> bool:
    """Faux si le texte n'est fait que de blancs, contrôles ou formats (BOM…)."""
    return any(unicodedata.category(c)[0] not in "ZC" for c in text)
