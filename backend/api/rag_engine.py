"""
RAG Engine v6.0 — AMD BC-250 (Cyan Skillfish / RDNA2)
=======================================================
CORRECTIFS v6.0 appliqués :
  - FIX BUG#2 : f-string SQL supprimé → deux requêtes paramétrées distinctes
  - FIX BUG#3 : pool asyncpg unique — réutilise get_db() de database.py
  - FIX BUG#4 : ON CONFLICT protégé par UNIQUE(file_id, chunk_index) dans database.py
  - FIX W4   : half() avant torch.compile() (ordre corrigé)
  - FIX W10  : schéma rag_chunks supprimé ici — database.py est la seule source de vérité

ARCHITECTURE v6.1 (DIP + SRP) :
  - EmbeddingProvider injecté (Protocol) — pas de SentenceTransformer direct
  - LLMClient injecté (Protocol) — pas de httpx direct
  - Pool DB partagé via database.get_db()
  - Responsabilités séparées (PR P1) :
      * Retriever  → recherche vectorielle (HNSW pgvector)
      * Indexer    → indexation + stats + maintenance de la collection
      * Generator  → génération LLM (Ollama) + construction des prompts
  - RAGEngine = facade / composition root qui orchestre les trois.
"""

import asyncio
import json
import os
from typing import Any

import asyncpg
import numpy as np
from loguru import logger
from pydantic import ValidationError

# ── PyTorch : OPTIONNEL ────────────────────────────────────────────────────────
# L'inférence — embeddings compris — est servie par llama-server HORS conteneur
# (ADR-002/003/006). Ni torch ni sentence-transformers ne sont dans l'image.
# LocalEmbeddingProvider subsiste en legacy (G6-T01-B) mais son import est
# désormais PARESSEUX : `import api.rag_engine` ne doit pas exiger torch, sinon
# le backend refuse de démarrer dans une image sans PyTorch.
from .config import get_settings
from .protocols import EmbeddingProvider, LLMClient, StructuredOutputError
from .schemas import STRUCTURED_OUTPUT_SCHEMA, LayaContextSegment, LayaPayload

_settings = get_settings()


# ── Détection GPU AMD (legacy, torch optionnel) ────────────────────────────────

def _get_device():
    """
    CRITIQUE BC-250 : La GDDR6 est unifiée entre CPU et GPU.
    On force le device 'cuda' (alias ROCm sous PyTorch) pour que les
    tenseurs vivent déjà sur la mémoire GPU — pas de copie DMA.

    Legacy : n'est appelé que par LocalEmbeddingProvider. Lève ImportError si
    torch est absent, ce qui est le cas nominal en conteneur.
    """
    import torch

    if torch.cuda.is_available():  # ROCm expose l'API CUDA
        dev = torch.device("cuda:0")
        props = torch.cuda.get_device_properties(0)
        logger.info(
            f"🟢 GPU AMD détecté : {props.name} | "
            f"{props.total_memory // 1024**2} Mo GDDR6 unifiée | "
            f"{_settings.AMD_RDNA2_CUS} CUs configurés "
            f"({'débloqué 40 CU' if _settings.AMD_CU_UNLOCK_APPLIED else 'stock 24 CU'})"
        )
        return dev
    logger.warning("⚠️  Pas de GPU ROCm détecté — exécution CPU (performances dégradées)")
    return torch.device("cpu")


# ── LocalEmbeddingProvider (implémentation concrète du Protocol) ───────────────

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
    BATCH_SIZE = max(
        64,
        round(64 * _settings.AMD_RDNA2_CUS / 24)
    ) if not os.environ.get("EMBEDDING_BATCH_SIZE") else int(os.environ["EMBEDDING_BATCH_SIZE"])
    MODEL_NAME = "BAAI/bge-m3"  # 1024 dims — remplace paraphrase-multilingual-mpnet (768d, obsolète)

    def __init__(self, model_name: str = MODEL_NAME):
        import torch
        from sentence_transformers import SentenceTransformer

        device = _get_device()
        logger.info(f"📦 Chargement modèle d'embeddings → {model_name}")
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

        logger.info("✅ LocalEmbeddingProvider prêt")

    def encode(self, texts: list[str]) -> np.ndarray:
        """
        Encode une liste de textes en vecteurs normalisés.

        convert_to_numpy=False : le tenseur reste sur la GDDR6 unifiée.
        .cpu().float().numpy() : unique transfert GPU→CPU pour asyncpg.
        """
        import torch

        with torch.inference_mode():  # Plus rapide que no_grad() sous Python 3.13
            vecs = self.model.encode(
                texts,
                batch_size=self.BATCH_SIZE,
                normalize_embeddings=True,   # → produit scalaire = cosine
                convert_to_numpy=False,      # Reste sur GPU RDNA2
                convert_to_tensor=True,      # E2E 2026-10-09 : sans ceci,
                                             # sentence-transformers rend une
                                             # LISTE et .cpu() plantait l'indexation
                show_progress_bar=False,
            )
        return vecs.cpu().float().numpy()    # Unique transfert GPU→CPU

    def encode_single(self, text: str) -> np.ndarray:
        return self.encode([text])[0]


# ── Retriever (responsabilité unique : recherche vectorielle) ──────────────────

class Retriever:
    """
    Recherche les chunks les plus proches via pgvector HNSW.

    DIP : EmbeddingProvider injecté (pas d'instance interne SentenceTransformer).
    Le pool est partagé via attach_pool() (initialisé par database.get_db()).
    """

    def __init__(
        self,
        embedding_provider: EmbeddingProvider,
        reranker=None,  # LlamaCppReranker optionnel
    ):
        self.embedding_provider = embedding_provider
        self._reranker = reranker
        self._pool: asyncpg.Pool | None = None

    def attach_pool(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    RRF_K = 60  # constante standard de la fusion Reciprocal Rank Fusion

    # Seuils par langue (basé sur G6-PRE : FR 0.60, EN 0.72)
    THRESHOLD_BY_LANG = {
        "fr": 0.60,
        "en": 0.72,
        "default": 0.72,
    }

    # Mots français communs pour détection heuristique
    FR_INDICATORS = frozenset({
        "le", "la", "les", "un", "une", "des", "du", "de", "à", "au", "aux",
        "et", "ou", "mais", "donc", "car", "ni", "or", "dans", "sur", "sous",
        "avec", "sans", "pour", "par", "vers", "chez", "entre", "depuis",
        "est", "sont", "était", "étaient", "a", "ont", "fait", "faites",
        "qui", "que", "quoi", "où", "quand", "comment", "pourquoi", "combien",
        "ce", "cet", "cette", "ces", "mon", "ton", "son", "ma", "ta", "sa",
        "notre", "votre", "leur", "mes", "tes", "ses", "nos", "vos", "leurs",
        "je", "tu", "il", "elle", "nous", "vous", "ils", "elles", "me", "te",
        "se", "lui", "y", "en", "ne", "pas", "plus", "moins", "très",
        "bien", "mal", "bon", "mauvais", "grand", "petit", "nouveau", "vieux",
        "même", "autre", "certain", "chaque", "plusieurs", "quelques", "aucun",
        "tout", "tous", "toute", "toutes", "personne", "rien",
    })

    @staticmethod
    def detect_language(query: str) -> str:
        """Détection heuristique simple de la langue (FR/EN)."""
        if not query:
            return "default"
        words = query.lower().split()
        if not words:
            return "default"
        fr_count = sum(1 for w in words if w in Retriever.FR_INDICATORS)
        # Si plus de 20% des mots sont des indicateurs FR, on considère FR
        if fr_count / len(words) >= 0.2:
            return "fr"
        return "en"

    def get_threshold_for_query(self, query: str, default_threshold: float) -> float:
        """Retourne le seuil adapté selon la langue détectée."""
        lang = self.detect_language(query)
        return self.THRESHOLD_BY_LANG.get(lang, self.THRESHOLD_BY_LANG["default"])

    @staticmethod
    def _build_retrieve_sql(
        query_vec, top_k: int, threshold: float,
        query_text: str | None = None,
        lexical_variant: str = "AND",  # "AND" (plainto_tsquery) ou "OR" (to_tsquery avec |)
    ) -> tuple[str, list]:
        """Étape 4 (G3) : fusion RRF dense + lexicale en UNE requête CTE.

        - dense : cosine pgvector HNSW (rangé par distance)
        - lexicale : FTS 'simple' (multilingue, pas de stemming anglais
          qui casserait le français) via content_tsv @@ plainto_tsquery (AND)
          ou content_tsv @@ to_tsquery('simple', 'term1 | term2') (OR)
        - RRF : score = Σ 1/(RRF_K + rang) — fusionne les DEUX listes par
          rang, pas par score absolu → immunisé aux échelles hétérogènes
        - seuil (règle superviseur) : filtre la similarité cosinus des
          denses (score IS NULL pour les lexicaux seuls → conservés),
          jamais le rrf_score ; le contenu/metadata des lexicaux seuls
          est préservé via COALESCE(d.*, l.*)
        - si query_text absent (legacy/compat) : dense seul, comme avant

        v1.5 : l'axe « métier » est supprimé. Le paramètre `metier_filter` et
        les deux branches SQL `WHERE metadata->>'metier' = $4` qu'il portait
        n'existent plus — la pertinence vient du score de retrieval.
        """
        vec = query_vec.tolist()
        limit = top_k * 2
        rrf_k = Retriever.RRF_K

        # Préparer la requête lexicale selon la variante
        if lexical_variant == "OR" and query_text:
            # Convertir la requête en format OR pour to_tsquery
            # Échapper les caractères spéciaux tsquery et joindre avec |
            import re
            terms = re.split(r'\s+', query_text.strip())
            escaped_terms = [re.sub(r'[;&|!()\':*]', '', t) for t in terms if t]
            or_query = " | ".join(escaped_terms) if escaped_terms else query_text
            lex_query_param = or_query
            lex_tsquery_func = "to_tsquery('simple', $4)"
        else:
            # AND par défaut : plainto_tsquery
            lex_query_param = query_text
            lex_tsquery_func = "plainto_tsquery('simple', $4)"

        if query_text:
            sql = f"""
                WITH dense AS (
                    SELECT id, content, metadata, file_id, filename, embedding,
                           ROW_NUMBER() OVER (ORDER BY embedding <=> $1::vector) AS r
                        FROM rag_chunks
                        ORDER BY embedding <=> $1::vector
                        LIMIT $2
                    ),
                    lex AS (
                        SELECT id, content, metadata, file_id, filename,
                               ROW_NUMBER() OVER (ORDER BY ts_rank(content_tsv, q) DESC) AS r
                        FROM rag_chunks, {lex_tsquery_func} AS q
                        WHERE content_tsv @@ q
                        ORDER BY ts_rank(content_tsv, q) DESC
                        LIMIT $2
                    ),
                    rrf AS (
                        SELECT COALESCE(d.id, l.id) AS id,
                               COALESCE(d.content, l.content) AS content,
                               COALESCE(d.metadata, l.metadata) AS metadata,
                               COALESCE(d.file_id, l.file_id) AS file_id,
                               COALESCE(d.filename, l.filename) AS filename,
                               COALESCE(1.0 / ({rrf_k} + d.r), 0) + COALESCE(1.0 / ({rrf_k} + l.r), 0) AS rrf_score,
                               CASE WHEN d.id IS NOT NULL THEN 1 - (d.embedding <=> $1::vector) END AS score,
                               d.r AS dense_rank,
                               l.r AS lexical_rank
                        FROM dense d
                        FULL OUTER JOIN lex l ON d.id = l.id
                    )
                    SELECT content, metadata, file_id, filename, rrf_score, score, dense_rank, lexical_rank
                    FROM rrf
                    WHERE score IS NULL OR score >= $3
                    ORDER BY rrf_score DESC LIMIT $2;
            """
            return sql, [vec, limit, threshold, lex_query_param]

        # Dense seul (legacy — pas de query_text passée)
        sql = """
            WITH ranked AS (
                SELECT content, metadata, file_id, filename,
                       1 - (embedding <=> $1::vector) AS score
                    FROM rag_chunks
                    ORDER BY embedding <=> $1::vector
                    LIMIT $2
                )
                SELECT content, metadata, file_id, filename, score FROM ranked WHERE score >= $3 ORDER BY score DESC;
        """
        return sql, [vec, limit, threshold]

    async def _search(
        self, query_vec, top_k: int, threshold: float,
        query_text: str | None = None,
        lexical_variant: str = "AND",
    ) -> list[dict[str, Any]]:
        sql, params = self._build_retrieve_sql(
            query_vec, top_k, threshold, query_text, lexical_variant
        )
        async with self._pool.acquire() as conn:
            rows = await conn.fetch(sql, *params)

        results = []
        for i, row in enumerate(rows[:top_k]):
            result = {
                "text":     row["content"],
                "metadata": dict(row["metadata"]),
                "score":    float(row["score"]) if row["score"] is not None else 0.0,
                "rank":     i + 1,
            }
            # Ajouter les nouveaux champs RRF si disponibles
            if "rrf_score" in row:
                result["rrf_score"] = float(row["rrf_score"])
            if "dense_rank" in row and row["dense_rank"] is not None:
                result["dense_rank"] = int(row["dense_rank"])
            if "lexical_rank" in row and row["lexical_rank"] is not None:
                result["lexical_rank"] = int(row["lexical_rank"])
            results.append(result)
        return results

    @staticmethod
    def to_laya_segment(chunk: dict[str, Any]) -> LayaContextSegment | None:
        """Traduit un résultat de retrieval en segment de contexte Laya.

        C'est le seul endroit du pipeline qui produit un `LayaContextSegment` : le
        mapping est donc défini une fois, pas réinventé par chaque appelant.

        Fail-closed : un chunk sans `chunk_id` n'est pas conforme au contrat de
        provenance (G3-T01) et rend `None` — il ne sera ni cité, ni vérifiable.
        Aucun identifiant n'est inventé pour le rendre présentable.
        """
        metadata = chunk.get("metadata") or {}
        chunk_id = metadata.get("chunk_id")
        if not chunk_id:
            logger.warning(
                "Chunk sans chunk_id — non conforme au contrat de provenance, "
                "ignoré par le Quality Gate (ré-ingestion requise)"
            )
            return None
        return LayaContextSegment(
            chunk_id=str(chunk_id),
            text=chunk.get("text", ""),
            source=metadata.get("source", "") or "",
            source_id=metadata.get("source_id"),
            declared_format=metadata.get("declared_format"),
            format_verified=metadata.get("format_verified"),
            detected_format=metadata.get("detected_format"),
        )

    async def retrieve(
        self,
        query: str,
        top_k: int = 5,
        threshold: float = 0.72,   # Aligné sur config.py RAG_THRESHOLD (fallback)
        lexical_variant: str = "AND",  # "AND" (plainto_tsquery) ou "OR" (to_tsquery avec |)
        use_reranker: bool = True,     # Activer le reranker si disponible
    ) -> list[dict[str, Any]]:
        """
        Recherche les chunks les plus proches via pgvector HNSW.

        FIX BUG#2 : ZÉRO f-string dans le SQL.
        Tous les paramètres sont liés via asyncpg ($1, $2, $3, $4) → pas d'injection.

        OPTIMISATION BC-250 :
        - encode_single via provider injecté (asyncio.to_thread pour ne pas bloquer asyncio).
        - vecteur numpy passé directement à asyncpg (pas de sérialisation JSON).
        - LIMIT top_k*2 puis slicing Python : over-fetch améliore le recall HNSW.

        NOUVEAUTÉS Phase 1 :
        - Seuil adaptatif par langue (FR 0.60, EN 0.72)
        - Variante lexicale OR/AND
        - Reranker optionnel (étape 4)
        - Exposition scores RRF (rrf_score, dense_rank, lexical_rank)

        v1.5 : le filtre métier disparaît (axe supprimé). La pertinence vient
        du score de retrieval et du Quality Gate, pas d'une étiquette manuelle.
        """
        # Seuil adaptatif selon la langue détectée
        adaptive_threshold = self.get_threshold_for_query(query, threshold)

        query_vec = await asyncio.to_thread(
            self.embedding_provider.encode_single, query
        )
        results = await self._search(
            query_vec, top_k, adaptive_threshold, query, lexical_variant
        )

        # Appliquer le reranker si disponible et demande
        reranker_state = "off"
        if use_reranker and self._reranker and results:
            reranker_state = "on"
            try:
                documents = [r["content"] for r in results]
                rerank_scores = await asyncio.to_thread(
                    self._reranker.rerank, query, documents
                )
                # Reordonner selon les scores de rerank
                if rerank_scores and len(rerank_scores) == len(results):
                    for i, r in enumerate(results):
                        r["rerank_score"] = rerank_scores[i]
                    results.sort(key=lambda x: x.get("rerank_score", 0.0), reverse=True)
                    logger.debug("Reranker applique - resultats reordonnes")
                else:
                    reranker_state = "error:invalid_scores"
                    logger.warning("Reranker a retourne un nombre incorrect de scores")
            except Exception as e:
                reranker_state = f"error:{type(e).__name__}"
                logger.warning(f"Reranker error: {e} - resultats non rerankes")

        n_dense = sum(1 for r in results if float(r.get("score", 0.0) or 0.0) >= adaptive_threshold)
        n_lexical = len(results) - n_dense
        logger.info(
            f"📚 {len(results)} chunks retenus (top {top_k}) : "
            f"{n_dense} dense ≥ seuil {adaptive_threshold:.2f}, {n_lexical} lexical-only "
            f"(lang={self.detect_language(query)}, "
            f"lexical={lexical_variant}, reranker={reranker_state})"
        )

        return results

    async def check_db_health(self) -> None:
        async with self._pool.acquire() as conn:
            await conn.fetchval("SELECT 1;")


# ── Indexer (responsabilité unique : indexation + stats + maintenance) ─────────

class Indexer:
    """
    Indexe les chunks et gère la collection pgvector (stats + reset).

    DIP : EmbeddingProvider injecté (pas d'instance interne SentenceTransformer).
    Le pool est partagé via attach_pool() (initialisé par database.get_db()).
    """

    def __init__(self, embedding_provider: EmbeddingProvider):
        self.embedding_provider = embedding_provider
        self._pool: asyncpg.Pool | None = None

    def attach_pool(self, pool: asyncpg.Pool) -> None:
        self._pool = pool

    @staticmethod
    def _validate_embeddings(
        embeddings: np.ndarray, filename: str
    ) -> None:
        if not np.isfinite(embeddings).all():
            nan_chunks = int(np.sum(~np.isfinite(embeddings).any(axis=1)))
            logger.error(
                f"❌ {nan_chunks} vecteurs NaN détectés dans « {filename} » "
                f"— probable OOM GPU partiel — indexation annulée"
            )
            raise RuntimeError(
                f"{nan_chunks} embeddings NaN dans {filename} — vérifiez la VRAM disponible"
            )

    @staticmethod
    def _build_index_records(
        chunks: list[dict[str, Any]],
        embeddings: np.ndarray,
        file_id: str,
        filename: str,
    ) -> list[tuple]:
        records = []
        for i, (chunk, emb) in enumerate(zip(chunks, embeddings, strict=True)):
            meta = {
                "source": filename,
                "chunking_method": chunk.get("metadata", {}).get(
                    "chunking_method", "unknown"
                ),
                **chunk.get("metadata", {}),
            }
            records.append((
                file_id,
                filename,
                i,
                chunk["text"],
                meta,
                emb.tolist(),
            ))
        return records

    async def index_chunks(
        self,
        chunks: list[dict[str, Any]],
        file_id: str,
        filename: str,
    ):
        """
        Indexe des chunks avec embeddings batch GPU + INSERT bulk asyncpg.

        OPTIMISATION BC-250 :
        - Un seul appel GPU pour TOUS les textes du fichier (vectorisation totale).
        - executemany() envoie toutes les lignes en une transaction.
        - ON CONFLICT DO NOTHING protégé par UNIQUE(file_id, chunk_index) dans DB
          (FIX BUG#4) → réindexer un fichier ne crée pas de doublons.
        """
        if not chunks:
            logger.warning("⚠️  Aucun chunk à indexer")
            return

        texts = [c["text"] for c in chunks]
        logger.info(f"🔢 Encodage batch : {len(texts)} chunks pour « {filename} »...")

        embeddings = await asyncio.to_thread(
            self.embedding_provider.encode, texts
        )

        self._validate_embeddings(embeddings, filename)

        records = self._build_index_records(chunks, embeddings, file_id, filename)

        async with self._pool.acquire() as conn:
            await conn.executemany(
                """
                INSERT INTO rag_chunks
                    (file_id, filename, chunk_index, content, metadata, embedding)
                VALUES ($1, $2, $3, $4, $5, $6::vector)
                ON CONFLICT ON CONSTRAINT rag_chunks_file_chunk_unique DO NOTHING;
                """,
                records,
            )

        logger.info(f"✅ {len(records)} chunks indexés pour « {filename} »")

    async def get_collection_stats(self) -> dict[str, Any]:
        async with self._pool.acquire() as conn:
            total = await conn.fetchval("SELECT COUNT(*) FROM rag_chunks;")
            files = await conn.fetchval(
                "SELECT COUNT(DISTINCT file_id) FROM rag_chunks;"
            )
        return {
            "total_chunks":    total,
            "total_documents": files,
            "collection_name": "rag_chunks (pgvector HNSW)",
            "backend":         "PostgreSQL + pgvector v6.1",
        }

    async def reset_collection(self):
        """Vide la table rag_chunks et réinitialise les séquences."""
        async with self._pool.acquire() as conn:
            count = await conn.fetchval("SELECT COUNT(*) FROM rag_chunks;")
            logger.warning(
                f"⚠️  RESET COLLECTION : {count} chunks vont être supprimés — irréversible"
            )
            await conn.execute("TRUNCATE TABLE rag_chunks RESTART IDENTITY;")
            logger.warning("✅ Collection réinitialisée (TRUNCATE + RESTART IDENTITY)")

    async def check_db_health(self) -> None:
        async with self._pool.acquire() as conn:
            await conn.fetchval("SELECT 1;")


# ── Generator (responsabilité unique : génération LLM + prompts) ────────────────

class Generator:
    """
    Génère la réponse finale via le LLM injecté (Ollama).

    DIP : LLMClient injecté (pas de httpx direct).
    Construit les prompts système / complet (logique pure, testable).
    """

    def __init__(self, llm_client: LLMClient):
        self.llm_client = llm_client

    @staticmethod
    def _build_system_prompt(system_prompt: str) -> str:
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

    async def generate(
        self,
        query: str,
        context: str | None = None,
        system_prompt: str = "",
    ) -> str:
        safe_system = self._build_system_prompt(system_prompt)
        full_prompt = self._build_full_prompt(query, context)
        return await self.llm_client.generate(full_prompt, safe_system)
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
            "1. Chaque affirmation doit être Supported par le CONTEXTE.\n"
            "2. `chunk_id` : recopie mot pour mot l'identifiant figurant dans le "
            "marqueur [Source n — <source> — <chunk_id>] du CONTEXTE. "
            "N'invente jamais un identifiant ; s'il n'y en a pas, tu declines.\n"
            "3. `quote` : extrait mot pour mot du texte du chunk cité.\n"
            "4. Si l'information est absente du contexte, ou si aucune source ne "
            "la soutient : \"declined\": true et \"claims\": [].\n"
            "5. Aucun texte en dehors de l'objet JSON."
        )

    async def generate_claims(
        self,
        query: str,
        context: str | None = None,
    ) -> LayaPayload:
        """Produit une réponse structurée conforme à `LayaPayload`.

        Fail-closed : une sortie illisible, un champ manquant, un type faux, une
        structure inconnue ou une claim sans `chunk_id` lèvent
        `StructuredOutputError`. Aucune reprise, aucune conversion de texte
        libre, aucun identifiant fabriqué — le contrat est validé, jamais deviné.

        Ce chemin ne câble pas le Quality Gate et ne modifie aucun contrat HTTP :
        il produit une valeur, sa consumption est une décision distincte.
        """
        system = self._build_claims_system_prompt()
        prompt = self._build_full_prompt(query, context)

        try:
            brut = await self.llm_client.generate_structured(
                prompt,
                system,
                STRUCTURED_OUTPUT_SCHEMA,
                timeout=_settings.GENERATION_TIMEOUT_S,
            )
        except StructuredOutputError:
            raise
        except Exception as exc:
            raise StructuredOutputError(f"génération structurée impossible : {exc}") from exc

        return self._parse_claims(brut)

    @staticmethod
    def _parse_claims(brut: str) -> LayaPayload:
        """Valide une sortie brute contre le contrat. Ne répare rien."""
        if not isinstance(brut, str) or not brut.strip():
            raise StructuredOutputError("sortie structurée vide")
        try:
            data = json.loads(brut)
        except json.JSONDecodeError as exc:
            raise StructuredOutputError(f"sortie non JSON : {exc}") from exc
        try:
            return LayaPayload.model_validate(data)
        except ValidationError as exc:
            raise StructuredOutputError(f"sortie hors contrat : {exc}") from exc




# ── RAGEngine (facade / composition root) ──────────────────────────────────────

class RAGEngine:
    """
    Orchestrateur RAG v6.1 — PostgreSQL + pgvector HNSW.

    DIP appliqué :
    - EmbeddingProvider injecté (pas d'instance interne)
    - LLMClient injecté (pas de httpx direct)
    - Pool DB partagé via database.get_db()

    SRP (PR P1) : les responsabilités sont déléguées à Retriever / Indexer /
    Generator. RAGEngine reste la facade utilisée par l'API (endpoints /chat,
    /documents, /indexing…) et par PGVectorStore.
    """

    def __init__(
        self,
        db_url: str,
        embedding_provider: EmbeddingProvider,
        llm_client: LLMClient,
        model_name: str = "Qwen2.5-7B-Instruct-Q6_K",
        reranker=None,  # étape 4 (G3) : LlamaCppReranker optionnel
    ):
        self.db_url = db_url
        self.model_name = model_name

        # Dépendances injectées
        self.embedding_provider = embedding_provider
        self.llm_client = llm_client
        self._reranker = reranker  # étape 4 : None = pas de rerank (legacy)

        # Composants (SRP) — chaque responsabilité est isolée et testable
        self._retriever = Retriever(embedding_provider, reranker=reranker)
        self._indexer = Indexer(embedding_provider)
        self._generator = Generator(llm_client)

        # Routeur Laya (G3/G4) — planification retrieval
        from .dependencies import get_laya_router
        self._router = get_laya_router()

        # Pool partagé (initialisé dans initialize())
        self._pool: asyncpg.Pool | None = None

    # ── Initialisation ─────────────────────────────────────────────────────────

    async def initialize(self):
        """
        Récupère le pool partagé de database.py et vérifie Ollama via client injecté.
        """
        logger.info("🔧 Initialisation RAG Engine v6.1...")

        # Réutiliser le pool global — init_db() a déjà créé les tables
        from .database import get_db
        self._pool = await get_db()
        self._retriever.attach_pool(self._pool)
        self._indexer.attach_pool(self._pool)

        logger.info("✅ Pool pgvector partagé (database.py)")

        try:
            await self.check_llama_health()
            logger.info(f"✅ llama-server opérationnel — modèle : {self.model_name}")
        except Exception as e:
            logger.warning(f"⚠️  llama-server non disponible au démarrage : {e}")

    # ── Délégation Retriever ──────────────────────────────────────────────────

    async def retrieve(
        self,
        query: str,
        top_k: int | None = None,
        threshold: float | None = None,
        lexical_variant: str | None = None,
        use_reranker: bool | None = None,
    ) -> list[dict[str, Any]]:
        # Si paramètres non fournis, utiliser le routeur Laya pour décider
        if any(p is None for p in (top_k, threshold, lexical_variant, use_reranker)):
            plan = self._router.route(query)

            if top_k is None:
                top_k = plan.top_k
            if threshold is None:
                threshold = plan.threshold
            if lexical_variant is None:
                lexical_variant = plan.lexical_variant
            if use_reranker is None:
                use_reranker = plan.use_reranker

            logger.info(
                f"🗺️  Laya Router: intent={plan.intent.value}, complexity={plan.complexity.value}, "
                f"mode={plan.mode.value}, top_k={top_k}, threshold={threshold:.2f}, "
                f"lexical={lexical_variant}, reranker={use_reranker}, "
                f"confidence={plan.confidence:.2f}"
            )

        return await self._retriever.retrieve(
            query, top_k, threshold, lexical_variant, use_reranker
        )

    # ── Délégation Indexer ────────────────────────────────────────────────────

    async def index_chunks(
        self,
        chunks: list[dict[str, Any]],
        file_id: str,
        filename: str,
    ):
        return await self._indexer.index_chunks(chunks, file_id, filename)

    async def get_collection_stats(self) -> dict[str, Any]:
        return await self._indexer.get_collection_stats()

    async def reset_collection(self):
        return await self._indexer.reset_collection()

    # ── Délégation Generator ──────────────────────────────────────────────────

    async def generate(
        self,
        query: str,
        context: str | None = None,
        system_prompt: str = "",
    ) -> str:
        return await self._generator.generate(query, context, system_prompt)

    async def generate_claims(
        self,
        query: str,
        context: str | None = None,
    ) -> LayaPayload:
        """Sortie structurée conforme au contrat du Quality Gate (D1).

        Façade symétrique de `generate` : même dépendance injectée, aucun
        câblage HTTP ici. C'est le chemin `/chat` qui l'appelle désormais.
        """
        return await self._generator.generate_claims(query, context)

    # ── Health checks ──────────────────────────────────────────────────────────

    async def check_llama_health(self):
        return await self.llm_client.check_health()

    async def check_db_health(self):
        await self._retriever.check_db_health()

    # ── Fermeture ─────────────────────────────────────────────────────────────

    async def close(self):
        """
        Ferme le client HTTP Ollama via le client injecté.
        NE ferme PAS self._pool — c'est le pool partagé de database.py,
        fermé par close_db() au shutdown de l'application FastAPI.
        """
        if hasattr(self.llm_client, 'close'):
            await self.llm_client.close()
        logger.info("✅ RAG Engine v6.1 fermé (pool DB géré par database.py)")
