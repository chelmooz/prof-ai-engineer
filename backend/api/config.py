"""
Configuration v6.0 — Prof IA Engineer (AMD BC-250 / Cyan Skillfish)
============================================================
Calibrée pour :
  - 16 Go GDDR6 unifiée (amdgpu.gttsize=12288 → 12 Go VRAM disponibles)
  - 6 cœurs Zen 2 / 24 CUs RDNA2
  - ROCm 7.2 + PyTorch 2.11+ / Python 3.13

CORRECTIFS v6.0 :
  - pg18    : PostgreSQL 18.2 (cohérent avec toute la documentation)
  - Ports   : tout ouvert — réseau local isolé (LAN derrière pare-feu)
  - CORS    : toutes origines autorisées (*)
  - JWT     : aucun JWT émis — API_TOKEN sert uniquement à sécuriser l'API locale (pas d'accès GitHub)
CORRECTIFS v6.0 CONSERVÉS :
  - FIX BUG#1 : main.py créé
  - FIX BUG#2 : Dockerfiles créés
  - FIX BUG#3 : nginx.conf créé
  - FIX BUG#4 : register_vector() dans database.py
  - FIX BUG#5 : num_gpu=99 (toutes les couches GPU) dans rag_engine.py
  - FIX BUG#6 : JWT_SECRET renommé API_TOKEN_SOURCE (pas de JWT émis)
"""

from functools import lru_cache

from pydantic import field_validator
from pydantic_settings import BaseSettings

from .validators import (
    _inject_rocm_env,
    _validate_amd_cus,
    _validate_api_token,
    _validate_cors,
    _validate_database_url,
    _validate_token_source,
    parse_size,
)


class Settings(BaseSettings):

    # ── Application ─────────────────────────────────────────────
    APP_NAME:    str  = "Prof IA Engineer v1.5 (BC-250)"
    APP_VERSION: str  = "1.5.0"
    DEBUG:       bool = False

    # ── PostgreSQL (unique backend : conversations + vecteurs) ──
    # pgvector remplace ChromaDB — un seul moteur, latence ~1-3 ms
    # OBLIGATOIRE : définir DATABASE_URL dans .env
    # Exemple : postgresql://user:password@localhost:5432/prof_ai_engineer
    DATABASE_URL: str = ""
    # Mot de passe du CONTENEUR PostgreSQL (lu dans le même .env via env_file).
    # Optionnel côté backend : s'il est défini, il doit être réel et identique à
    # celui de DATABASE_URL (sinon la base est inaccessible).
    POSTGRES_PASSWORD: str = ""

    # ── llama.cpp hôte (ADR-002/003) ──────────────────────────────
    # Endpoint canonique pour l'inférence LLM (remplace Ollama pour le chat/completion).
    # Injecté via docker-compose.yml : extra_hosts llama-host:172.30.50.1 (ADR-003).
    LLAMA_SERVER_URL: str = "http://llama-host:8081"
    # Embeddings via llama-server dédié (ADR-006 §3) — G6-T02 (2026-10-09) :
    # Qwen3-Embedding-0.6B-Q8_0 remplace bge-m3-q8_0 (marge translingue FR→EN
    # 0,766 vs 0,724 — bge ne dépassait le seuil 0,72 que d'un cheveu).
    LLAMA_EMBEDDINGS_URL: str = "http://llama-host:8082"
    # Instruction documentée Qwen3-Embedding, côté REQUÊTE seulement.
    # Laisser vide ("") pour un modèle sans instruction (bge-m3).
    LLAMA_EMBEDDINGS_QUERY_INSTRUCTION: str = (
        "Given a web search query, retrieve relevant passages that answer the query"
    )
    # Reranker via llama-server dédié (étape 4, ADR-006 §3)
    LLAMA_RERANKER_URL: str = "http://llama-host:8083"
    # Reranker opt-in : False par défaut car le service :8083 n'est pas installé
    # par install.sh (sauf --with-reranker) et RAGEngine ne doit pas dépendre
    # d'un service absent. Activer uniquement quand le reranker est déployé.
    RERANKER_ENABLED: bool = False
    # Modèle servi par llama-server — identique au MODEL_FILE du service
    # systemd (deploy/systemd/prof-ai-engineer-llama.service).
    LLAMA_MODEL: str = "Qwen2.5-7B-Instruct-Q6_K"

    # ── Ollama (options de génération) ───────────────────────────
    # ── ROCm / AMD BC-250 ────────────────────────────────────────
    HSA_OVERRIDE_GFX_VERSION: str = "10.1.3"  # Cyan Skillfish → gfx1013
    # Budget LOGIQUE utilisé par l'appli (PYTORCH_HIP_ALLOC_CONF). Le vrai
    # plafond kernel est posé via ttm.pages_limit=3014656 (Bazzite :
    # `rpm-ostree kargs --append-if-missing="ttm.pages_limit=3014656"`) +
    # UMA_SIZE=512 Mo (CMOS bc250memcfg) → split serveur 12 Go GPU / 4 Go CPU
    # (cf. vault/docs/superpowers/specs/
    # 2026-08-26-bc250-bazzite-deployment.md). Le triplet
    # gttsize=14750/pages_limit/page_pool_size=3959290 (~15 Go) est ÉVITÉ :
    # il pomperait la RAM CPU sur un système unifié 16 Go.
    AMD_GTT_SIZE_MB:          int = 12288
    # 24 = stock (16 CUs fusionnés en firmware). Après déblocage 40 CU
    # (déblocage 40 CU via UMR, cf. scripts/bc250/40cu-unlock/bc250-cu-live-manager.sh), passer à 40
    # dans .env — NE JAMAIS mettre 40 ici sans avoir vérifié au préalable
    # `sudo dmesg | grep active_cu_number` (doit afficher 40, pas 24).
    AMD_RDNA2_CUS:            int = 24
    # true uniquement si le module amdgpu patché (bc250-40cu-unlock) est
    # chargé ET vérifié via dmesg. Sert à afficher un avertissement cohérent
    # au démarrage — ne modifie aucun registre matériel à lui seul.
    AMD_CU_UNLOCK_APPLIED:    bool = False

    # ── RAG (pgvector) ───────────────────────────────────────────
    RAG_THRESHOLD:  float = 0.72  # seuil de similarité cosine
    RAG_TOP_K:      int   = 5
    CHUNK_SIZE:     int   = 400   # tokens (tokenizer BGE-M3) — plafond par chunk
    CHUNK_OVERLAP:  int   = 80    # tokens réutilisés en tête du chunk suivant

    # ── Embeddings ───────────────────────────────────────────────
    # BGE-M3 (BAAI, Apache 2.0) — remplace paraphrase-multilingual-mpnet
    # (2021, obsolète sur MTEB 2026). Meilleur choix local pour retrieval FR.
    # ⚠️ Dimension 1024 (vs 768 avant) — cf. database.py vector(1024) et
    # rag_engine.py. Changement de modèle = changement d'espace vectoriel :
    # TOUS les documents existants doivent être ré-indexés, un simple
    # redimensionnement de colonne ne suffit pas (vecteurs incompatibles).
    # Affichage /health + nom sémantique du modèle servi par :8082 (G6-T02).
    # Le chemin actif (LlamaCppEmbeddings) ne lit pas ce champ — l'URL suffit.
    # Le legacy LocalEmbeddingProvider (G6-T01-B) doit recevoir son modèle
    # explicitement ("BAAI/bge-m3") à la construction.
    EMBEDDING_MODEL:      str = "Qwen/Qwen3-Embedding-0.6B"
    # Chemin local du tokenizer BGE-M3 utilisé par le CHUNKING (400/80 tokens).
    # A4 (réseau privé) : aucun téléchargement HuggingFace au démarrage. Le
    # tokenizer est monté dans l'image ou dans un volume, et ce chemin doit
    # contenir tokenizer.json + tokenizer_config.json + special_tokens_map.json.
    # Vide ("") → repli sur le dépôt HF "BAAI/bge-m3" (exige un accès réseau).
    BGE_M3_TOKENIZER_PATH: str = "/app/tokenizer/bge-m3"
    # Repli sur HuggingFace si le tokenizer local est absent. True par défaut
    # (dev, CI) ; le compose le met à false : en réseau privé (A4), un tokenizer
    # absent ou incomplet doit faire échouer le backend, pas le télécharger.
    BGE_M3_ALLOW_HF_FALLBACK: bool = True
    # Règle master G3 : batch ≤ 4 sur CPU BC-250 (mémoire unifiée). Avec
    # llama-server le lot HTTP n'est qu'une amortisation de requête — le
    # serveur découpe en interne — mais on reste conforme au maître.
    EMBEDDING_BATCH_SIZE: int = 4

    # ── Fine-tuning & Logging ────────────────────────────────────
    ENABLE_LOGGING:   bool  = True
    # NOTE : l'auto-scoring (LLM-juge) n'est PAS encore câblé dans v6.0.
    # AUTO_EVALUATE=False => aucune note automatique n'est générée ; le
    # marquage is_golden repose uniquement sur le feedback humain via POST
    # /feedback. Le job d'auto-scoring est un développement futur (voir README §7).
    AUTO_EVALUATE:    bool  = False
    GOLDEN_THRESHOLD: float = 0.85

# ── Génération principale ───────────────────────────────────
    # Budget d'une génération structurée (/chat). Distinct de EVAL_TIMEOUT_S
    # (15 s, calibré pour le juge à 150 tokens) : un 7B Q6_K sur BC-250 avec
    # max_tokens=1024 dépasse largement 15 s -> refus systématiques.
    GENERATION_TIMEOUT_S: float = 180.0

# ── Auto-évaluation (Juge + Avocat du diable) ───────────────
    # Quality-first : temperature=0 (déterministe), format=json.
    # Exécution SÉQUENTIELLE — pas de gather.
    EVAL_TIMEOUT_S:   float = 15.0
    EVAL_NUM_PREDICT: int   = 150
    EVAL_NUM_CTX:     int   = 2048
    # 1.0 = toutes les conversations évaluées (quality-first).
    # Réductible (0.5 / 0.3) si la charge dépasse le budget BC-250.
    EVAL_SAMPLE_RATE: float = 1.0

    # ── Génération LLM (llama.cpp) ──────────────────────────────
    # Paramètres de génération pour llama-server (remplace Ollama).
    # Calibrés pour BC-250 (validated point 3).
    GENERATION_TEMPERATURE: float = 0.3
    GENERATION_TOP_P:       float = 0.9
    GENERATION_TOP_K:       int   = 40
    GENERATION_NUM_PREDICT: int   = 1024
    GENERATION_NUM_CTX:     int   = 4096
    GENERATION_NUM_THREAD:  int   = 6
    GENERATION_NUM_GPU:     int   = 99
    GENERATION_F16_KV:      bool  = True

    # ── Sécurité ─────────────────────────────────────────────────
    # Clé source pour générer API_TOKEN si non défini explicitement.
    # NOM IMPORTANT : bien que nommée JWT_SECRET, elle n'est PAS utilisée
    # pour signer/vérifier des JWT (aucun JWT n'est émis). Elle sert
    # uniquement de fallback aléatoire pour API_TOKEN (Bearer token statique).
    # Génération : python -c "import secrets; print(secrets.token_urlsafe(32))"
    # Par défaut : aléatoire (changée à chaque redémarrage si .env absent).
    API_TOKEN_SOURCE:   str = ""
    # Token API pour authentifier les requêtes client (Bearer token statique)
    # Doit être identique côté client (REACT_APP_API_TOKEN)
    # Par défaut : identique à API_TOKEN_SOURCE si non défini séparément
    API_TOKEN:    str = ""
    # Défaut restreint (localhost) — en prod, listez les origines exactes dans .env
    # (ex: CORS_ORIGINS=http://localhost:3000,http://192.168.1.11:3000).
    CORS_ORIGINS: str = "http://localhost:3000,http://127.0.0.1:3000"

    # ── Upload ──────────────────────────────────────────────────
    # Écrit en clair dans .env (`50M`), converti en octets par `max_upload_bytes`.
    MAX_UPLOAD_SIZE: str = "50M"

    @field_validator("MAX_UPLOAD_SIZE")
    @classmethod
    def _valider_taille_upload(cls, valeur: str) -> str:
        """Refuse une taille illisible au démarrage, pas au premier upload.

        Sans cette validation, `parse_size` n'était appelé qu'à l'usage : une
        faute de frappe dans `.env` donnait une 500 à chaque upload au lieu
        d'un échec immédiat et lisible.
        """
        parse_size(valeur)
        return valeur

    # ── Chemins ──────────────────────────────────────────────────
    UPLOAD_DIR: str = "/app/data/uploads"
    MODELS_DIR: str = "/app/models"
    LOGS_DIR:   str = "/app/data/logs"

    # v6.0 : validateur JWT supprimé — token libre pour auth GitHub datasets

    @property
    def max_upload_bytes(self) -> int:
        """Plafond d'upload en octets, lu par `DocumentProcessor.save_file`.

        `MAX_UPLOAD_SIZE` reste la clé d'environnement (majuscules imposées par
        `.env`) ; la propriété dérivée suit la convention Python.
        """
        return parse_size(self.MAX_UPLOAD_SIZE)

    model_config = {
        "env_file": ".env",
        "case_sensitive": True,
        "extra": "ignore",
    }


@lru_cache
def get_settings() -> Settings:
    """
    Retourne les settings en singleton (lru_cache).

    Injecte les variables ROCm dans l'environnement process si non définies,
    AVANT que torch soit importé ailleurs dans le code.
    Note : lru_cache garantit que os.environ.setdefault n'est appelé qu'une fois
    — correct en production, à désactiver dans les tests unitaires si nécessaire.
    """
    s = Settings()

    _validate_token_source(s)
    _validate_database_url(s)
    _validate_api_token(s)
    _validate_cors(s)
    _validate_amd_cus(s)
    _inject_rocm_env(s)
    return s
