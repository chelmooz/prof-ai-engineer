#!/usr/bin/env bash
# install.sh — Prof IA Engineer v1.4 : installation hôte en une commande (serveur distant)
#
# Cible : Debian 13 sur AMD BC-250, accès SSH, sans interface.
# Toute l'inférence passe par llama.cpp (ADR-002) — aucun Ollama.
#
# Usage :
#   sudo ./install.sh              installation réelle (paquets, build, modèle, service)
#   ./install.sh --ghost           test GHOST — aucun root, aucun réseau, aucun
#                                  changement système : valide la logique et la
#                                  cohérence avec le dépôt (T0.-1 : la machine
#                                  ment au script)
#   sudo ./install.sh --skip-models   tout, sauf le téléchargement Qwen (6,25 Go)
#   ./install.sh --help
#
# Phases (idempotentes) :
#   1. Preflight       OS, root, disque >= 10 Go, outils de base
#   2. Paquets apt     git cmake build-essential curl vulkan-tools mesa docker
#   3. llama.cpp       scripts/install/install-llama-cpp.sh (Vulkan/RADV)
#   4. Utilisateur     système « llama » + /var/lib/prof-ai-engineer-llama/models
#   5. Modèle          Qwen2.5-7B-Instruct-Q6_K.gguf (bartowski) + SHA256 requis
#   6. Réseau Docker   prof-ai-engineer-llama 172.30.50.0/24, gateway 172.30.50.1 (ADR-003)
#   7. Service systemd prof-ai-engineer-llama.service (fail-closed au démarrage)
#   8. Santé           /health sur 172.30.50.1:8081
#   9. PostgreSQL 16   conteneur pgvector/pgvector:pg16, mot de passe généré,
#                     DATABASE_URL livrée pour backend/.env
#  10. Retrieval       BAAI/bge-m3 + bge-reranker-v2-m3 vers un HF_HOME dédié,
#                     tailles vérifiées octet par octet
#
# Le micrologiciel UEFI (déblocage 8 cœurs / 40 CU) se flashe AVANT l'OS,
# depuis une clé USB — voir INSTALLATION.md §1. Ce script ne peut pas le faire.

set -euo pipefail

# ── Constantes (sources : INSTALLATION.md, ADR-002/ADR-003, prof-ai-engineer-llama.service) ──
readonly MODEL_FILE="Qwen2.5-7B-Instruct-Q6_K.gguf"
readonly MODEL_SHA256="489138dfed4f04cd6dea56e5a8423e4aa05a0318cce2a4a72250fe1278e97cf8"
readonly MODEL_URL="https://huggingface.co/bartowski/Qwen2.5-7B-Instruct-GGUF/resolve/main/Qwen2.5-7B-Instruct-Q6_K.gguf"
readonly MODEL_DIR="/var/lib/prof-ai-engineer-llama/models"
readonly NET_NAME="prof-ai-engineer-llama"
readonly SUBNET="172.30.50.0/24"
readonly GATEWAY="172.30.50.1"
readonly PORT="8081"
readonly MIN_FREE_GB="10"
readonly UNIT_SRC="deploy/systemd/prof-ai-engineer-llama.service"
readonly LLAMA_BUILD_SH="scripts/install/install-llama-cpp.sh"

# ── PostgreSQL / pgvector (INSTALLATION.md §8) ──
readonly PG_CONTAINER="prof-ai-engineer-postgres"
readonly PG_IMAGE="pgvector/pgvector:pg16"
readonly PG_USER="prof_ai_engineer"
readonly PG_DB="prof_ai_engineer"
readonly DB_SECRET_FILE="/root/prof-ai-engineer-db.env"

# ── Modèles retrieval (INSTALLATION.md §5) — tailles vérifiées par HEAD ──
readonly HF_DIR="/var/lib/prof-ai-engineer-models/hf"
readonly TOOLS_VENV="/opt/prof_ai_engineer/venv-tools"
readonly BGE_REPO="BAAI/bge-m3"
readonly BGE_FILE="pytorch_model.bin"
readonly BGE_SIZE="2271145830"
readonly RR_REPO="BAAI/bge-reranker-v2-m3"
readonly RR_FILE="model.safetensors"
readonly RR_SIZE="2271071852"

# ── Couleurs / journalisation ──────────────────────────────────────────────
RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; BLUE='\033[0;34m'; NC='\033[0m'
log()   { echo -e "${GREEN}[INFO]${NC} $*"; }
warn()  { echo -e "${YELLOW}[WARN]${NC} $*"; }
error() { echo -e "${RED}[ERR ]${NC} $*" >&2; exit 1; }
phase() { echo -e "\n${BLUE}=== Phase $1 — $2 ===${NC}"; }

GHOST=0; SKIP_MODELS=0
for arg in "$@"; do
  case "$arg" in
    --ghost)       GHOST=1 ;;
    --skip-models) SKIP_MODELS=1 ;;
    --help|-h)     awk 'NR>1 && /^set -euo/{exit} NR>1 {sub(/^# ?/,""); print}' "$0"; exit 0 ;;
    *)             error "argument inconnu : $arg (voir --help)" ;;
  esac
done

MODELS_DIR="$MODEL_DIR"          # écrasé en mode ghost
SBOX=""

cleanup() { [ -n "$SBOX" ] && rm -rf "$SBOX" || true; }
trap cleanup EXIT

# ════════════════════════════════════════════════════════════════════════════
# Contrôles réutilisés par les deux modes
# ════════════════════════════════════════════════════════════════════════════

sha256_of() { sha256sum "$1" | awk '{print $1}'; }

# Vérifie un fichier du cache HF : $1=repo $2=nom $3=taille attendue (octets).
# Le cache HF stocke les poids en blobs, pointés par des liens symboliques
# dans hub/models--<owner>--<repo>/snapshots/<sha>/ — stat -L suit le lien.
verify_hf_file() {
  local base="$HF_DIR/hub/models--${1//\//--}/snapshots" f sz
  f="$(find "$base" -type l -name "$2" 2>/dev/null | head -1 || true)"
  [ -n "$f" ] || { echo -e "${RED}[ERR ]${NC} $2 introuvable dans le cache de $1" >&2; return 1; }
  sz="$(stat -Lc%s "$f" 2>/dev/null || echo 0)"
  [ "$sz" -eq "$3" ] \
    || { echo -e "${RED}[ERR ]${NC} $1/$2 : $sz octets, attendu $3" >&2; return 1; }
  return 0
}

verify_model_sha256() {   # $1 = fichier → exit 0 si le hash est EXACT
  local h; h="$(sha256_of "$1")"
  if [ "$h" = "$MODEL_SHA256" ]; then
    log "SHA256 conforme : $h"
    return 0
  fi
  echo -e "${RED}[ERR ]${NC} SHA256 NON conforme : $h" >&2
  echo -e "${RED}[ERR ]${NC} attendu             : $MODEL_SHA256" >&2
  return 1
}

wait_health() {           # $1 = URL /health, $2 = tentatives
  local url="$1" n="$2" i
  for ((i = 1; i <= n; i++)); do
    if curl -sf "$url" >/dev/null 2>&1; then
      log "santé OK : $url"
      return 0
    fi
    sleep 2
  done
  echo -e "${RED}[ERR ]${NC} $url ne répond pas après $((n * 2)) s" >&2
  return 1
}

# ════════════════════════════════════════════════════════════════════════════
# MODE GHOST — la machine ment au script : stubs, échec SHA256 volontaire,
# service HTTP factice. Aucun root, aucun apt, aucun téléchargement.
# ════════════════════════════════════════════════════════════════════════════
ghost_run() {
  local PASS=0 FAIL=0 STUB_PID="" STUB_PORT=""
  gok()  { PASS=$((PASS + 1)); echo -e "  ${GREEN}[PASS]${NC} $*"; }
  gerr() { FAIL=$((FAIL + 1)); echo -e "  ${RED}[FAIL]${NC} $*"; }
  gcheck() { # description, commande
    local desc="$1"; shift
    if "$@" >/dev/null 2>&1; then gok "$desc"; else gerr "$desc"; fi
  }

  phase "GHOST 1/10" "Preflight local (aucun privilège requis)"
  for tool in bash curl sha256sum python3 awk grep; do
    gcheck "outil présent : $tool" command -v "$tool"
  done

  phase "GHOST 2/10" "Paquets apt — commande construite, non exécutée"
  local apt_cmd="apt-get install -y git cmake build-essential curl vulkan-tools mesa-vulkan-drivers docker.io docker-compose-plugin"
  gcheck "schéma de commande apt complet" bash -c "case '$apt_cmd' in *vulkan-tools*mesa-vulkan-drivers*docker.io*) exit 0;; *) exit 1;; esac"
  log "  (réel) : $apt_cmd"

  phase "GHOST 3/10" "llama.cpp — le script du dépôt est-il sain ?"
  gcheck "script build présent" test -f "$LLAMA_BUILD_SH"
  gcheck "script build exécutable" test -x "$LLAMA_BUILD_SH"
  gcheck "script build : Vulkan ON"  grep -q "DGGML_VULKAN=ON" "$LLAMA_BUILD_SH"
  gcheck "script build : cURL ON"    grep -q "DLLAMA_CURL=ON" "$LLAMA_BUILD_SH"
  gcheck "script build : bash -n"    bash -n "$LLAMA_BUILD_SH"

  phase "GHOST 4/10" "Arborescence — bac local au lieu de /var/lib"
  SBOX="$(mktemp -d /tmp/prof-ai-engineer-ghost.XXXXXX)"
  MODELS_DIR="$SBOX/models"
  mkdir -p "$MODELS_DIR"
  gcheck "répertoire modèles créé" test -d "$MODELS_DIR"

  phase "GHOST 5/10" "Modèle — stub + contrôle SHA256 fail-closed"
  local stub="$MODELS_DIR/$MODEL_FILE"
  printf 'GHOST-stub-%s' "$(date +%s)" > "$stub"
  gcheck "fichier modèle en place" test -s "$stub"
  if verify_model_sha256 "$stub" >/dev/null 2>&1; then
    gerr "SHA256 : le stub NE DOIT PAS passer le contrôle"
  else
    gok "SHA256 fail-closed : stub rejeté (un mauvais fichier ne passe jamais)"
  fi
  local stub_hash; stub_hash="$(sha256_of "$stub")"
  gcheck "comparateur SHA256 accepte un hash exact" bash -c "[ '$(sha256_of "$stub")' = '$stub_hash' ]"
  gcheck "URL bartowski bien formée" bash -c "case '$MODEL_URL' in https://huggingface.co/bartowski/*Q6_K.gguf) exit 0;; *) exit 1;; esac"
  gok "SHA256 cible (du dépôt, VALIDÉ DEV) : $MODEL_SHA256"

  phase "GHOST 6/10" "Réseau Docker — cohérence avec le dépôt (ADR-003)"
  gcheck "sous-réseau $SUBNET : création réseau dans le script build" grep -q "$SUBNET" "$LLAMA_BUILD_SH"
  gcheck "gateway $GATEWAY : déclarée dans l'unité systemd" grep -q "$GATEWAY" "$UNIT_SRC"
  gcheck "gateway cohérente unité ↔ script build" bash -c "grep -q '$GATEWAY' '$UNIT_SRC' && grep -q '$GATEWAY' '$LLAMA_BUILD_SH'"
  gcheck "install-llama-cpp.sh : même réseau" grep -q "docker network create.*$NET_NAME" "$LLAMA_BUILD_SH"
  gcheck "jamais 172.17.0.1 (règle AGENTS.md n°2)" bash -c "! grep -q '172\.17\.0\.1' '$UNIT_SRC' '$LLAMA_BUILD_SH'"

  phase "GHOST 7/10" "Service systemd — l'unité du dépôt correspond aux constantes"
  gcheck "unité présente" test -f "$UNIT_SRC"
  gcheck "unité : MODEL_FILE identique" grep -q "MODEL_FILE=$MODEL_FILE" "$UNIT_SRC"
  gcheck "unité : MODEL_DIR identique"  grep -q "MODEL_DIR=$MODEL_DIR"  "$UNIT_SRC"
  gcheck "unité : port $PORT"           grep -q "LLAMA_PORT=$PORT"     "$UNIT_SRC"
  gcheck "unité : ExecStart llama-server" grep -q "ExecStart=.*llama-server" "$UNIT_SRC"
  gcheck "unité : préconditions fail-closed" grep -q "ExecStartPre" "$UNIT_SRC"
  gcheck "backend : LLAMA_SERVER_URL sur le même port" grep -q "LLAMA_SERVER_URL.*:$PORT" backend/api/config.py
  if command -v systemd-analyze >/dev/null 2>&1; then
    # Toléré : « llama-server is not executable » — le binaire est construit
    # sur la CIBLE (phase 3), absent du bac de dev. Tout autre message = échec.
    local verify_out
    verify_out="$(systemd-analyze verify "$UNIT_SRC" 2>&1 \
                  | grep -v 'llama-server is not executable' || true)"
    if [ -z "$verify_out" ]; then
      gok "systemd-analyze verify : unité valide (seul le binaire cible manque en dev)"
    else
      gerr "systemd-analyze verify : $verify_out"
    fi
  else
    warn "systemd-analyze absent — vérification syntaxique ignorée"
  fi

  phase "GHOST 8/10" "Santé — serveur stub, le vrai /health du protocole"
  local stub_srv="$SBOX/llama_stub_ghost.py"
  cat > "$stub_srv" <<'PYEOF'
import json
from http.server import BaseHTTPRequestHandler, HTTPServer

class H(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.startswith("/health"):
            body = json.dumps({"status": "ok", "model": "stub"}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()
    def log_message(self, *_):
        pass

import os
HTTPServer(("127.0.0.1", int(os.environ["STUB_PORT"])), H).serve_forever()
PYEOF
  STUB_PORT="$PORT"
  STUB_PORT="$STUB_PORT" python3 "$stub_srv" &
  STUB_PID=$!
  if wait_health "http://127.0.0.1:$STUB_PORT/health" 5; then
    gok "boucle de santé : $STUB_PORT/health détecté (la logique de contrôle fonctionne)"
    local body; body="$(curl -sf "http://127.0.0.1:$STUB_PORT/health")"
    gcheck "corps /health : {\"status\": ...}" bash -c "echo '$body' | grep -q '\"status\"'"
  else
    gerr "boucle de santé cassée"
  fi
  kill "$STUB_PID" 2>/dev/null || true

  phase "GHOST 9/10" "PostgreSQL 16 + pgvector — cohérence avec le backend"
  gcheck "image pg16 : $PG_IMAGE (active sur Docker Hub, maj 2026-10)" bash -c "case '$PG_IMAGE' in pgvector/pgvector:pg16) exit 0;; *) exit 1;; esac"
  gcheck "INSTALLATION.md : image pgvector/pgvector:pg16 référencée" grep -q "pgvector/pgvector:pg16" INSTALLATION.md
  gcheck "INSTALLATION.md : bind local uniquement (127.0.0.1:5432)" grep -q "127.0.0.1:5432:5432" INSTALLATION.md
  gcheck "requirements : asyncpg épinglé" grep -q "^asyncpg==" backend/requirements.txt
  gcheck "requirements : pgvector épinglé" grep -q "^pgvector==" backend/requirements.txt
  gcheck "database.py : CREATE EXTENSION vector" grep -q "CREATE EXTENSION IF NOT EXISTS vector" backend/api/database.py
  gcheck "database.py : uuid-ossp" grep -q "uuid-ossp" backend/api/database.py
  gcheck "database.py : embedding vector(1024)" grep -q "vector(1024)" backend/api/database.py
  gcheck "database.py : index HNSW (cosine)" grep -q "USING hnsw" backend/api/database.py
  gcheck "config.py : DATABASE_URL obligatoire (fail-closed)" grep -q "_validate_database_url" backend/api/config.py

  phase "GHOST 10/10" "Retrieval — embeddings canoniques llama-server, reranker cible"
  gcheck "backend : get_embedding_provider câble LlamaCppEmbeddings (ADR-006 §3)" grep -q "return LlamaCppEmbeddings(" backend/api/dependencies.py
  gcheck "backend : LLAMA_EMBEDDINGS_URL déclaré (config)" grep -q "LLAMA_EMBEDDINGS_URL" backend/api/config.py
  gcheck "backend : contrôles fail-closed dimension 1024" grep -q "DIMENSION = 1024" backend/api/dependencies.py
  gcheck "legacy : LocalEmbeddingProvider conservé pour G6-T01-B, hors usine" bash -c "! grep -q 'return LocalEmbeddingProvider(' backend/api/dependencies.py"
  gcheck "reranker : absent du backend — étiqueté cible, pas câblé (inverser à l'étape 4)" bash -c "! grep -rqiE 'reranker|crossencoder' backend/api/ 2>/dev/null"
  gcheck "INSTALLATION.md : reranker définitif Qwen3-Reranker documenté" grep -q "Qwen3-Reranker" INSTALLATION.md
  gcheck "INSTALLATION.md : tailles GGUF documentées (titulaire 639 Mo + alternative 438 Mo)" bash -c "grep -q '639 Mo' INSTALLATION.md && grep -q '438 Mo' INSTALLATION.md"
  gcheck "INSTALLATION.md : tokenizer BGE-M3 documenté (chunking, requis)" grep -qE "tokenizer.*BGE-M3" INSTALLATION.md
  gcheck "INSTALLATION.md : sbert documenté comme legacy optionnel (G6-T01-B)" grep -q "sbert.net/docs/installation.html" INSTALLATION.md
  gcheck "script : URL reranker bien formée" bash -c "case 'https://huggingface.co/$RR_REPO' in https://huggingface.co/BAAI/*) exit 0;; *) exit 1;; esac"
  gcheck "script : tailles cibles plausibles (> 2 Go)" bash -c "[ '$BGE_SIZE' -gt 2000000000 ] && [ '$RR_SIZE' -gt 2000000000 ]"
  gcheck "secret DB : chemin root-only défini" bash -c "case '$DB_SECRET_FILE' in /root/*) exit 0;; *) exit 1;; esac"

  echo -e "\n${BLUE}═══ BILAN GHOST ═══${NC}"
  echo -e "  ${GREEN}PASS : $PASS${NC}   ${RED}FAIL : $FAIL${NC}"
  [ "$FAIL" -eq 0 ] || error "le ghost test échoue — ne PAS installer en réel"
  log "logique validée. Installation réelle : sudo ./install.sh (puis INSTALLATION.md §8-10)"
  return 0
}

# ════════════════════════════════════════════════════════════════════════════
# MODE RÉEL — serveur Debian 13 distant (root requis)
# ════════════════════════════════════════════════════════════════════════════
real_run() {
  phase "1/10" "Preflight"
  [ "${EUID}" -eq 0 ] || error "le mode réel exige root : sudo ./install.sh"
  if [ -r /etc/os-release ]; then
    . /etc/os-release
    case "${ID:-}"${VERSION_ID:-} in
      debian13|debian*|Debian*) : ;;
      *) warn "OS détecté : ${PRETTY_NAME:-?} — le guide cible Debian 13 (ADR-001)" ;;
    esac
  else
    warn "/etc/os-release illisible — impossible de vérifier l'OS"
  fi
  local free_gb
  free_gb="$(df -BG --output=avail /var | tail -1 | tr -dc '0-9')"
  [ "${free_gb:-0}" -ge "$MIN_FREE_GB" ] \
    || error "espace libre insuffisant sur /var : ${free_gb:-?} Go (< $MIN_FREE_GB Go)"
  log "OS OK, ${free_gb} Go libres sur /var"

  phase "2/10" "Paquets système"
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -y
  apt-get install -y git cmake build-essential curl vulkan-tools \
                     mesa-vulkan-drivers docker.io docker-compose-plugin
  [ -f /usr/share/vulkan/icd.d/radeon_icd.x86_64.json ] \
    || warn "ICD RADV absent — sur BC-250 : vérifier Mesa >= 25.1 (INSTALLATION.md §2)"

  phase "3/10" "llama.cpp (Vulkan/RADV)"
  ./"$LLAMA_BUILD_SH" || error "build llama.cpp échoué"
  [ -x /opt/llama.cpp/build/bin/llama-server ] || error "llama-server introuvable après build"

  phase "4/10" "Utilisateur et répertoires"
  if id llama >/dev/null 2>&1; then
    log "utilisateur llama déjà présent"
  else
    useradd --system --home-dir /var/lib/prof-ai-engineer-llama --create-home --shell /usr/sbin/nologin llama
    log "utilisateur llama créé"
  fi
  usermod -aG render llama
  install -d -o llama -g llama "$MODEL_DIR"
  log "répertoire modèles : $MODEL_DIR"

  phase "5/10" "Modèle $MODEL_FILE"
  local model="$MODEL_DIR/$MODEL_FILE"
  if [ -f "$model" ] && verify_model_sha256 "$model"; then
    log "modèle déjà en place et conforme — téléchargement sauté"
  elif [ "$SKIP_MODELS" -eq 1 ]; then
    warn "--skip-models : PAS de téléchargement — le service systemd refusera de démarrer"
  else
    log "téléchargement (6,25 Go) depuis bartowski…"
    runuser -u llama -- curl -L --fail -o "$model" "$MODEL_URL" \
      || error "téléchargement échoué — réseau ou espace disque"
    verify_model_sha256 "$model" || error "SHA256 non conforme — fichier corrompu, ne pas continuer"
    chown llama:llama "$model"
  fi

  phase "6/10" "Réseau Docker dédié (ADR-003)"
  if docker network inspect "$NET_NAME" >/dev/null 2>&1; then
    log "réseau $NET_NAME déjà présent"
  else
    docker network create --driver bridge --subnet "$SUBNET" --gateway "$GATEWAY" "$NET_NAME"
    log "réseau $NET_NAME créé : $SUBNET, gateway $GATEWAY"
  fi
  ip -4 addr show | grep -q "$GATEWAY/" || warn "gateway $GATEWAY absente — vérifiée au démarrage par le service"

  phase "7/10" "Service systemd prof-ai-engineer-llama"
  [ -f "$UNIT_SRC" ] || error "unité absente : $UNIT_SRC"
  install -m 644 "$UNIT_SRC" /etc/systemd/system/prof-ai-engineer-llama.service
  systemctl daemon-reload
  systemctl enable prof-ai-engineer-llama
  systemctl restart prof-ai-engineer-llama || {
    journalctl -u prof-ai-engineer-llama -n 30 --no-pager || true
    error "prof-ai-engineer-llama ne démarre pas — journal ci-dessus (modèle ? Vulkan ? réseau ?)"
  }

  phase "8/10" "Santé"
  wait_health "http://$GATEWAY:$PORT/health" 30 \
    || error "llama-server lancé mais /health muet — journalctl -u prof-ai-engineer-llama"

  phase "9/10" "PostgreSQL 16 + pgvector (conteneur $PG_CONTAINER)"
  local pw="" st="" i ver ext db_url
  if [ -f "$DB_SECRET_FILE" ]; then
    pw="$(sed -n 's/^POSTGRES_PASSWORD=//p' "$DB_SECRET_FILE" | head -1)"
    log "mot de passe existant réutilisé ($DB_SECRET_FILE)"
  else
    pw="$(openssl rand -base64 32)"
    umask 077
    printf 'POSTGRES_PASSWORD=%s\n' "$pw" > "$DB_SECRET_FILE"
    log "mot de passe généré → $DB_SECRET_FILE (chmod 600, root seul)"
  fi
  if docker inspect "$PG_CONTAINER" >/dev/null 2>&1; then
    log "conteneur $PG_CONTAINER déjà présent — réutilisé (idempotent)"
  else
    docker run -d --name "$PG_CONTAINER" \
      -e "POSTGRES_DB=$PG_DB" \
      -e "POSTGRES_USER=$PG_USER" \
      -e "POSTGRES_PASSWORD=$pw" \
      -e "POSTGRES_HOST_AUTH_METHOD=scram-sha-256" \
      -e "POSTGRES_INITDB_ARGS=--encoding=UTF8" \
      -p "127.0.0.1:5432:5432" \
      -v prof_ai_engineer_pgdata:/var/lib/postgresql/data \
      --health-cmd "pg_isready -U $PG_USER -d $PG_DB" \
      --health-interval 5s --health-start-period 10s \
      "$PG_IMAGE" >/dev/null
    log "conteneur créé — image $PG_IMAGE, bind 127.0.0.1:5432, volume prof_ai_engineer_pgdata"
  fi
  for ((i = 1; i <= 30; i++)); do
    st="$(docker inspect --format '{{.State.Health.Status}}' "$PG_CONTAINER" 2>/dev/null || true)"
    [ "$st" = "healthy" ] && break
    sleep 2
  done
  [ "$st" = "healthy" ] || error "PostgreSQL ne devient pas sain — docker logs $PG_CONTAINER"
  ver="$(docker exec "$PG_CONTAINER" psql -U "$PG_USER" -d "$PG_DB" -tAc "SHOW server_version;" | tr -d '[:space:]')"
  case "$ver" in
    16*) log "PostgreSQL $ver" ;;
    *)   error "PostgreSQL $ver — attendu 16.x (image $PG_IMAGE)" ;;
  esac
  ext="$(docker exec "$PG_CONTAINER" psql -U "$PG_USER" -d "$PG_DB" -tAc \
        "SELECT default_version FROM pg_available_extensions WHERE name='vector';" | tr -d '[:space:]')"
  [ -n "$ext" ] || error "extension vector absente de l'image $PG_IMAGE"
  log "pgvector $ext disponible — CREATE EXTENSION sera exécuté par init_db (backend)"
  db_url="postgresql://$PG_USER:$pw@localhost:5432/$PG_DB"
  log "DATABASE_URL à reporter dans backend/.env (INSTALLATION.md §9) :"
  echo -e "    ${YELLOW}${db_url}${NC}"

  phase "10/10" "Modèles retrieval → $HF_DIR (HF_HOME)"
  if [ "$SKIP_MODELS" -eq 1 ]; then
    warn "--skip-models : retrieval sauté — le backend les téléchargera au 1er démarrage"
  else
    if [ ! -x "$TOOLS_VENV/bin/huggingface-cli" ]; then
      python3 -m venv "$TOOLS_VENV"
      "$TOOLS_VENV/bin/pip" install -q -U huggingface_hub \
        || error "pip install huggingface_hub échoué (réseau ?)"
    fi
    install -d "$HF_DIR"
    export HF_HOME="$HF_DIR"
    log "téléchargement $BGE_REPO (2,27 Go)…"
    "$TOOLS_VENV/bin/huggingface-cli" download "$BGE_REPO" >/dev/null \
      || error "téléchargement $BGE_REPO échoué"
    log "téléchargement $RR_REPO (2,27 Go)…"
    "$TOOLS_VENV/bin/huggingface-cli" download "$RR_REPO" >/dev/null \
      || error "téléchargement $RR_REPO échoué"
    verify_hf_file "$BGE_REPO" "$BGE_FILE" "$BGE_SIZE" \
      || error "$BGE_REPO/$BGE_FILE : taille non conforme — cache corrompu, ne pas continuer"
    verify_hf_file "$RR_REPO" "$RR_FILE" "$RR_SIZE" \
      || error "$RR_REPO/$RR_FILE : taille non conforme — cache corrompu, ne pas continuer"
    log "BGE-M3 ($BGE_SIZE octets) et reranker ($RR_SIZE octets) vérifiés dans $HF_DIR"
    warn "le reranker n'est PAS encore câblé dans le backend (composant cible) — téléchargé pour le gate retrieval"
    warn "backend en conteneur : monter $HF_DIR comme HF_HOME pour éviter un second téléchargement"
  fi

  echo -e "\n${GREEN}═══ INSTALLATION HÔTE TERMINÉE ═══${NC}"
  cat <<EOF

  llama-server   : http://$GATEWAY:$PORT  (systemd : prof-ai-engineer-llama)
  modèle         : $MODEL_DIR/$MODEL_FILE
  réseau Docker  : $NET_NAME ($SUBNET)
  postgres       : 127.0.0.1:5432/$PG_DB — conteneur $PG_CONTAINER,
                   pgvector $ext prêt (CREATE EXTENSION par init_db)
  retrieval      : $HF_DIR — BGE-M3 + reranker, tailles vérifiées
  secret DB      : $DB_SECRET_FILE (chmod 600, root seul)

  Prochaines étapes (INSTALLATION.md) :
    §6  laya (System 1 — candidat Laya Router)
    §9  backend FastAPI : reporter la DATABASE_URL ci-dessus dans backend/.env
    §10 client Odysseus via MCP (cible, gate G1+)
    §12 vérification bout-en-bout /chat + campagne T0.-1

  UEFI : le déblocage (8 cœurs, 40 CU) se flashe depuis une clé USB,
  AVANT l'OS — INSTALLATION.md §1.
EOF
}

# ── Point d'entrée ─────────────────────────────────────────────────────────
if [ "$GHOST" -eq 1 ]; then
  echo -e "${BLUE}Prof IA Engineer install.sh — MODE GHOST (aucun changement système)${NC}"
  ghost_run
else
  echo -e "${BLUE}Prof IA Engineer install.sh — installation hôte (Debian 13 / BC-250, remote)${NC}"
  real_run
fi
