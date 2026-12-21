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
#  10. Rappel          PostgreSQL et backend appartiennent à deploy/docker-compose.yml
#
# Options : --ghost  --skip-models  --with-reranker  --help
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
readonly UNIT_EMB="deploy/systemd/prof-ai-engineer-llama-embeddings.service"
readonly UNIT_RER="deploy/systemd/prof-ai-engineer-llama-reranker.service"
readonly LLAMA_BUILD_SH="scripts/install/install-llama-cpp.sh"
readonly PORT_EMB="8082"
readonly PORT_RER="8083"

# ── Modèles retrieval (INSTALLATION.md §5) ──
# Servis par llama-server depuis le répertoire de modèles de l'hôte.
# PostgreSQL n'est PAS géré ici : il appartient au compose (deploy/).
readonly EMB_FILE="Qwen3-Embedding-0.6B-Q8_0.gguf"
readonly EMB_URL="https://huggingface.co/Qwen/Qwen3-Embedding-0.6B-GGUF/resolve/main/Qwen3-Embedding-0.6B-Q8_0.gguf"
readonly EMB_SIZE="639150592"
readonly RER_FILE="Qwen3-Reranker-0.6B.Q8_0.gguf"
readonly RER_URL="https://huggingface.co/mradermacher/Qwen3-Reranker-0.6B-GGUF/resolve/main/Qwen3-Reranker-0.6B.Q8_0.gguf"
readonly RER_SIZE="639150752"

# ── Tokenizer BGE-M3 (chunking 400/80) ──
# Fichiers seuls, aucun poids. Copiés dans deploy/tokenizer/bge-m3, montés en
# lecture seule par le compose : le backend ne touche jamais HuggingFace (A4).
readonly TOK_DIR="deploy/tokenizer/bge-m3"
readonly TOK_BASE="https://huggingface.co/BAAI/bge-m3/resolve/main"
readonly -a TOK_FILES=("tokenizer.json:17098108" "tokenizer_config.json:444" \
                       "special_tokens_map.json:964" "sentencepiece.bpe.model:5069051")

# ── Couleurs / journalisation ──────────────────────────────────────────────
RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; BLUE='\033[0;34m'; NC='\033[0m'
log()   { echo -e "${GREEN}[INFO]${NC} $*"; }
warn()  { echo -e "${YELLOW}[WARN]${NC} $*"; }
error() { echo -e "${RED}[ERR ]${NC} $*" >&2; exit 1; }
phase() { echo -e "\n${BLUE}=== Phase $1 — $2 ===${NC}"; }

GHOST=0; SKIP_MODELS=0; WITH_RERANKER=0
for arg in "$@"; do
  case "$arg" in
    --ghost)       GHOST=1 ;;
    --skip-models) SKIP_MODELS=1 ;;
    --with-reranker) WITH_RERANKER=1 ;;   # opt-in : non câblé dans RAGEngine (reranker=None)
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

# Vérifie la taille d'un fichier téléchargé : $1=chemin $2=octets attendus.
# Une taille exacte suffit à détecter un téléchargement tronqué ou un HTML
# d'erreur ; le SHA256 du modèle principal reste le contrôle fort.
verify_size() {
  local f="$1" attendu="$2" sz
  [ -s "$f" ] || { echo -e "${RED}[ERR ]${NC} fichier absent ou vide : $f" >&2; return 1; }
  sz="$(stat -c%s "$f" 2>/dev/null || echo 0)"
  [ "$sz" -eq "$attendu" ] \
    || { echo -e "${RED}[ERR ]${NC} $f : $sz octets, attendu $attendu" >&2; return 1; }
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
  # `docker-compose-plugin` n'existe PAS dans Debian (il vient du dépôt Docker
  # Inc.) : l'inclure faisait échouer tout l'apt-get. Debian 13 fournit
  # `docker-compose` (2.26.1-4), qui installe aussi le plugin `docker compose`.
  # `glslc`, `libvulkan-dev` et `libcurl4-openssl-dev` sont exigés par le build
  # Vulkan + cURL de llama.cpp : sans eux, la configuration CMake échoue.
  local apt_cmd="apt-get install -y git cmake build-essential curl vulkan-tools mesa-vulkan-drivers libvulkan-dev glslc libcurl4-openssl-dev docker.io docker-compose"
  gcheck "schéma de commande apt complet" bash -c "case '$apt_cmd' in *vulkan-tools*mesa-vulkan-drivers*docker.io*docker-compose*) exit 0;; *) exit 1;; esac"
  gcheck "apt : paquets de build Vulkan présents" bash -c "case '$apt_cmd' in *libvulkan-dev*glslc*) exit 0;; *) exit 1;; esac"
  gcheck "apt : aucun paquet inexistant sous Debian (docker-compose-plugin)" \
    bash -c "case '$apt_cmd' in *docker-compose-plugin*) exit 1;; *) exit 0;; esac"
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

  phase "GHOST 7/10" "Services systemd — les trois unités correspondent aux constantes"
  gcheck "unité génération présente" test -f "$UNIT_SRC"
  gcheck "unité embeddings présente" test -f "$UNIT_EMB"
  gcheck "unité reranker présente"   test -f "$UNIT_RER"
  gcheck "unité : MODEL_FILE identique" grep -q "MODEL_FILE=$MODEL_FILE" "$UNIT_SRC"
  gcheck "unité : MODEL_DIR identique"  grep -q "MODEL_DIR=$MODEL_DIR"  "$UNIT_SRC"
  gcheck "unité : port $PORT"           grep -q "LLAMA_PORT=$PORT"     "$UNIT_SRC"
  gcheck "unité embeddings : port $PORT_EMB" grep -q "LLAMA_PORT=$PORT_EMB" "$UNIT_EMB"
  gcheck "unité reranker : port $PORT_RER"   grep -q "LLAMA_PORT=$PORT_RER" "$UNIT_RER"
  gcheck "unité embeddings : --embedding"    grep -q -- "--embedding"  "$UNIT_EMB"
  gcheck "unité reranker : --rerank"         grep -q -- "--rerank"     "$UNIT_RER"
  gcheck "unité : ExecStart llama-server" grep -q "ExecStart=.*llama-server" "$UNIT_SRC"
  gcheck "unité : préconditions fail-closed" grep -q "ExecStartPre" "$UNIT_SRC"
  gcheck "aucune unité n'active MemoryDenyWriteExecute (Vulkan)" \
    bash -c "! grep -qE '^MemoryDenyWriteExecute[[:space:]]*=[[:space:]]*true' '$UNIT_SRC' '$UNIT_EMB' '$UNIT_RER'"
  gcheck "backend : LLAMA_SERVER_URL sur le même port" grep -q "LLAMA_SERVER_URL.*:$PORT" backend/api/config.py
  gcheck "backend : LLAMA_EMBEDDINGS_URL sur $PORT_EMB" grep -q "LLAMA_EMBEDDINGS_URL.*:$PORT_EMB" backend/api/config.py
  gcheck "backend : LLAMA_RERANKER_URL sur $PORT_RER"   grep -q "LLAMA_RERANKER_URL.*:$PORT_RER" backend/api/config.py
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

  phase "GHOST 9/10" "PostgreSQL — propriétaire unique : le compose (pas install.sh)"
  # Motifs non littéraux : écrire la commande telle quelle dans ce fichier
  # ferait échouer le test qui l'interdit (auto-référence).
  gcheck "install.sh ne crée pas de conteneur PostgreSQL" \
    bash -c "! grep -qE 'docker[ ]run' install.sh"
  gcheck "install.sh ne déclare pas d'utilisateur PostgreSQL" \
    bash -c "! grep -qE 'PG_USER[ ]=' install.sh"
  gcheck "compose déclare POSTGRES_USER=user (source unique)" \
    grep -q "POSTGRES_USER: user" deploy/docker-compose.yml
  gcheck "compose déclare POSTGRES_DB=prof_ai_engineer" \
    grep -q "POSTGRES_DB: prof_ai_engineer" deploy/docker-compose.yml
  gcheck "réseau llama externe dans le compose (propriétaire : install.sh)" \
    grep -q "external: true" deploy/docker-compose.yml
  gcheck "compose monte le tokenizer local" \
    grep -q "deploy/tokenizer/bge-m3" deploy/docker-compose.yml
  gcheck "requirements : asyncpg épinglé" grep -q "^asyncpg==" backend/requirements.txt
  gcheck "requirements : pgvector épinglé" grep -q "^pgvector==" backend/requirements.txt
  gcheck "database.py : CREATE EXTENSION vector" grep -q "CREATE EXTENSION IF NOT EXISTS vector" backend/api/database.py
  gcheck "database.py : uuid-ossp" grep -q "uuid-ossp" backend/api/database.py
  gcheck "database.py : embedding vector(1024)" grep -q "vector(1024)" backend/api/database.py
  gcheck "database.py : index HNSW (cosine)" grep -q "USING hnsw" backend/api/database.py
  gcheck "config.py : DATABASE_URL obligatoire (fail-closed)" grep -q "_validate_database_url" backend/api/config.py

  phase "GHOST 10/10" "Retrieval — llama-server :8081/:8082/:8083 et tokenizer local"
  gcheck "backend : get_embedding_provider câble LlamaCppEmbeddings (ADR-006 §3)" grep -q "return LlamaCppEmbeddings(" backend/api/dependencies.py
  gcheck "backend : LLAMA_EMBEDDINGS_URL déclaré (config)" grep -q "LLAMA_EMBEDDINGS_URL" backend/api/config.py
  gcheck "backend : contrôles fail-closed dimension 1024" grep -q "DIMENSION = 1024" backend/api/dependencies.py
  gcheck "legacy : LocalEmbeddingProvider conservé pour G6-T01-B, hors usine" bash -c "! grep -q 'return LocalEmbeddingProvider(' backend/api/dependencies.py"
  gcheck "reranker : fabrique get_reranker présente (non appelée par RAGEngine : unit en opt-in)" \
    grep -q "return LlamaCppReranker(" backend/api/dependencies.py
  gcheck "reranker : installation conditionnée par WITH_RERANKER (opt-in)" grep -q 'WITH_RERANKER" -eq 1' install.sh
  gcheck "INSTALLATION.md : reranker définitif Qwen3-Reranker documenté" grep -q "Qwen3-Reranker" INSTALLATION.md
  gcheck "INSTALLATION.md : tailles GGUF documentées (titulaire 639 Mo + alternative 438 Mo)" bash -c "grep -q '639 Mo' INSTALLATION.md && grep -q '438 Mo' INSTALLATION.md"
  gcheck "INSTALLATION.md : tokenizer BGE-M3 documenté (chunking, requis)" grep -qE "tokenizer.*BGE-M3" INSTALLATION.md
  gcheck "INSTALLATION.md : sbert documenté comme legacy optionnel (G6-T01-B)" grep -q "sbert.net/docs/installation.html" INSTALLATION.md
  gcheck "épinglage : URL embeddings bien formée (Qwen)" \
    bash -c "case '$EMB_URL' in https://huggingface.co/Qwen/*Qwen3-Embedding-0.6B-Q8_0.gguf) exit 0;; *) exit 1;; esac"
  gcheck "épinglage : URL reranker bien formée (Qwen3-Reranker)" \
    bash -c "case '$RER_URL' in https://huggingface.co/*/*Qwen3-Reranker-0.6B*.gguf) exit 0;; *) exit 1;; esac"
  gcheck "tokenizer : 4 fichiers déclarés" test "${#TOK_FILES[@]}" -eq 4
  gcheck "tokenizer : montage pointé vers le chemin de la config" \
    grep -q "/app/tokenizer/bge-m3" deploy/docker-compose.yml
  gcheck "install.sh télécharge le modèle embeddings (pas seulement déclaré)" \
    grep -q 'download_gguf "$EMB_FILE" "$EMB_URL" "$EMB_SIZE"' install.sh
  gcheck "install.sh télécharge le modèle reranker (pas seulement déclaré)" \
    grep -q 'download_gguf "$RER_FILE" "$RER_URL" "$RER_SIZE"' install.sh
  gcheck "install.sh vérifie la taille des GGUF embeddings/reranker" \
    grep -q 'verify_size' install.sh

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
  # `docker-compose-plugin` n'existe pas dans Debian : c'est `docker-compose`
  # (2.26.1-4) qui fournit la commande `docker compose`. `glslc`,
  # `libvulkan-dev` et `libcurl4-openssl-dev` sont requis par le build Vulkan.
  apt-get install -y git cmake build-essential curl vulkan-tools \
                     mesa-vulkan-drivers libvulkan-dev glslc \
                     libcurl4-openssl-dev docker.io docker-compose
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

  download_gguf() { # nom url taille_attendue sha256_attendu(ou vide)
    local nom="$1" url="$2" attendu="$3" sha="$4"
    local cible="$MODEL_DIR/$nom"   # séparé : `set -u` + expansion avant affectation (SC2318)
    if [ -f "$cible" ]; then
      if [ -n "$sha" ]; then
        verify_model_sha256 "$cible" && { log "$nom déjà en place et conforme — téléchargement sauté"; return 0; }
      else
        verify_size "$cible" "$attendu" 2>/dev/null && { log "$nom déjà en place ($attendu octets) — téléchargement sauté"; return 0; }
      fi
      warn "$nom présent mais invalide — retéléchargement"
    fi
    if [ "$SKIP_MODELS" -eq 1 ]; then
      warn "--skip-models : PAS de téléchargement de $nom — le service systemd correspondant refusera de démarrer"
      return 0
    fi
    log "téléchargement $nom depuis $url"
    runuser -u llama -- curl -L --fail --retry 3 -o "$cible" "$url" \
      || error "téléchargement échoué : $nom — réseau ou espace disque"
    if [ -n "$sha" ]; then
      verify_model_sha256 "$cible" || error "SHA256 non conforme pour $nom — fichier corrompu, ne pas continuer"
    else
      verify_size "$cible" "$attendu" || error "$nom : taille non conforme — téléchargement corrompu"
    fi
    chown llama:llama "$cible"
  }

  phase "5/10" "Modèles GGUF (génération + embeddings, reranker en option)"
  download_gguf "$MODEL_FILE" "$MODEL_URL" "" "$MODEL_SHA256"
  download_gguf "$EMB_FILE" "$EMB_URL" "$EMB_SIZE" ""
  if [ "$WITH_RERANKER" -eq 1 ]; then
    download_gguf "$RER_FILE" "$RER_URL" "$RER_SIZE" ""
  else
    log "reranker non installé (opt-in : --with-reranker) — RAGEngine ne l'appelle pas encore"
  fi

  phase "6/10" "Réseau Docker dédié (ADR-003)"
  # install.sh est le SEUL propriétaire de ce réseau : systemd en dépend
  # (ExecStartPre) et le compose le déclare `external: true`.
  if docker network inspect "$NET_NAME" >/dev/null 2>&1; then
    log "réseau $NET_NAME déjà présent"
  else
    docker network create --driver bridge --subnet "$SUBNET" --gateway "$GATEWAY" "$NET_NAME"
    log "réseau $NET_NAME créé : $SUBNET, gateway $GATEWAY"
  fi
  ip -4 addr show | grep -q "$GATEWAY/" || warn "gateway $GATEWAY absente — vérifiée au démarrage par le service"

  phase "7/10" "Services systemd (génération, embeddings, reranker en option)"
  local -a units=("$UNIT_SRC" "$UNIT_EMB") svcs=(prof-ai-engineer-llama prof-ai-engineer-llama-embeddings)
  if [ "$WITH_RERANKER" -eq 1 ]; then
    units+=("$UNIT_RER"); svcs+=(prof-ai-engineer-llama-reranker)
  fi
  for unit_src in "${units[@]}"; do
    [ -f "$unit_src" ] || error "unité absente : $unit_src"
  done
  install -m 644 "$UNIT_SRC" /etc/systemd/system/prof-ai-engineer-llama.service
  install -m 644 "$UNIT_EMB" /etc/systemd/system/prof-ai-engineer-llama-embeddings.service
  if [ "$WITH_RERANKER" -eq 1 ]; then
    install -m 644 "$UNIT_RER" /etc/systemd/system/prof-ai-engineer-llama-reranker.service
  else
    # Reranker désactivé : ne laisse pas tourner une ancienne installation.
    systemctl disable --now prof-ai-engineer-llama-reranker 2>/dev/null || true
  fi
  systemctl daemon-reload
  for svc in "${svcs[@]}"; do
    systemctl enable "$svc"
    systemctl restart "$svc" || {
      journalctl -u "$svc" -n 30 --no-pager || true
      error "démarrage échoué : $svc"
    }
  done

  phase "8/10" "Santé des serveurs llama.cpp"
  wait_health "http://$GATEWAY:$PORT/health" 30 \
    || error "llama-server (génération) muet — journalctl -u prof-ai-engineer-llama"
  wait_health "http://$GATEWAY:$PORT_EMB/health" 30 \
    || error "llama-server (embeddings) muet — journalctl -u prof-ai-engineer-llama-embeddings"
  if [ "$WITH_RERANKER" -eq 1 ]; then
    wait_health "http://$GATEWAY:$PORT_RER/health" 30 \
      || error "llama-server (reranker) muet — journalctl -u prof-ai-engineer-llama-reranker"
  fi

  phase "9/10" "Tokenizer BGE-M3 → $TOK_DIR (monté par le compose)"
  install -d "$TOK_DIR"
  local entree nom taille
  for entree in "${TOK_FILES[@]}"; do
    nom="${entree%%:*}"
    taille="${entree##*:}"
    if [ -f "$TOK_DIR/$nom" ] && verify_size "$TOK_DIR/$nom" "$taille" 2>/dev/null; then
      log "$nom déjà en place ($taille octets)"
    else
      curl -fL --retry 3 -o "$TOK_DIR/$nom" "$TOK_BASE/$nom" \
        || error "téléchargement $nom échoué (réseau ?)"
      verify_size "$TOK_DIR/$nom" "$taille" \
        || error "$nom : taille non conforme — téléchargement corrompu"
    fi
  done
  log "tokenizer complet dans $TOK_DIR — le backend ne contactera pas HuggingFace"

  phase "10/10" "Rappel : PostgreSQL et le backend appartiennent au compose"
  log "PostgreSQL n'est PAS créé par ce script : deploy/docker-compose.yml en est"
  log "le seul propriétaire (conteneur prof-ai-engineer-postgres, volume"
  log "prof_ai_engineer_pgdata, utilisateur défini par POSTGRES_USER dans .env)."
  if [ ! -f .env ]; then
    warn "aucun .env à la racine — copier .env.example puis renseigner les secrets :"
    warn "  cp .env.example .env && openssl rand -hex 32   # → API_TOKEN, API_TOKEN_SOURCE"
  fi

  local RER_LINE="non installé (opt-in : ./install.sh --with-reranker)"
  [ "$WITH_RERANKER" -eq 1 ] && RER_LINE="http://$GATEWAY:$PORT_RER (systemd : prof-ai-engineer-llama-reranker)"
  echo -e "\n${GREEN}═══ INSTALLATION HÔTE TERMINÉE ═══${NC}"
  cat <<EOF

  llama-server   : http://$GATEWAY:$PORT     (systemd : prof-ai-engineer-llama)
  embeddings     : http://$GATEWAY:$PORT_EMB     (systemd : prof-ai-engineer-llama-embeddings)
  reranker       : $RER_LINE
  modèles        : $MODEL_DIR
  réseau Docker  : $NET_NAME ($SUBNET)
  tokenizer      : $TOK_DIR — monté en lecture seule par le compose
  backend        : copiez .env.example → .env, alignez POSTGRES_*/DATABASE_URL, puis
                   docker compose -f deploy/docker-compose.yml up -d (réseau privé, sans ports)

  Relevez sur la cible : bash scripts/benchmark/hardware_survey.sh
  (lit la vérité matérielle — commit 8193fa8 — pas un bench, un acte de lecture)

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
