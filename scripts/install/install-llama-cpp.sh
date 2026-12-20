#!/usr/bin/env bash
# install-llama-cpp.sh — Build llama.cpp (Vulkan/RADV + CPU fallback) pour BC-250
# Usage: ./install-llama-cpp.sh [VERSION_TAG|COMMIT_HASH]
# Exemple: ./install-llama-cpp.sh b4177

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
VERSION_FILE="${REPO_ROOT}/deploy/llama/VERSION"
BUILD_DIR="/opt/llama.cpp"
TARGET_VERSION="${1:-}"

# ── Colors ──────────────────────────────────────────────────────────────
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m'

log()   { echo -e "${GREEN}[INFO]${NC} $*"; }
warn()  { echo -e "${YELLOW}[WARN]${NC} $*"; }
error() { echo -e "${RED}[ERR ]${NC} $*" >&2; exit 1; }

# ── Déterminer la version à épingler ────────────────────────────────────
if [[ -z "${TARGET_VERSION}" ]]; then
    if [[ -f "${VERSION_FILE}" ]]; then
        TARGET_VERSION=$(cat "${VERSION_FILE}")
        log "Version lue depuis ${VERSION_FILE}: ${TARGET_VERSION}"
    else
        # Dernier tag stable connu compatible Vulkan (maj 2026-10)
        TARGET_VERSION="b4177"
        warn "Aucune version fournie ni dans VERSION, utilisation par défaut: ${TARGET_VERSION}"
    fi
fi

# ── Prérequis ───────────────────────────────────────────────────────────
command -v git >/dev/null || error "git non installé"
command -v cmake >/dev/null || error "cmake non installé (>= 3.20)"
command -v nproc >/dev/null || error "nproc non installé"

# Vérifier Vulkan SDK / ICD
if [[ ! -f /usr/share/vulkan/icd.d/radeon_icd.x86_64.json ]]; then
    warn "Fichier ICD RADV non trouvé à /usr/share/vulkan/icd.d/radeon_icd.x86_64.json"
    warn "Sur BC-250 Debian 13: apt install mesa-vulkan-drivers vulkan-tools"
fi

# ── Clone / Update ──────────────────────────────────────────────────────
if [[ -d "${BUILD_DIR}/.git" ]]; then
    log "Repo existant détecté, mise à jour..."
    cd "${BUILD_DIR}"
    git fetch --tags --force
else
    log "Clonage llama.cpp..."
    git clone https://github.com/ggml-org/llama.cpp.git "${BUILD_DIR}"
    cd "${BUILD_DIR}"
fi

log "Checkout version: ${TARGET_VERSION}"
git checkout "${TARGET_VERSION}" 2>/dev/null || git checkout "tags/${TARGET_VERSION}" 2>/dev/null || error "Impossible de checkout ${TARGET_VERSION}"

# Enregistrer la version exacte (commit hash) pour reproductibilité
ACTUAL_COMMIT=$(git rev-parse HEAD)
echo "${ACTUAL_COMMIT}" > "${VERSION_FILE}"
log "Version épinglée: ${ACTUAL_COMMIT} (écrit dans ${VERSION_FILE})"

# ── Build Vulkan + CPU ──────────────────────────────────────────────────
log "Configuration CMake (Vulkan + cURL)..."
cmake -B build \
    -DGGML_VULKAN=ON \
    -DLLAMA_CURL=ON \
    -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_INSTALL_PREFIX=/usr/local

log "Compilation ($(nproc) jobs)..."
cmake --build build --config Release -j"$(nproc)"

# ── Vérification binaire ────────────────────────────────────────────────
BIN="${BUILD_DIR}/build/bin/llama-server"
if [[ ! -x "${BIN}" ]]; then
    error "Binaire non trouvé: ${BIN}"
fi

log "Test binaire..."
"${BIN}" --help | head -5

# ── Installation système (optionnelle, pour PATH global) ────────────────
if [[ "${EUID}" -eq 0 ]]; then
    log "Installation dans /usr/local/bin (root détecté)..."
    cmake --install build --prefix /usr/local 2>/dev/null || \
        cp "${BIN}" /usr/local/bin/llama-server
else
    warn "Pas root: binaire dispo uniquement à ${BIN}"
    warn "Pour installer globalement: sudo cmake --install ${BUILD_DIR}/build --prefix /usr/local"
fi

# ── Résumé ──────────────────────────────────────────────────────────────
cat <<EOF

${GREEN}✅ llama.cpp installé avec succès${NC}
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
Version (commit) : ${ACTUAL_COMMIT}
Binaire          : ${BIN}
Backend          : Vulkan (RADV) + CPU fallback
cURL             : Activé (pour -hf HuggingFace)

Prochaines étapes :
  1. Créer l'utilisateur llama + placer le modèle GGUF
     sudo useradd --system --home-dir /var/lib/prof-ai-engineer-llama --create-home --shell /usr/sbin/nologin llama
     sudo usermod -aG render llama
     sudo install -d -o llama -g llama /var/lib/prof-ai-engineer-llama/models
     # cp votre_modèle.gguf /var/lib/prof-ai-engineer-llama/models/

  2. Créer le réseau Docker dédié (une seule fois)
     docker network create --driver bridge --subnet 172.30.50.0/24 --gateway 172.30.50.1 prof-ai-engineer-llama

  3. Déployer le service systemd (voir deploy/systemd/prof-ai-engineer-llama.service)
     sudo cp deploy/systemd/prof-ai-engineer-llama.service /etc/systemd/system/
     sudo systemctl daemon-reload
     sudo systemctl enable --now prof-ai-engineer-llama

  4. Tester
     curl http://172.30.50.1:8081/health

EOF