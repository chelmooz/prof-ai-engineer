# =============================================================================
# Prof IA v1.5 — Dockerfile Backend (FastAPI)
# =============================================================================
# Principe : l'image ne contient QUE l'API.
# L'inférence (LLM, embeddings, reranker) tourne HORS Docker, sur l'hôte BC-250,
# en Vulkan/RADV via llama-server (172.30.50.1:8081/8082/8083 — ADR-002/003/006).
#
# Conséquence : ni PyTorch, ni ROCm, ni Whisper, ni ffmpeg dans cette image.
# Le chunking reste exact (400/80 tokens) : il n'utilise que le tokenizer
# BGE-M3 (fichiers tokenizer, aucun poids), servi par `transformers`.
# =============================================================================

# NOTE : aucun commentaire sur cette ligne — Docker inclut le commentaire dans
# la valeur de l'ARG et l'image `python:3.11  # ...-slim` devient introuvable.
ARG PYTHON_VERSION=3.11
FROM python:${PYTHON_VERSION}-slim AS base

# ── Dépendances système ───────────────────────────────────────────────────────
# libpq-dev : en-têtes PostgreSQL (asyncpg)
# curl      : HEALTHCHECK
# Plus de build-essential ni ffmpeg : aucun paquet compilé, aucun média traité.
RUN apt-get update && apt-get install -y --no-install-recommends \
    libpq-dev \
    curl \
    && rm -rf /var/lib/apt/lists/*

# ── Répertoire de travail ─────────────────────────────────────────────────────
WORKDIR /app

# ── Dépendances Python ────────────────────────────────────────────────────────
# Copie séparée pour profiter du cache Docker (ne rebuild que si requirements changent)
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# ── Code de l'application ─────────────────────────────────────────────────────
# Le contexte de build est `backend/` (docker-compose.yml : context: ../backend).
COPY api/ /app/api/

# ── Répertoires de données ────────────────────────────────────────────────────
RUN mkdir -p /app/data/uploads /app/data/logs

# ── Utilisateur non-root ─────────────────────────────────────────────────────
RUN groupadd --gid 1001 appgroup && \
    useradd --uid 1001 --gid appgroup --shell /bin/bash --create-home appuser && \
    chown -R appuser:appgroup /app

# Exécution sans WAN : aucun téléchargement ni télémétrie HuggingFace.
ENV HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_HUB_DISABLE_TELEMETRY=1

USER appuser

# ── Port ─────────────────────────────────────────────────────────────────────
EXPOSE 8000

# ── Healthcheck ───────────────────────────────────────────────────────────────
# /health est dans PUBLIC_PATHS : aucun token requis.
HEALTHCHECK --interval=30s --timeout=10s --start-period=60s --retries=3 \
    CMD curl -f http://localhost:8000/health || exit 1

# ── Commande par défaut ───────────────────────────────────────────────────────
CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
