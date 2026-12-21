"""
Composants documentaires — Extracteurs, chunker et transcribeur.

Regroupent les composants d'ingestion qui étaient dans dependencies.py.
"""

from __future__ import annotations

import logging
import os

from .protocols import (
    ExtractionError,
    InvalidAudioError,
    TranscriptionError,
    TranscriptionUnavailableError,
)

logger = logging.getLogger(__name__)



class PDFExtractor:
    """Extracteur PDF."""

    @property
    def supported_extensions(self) -> set[str]:
        return {".pdf"}

    def extract(self, file_path: str) -> str:
        import pypdf
        text_parts = []
        try:
            with open(file_path, "rb") as f:
                reader = pypdf.PdfReader(f)
                for page in reader.pages:
                    t = page.extract_text()
                    if t:
                        text_parts.append(t)
        except Exception as e:
            logger.error(f"Extraction PDF : {e}")
            raise ExtractionError(f"extraction PDF impossible : {type(e).__name__}") from e
        return "\n\n".join(text_parts)


class TextExtractor:
    """Extracteur texte / markdown."""

    @property
    def supported_extensions(self) -> set[str]:
        return {".txt", ".md"}

    def extract(self, file_path: str) -> str:
        try:
            with open(file_path, encoding="utf-8", errors="replace") as f:
                return f.read()
        except Exception as e:
            logger.error(f"Extraction texte : {e}")
            raise ExtractionError(f"extraction texte impossible : {type(e).__name__}") from e


class DocxExtractor:
    """Extracteur DOCX."""

    @property
    def supported_extensions(self) -> set[str]:
        return {".docx"}

    def extract(self, file_path: str) -> str:
        try:
            import docx
            doc = docx.Document(file_path)
            return "\n\n".join(p.text for p in doc.paragraphs if p.text.strip())
        except Exception as e:
            logger.error(f"Extraction DOCX : {e}")
            raise ExtractionError(f"extraction DOCX impossible : {type(e).__name__}") from e


class PptxExtractor:
    """Extracteur PPTX."""

    @property
    def supported_extensions(self) -> set[str]:
        return {".pptx"}

    def extract(self, file_path: str) -> str:
        try:
            import pptx
            prs = pptx.Presentation(file_path)
            parts = []
            for slide in prs.slides:
                for shape in slide.shapes:
                    if hasattr(shape, "text") and shape.text.strip():
                        parts.append(shape.text)
            return "\n\n".join(parts)
        except Exception as e:
            logger.error(f"Extraction PPTX : {e}")
            raise ExtractionError(f"extraction PPTX impossible : {type(e).__name__}") from e


class XlsxExtractor:
    """Extracteur XLSX."""

    @property
    def supported_extensions(self) -> set[str]:
        return {".xlsx"}

    def extract(self, file_path: str) -> str:
        import openpyxl
        try:
            wb = openpyxl.load_workbook(file_path, data_only=True, read_only=True)
            rows = []
            for sheet in wb:
                for row in sheet.iter_rows(values_only=True):
                    r = " | ".join(str(c) for c in row if c is not None)
                    if r:
                        rows.append(r)
            wb.close()
            return "\n".join(rows)
        except Exception as e:
            logger.error(f"Extraction XLSX : {e}")
            raise ExtractionError(f"extraction XLSX impossible : {type(e).__name__}") from e


class DefaultChunker:
    """Chunking token-based : RecursiveCharacterTextSplitter + tokenizer BGE-M3.

    Décision XZ (ticket chunking v1.4) : plafond 400 TOKENS / overlap 80 TOKENS,
    mesurés par le tokenizer du pipeline d'embeddings (voie A) :
    AutoTokenizer.from_pretrained("BAAI/bge-m3") — même dépôt HF que les
    embeddings, aucune nouvelle dépendance (transformers déjà requis),
   aucun second modèle (fichiers tokenizer uniquement, pas les poids).
    """

    CHUNKING_METHOD = "recursive_token_bge_m3"

    def __init__(self, chunk_size: int = 400, chunk_overlap: int = 80, tokenizer=None):
        from langchain_text_splitters import RecursiveCharacterTextSplitter

        # tokenizer=None → voie A (chargement mis en cache par processus)
        if tokenizer is None:
            from .embedding_clients import get_bge_m3_tokenizer

            tokenizer = get_bge_m3_tokenizer()
        self._tokenizer = tokenizer
        self._chunk_size = chunk_size
        self._chunk_overlap = chunk_overlap

        def _token_length(text: str) -> int:
            return len(tokenizer.encode(text, add_special_tokens=False))

        self._splitter = RecursiveCharacterTextSplitter(
            chunk_size=chunk_size,
            chunk_overlap=chunk_overlap,
            separators=["\n\n", "\n", ". ", " ", ""],
            length_function=_token_length,
        )

    def _count_tokens(self, text: str) -> int:
        return len(self._tokenizer.encode(text, add_special_tokens=False))

    def chunk(self, text: str, source: str, file_type: str) -> list[dict]:
        if not text.strip():
            return []
        raw_chunks = self._splitter.split_text(text)
        return [
            {
                "text": chunk,
                "metadata": {
                    "source": source,
                    "file_type": file_type,
                    "chunking_method": self.CHUNKING_METHOD,
                    # cible de découpage (tokens) — ne mesure PAS une longueur
                    "chunk_size": self._chunk_size,
                    # longueur RÉELLE du chunk, en tokens BGE-M3
                    "chunk_tokens": self._count_tokens(chunk),
                },
            }
            for chunk in raw_chunks
            if chunk.strip()
        ]


class WhisperTranscriber:
    """Whisper implementation of Transcriber protocol (singleton)."""

    def __init__(self):
        self._model = None
        self._device = None

    def _get_model(self):
        import torch as _torch
        import whisper
        current_device = "cuda" if _torch.cuda.is_available() else "cpu"
        # Jamais de nom de modèle : load_model("base") le téléchargerait.
        model_path = os.environ.get("WHISPER_MODEL_PATH", "")
        if not os.path.isfile(model_path):
            raise FileNotFoundError(
                "WHISPER_MODEL_PATH doit désigner un modèle Whisper local (.pt)"
            )
        if self._model is not None or self._device != current_device:
            if self._model is not None:
                import logging
                logging.getLogger(__name__).info("Whisper: rechargement (changement device)")
            import logging
            logging.getLogger(__name__).info(f"Chargement Whisper base ({current_device})...")
            self._model = whisper.load_model(model_path, device=current_device)
            self._device = current_device
            import logging
            logging.getLogger(__name__).info(f"Whisper base chargé sur {current_device}")
        return self._model

    def transcribe(self, file_path: str) -> str:
        """Rend le texte transcrit, éventuellement vide ; tout échec lève.

        Raises:
            TranscriptionUnavailableError: Whisper, modèle local ou ffmpeg absent.
            InvalidAudioError: fichier non décodable.
            TranscriptionError: le modèle a échoué ou rendu un résultat invalide.
        """
        try:
            model = self._get_model()
            import whisper
        except Exception as e:
            logger.error(f"Transcription indisponible : {type(e).__name__}: {e}")
            raise TranscriptionUnavailableError("Whisper ou son modèle local indisponible") from e

        try:
            audio = whisper.load_audio(file_path)
        except FileNotFoundError as e:  # ffmpeg introuvable
            raise TranscriptionUnavailableError("ffmpeg indisponible") from e
        except Exception as e:
            logger.error(f"Audio illisible : {e}")
            raise InvalidAudioError("fichier audio illisible ou non exploitable") from e

        fp16 = self._device == "cuda"
        logger.info(f"Transcription {file_path} (fp16={fp16})...")
        try:
            result = model.transcribe(audio, language="fr", fp16=fp16)
            text = result["text"]
        except Exception as e:
            logger.error(f"Transcription : {type(e).__name__}: {e}")
            raise TranscriptionError("la transcription a échoué") from e
        if not isinstance(text, str):
            raise TranscriptionError("résultat de transcription invalide")
        logger.info(f"Transcription terminée ({len(text)} chars)")
        return text

    def unload(self) -> None:
        if self._model is not None:
            import torch as _torch
            del self._model
            self._model = None
            self._device = None
            if _torch.cuda.is_available():
                _torch.cuda.empty_cache()
            import logging
            logging.getLogger(__name__).info("Whisper déchargé (VRAM libérée)")

class AudioVideoExtractor:
    """Uses WhisperTranscriber for audio/video."""

    def __init__(self, transcriber: WhisperTranscriber):
        self.transcriber = transcriber

    @property
    def supported_extensions(self) -> set[str]:
        return {".mp3", ".mp4", ".wav"}

    def extract(self, file_path: str) -> str:
        return self.transcriber.transcribe(file_path)
