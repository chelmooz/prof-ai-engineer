"""
Prof IA Engineer v6.1 — Point d'entrée FastAPI (AMD BC-250 / Cyan Skillfish)
====================================================================
DIP appliqué : dépendances injectées via FastAPI Depends
"""

import asyncio
import hashlib
import os
import re
import secrets
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
from fastapi import Depends, FastAPI, File, HTTPException, Query, Request, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from loguru import logger

from .config import get_settings
from .database import close_db, get_db, init_db, save_auto_evaluation, save_feedback
from .dependencies import (
    get_document_processor as get_doc_processor_dep,
)
from .dependencies import (
    get_rag_engine as get_rag_engine_dep,
)
from .document_processor import FichierTropVolumineuxError
from .embedding_clients import TokenizerIndisponibleError
from .evaluation import build_issues, run_evaluation
from .http_limits import PlafondCorpsMiddleware
from .laya.gate import evaluate_raw
from .protocols import (
    ExtractionError,
    GenerationError,
    GenerationTimeoutError,
    GenerationUnavailableError,
    IngestionError,
    InvalidAudioError,
    NoIndexableContentError,
    StructuredOutputError,
    TranscriptionError,
    TranscriptionUnavailableError,
)
from .rag_engine import Retriever
from .schemas import (
    LAYA_REFUSAL_MESSAGE,
    ChatRequest,
    ChatResponse,
    ChatSource,
    ClaimStatus,
    ConversationRecord,
    FeedbackRequest,
    FeedbackResponse,
    HealthResponse,
    LayaContextSegment,
    LayaPayload,
    LayaResult,
    LayaVerdict,
)

settings = get_settings()

# ── Authentification API ──────────────────────────────────────────────────────

# `/health` reste ouvert : le HEALTHCHECK Docker ne porte pas de token.
# `/docs`, `/redoc` et `/openapi.json` sont FERMÉS (docs_url=None ci-dessous) :
# exposer le contrat complet sans authentification en production donne la carte
# du système à qui sait lire. Les rouvrir explicitement en DEBUG reste possible.
PUBLIC_PATHS = {"/health"}


async def verify_api_token(request: Request):
    """Vérifie le token API dans le header Authorization.
    Les endpoints publics sont exemptés. Le token est comparé à settings.API_TOKEN."""
    if request.url.path in PUBLIC_PATHS:
        return True
    auth = request.headers.get("Authorization", "")
    expected = f"Bearer {settings.API_TOKEN}"
    if secrets.compare_digest(auth, expected):
        return True
    raise HTTPException(
        status_code=401,
        detail="Token API invalide ou manquant. Ajoutez Authorization: Bearer <token>"
    )


# ── Lifecycle ──────────────────────────────────────────────────────────────────

@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Startup : init DB (pgvector + register_vector) + warm-up dependencies.
    Shutdown : fermeture propre clients + pool PostgreSQL.
    """
    logger.info("🚀 Démarrage Prof IA Engineer v6.1 (AMD BC-250)...")

    # En mode E2E explicitement armé, valider la base réellement configurée
    # par le serveur AVANT tout DDL ou écriture de démarrage.
    app.state.test_database_campaign = None
    if os.getenv("TEST_API_ALLOW_MUTATION") == "1":
        import asyncpg

        from .database_safety import (
            inspect_database_identity,
            validate_test_database_url,
        )

        test_target = validate_test_database_url(
            settings.DATABASE_URL, require_mutation_opt_in=True
        )
        if not re.search(r"_[0-9a-f]{12}$", test_target.database):
            raise RuntimeError(
                "Mode E2E API refusé : DATABASE_URL doit cibler une base de campagne UUID"
            )
        identity_conn = await asyncpg.connect(settings.DATABASE_URL, timeout=5)
        try:
            await inspect_database_identity(
                identity_conn,
                expected_database=test_target.database,
                expected_port=int(os.environ["TEST_DATABASE_SERVER_PORT"])
                if os.getenv("TEST_DATABASE_SERVER_PORT") else None,
            )
        finally:
            await identity_conn.close()
        app.state.test_database_campaign = test_target.database

    rag = None
    try:
        await init_db()
        logger.info("✅ Base de données initialisée (pgvector enregistré)")

        # Les usines DI sont synchrones ; le lifespan initialise l'instance
        # singleton réutilisée par les routes. Pas de warm-up du
        # DocumentProcessor : un appel direct à l'usine ne résout pas Depends.
        rag = get_rag_engine_dep()
        await rag.initialize()
        logger.info("✅ RAG Engine initialisé")

        logger.info(f"🟢 Prof IA Engineer v6.1 prêt — {settings.APP_NAME}")
        try:
            yield  # Application en service
        finally:
            # Drainer les écritures avant de fermer les ressources.
            logger.info("🔴 Arrêt de Prof IA Engineer v6.1...")
            await _drain_bg_tasks()
    except BaseException:
        await _release_resources(rag)
        raise
    else:
        erreurs = await _release_resources(rag)
        if erreurs:
            raise erreurs[0]
        logger.info("✅ Arrêt propre effectué")


async def _release_resources(rag) -> list[Exception]:
    """Ferme façade puis pool ; journalise sans masquer l'erreur en cours."""
    erreurs: list[Exception] = []
    for fermer in (rag.close if rag is not None else None, close_db):
        if fermer is None:
            continue
        try:
            await fermer()
        except Exception as exc:
            logger.exception("Fermeture en échec")
            erreurs.append(exc)
    # La façade fermée ne doit pas être resservie par le cache DI.
    getattr(get_rag_engine_dep, "cache_clear", lambda: None)()
    return erreurs


# ── Application FastAPI ────────────────────────────────────────────────────────

app = FastAPI(
    title=settings.APP_NAME,
    version=settings.APP_VERSION,
    description="Système RAG optimisé AMD BC-250 (Cyan Skillfish / RDNA2)",
    lifespan=lifespan,
    # Documentation interactive fermée hors DEBUG : elle décrit toutes les
    # routes, tous les schémas et tous les codes d'erreur sans authentification.
    # `DEBUG=true` dans .env la rouvre pour le développement local.
    docs_url="/docs" if settings.DEBUG else None,
    redoc_url="/redoc" if settings.DEBUG else None,
    openapi_url="/openapi.json" if settings.DEBUG else None,
)

app.state.test_database_campaign = None

# CORS — piloté par settings.CORS_ORIGINS (.env)
_cors_origins = (
    ["*"] if settings.CORS_ORIGINS.strip() == "*"
    else [o.strip() for o in settings.CORS_ORIGINS.split(",") if o.strip()]
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins,
    allow_credentials=False,   # credentials=False obligatoire si "*" est dans allow_origins
    allow_methods=["*"],
    allow_headers=["*"],
)
# Refuse un corps trop gros AVANT que Starlette ne le tamponne sur /tmp.
# Le plafond est lu à chaque requête : un changement de settings est pris en compte.
app.add_middleware(
    PlafondCorpsMiddleware,
    plafond_octets=lambda: settings.max_upload_bytes,
)


@app.exception_handler(TokenizerIndisponibleError)
async def tokenizer_indisponible(request: Request, exc: TokenizerIndisponibleError):
    logger.error(f"Modèle local indisponible : {exc}")
    return JSONResponse(status_code=503, content={"detail": f"Modèle local indisponible : {exc}"})


# ═══════════════════════════════════════════════════════════════════════════════
# HEALTH
# ═══════════════════════════════════════════════════════════════════════════════

HEALTH_PROBE_TIMEOUT = 6.0


async def _probe(check, *, none_is_ok: bool = False) -> tuple[bool, str]:
    """Exécute une sonde bornée. ``False`` ou une exception valent indisponible."""
    try:
        resultat = await asyncio.wait_for(check(), HEALTH_PROBE_TIMEOUT)
    except Exception as exc:
        logger.warning(f"Sonde de santé en échec : {type(exc).__name__}: {exc}")
        return False, f"unavailable: {type(exc).__name__}"
    if resultat or (none_is_ok and resultat is None):
        return True, "ok"
    return False, "unavailable"


@app.get("/health", response_model=HealthResponse, tags=["Monitoring"])
async def health_check(
    response: Response,
    rag = Depends(get_rag_engine_dep),
):
    """État des dépendances.

    - ``unavailable`` (503) : PostgreSQL, LLM ou embeddings indisponible.
    - ``degraded`` (200) : seul le reranker, optionnel, est indisponible.
    - ``healthy`` (200) : tout ce qui est configuré répond.

    Endpoint public (HEALTHCHECK Docker, pas de token).
    """
    db_ok, db_status = await _probe(rag.check_db_health, none_is_ok=True)
    llama_ok, llama_status = await _probe(rag.check_llama_health)
    emb_ok, emb_status = await _probe(rag.check_embeddings_health)
    rerank_ok, rerank_status = await _probe(rag.check_reranker_health, none_is_ok=True)
    if llama_ok:
        llama_status = f"ok ({settings.LLAMA_MODEL})"

    gpu_status = "non applicable (inférence sur l'hôte via llama-server)"

    if not (db_ok and llama_ok and emb_ok):
        overall = "unavailable"
        response.status_code = 503
    else:
        overall = "healthy" if rerank_ok else "degraded"
    campaign_database = getattr(app.state, "test_database_campaign", None)
    if campaign_database:
        response.headers["X-Test-Database-Campaign"] = campaign_database
    return HealthResponse(
        status=overall,
        version=settings.APP_VERSION,
        database=db_status,
        embeddings=emb_status,
        reranker=rerank_status,
        llama=llama_status,
        gpu=gpu_status,
        embedding_model=settings.EMBEDDING_MODEL,
    )


# ═══════════════════════════════════════════════════════════════════════════════
# CHAT / RAG
# ═══════════════════════════════════════════════════════════════════════════════

def _build_context(segments: list[LayaContextSegment]) -> tuple[bool, str | None]:
    """Construit le contexte RAG À PARTIR DES SEGMENTS.

    Les segments — et non les chunks bruts — sont la source unique : ce que le
    modèle lit est exactement ce que le Quality Gate vérifiera. Construire le
    contexte ailleurs ferait diverger les deux, et C1 ne mesurerait plus rien.

    Le marqueur reprend la forme annoncée au générateur (D1) :
    `[Source n — <source> — <chunk_id>]`.
    """
    if not segments:
        return False, None
    parts = [
        f"[Source {i} — {segment.source or 'inconnu'} — {segment.chunk_id}]"
        f"\n{segment.text}"
        for i, segment in enumerate(segments, 1)
    ]
    return True, "\n\n---\n\n".join(parts)


def _to_laya_segments(chunks: list[dict]) -> list[LayaContextSegment]:
    """Convertit les chunks en segments conformes au contrat de provenance.

    Les segments sont la source unique du contexte ET du contrôle : un chunk
    sans `chunk_id` est écarté par l'adaptateur, sans identifiant inventé.
    """
    return [
        segment
        for segment in (Retriever.to_laya_segment(chunk) for chunk in chunks)
        if segment is not None
    ]


async def _generate_laya_raw(query: str, context: str | None, rag, rag_used: bool) -> str | bytes:
    """Produit l'entrée brute du Gate : un refus explicite ou une génération.

    Sans contexte exploitable, aucun appel LLM. Sortie du modèle hors contrat :
    aucun payload fabriqué, le Gate tranche (C6). Panne technique (délai,
    indisponibilité, réponse vide) : `GenerationError`, jamais un refus en 200.
    """
    if not rag_used:
        return LayaPayload(declined=True, claims=[]).model_dump_json()
    try:
        payload = await rag.generate_claims(query=query, context=context)
    except GenerationError:
        raise
    except StructuredOutputError:
        logger.warning("Sortie du modèle hors contrat - refus par le Gate")
        return b""
    except TimeoutError as exc:
        raise GenerationTimeoutError(str(exc)) from exc
    except Exception as exc:
        raise GenerationError(f"{type(exc).__name__}: {exc}") from exc
    return payload.model_dump_json()


def _generation_http_error(exc: GenerationError) -> HTTPException:
    """Réponse d'erreur sans détail interne ; la cause part dans les journaux."""
    logger.error(f"Génération en échec : {type(exc).__name__}: {exc}")
    if isinstance(exc, GenerationTimeoutError):
        status, code, message = 504, "generation_timeout", "La génération a expiré."
    elif isinstance(exc, GenerationUnavailableError):
        status, code, message = 503, "generation_unavailable", "Service LLM indisponible."
    else:
        status, code, message = 502, "generation_failed", "La génération a échoué."
    return HTTPException(status_code=status, detail={"code": code, "message": message})


def _response_text(verdict: LayaResult) -> str:
    """N'affiche le texte du modèle que si le Gate autorise la réponse."""
    if verdict.verdict is LayaVerdict.ANSWER and verdict.answer_text:
        return verdict.answer_text
    return LAYA_REFUSAL_MESSAGE


def _build_sources(
    chunks: list[dict],
    segments: list[LayaContextSegment],
    verdict: LayaResult,
) -> list[ChatSource]:
    """Prépare les sources affichées, provenance comprise.

    `verified` est une **projection** des contrôles du Gate, jamais une
    décision nouvelle : une source vaut `True` si elle soutient au moins une
    affirmation `proven`, `False` si elle n'est citée que par des affirmations
    `traced` ou `unproven`, `None` si aucune affirmation ne la cite.

    Ce qui n'est pas conforme au contrat de provenance n'apparaît pas : un chunk
    sans `chunk_id` est non traçable et n'est pas présenté comme une source.
    """
    par_chunk = {segment.chunk_id: segment for segment in segments}
    verifies = {
        report.chunk_id
        for report in verdict.claims
        if report.status is ClaimStatus.PROVEN
    }
    cites = {report.chunk_id for report in verdict.claims}

    sources: list[ChatSource] = []
    for chunk in chunks:
        chunk_id = chunk.get("metadata", {}).get("chunk_id")
        segment = par_chunk.get(chunk_id) if chunk_id else None
        if segment is None:
            continue
        sources.append(
            ChatSource(
                rank=chunk["rank"],
                text=chunk["text"][:200] + "..." if len(chunk["text"]) > 200 else chunk["text"],
                score=round(chunk["score"], 4),
                source=segment.source or "inconnu",
                chunk_id=segment.chunk_id,
                source_id=segment.source_id,
                verified=True if chunk_id in verifies else (False if chunk_id in cites else None),
            )
        )
    return sources


async def _persist_conversation(record: ConversationRecord):
    """Persiste la conversation en base de données."""
    try:
        pool = await get_db()
        async with pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO conversations (
                    id, session_id, user_query, model_response,
                    rag_context, rag_sources, rag_used,
                    chunks_used, rag_threshold, response_time_ms,
                    model_name
                ) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11)
                """,
                record.id, record.session_id, record.query, record.response, record.context,
                [{"text": c["text"], "score": c["score"],
                  "source": c["metadata"].get("source")} for c in record.chunks],
                record.rag_used, len(record.chunks), record.threshold, record.elapsed_ms,
                record.model_name,
            )
    except Exception as e:
        logger.warning(f"⚠️  Persistance conversation échouée : {e}")


# ── Tâches d'arrière-plan (tracking pour cleanup) ──────────────────────────────
_bg_tasks: set[asyncio.Task] = set()
# Délai laissé aux tâches d'arrière-plan pour aboutir avant l'arrêt (SIGTERM).
# 25 s, sous le `stop_grace_period: 30s` du compose : Docker laisse au drainage
# le temps de finir (ou d'annuler proprement) avant d'envoyer SIGKILL.
_DRAIN_TIMEOUT_S = 25.0


def _track_bg(task: asyncio.Task) -> None:
    _bg_tasks.add(task)
    task.add_done_callback(_bg_tasks.discard)


async def _drain_bg_tasks(timeout: float = _DRAIN_TIMEOUT_S) -> None:
    """Attend les tâches d'arrière-plan avant l'arrêt, puis annule le reste.

    Un arrêt doit être **borné** : attendre indéfiniment une tâche bloquée
    empêcherait le conteneur de s'arrêter. On laisse donc `timeout` secondes,
    puis on annule ce qui reste et on absorbe l'annulation — l'arrêt prime sur
    une persistance perdue, mais celle-ci doit être tentée d'abord.
    """
    if not _bg_tasks:
        return

    en_cours = list(_bg_tasks)
    _, restantes = await asyncio.wait(en_cours, timeout=timeout)
    for tache in restantes:
        tache.cancel()
    if restantes:
        logger.warning(f"⚠️  {len(restantes)} tâche(s) d'arrière-plan annulée(s) après {timeout} s")
        await asyncio.gather(*restantes, return_exceptions=True)


def _should_evaluate(conversation_id: str) -> bool:
    """MT-02.05 : échantillonnage déterministe via EVAL_SAMPLE_RATE.

    Même conversation_id → même décision (seedé sur le hash), donc reproductible
    en test. 1.0 = tout évalué, 0.0 = rien, sinon tirage < rate.
    """
    rate = settings.EVAL_SAMPLE_RATE
    if rate >= 1.0:
        return True
    if rate <= 0.0:
        return False
    h = hashlib.sha256(conversation_id.encode()).hexdigest()
    return int(h[:8], 16) / 0xFFFFFFFF < rate


async def _eval_after_persist(
    persist_task: asyncio.Task,
    conversation_id: str,
    query: str,
    context: str | None,
    response: str,
) -> None:
    """MT-02.03/MT-02.04 : attend la persistance (FK conversation) puis auto-évalue.

    La course FK est évitée en attendant persist_task AVANT tout accès DB à
    response_evaluations / response_issues. Si AUTO_EVALUATE=False ou si
    l'échantillonnage exclut cette conversation, on ne fait rien.
    """
    try:
        await persist_task
    except Exception:
        logger.warning("⚠️  Persistance échouée — auto-évaluation annulée")
        return

    if not settings.AUTO_EVALUATE:
        return
    if not _should_evaluate(conversation_id):
        return

    try:
        async with httpx.AsyncClient(timeout=settings.EVAL_TIMEOUT_S) as client:
            payload = await run_evaluation(
                query=query, context=context or "", response=response,
                client=client, conversation_id=conversation_id,
            )
        issues = build_issues(payload)
        pool = await get_db()
        async with pool.acquire() as conn:
            await save_auto_evaluation(
                conn,
                conversation_id=conversation_id,
                auto_score=payload.judge.score,
                auto_criteria=payload.judge.criteria,
                evaluation_run_id=payload.evaluation_run_id,
                issues=issues,
            )
    except Exception as e:
        logger.warning(f"⚠️  Auto-évaluation échouée : {e}")


@app.post("/chat", response_model=ChatResponse, tags=["Chat"])
async def chat(
    request: ChatRequest,
    rag = Depends(get_rag_engine_dep),
    _=Depends(verify_api_token),
):
    """
    Pipeline RAG complet :
    1. Embeddings de la query sur GPU RDNA2
    2. Recherche HNSW dans pgvector
    3. Génération Ollama avec contexte
    4. Persistance de la conversation en DB
    """
    t_start = time.monotonic()
    session_id = request.session_id or str(uuid.uuid4())
    conversation_id = str(uuid.uuid4())
    # `or` confondait 0.0 (tout accepter) et None (défaut serveur) : un client qui
    # demande explicitement threshold=0 se voyait imposer 0,72.
    top_k = request.top_k if request.top_k is not None else settings.RAG_TOP_K
    threshold = (
        request.threshold if request.threshold is not None else settings.RAG_THRESHOLD
    )

    chunks = await rag.retrieve(
        query=request.query, top_k=top_k, threshold=threshold,
    )
    segments = _to_laya_segments(chunks)
    rag_used, context = _build_context(segments)
    try:
        brut = await _generate_laya_raw(request.query, context, rag, rag_used)
    except GenerationError as exc:
        raise _generation_http_error(exc) from exc
    verdict = evaluate_raw(brut, segments)
    response_text = _response_text(verdict)
    elapsed_ms = int((time.monotonic() - t_start) * 1000)

    _persist_task = asyncio.create_task(_persist_conversation(
        ConversationRecord(
            id=conversation_id,
            session_id=session_id,
            query=request.query,
            response=response_text,
            context=context,
            chunks=chunks,
            rag_used=rag_used,
            threshold=threshold,
            elapsed_ms=elapsed_ms,
            model_name=settings.LLAMA_MODEL,
        )
    ))
    # MT-02.04 : auto-évaluation branchée APRÈS la persistance (FK race évité
    # dans _eval_after_persist qui await _persist_task avant tout accès DB).
    _track_bg(asyncio.create_task(_eval_after_persist(
        _persist_task, conversation_id, request.query, context, response_text,
    )))

    return ChatResponse(
        response=response_text,
        sources=_build_sources(chunks, segments, verdict),
        session_id=session_id,
        rag_used=rag_used,
        chunks_retrieved=len(chunks),
        response_time_ms=elapsed_ms,
        conversation_id=conversation_id,
        verdict=verdict.verdict,
        confidence_level=verdict.confidence_level,
        reason=verdict.reason,
        claims=verdict.claims or None,
    )


@app.post("/feedback", response_model=FeedbackResponse, tags=["Feedback"])
async def submit_feedback(
    payload: FeedbackRequest,
    _=Depends(verify_api_token),
):
    """
    Feedback humain sur une réponse (boucle d'amélioration humain-dans-la-boucle).

    Reçoit l'ID de conversation renvoyé par /chat et l'enregistre dans
    response_evaluations. Les réponses marquées is_golden=true alimentent
    ensuite experimental/fine_tuning/train.py (export SFT JSONL).
    """
    if payload.human_rating is not None and not (1 <= payload.human_rating <= 5):
        raise HTTPException(status_code=400, detail="human_rating doit être entre 1 et 5")
    pool = await get_db()
    async with pool.acquire() as conn:
        await save_feedback(
            conn,
            payload.conversation_id,
            payload.human_rating,
            payload.human_feedback,
            payload.is_golden,
        )
    return FeedbackResponse(
        status="ok",
        conversation_id=payload.conversation_id,
        is_golden=payload.is_golden,
    )


@app.get("/chat/history", tags=["Chat"])
async def get_history(
    session_id: str | None = None,
    limit: int = Query(default=20, ge=1, le=100),
    _=Depends(verify_api_token),
):
    """Récupère l'historique des conversations."""
    pool = await get_db()
    async with pool.acquire() as conn:
        if session_id:
            rows = await conn.fetch(
                """SELECT id, session_id, timestamp, user_query, model_response,
                          rag_used, chunks_used, response_time_ms
                     FROM conversations
                     WHERE session_id = $1
                     ORDER BY timestamp DESC LIMIT $2""",
                session_id, limit
            )
        else:
            rows = await conn.fetch(
                """SELECT id, session_id, timestamp, user_query, model_response,
                          rag_used, chunks_used, response_time_ms
                     FROM conversations
                     ORDER BY timestamp DESC LIMIT $1""",
                limit
            )
    return [dict(r) for r in rows]


# ═══════════════════════════════════════════════════════════════════════════════
# DOCUMENTS
# ═══════════════════════════════════════════════════════════════════════════════

# Du plus spécifique au plus général : la première classe correspondante gagne.
_INGESTION_STATUS: tuple[tuple[type[IngestionError], int], ...] = (
    (TranscriptionUnavailableError, 503),
    (InvalidAudioError, 422),
    (TranscriptionError, 500),
    (ExtractionError, 422),
    (NoIndexableContentError, 422),
)


def _ingestion_http_error(exc: IngestionError) -> HTTPException:
    status = next((s for cls, s in _INGESTION_STATUS if isinstance(exc, cls)), 500)
    return HTTPException(status_code=status, detail={"code": exc.code, "message": str(exc)})


def _discard_upload(file_path: str) -> None:
    """Supprime le fichier créé par l'opération en cours, sans masquer son échec."""
    try:
        Path(file_path).unlink(missing_ok=True)
    except OSError as exc:
        logger.error(f"Fichier orphelin non supprimé : {file_path} ({exc})")


@app.post("/documents/upload", tags=["Documents"])
async def upload_document(
    file: UploadFile = File(...),
    rag = Depends(get_rag_engine_dep),
    proc = Depends(get_doc_processor_dep),
    _=Depends(verify_api_token),
):
    """
    Upload, extraction et indexation d'un document.
    Formats supportés : PDF, TXT, MD, DOCX, PPTX, XLSX, MP3, MP4, WAV.
    """
    file_id = str(uuid.uuid4())

    try:
        file_path = await proc.save_file(file, file_id)
    except FichierTropVolumineuxError as e:
        raise HTTPException(status_code=413, detail=str(e)) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e

    # Le fichier n'est conservé que si l'indexation aboutit : le `finally`
    # couvre aussi l'annulation de la requête.
    indexed = False
    try:
        chunks = await proc.process_document(file_path, file.filename)
        if not chunks:
            raise NoIndexableContentError(f"aucun contenu indexable dans « {file.filename} »")
        written = await rag.index_chunks(chunks, file_id, file.filename)
        if not written:
            raise NoIndexableContentError("aucun chunk écrit en base")
        indexed = True
    except IngestionError as e:
        logger.warning(f"Ingestion refusée {file.filename} : {e.code} : {e}")
        raise _ingestion_http_error(e) from e
    except Exception as e:
        logger.error(f"❌ Erreur indexation {file.filename} : {e}")
        raise HTTPException(
            status_code=500,
            detail={"code": "internal_error", "message": "Erreur interne lors de l'indexation"},
        ) from e
    finally:
        if not indexed:
            _discard_upload(file_path)

    return {
        "file_id": file_id,
        "filename": file.filename,
        "chunks_created": written,
        "status": "indexed",
    }


@app.get("/documents/list", tags=["Documents"])
async def list_documents(
    _=Depends(verify_api_token),
):
    """Liste tous les documents indexés avec leur nombre de chunks."""
    pool = await get_db()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            """SELECT file_id, filename,
                      COUNT(*) AS chunks,
                      MIN(created_at) AS indexed_at
               FROM rag_chunks
               GROUP BY file_id, filename
               ORDER BY indexed_at DESC"""
        )
    return [dict(r) for r in rows]


@app.delete("/documents/{file_id}", tags=["Documents"])
async def delete_document(
    file_id: str,
    _=Depends(verify_api_token),
):
    """Supprime un document et tous ses chunks de la base vectorielle."""
    pool = await get_db()
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "DELETE FROM rag_chunks WHERE file_id = $1 RETURNING id",
            file_id,
        )
        deleted = len(rows)
        # Suppression du fichier physique si présent
        upload_path = Path(settings.UPLOAD_DIR)
        for ext in (".pdf", ".txt", ".md", ".docx", ".pptx", ".xlsx",
                    ".mp3", ".mp4", ".wav"):
            f = upload_path / f"{file_id}{ext}"
            if f.exists():
                f.unlink()
                break

    return {"file_id": file_id, "chunks_deleted": deleted, "status": "deleted"}


# ═══════════════════════════════════════════════════════════════════════════════
# INDEXATION
# ═══════════════════════════════════════════════════════════════════════════════

@app.get("/indexing/status", tags=["Indexation"])
async def indexing_status(
    rag = Depends(get_rag_engine_dep),
    _=Depends(verify_api_token),
):
    """Statistiques de la collection RAG (total chunks, documents, backend)."""
    return await rag.get_collection_stats()


@app.post("/indexing/directory", tags=["Indexation"])
async def index_directory(
    directory: str,
    rag = Depends(get_rag_engine_dep),
    proc = Depends(get_doc_processor_dep),
    _=Depends(verify_api_token),
):
    """
    Indexe en parallèle tous les fichiers d'un répertoire.
    Utilise asyncio.gather + Semaphore pour le parallélisme.
    """
    try:
        stats = await proc.index_directory(directory, rag)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return stats


@app.post("/indexing/reset", tags=["Indexation"])
async def reset_collection(
    rag = Depends(get_rag_engine_dep),
    _=Depends(verify_api_token),
):
    """Vide entièrement la collection RAG (TRUNCATE). Action irréversible."""
    await rag.reset_collection()
    return {"status": "reset", "message": "Collection vidée (TRUNCATE + RESTART IDENTITY)"}
