"""
Document Processor v6.1 — AMD BC-250 (Cyan Skillfish)
=======================================================
DIP appliqué :
  - DocumentExtractor injectés (un par format)
  - Chunker injecté (Protocol)
  - Transcriber injecté (Protocol)
  - Plus de Whisper singleton interne — délégué au Transcriber injecté
"""

import asyncio
import hashlib
import uuid
from pathlib import Path
from typing import Any

from loguru import logger

from .config import get_settings
from .document_format import (
    FormatDeclaration,
    declared_format_of,
    read_frontmatter,
    verify,
)
from .protocols import (
    Chunker,
    DocumentExtractor,
    NoIndexableContentError,
    Transcriber,
    has_indexable_content,
)
import re
from .protocols import (
    TranscriptionUnavailableError,
    InvalidAudioError,
    ExtractionError,
)

settings = get_settings()

# Taille de lecture pour le calcul de l'identité de contenu. Le hachage est
# séquentiel par nature : pas de lecture intégrale en mémoire.
_HASH_BLOCK_BYTES = 1024 * 1024


class FichierTropVolumineuxError(ValueError):
    """Le flux dépasse le plafond d'upload.

    Hérite de `ValueError` : les appelants existants qui attrapent `ValueError`
    continuent de fonctionner, mais `main.py` peut désormais distinguer ce cas
    d'une extension refusée et rendre 413 plutôt que 400.
    """


def source_id_from_path(file_path: str) -> str:
    """Identité de provenance d'une source : SHA-256 COMPLET de ses octets.

    Le nom de fichier n'entre pas dans le calcul, et `file_id` non plus : tous
    deux désignent une *copie*, pas une *source*. Le même contenu réingéré
    retrouve donc la même identité, et deux contenus différents ne peuvent pas
    la partager. Aucun horodatage, aucune valeur aléatoire.

    La forme canonique est hexadécimale minuscule, 64 caractères.
    """
    condensat = hashlib.sha256()
    with open(file_path, "rb") as flux:
        while bloc := flux.read(_HASH_BLOCK_BYTES):
            condensat.update(bloc)
    return condensat.hexdigest()


def chunk_id_for(source_id: str, chunk_index: int) -> str:
    """Identité de chunk, purely dérivée : `<source_id[:16]>#<chunk_index>`.

    Aucun hash supplémentaire, aucun identifiant de stockage : l'identité suit
    le contenu de la source, pas la ligne SQL qui le porte.
    """
    return f"{source_id[:16]}#{chunk_index}"


def _file_id_for(path: Path) -> str:
    """Identité d'un fichier indexé depuis un répertoire.

    Un nom UUID (fichier téléversé) est conservé ; sinon l'identité dérive du
    chemin complet, pour que ``a.txt`` et ``a.md`` ne se remplacent pas.
    """
    try:
        return str(uuid.UUID(path.stem))
    except ValueError:
        return str(uuid.uuid5(uuid.NAMESPACE_URL, path.resolve().as_posix()))


class DocumentProcessor:
    """Processeur de documents multi-formats — dépendances injectées (DIP)."""

    SUPPORTED_FORMATS = {
        ".pdf":  "pdf",
        ".txt":  "text",
        ".md":   "text",
        ".docx": "docx",
        ".pptx": "pptx",
        ".xlsx": "xlsx",
        ".mp3":  "audio",
        ".mp4":  "video",
        ".wav":  "audio",
    }

    def __init__(
        self,
        upload_dir: str = "/app/data/uploads",
        extractors: list[DocumentExtractor] | None = None,
        chunker: Chunker | None = None,
        transcriber: Transcriber | None = None,
        max_upload_bytes: int | None = None,
    ):
        self.upload_dir = Path(upload_dir)
        self.upload_dir.mkdir(parents=True, exist_ok=True)
        self._max_upload_bytes = (
            max_upload_bytes if max_upload_bytes is not None else settings.max_upload_bytes
        )

        # Dépendances injectées (avec fallbacks pour compatibilité)
        self._extractors = extractors or []
        self._chunker = chunker
        self._transcriber = transcriber

        # Build extension -> extractor map
        self._extractor_map: dict[str, DocumentExtractor] = {}
        for ext in self._extractors:
            for e in ext.supported_extensions:
                self._extractor_map[e.lower()] = ext

    # ── Sauvegarde fichier ─────────────────────────────────────────────────────

    async def save_file(self, file, file_id: str) -> str:
        """Sauvegarde un fichier uploadé en streaming, dans la limite du plafond.

        Le plafond est appliqué **pendant** l'écriture (cumul des blocs), pas
        après : un fichier refusé ne doit pas avoir rempli le disque d'abord.
        Un refus nettoie le fichier partiel.

        POURQUOI des blocs de 8 Mo ?
        La GDDR6 unifiée BC-250 traite les accès mémoire en bursts de 256 bits.
        Lire le fichier entier d'un coup peut saturer les 16 Go si plusieurs
        uploads sont simultanés. 8 Mo = bon compromis débit / pression mémoire.
        """
        ext = Path(file.filename or "").suffix.lower()
        if ext not in self.SUPPORTED_FORMATS:
            raise ValueError(f"Extension non autorisée : {ext}")

        # file_id est toujours un UUID (généré par l'appelant) → pas de path traversal
        file_path = self.upload_dir / f"{file_id}{ext}"
        try:
            ecrits = await self._write_bounded(file, file_path)
        except FileExistsError:
            raise  # fichier d'une autre opération : ne pas y toucher
        except BaseException:  # y compris l'annulation de la requête
            file_path.unlink(missing_ok=True)
            raise

        logger.info(f"💾 Sauvegardé : {file_path.name} ({ecrits // 1024} Ko)")
        return str(file_path)

    async def _write_bounded(self, file, file_path: Path) -> int:
        """Écrit le flux par blocs de 8 Mo et rend le nombre d'octets écrits."""
        chunk_size = 8 * 1024 * 1024  # 8 Mo
        total = 0
        with open(file_path, "xb") as f:  # création exclusive
            while True:
                data = await file.read(chunk_size)
                if not data:
                    break
                total += len(data)
                if total > self._max_upload_bytes:
                    raise FichierTropVolumineuxError(
                        f"Fichier trop volumineux : plafond "
                        f"{self._max_upload_bytes} octets"
                    )
                f.write(data)
        return total

    # ── Pipeline principal ─────────────────────────────────────────────────────

    @staticmethod
    def _stamp_identity(
        chunks: list[dict[str, Any]],
        source_id: str,
        declaration: FormatDeclaration | None = None,
    ) -> list[dict]:
        """Pose l'identité de provenance et de chunk dans les métadonnées.

        L'identité est posée ici, au seul endroit qui connaît à la fois les octets
        de la source et la position du chunk. `source` n'est pas touchée : elle
        reste une information de présentation, jamais une identité.

        Les clés de format suivent la même règle de fail-closed :

        - `detected_format` n'est écrite que si les octets se rattachent ;
        - `declared_format` n'est écrite que si le document **déclare**
          explicitement une valeur du vocabulaire fermé ;
        - `format_verified` n'est écrite que s'il existe une déclaration — une
          absence de preuve n'est jamais écrite `false`.
        """
        for index, chunk in enumerate(chunks):
            metadata = chunk.setdefault("metadata", {})
            metadata["source_id"] = source_id
            metadata["chunk_index"] = index
            metadata["chunk_id"] = chunk_id_for(source_id, index)
            if declaration is not None:
                if declaration.detected_format is not None:
                    metadata["detected_format"] = declaration.detected_format
                if declaration.declared_format is not None:
                    metadata["declared_format"] = declaration.declared_format
                    metadata["format_verified"] = declaration.format_verified
        return chunks

    @staticmethod
    def _resolve_declaration(file_path: str) -> FormatDeclaration:
        """Croise la déclaration documentaire et la preuve d'octets, une fois.

        La déclaration vient du frontmatter OKF (`format:`) — jamais de
        l'extension ni d'un `mimeType`. La preuve vient des octets. Sans
        déclaration, aucune clé de vérification n'est produite : l'ingestion
        reste possible et c'est le Quality Gate qui refusera ensuite.
        """
        frontmatter = read_frontmatter(file_path)
        declare = declared_format_of(frontmatter)
        preuve = verify(file_path, expected=declare)
        return FormatDeclaration(
            declared_format=declare,
            detected_format=preuve.detected_format,
            format_verified=preuve.format_verified,
        )

    async def process_document(
        self, file_path: str, filename: str
    ) -> list[dict[str, Any]]:
        """
        Pipeline complet : extraction + chunking + identité de provenance.

        Les extractions lourdes (PDF, DOCX…) sont CPU-bound.
        asyncio.to_thread() les délègue à un thread OS pour ne pas bloquer
        la boucle d'événements FastAPI pendant le traitement.
        """
        ext = Path(file_path).suffix.lower()
        if ext not in self.SUPPORTED_FORMATS:
            raise ValueError(f"Format non supporté : {ext}")

        # Trouver l'extracteur approprié
        extractor = self._extractor_map.get(ext.lower())
        if not extractor:
            raise ValueError(f"Aucun extracteur pour l'extension : {ext}")

        text = await asyncio.to_thread(extractor.extract, file_path)
        chunks = self._chunk_text(text, filename, self.SUPPORTED_FORMATS[ext])
        source_id = source_id_from_path(file_path)
        declaration = self._resolve_declaration(file_path)
        self._stamp_identity(chunks, source_id, declaration)
        logger.info(
            f"✅ {len(chunks)} chunks créés pour « {filename} » "
            f"(source_id={source_id[:16]}…)"
        )
        return chunks

    # ── Chunking (délégué au Chunker injecté) ──────────────────────────────────

    def _chunk_text(
        self,
        text: str,
        source: str,
        file_type: str,
    ) -> list[dict[str, Any]]:
        """
        Découpe le texte via le Chunker injecté.

        Interdit de chunker du texte contenant des messages d'erreur de
        transcription (ex. "[Transcription non disponible ...]"). Ces texts
        sont rejetés d'entrée : aucun chunk n'est produit et le caller reçoit
        une erreur NoIndexableContentError ou TranslationError selon le contexte.
        """
        # Rejet des messages d'erreur de transcription connus
        error_patterns = [
            r"Transcription non disponible",
            r"Modèle local indisponible",
            r"ffmpeg indisponible",
            r"fichier audio illisible",
        ]
        for pattern in error_patterns:
            if re.search(pattern, text, re.IGNORECASE):
                logger.warning(
                    f"Rejet de texte contenant message d'erreur transcription : {text[:80]}..."
                )
                return []

        if not has_indexable_content(text):
            return []

        if self._chunker:
            return self._chunker.chunk(text, source, file_type)

        # Fallback (ne devrait pas arriver si DI configuré) — MÊME logique
        # token-based 400/80 que la production (DefaultChunker, BGE-M3).
        # Import différé : dependencies.py importe ce module au niveau module.
        from .dependencies import DefaultChunker

        chunker = DefaultChunker(settings.CHUNK_SIZE, settings.CHUNK_OVERLAP)
        return chunker.chunk(text, source, file_type)

    # ── Indexation répertoire ──────────────────────────────────────────────────

    def _validate_directory(self, directory: str) -> Path:
        dir_path = Path(directory).resolve(strict=False)
        allowed = self.upload_dir.resolve()
        if not dir_path.is_relative_to(allowed):
            raise ValueError(
                f"Chemin refusé : {dir_path} — seuls les sous-répertoires de "
                f"{allowed} sont autorisés"
            )
        if not dir_path.exists():
            raise ValueError(f"Répertoire inexistant : {directory}")
        return dir_path

    @staticmethod
    def _collect_files(dir_path: Path) -> list[Path]:
        return [
            p for p in dir_path.rglob("*")
            if p.is_file() and p.suffix.lower() in DocumentProcessor.SUPPORTED_FORMATS
        ]

    async def index_directory(
        self,
        directory: str,
        rag_engine,
    ) -> dict[str, Any]:
        """
        Indexe tous les fichiers d'un répertoire EN PARALLÈLE.

        asyncio.gather + Semaphore (compat Python 3.11+) pour le parallélisme.
        Chaque tâche = extraction (thread) + encodage GPU batch + INSERT asyncpg.

        try/except dans _process_one : un fichier défaillant n'annule pas tout.
        Les compteurs suivent le contrat :
        - total_files : nombre total de fichiers candidats
        - processed_files : nombre de fichiers dont le traitement a été tenté
        - successful_files : nombre de fichiers ayant produit au moins un chunk en base
        - failed_files : nombre de fichiers en échec (exception levée)
        - total_chunks : nombre réel de chunks écrits en base.
        """
        dir_path = self._validate_directory(directory)

        files = self._collect_files(dir_path)

        stats = {
            "total_files": len(files),
            "processed_files": 0,
            "successful_files": 0,
            "failed_files": 0,
            "total_chunks": 0,
        }

        semaphore = asyncio.Semaphore(4)  # Limite concurrence

        async def _process_one(file_path: Path):
            async with semaphore:
                try:
                    chunks = await self.process_document(str(file_path), file_path.name)
                    ecrits = await rag_engine.index_chunks(
                        chunks, _file_id_for(file_path), file_path.name
                    )
                    if not ecrits:
                        raise NoIndexableContentError("aucun chunk écrit")
                    stats["processed_files"] += 1
                    stats["successful_files"] += 1
                    stats["total_chunks"] += ecrits
                    logger.info(f"✅ {file_path.name} : {ecrits} chunks indexés")
                except Exception as e:
                    stats["processed_files"] += 1
                    stats["failed_files"] += 1
                    logger.error(f"❌ {file_path.name} : {e}")

        await asyncio.gather(*[_process_one(fp) for fp in files])

        logger.info(
            f"📊 Indexation terminée : {stats['processed_files']}/{stats['total_files']} "
            f"fichiers traités | {stats['successful_files']} avec succès | "
            f"{stats['total_chunks']} chunks | {stats['failed_files']} erreurs"
        )
        return stats
