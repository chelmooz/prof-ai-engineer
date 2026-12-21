"""
Dependency Injection Container for Prof IA Engineer v6.1.
Wires concrete implementations to protocols.
"""
from functools import lru_cache

from fastapi import Depends

from .config import get_settings
from .database import close_db, get_db
from .document_processor import DocumentProcessor
from .laya.router import LayaRouter
from .protocols import (
    Chunker,
    DocumentExtractor,
    EmbeddingProvider,
    LLMClient,
    StructuredOutputError,
    Transcriber,
    VectorStore,
)
from .rag_engine import Indexer, RAGEngine, Retriever

# ── Concrete Implementations ──────────────────────────────────────────────────

class OllamaLLMClient:
    """Ollama implementation of LLMClient protocol."""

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
            return response.json().get("response", "Erreur : réponse Ollama vide")
        except Exception as e:
            return f"Erreur lors de la génération : {e}"

    async def generate_structured(
        self,
        prompt: str,
        system: str,
        schema: dict,
        *,
        options: dict | None = None,
        timeout: float | None = None,
    ) -> str:
        """Demande une sortie contrainte par schéma JSON (capacité D1).

        L'API Ollama accepte un objet JSON Schema dans `format` : c'est la même
        clé que le mode JSON déjà utilisé par l'évaluation legacy, et le seul
        mécanisme nécessaire ici.

        Le schéma **guide** la génération, il ne la garantit pas : la validation
        déterministe reste faite par l'appelant, sur le modèle Pydantic. Aucune
       exception n'est avalée ici — un fournisseur qui refuse est un
        StructuredOutputError chez l'appelant, pas un texte vide.
        """
        settings = get_settings()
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
                timeout=timeout or settings.EVAL_TIMEOUT_S,
            )
            resp.raise_for_status()
            return resp.json().get("response", "")
        except Exception as exc:
            raise StructuredOutputError(f"fournisseur structuré en échec : {exc}") from exc

    async def check_health(self) -> bool:
        try:
            r = await self._client.get(f"{self.host}/api/tags")
            r.raise_for_status()
            return True
        except Exception:
            return False

    async def close(self):
        await self._client.aclose()


class LlamaCppClient:
    """llama.cpp implementation of LLMClient protocol (ADR-002/003).

    llama-server (service systemd `prof-ai-engineer-llama`) expose l'API
    OpenAI-compatible sur `LLAMA_SERVER_URL` : un seul serveur, un seul
    modèle. Le schéma **guide** la génération via response_format
    json_schema, il ne la garantit pas — la validation déterministe reste
    faite par l'appelant, sur le modèle Pydantic (D1). Un fournisseur en
    échec est un `StructuredOutputError` chez l'appelant, pas un texte vide.
    """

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
            return response.json()["choices"][0]["message"]["content"]
        except Exception as e:
            return f"Erreur lors de la génération : {e}"

    async def generate_structured(
        self,
        prompt: str,
        system: str,
        schema: dict,
        *,
        options: dict | None = None,
        timeout: float | None = None,
    ) -> str:
        """Sortie contrainte par schéma JSON via response_format (capacité D1).

        Les paramètres de génération voyage en corps de requête :
        temperature/top_p/top_k tels quels, num_predict → max_tokens. Les
        réglages serveurs (contexte, threads, couches GPU) appartiennent aux
        drapeaux CLI de llama-server, pas à la requête.
        """
        settings = get_settings()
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
                timeout=timeout or settings.EVAL_TIMEOUT_S,
            )
            resp.raise_for_status()
            return resp.json()["choices"][0]["message"]["content"]
        except Exception as exc:
            raise StructuredOutputError(f"fournisseur structuré en échec : {exc}") from exc

    async def check_health(self) -> bool:
        try:
            r = await self._client.get(f"{self.url}/health")
            r.raise_for_status()
            return True
        except Exception:
            return False

    async def close(self):
        await self._client.aclose()


class PGVectorStore:
    """PostgreSQL + pgvector implementation of VectorStore protocol.

    Compose Retriever (recherche) + Indexer (indexation/stats/maintenance).
    Le pool DB est partagé via database.get_db() et distribué aux composants.
    """

    def __init__(self, db_url: str, embedding_provider: EmbeddingProvider):
        self.db_url = db_url
        self.embedding_provider = embedding_provider
        self._pool = None
        self._retriever = Retriever(embedding_provider)
        self._indexer = Indexer(embedding_provider)

    async def initialize(self) -> None:
        # Pool is created by database.get_db() at app startup
        self._pool = await get_db()
        self._retriever.attach_pool(self._pool)
        self._indexer.attach_pool(self._pool)

    async def retrieve(
        self,
        query_vector,
        top_k: int,
        threshold: float,
        lexical_variant: str = "AND",
    ) -> list[dict]:
        if not self._pool:
            await self.initialize()
        return await self._retriever._search(
            query_vector, top_k, threshold, None, lexical_variant
        )

    async def index_chunks(
        self,
        chunks: list[dict[str, object]],
        file_id: str,
        filename: str,
    ) -> None:
        if not self._pool:
            await self.initialize()
        await self._indexer.index_chunks(chunks, file_id, filename)

    async def get_stats(self) -> dict[str, object]:
        if not self._pool:
            await self.initialize()
        return await self._indexer.get_collection_stats()

    async def reset(self) -> None:
        if not self._pool:
            await self.initialize()
        await self._indexer.reset_collection()

    async def check_health(self) -> bool:
        if not self._pool:
            await self.initialize()
        try:
            await self._indexer.check_db_health()
            return True
        except Exception:
            return False

    async def close(self) -> None:
        await close_db()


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
            tokenizer = get_bge_m3_tokenizer()
        self._tokenizer = tokenizer
        self._chunk_size = chunk_size
        self._chunk_overlap = chunk_overlap

        def _token_length(text: str) -> int:
            return len(tokenizer.encode(text, add_special_tokens=False))

        self._splitter = RecursiveCharacterTextSplitter(
            chunk_size=chunk_size,          # plafond en tokens
            chunk_overlap=chunk_overlap,   # overlap en tokens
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
        if self._model is None or self._device != current_device:
            if self._model is not None:
                import logging
                logging.getLogger(__name__).info("Whisper: rechargement (changement device)")
            import logging
            logging.getLogger(__name__).info(f"Chargement Whisper base ({current_device})...")
            self._model = whisper.load_model("base", device=current_device)
            self._device = current_device
            import logging
            logging.getLogger(__name__).info(f"Whisper base chargé sur {current_device}")
        return self._model

    def transcribe(self, file_path: str) -> str:
        try:
            model = self._get_model()
            fp16 = (self._device == "cuda")
            import logging
            logging.getLogger(__name__).info(f"Transcription {file_path} (fp16={fp16})...")
            result = model.transcribe(file_path, language="fr", fp16=fp16)
            text = result.get("text", "")
            import logging
            logging.getLogger(__name__).info(f"Transcription terminée ({len(text)} chars)")
            return text
        except ImportError:
            import logging
            logging.getLogger(__name__).warning("Whisper non installé — transcription ignorée")
            return "[Transcription non disponible — installer openai-whisper]"
        except Exception as e:
            import logging
            logging.getLogger(__name__).error(f"Transcription : {e}")
            return ""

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


# ── Document Extractors (one per format) ──────────────────────────────────────

class PDFExtractor:
    @property
    def supported_extensions(self) -> set[str]:
        return {".pdf"}

    def extract(self, file_path: str) -> str:
        from pypdf import PdfReader
        text_parts = []
        try:
            with open(file_path, "rb") as f:
                reader = PdfReader(f)
                for page in reader.pages:
                    t = page.extract_text()
                    if t:
                        text_parts.append(t)
        except Exception as e:
            import logging
            logging.getLogger(__name__).error(f"Extraction PDF : {e}")
        return "\n\n".join(text_parts)


class TextExtractor:
    @property
    def supported_extensions(self) -> set[str]:
        return {".txt", ".md"}

    def extract(self, file_path: str) -> str:
        try:
            with open(file_path, encoding="utf-8", errors="replace") as f:
                return f.read()
        except Exception as e:
            import logging
            logging.getLogger(__name__).error(f"Extraction texte : {e}")
            return ""


class DocxExtractor:
    @property
    def supported_extensions(self) -> set[str]:
        return {".docx"}

    def extract(self, file_path: str) -> str:
        from docx import Document as DocxDocument
        try:
            doc = DocxDocument(file_path)
            return "\n\n".join(p.text for p in doc.paragraphs if p.text.strip())
        except Exception as e:
            import logging
            logging.getLogger(__name__).error(f"Extraction DOCX : {e}")
            return ""


class PptxExtractor:
    @property
    def supported_extensions(self) -> set[str]:
        return {".pptx"}

    def extract(self, file_path: str) -> str:
        from pptx import Presentation
        try:
            prs = Presentation(file_path)
            parts = []
            for slide in prs.slides:
                for shape in slide.shapes:
                    if hasattr(shape, "text") and shape.text.strip():
                        parts.append(shape.text)
            return "\n\n".join(parts)
        except Exception as e:
            import logging
            logging.getLogger(__name__).error(f"Extraction PPTX : {e}")
            return ""


class XlsxExtractor:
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
            import logging
            logging.getLogger(__name__).error(f"Extraction XLSX : {e}")
            return ""


class AudioVideoExtractor:
    """Uses WhisperTranscriber for audio/video."""

    def __init__(self, transcriber: WhisperTranscriber):
        self.transcriber = transcriber

    @property
    def supported_extensions(self) -> set[str]:
        return {".mp3", ".mp4", ".wav"}

    def extract(self, file_path: str) -> str:
        return self.transcriber.transcribe(file_path)


# ── Dependency Providers (FastAPI Depends) ────────────────────────────────────

@lru_cache
def get_settings_cached():
    return get_settings()


class LlamaCppEmbeddings:
    """Embeddings via llama-server dédié (ADR-006 §3).

    bge-m3 GGUF servi par `--embedding --pooling cls` : vecteurs 1024-d
    déjà normalisés (norme 1.0, mesuré sur le serveur réel). La réponse
    llama-server est imbriquée — [{index: i, embedding: [[1024…]]}] — et
    ce provider la réduit en matrice (n, 1024). Fail-closed : un serveur
    qui rend une autre dimension est une panne, jamais un vecteur.
    """

    DIMENSION = 1024  # contrat rag_chunks — vector(1024)

    def __init__(
        self,
        url: str,
        batch_size: int = 4,
        query_instruction: str | None = None,
    ):
        self.url = url
        self.batch_size = batch_size
        # G6-T02 : Qwen3-Embedding exige une instruction documentée côté
        # requête (corpus nu). bge-m3 : laisser None.
        self.query_instruction = query_instruction
        import httpx
        self._client = httpx.Client(timeout=180.0)

    def encode(self, texts: list[str]):
        import numpy as np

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
        return np.asarray(lignes)

    def encode_single(self, text: str):
        """Chemin requête du Retriever : instruction documentée si le modèle
        l'exige (Qwen3-Embedding). Le corpus (encode, lot) reste toujours nu —
        contaminer les embeddings de corpus fausserait tout le référentiel."""
        if self.query_instruction:
            return self.encode(
                [f"Instruct: {self.query_instruction}\nQuery: {text}"]
            )[0]
        return self.encode([text])[0]

    def check_health(self) -> bool:
        try:
            r = self._client.get(f"{self.url}/health")
            r.raise_for_status()
            return True
        except Exception:
            return False


class LlamaCppReranker:
    """Reranker via llama-server --rerank (étape 4, ADR-006 §3).

    Qwen3-Reranker-0.6B-Q8_0 sur :8083 (choix définitif G6-T02).
    POST /rerank {query, documents, top_n} → results[{index, relevance_score}].
    Fail-closed : serveur muet → liste vide, jamais de scores inventés.
    """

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
            return [r["relevance_score"] for r in resp.json()["results"]]
        except Exception:
            return []

    def close(self):
        self._client.close()


def get_reranker() -> LlamaCppReranker | None:
    """Reranker canonique : llama-server :8083 (opt-in, désactivé par défaut).

    Retourne None quand RERANKER_ENABLED=false (défaut) : le service reranker
    n'est pas installé par install.sh sauf --with-reranker. Un reranker None
    signifie explicitement « off » (pas d'appel réseau, pas d'échec masqué).
    """
    settings = get_settings_cached()
    if not settings.RERANKER_ENABLED:
        return None
    return LlamaCppReranker(settings.LLAMA_RERANKER_URL)


def get_embedding_provider() -> EmbeddingProvider:
    """Embeddings canoniques : llama-server :8082 (ADR-006 §3).

    sentence-transformers/LocalEmbeddingProvider quitte le chemin actif —
    il reste en legacy pour les comparaisons (G6-T01-B).
    """
    settings = get_settings_cached()
    return LlamaCppEmbeddings(
        settings.LLAMA_EMBEDDINGS_URL,
        batch_size=settings.EMBEDDING_BATCH_SIZE,
        query_instruction=settings.LLAMA_EMBEDDINGS_QUERY_INSTRUCTION,
    )


def get_llm_client() -> LLMClient:
    """Client LLM canonique : llama.cpp hôte (ADR-002/003).

    `LLAMA_SERVER_URL` remplace Ollama pour le chat/completion — le service
    systemd `prof-ai-engineer-llama` sert `LLAMA_MODEL` en Vulkan/RADV. Les paramètres
    de génération restent calibrés BC-250.
    """
    settings = get_settings_cached()
    options = {
        "temperature": settings.GENERATION_TEMPERATURE,
        "top_p": settings.GENERATION_TOP_P,
        "top_k": settings.GENERATION_TOP_K,
        "num_predict": settings.GENERATION_NUM_PREDICT,
        "num_ctx": settings.GENERATION_NUM_CTX,
        "num_thread": settings.GENERATION_NUM_THREAD,
        "num_gpu": settings.GENERATION_NUM_GPU,
        "f16_kv": settings.GENERATION_F16_KV,
    }
    return LlamaCppClient(settings.LLAMA_SERVER_URL, settings.LLAMA_MODEL, options)


def get_laya_router() -> "LayaRouter":
    """Routeur Laya — Planification de récupération (G3/G4).

    Détermine le RetrievalPlan avant exécution : intent, complexité,
    métier, top_k, seuil, variante lexicale, reranker.
    Déterministe, sans LLM, basé sur règles heuristiques.
    """
    from .laya.router import get_laya_router as _get_laya_router
    return _get_laya_router()


@lru_cache
def get_rag_engine() -> RAGEngine:
    """Composition root : LE RAGEngine partagé (singleton — découverte E2E).

    Une seule construction : le lifespan échauffe cette instance (pool +
    embedding) et chaque requête la réutilise via Depends. L'ancienne
    factory créait un moteur froid par appel (pool None au /health réel)
    et résolvait des marqueurs Depends() en appel direct. Le nom du modèle
    suit le service réellement câblé (LLAMA_MODEL, ADR-006).
    """
    settings = get_settings_cached()
    return RAGEngine(
        db_url=settings.DATABASE_URL,
        embedding_provider=get_embedding_provider(),
        llm_client=get_llm_client(),
        model_name=settings.LLAMA_MODEL,
        reranker=get_reranker(),
    )


def get_vector_store(
    embedding_provider: EmbeddingProvider = Depends(get_embedding_provider),
) -> VectorStore:
    settings = get_settings_cached()
    return PGVectorStore(settings.DATABASE_URL, embedding_provider)


BGE_M3_TOKENIZER = "BAAI/bge-m3"
"""Tokenizer du CHUNKING — décision XZ, ÉPINGLÉ structurellement (2026-10-10).

Le nom de la régle EMBEDDING_MODEL a changé de sens à la bascule G6-T02 :
il désigne désormais le modèle servi sur :8082 (Qwen3-Embedding). Le
chunker 400/80 est mesuré AU tokenizer BGE-M3 — ce sont deux décisions
distinctes. Épingler le littéral évite que le second suive le premier."""


@lru_cache
def get_bge_m3_tokenizer():
    """Charge le tokenizer BGE-M3 pour le chunking aligné (400/80 tokens).

    Réseau privé (A4) : si BGE_M3_TOKENIZER_PATH pointe vers un répertoire
    local, il est utilisé tel quel — aucun appel réseau. Sinon on retombe sur
    le dépôt HF, ce qui exige un accès Internet au premier démarrage.
    """
    import logging
    import os

    from transformers import AutoTokenizer

    from .config import get_settings

    settings = get_settings()
    local_path = settings.BGE_M3_TOKENIZER_PATH
    log = logging.getLogger(__name__)

    if local_path and os.path.isfile(os.path.join(local_path, "tokenizer.json")):
        return AutoTokenizer.from_pretrained(local_path)

    raison = (
        f"tokenizer local incomplet ou absent dans {local_path} (tokenizer.json manquant)"
        if local_path
        else "BGE_M3_TOKENIZER_PATH vide"
    )
    if not settings.BGE_M3_ALLOW_HF_FALLBACK:
        # Réseau privé (A4) : pas de repli silencieux vers Internet.
        raise FileNotFoundError(
            f"{raison}. Exécuter install.sh (phase 9) ou monter les fichiers tokenizer ; "
            "BGE_M3_ALLOW_HF_FALLBACK=false interdit le repli sur HuggingFace."
        )
    log.warning("%s — repli sur le dépôt HuggingFace « %s » (accès Internet requis).",
                raison, BGE_M3_TOKENIZER)
    return AutoTokenizer.from_pretrained(BGE_M3_TOKENIZER)


def get_chunker() -> Chunker:
    settings = get_settings_cached()
    return DefaultChunker(settings.CHUNK_SIZE, settings.CHUNK_OVERLAP)


def get_transcriber() -> Transcriber:
    return WhisperTranscriber()


def get_extractors(transcriber: Transcriber = Depends(get_transcriber)) -> list[DocumentExtractor]:
    return [
        PDFExtractor(),
        TextExtractor(),
        DocxExtractor(),
        PptxExtractor(),
        XlsxExtractor(),
        AudioVideoExtractor(transcriber),
    ]


def get_document_processor(
    chunker: Chunker = Depends(get_chunker),
    extractors: list[DocumentExtractor] = Depends(get_extractors),
    transcriber: Transcriber = Depends(get_transcriber),
) -> DocumentProcessor:
    """E2E 2026-10-09 : construction par le vrai constructeur, plus de chirurgie.

    L'ancienne usine contournait __init__ (DocumentProcessor.__new__ +
    affectations manuelles : _whisper_model, _whisper_device, _SPLITTER —
    tous morts, lus nulle part) et n'a pas suivi l'ajout de _extractor_map :
    le premier upload réel plantait. Le constructeur est la seule source
    de vérité de la forme de l'objet.
    """
    settings = get_settings_cached()
    return DocumentProcessor(
        upload_dir=settings.UPLOAD_DIR,
        extractors=extractors,
        chunker=chunker,
        transcriber=transcriber,
    )
