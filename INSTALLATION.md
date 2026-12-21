# INSTALLATION — Prof IA Engineer v1.4 sur AMD BC-250

**Statut :** pré-déploiement · **Date :** 2026-10-09
**Source de vérité :** [`docs/architecture/prof-ai-engineer-v1.4-master.md`](docs/architecture/prof-ai-engineer-v1.4-master.md) · ADR-001 à ADR-005
**Toute l'inférence passe par llama.cpp (ADR-002) — aucun Ollama.**

> **Conventions de statut** — chaque étape porte un badge explicite :
>
> | Badge | Signification |
> |-------|---------------|
> | `VALIDÉ DEV` | Testé sur la machine de développement actuelle |
> | `REQUIS CIBLE` | Exigé sur la BC-250, non encore validé dessus |
> | `CIBLE` | Composant planifié (gate G1+), non construit |
>
> **Aucune formulation du type « installation validée » n'est autorisée** sans
> preuve sur la BC-250 physique.

---

## 0. Architecture cible — services et rôles

Chaque élément du diagramme d'architecture du [`README.md`](README.md) est
couvert par une section de ce guide.

| Élément (Mermaid) | Rôle | État | Section |
|---|---|---|---|
| BC-250 débloquée | 8 cœurs, 40 CU, VRAM 512 MiB | `REQUIS CIBLE` | 1 |
| Debian 13 + RADV | OS hôte, Vulkan | `REQUIS CIBLE` | 2 |
| llama-server (systemd) | génération Qwen2.5-7B | `REQUIS CIBLE` | 3-4 |
| Qwen2.5-7B-Instruct Q6_K | génération (System 2) | `VALIDÉ DEV` | 4 |
| BGE-M3 (CPU) | embeddings 1024-d | `REQUIS CIBLE` | 5 |
| bge-reranker-v2-m3 | reranking top 5-8 — **non câblé (cible)** | `REQUIS CIBLE` | 5 |
| laya (convaiinnovations) | System 1 — candidat Laya Router | `CIBLE` | 6 |
| Laya Router | planifie le retrieval | `CIBLE` | 6 |
| Laya Quality Gate | vérifie chaque claim, fail-closed | **construit** | 7 |
| PostgreSQL 16 + pgvector + FTS | index opérationnel | `REQUIS CIBLE` | 8 |
| Backend FastAPI :8000 | API, /chat | **construit** | 9 |
| Client Odysseus (MCP) | interface étudiant, hors dépôt | `CIBLE` | 10 |
| knowledge/ OKF v0.2 | source de vérité éditoriale | dans le dépôt | 11 |
| Judge + Devil's Advocate | évaluation hors-ligne | code présent, off | 7 |

> **Repères de performance communautaires** ([elektricm — Compute & AI](https://elektricm.github.io/amd-bc250-docs/getting-started/introduction/#compute-ai)) :
> inférence LLM via llama.cpp (Vulkan) ≈ **60 tokens/s pour un modèle 8B** ;
> Stable Diffusion ≈ 1,1 it/s (512×512, SD1.5) ; **10–12 Go de VRAM
> utilisables** selon la configuration. Ce sont des repères, pas des seuils —
> seul le protocole T0.-1 sur la cible tranche (règle AGENTS.md :
> mesurer, ne pas seuiller).

### Installation en une commande (serveur distant)

L'hôte — paquets, llama.cpp, utilisateur, modèle Qwen + SHA256, réseau Docker,
service systemd, contrôle de santé, **PostgreSQL 16 + pgvector**, **modèles
retrieval (BGE-M3 + reranker)** — s'installe par un seul script, conçu
pour un accès SSH sans interface :

```bash
git clone https://github.com/chelmooz/prof-ai-engineer.git && cd prof-ai-engineer
./install.sh --ghost          # d'abord : test GHOST — sans root, sans réseau,
                              # sans la BC-250 : logique + cohérence dépôt (55 contrôles)
sudo ./install.sh             # puis : installation réelle, idempotente
```

Le mode `--ghost` applique le protocole T0.-1 (« la machine ment au
script ») : stubs locaux, contrôle SHA256 volontairement en échec (fail-closed
prouvé), serveur `/health` factice. `--skip-models` saute le téléchargement
des 6,25 Go. Le flash UEFI (§1) reste une opération **amont**, depuis une
clé USB — aucun script OS ne peut la faire.

---

## 1. Débloquer la BC-250 (matériel)

> **État de la carte cible (2026-10-09) : BIOS déjà à P3.00, UMA réglée à
> 512 Mo dynamique.** Le flash d'usine → P3.00 et la configuration mémoire
> sont acquis. Reste à vérifier sur la machine si le menu UEFI déverrouillé
> (8 cœurs, 40 CU) est accessible — sinon, le script ci-dessous flashe le
> firmware modifié basé sur le P3.00.

### 1.1 Pourquoi

La BC-250 (AMD Cyan Skillfish / RDNA2 / gfx1013, 16 Go GDDR6 unifiée) sort
d'usine bridée : 6 cœurs Zen 2 actifs sur 8, 24 CU actives sur 40, menu UEFI
verrouillé. Le déblocage passe par le flash d'un firmware communautaire.

> **Ne jamais utiliser Smokeless_UMAF sur la BC-250 — dommage permanent
> possible** (avertissement d'[elektricM/amd-bc250-docs](https://elektricm.github.io/amd-bc250-docs/)).

### 1.2 UEFI Firmware Menu Script — la méthode retenue

[Forbidden-Darkness/AMD-BC-250-UEFI-v2.2-Firmware-Menu-Script](https://github.com/Forbidden-Darkness/AMD-BC-250-UEFI-v2.2-Firmware-Menu-Script)
(GPL-3.0, release `v0.5.0`) — procédure **vérifiée dans le clone local** du
dépôt. Chaque option du menu UEFI (`menu.nsh`) flashe un BIOS complet
pré-patché via `AfuEfix64.efi` (`/P /B /N /K /RLC:E /CLRCFG`). L'option
BC250 flashe `BC250_3.00_MeiMeiDXEv3-BC250` : **8 cœurs débloqués +
correctif ACPI + logo de démarrage**. Rien d'autre — pas de CU, pas de
gouverneur (couche runtime, cf. §1.4).

```bash
# `REQUIS CIBLE` — sur la BC-250, depuis la racine d'une clé USB :
curl -LO https://github.com/Forbidden-Darkness/AMD-BC-250-UEFI-v2.2-Firmware-Menu-Script/releases/download/v0.5.0/reboot-uefi-v2.0.sh
curl -LO https://github.com/Forbidden-Darkness/AMD-BC-250-UEFI-v2.2-Firmware-Menu-Script/releases/download/v0.5.0/release-0.5.0.7z
chmod +x reboot-uefi-v2.0.sh && sudo bash reboot-uefi-v2.0.sh
#   Option 4 : extraire l'archive .7z vers la racine de la clé
#   Option 2 : redémarrer vers la clé (cible NVRAM one-time via efibootmgr)
# Puis dans le menu UEFI :
#   Option 0f (FIRMWARE) : SAUVEGARDE d'usine → \Firmware_Backup\bc250-backup.rom
#   Option 14 (BC250)    : flash du BIOS moddé (8 cœurs + ACPI + logo)
#   Option fr            : restauration depuis la sauvegarde si besoin
```

> **Flash de firmware = opération irréversible.** L'option `0f` écrit la
> sauvegarde d'usine sur la clé — la faire AVANT tout flash et la conserver.
> Le firmware P5.00_clv existe mais peut causer des problèmes ReBAR/USB.
> Firmware alternatif : [bc250-bios (TuxThePenguin0)](https://gitlab.com/TuxThePenguin0/bc250-bios/),
> guide : [elektricm — BIOS Flashing](https://elektricm.github.io/amd-bc250-docs/bios/flashing/).

### 1.3 Compute Units et gouverneur — couche runtime (≠ BIOS)

Le déblocage des CU (24 → 40) et la gestion des fréquences GPU ne passent
PAS par le BIOS : ce sont des outils runtime, orchestrés par
[bc250-beast](https://github.com/chelmooz/AMD-BC-250-at-his-Best)
(synthèse des guides Old Lamer, outils communautaires vendored) :

- **module 04** — CU unlock on-the-fly : `bc250-cu-live-manager` (WinnieLV),
  mode `custom` + `GPU_CU_DISABLE_LIST` pour masquer les WGP défectueuses ;
- **module 06** — gouverneur GPU `cyan-skillfish-governor` (filippor) ;
- **module 09** — batterie de validation (cœurs, CU, services, températures).

Pour Prof IA Engineer, la qualification CU est spécifique charge LLM :
`scripts/hardware/profile_bc250_cus.py` (progression 36 → 38 → 40,
mesure `llama-bench`, lecture `dmesg`, blacklist, JSON optimal — voir
[ADR-002 §5](architecture/adr/ADR-002-llama-cpp-vulkan.md)). Repères Old
Lamer : +25 à +30 % à fréquence identique — des repères, pas des seuils.

### 1.4 Vérification

```bash
nproc                                        # → 8
dmesg | grep active_cu_number=40             # → 40 CU actives
lspci -nn | grep -i 1002:13fe                # → BC-250 présente
sensors                                      # → nct6686 : températures, ventilateurs
```

---

## 2. OS hôte — Debian 13 (ADR-001) et contraintes BC-250

**ADR-001 : Debian 13 (trixie).** La BC-250 exige Mesa ≥ 25.1 (support RADV
gfx1013 amont standard depuis 25.1) et un noyau récent — sur Debian, Mesa 25.1+
vient du dépôt `experimental`
([elektricm — Debian Setup, §1 Add Experimental Repository](https://elektricm.github.io/amd-bc250-docs/linux/debian/#1-add-experimental-repository)).

```bash
# `REQUIS CIBLE`
# 1. Dépôt experimental + pin (Mesa uniquement)
echo "deb http://deb.debian.org/debian experimental main contrib non-free non-free-firmware" \
  | sudo tee -a /etc/apt/sources.list
sudo tee /etc/apt/preferences.d/experimental <<'EOF'
Package: *
Pin: release a=experimental
Pin-Priority: 1

Package: mesa-vulkan-drivers libgl1-mesa-dri
Pin: release a=experimental
Pin-Priority: 500
EOF
sudo apt update
sudo apt install -t experimental mesa-vulkan-drivers libgl1-mesa-dri

# 2. Noyau 6.18 LTS (éviter 6.15.0–6.15.6 et 6.17.8–6.17.10, cassés pour gfx1013)
#    Xanmod LTS — 6.18.18 testé fonctionnel (elektricm, jan. 2026) :
wget -qO - https://dl.xanmod.org/archive.key | sudo gpg --dearmor -o /usr/share/keyrings/xanmod-archive-keyring.gpg
echo 'deb [signed-by=/usr/share/keyrings/xanmod-archive-keyring.gpg] http://deb.xanmod.org releases main' \
  | sudo tee /etc/apt/sources.list.d/xanmod-kernel.list
sudo apt update && sudo apt install linux-xanmod-lts-x64v3

# 3. Paramètre noyau — éditer /etc/default/grub :
#    GRUB_CMDLINE_LINUX_DEFAULT="quiet amdgpu.sg_display=0"
sudo update-grub

# 4. Gouverneur GPU et CU : couche runtime via bc250-beast (§1.3) —
#    module 04 (CU) et module 06 (gouverneur cyan-skillfish, filippor).
#    Le BIOS flasché (§1.2) n'a aucun rôle ici.
#    sudo systemctl enable --now cyan-skillfish-governor-smu  # après module 06

# 5. Capteurs Nuvoton
echo "nct6683" | sudo tee /etc/modules-load.d/nct6683.conf
echo "options nct6683 force=true" | sudo tee /etc/modprobe.d/sensors.conf
sudo modprobe nct6683 force=true
```

### Vérification

```bash
# Version Mesa
glxinfo | grep "OpenGL version"
# Attendu : Mesa 25.1.X+

# Pilote Vulkan
vulkaninfo | grep "driverName"
# Attendu : driverName = radv

# Détection GPU
lspci | grep VGA
# Attendu : périphérique AMD/ATI

vulkaninfo | grep deviceName
# Attendu : AMD Radeon Graphics (RADV GFX1013)

# Version du noyau
uname -r
# Attendu : 6.18.18 LTS (recommandé) ou 6.17.11+

# Fréquences GPU (quel que soit le chemin gouverneur)
cat /sys/class/drm/card0/device/pp_dpm_sclk
# Attendu : plusieurs paliers, un astérisque qui se déplace
```

### Problèmes connus et remèdes

**Mesa trop vieille** — symptôme : `vulkaninfo` montre `llvmpipe` au lieu de
`radv`. Remède : vérifier que le dépôt est bien activé (Testing/Sid, pas
Stable), installer depuis `experimental`, contrôler avec
`apt policy mesa-vulkan-drivers`.

**Incompatibilité noyau** — symptôme : échecs d'initialisation GPU, écrans
noirs sur 6.15.0–6.15.6 ou 6.17.8–6.17.10. Remède : passer en 6.18.18 LTS
(recommandé) ou 6.17.11+ ; les noyaux LTS 6.12–6.14 offrent une stabilité
garantie ; **éviter** 6.15.0–6.15.6 et 6.17.8–6.17.10 (cassés, confirmés).

### Dépannage

**Écran noir au boot** — ajouter `nomodeset` aux paramètres noyau au GRUB,
démarrer, installer Mesa 25.1+, retirer `nomodeset` de `/etc/default/grub`,
`sudo update-grub`, redémarrer.

**GPU non détecté** —

```bash
apt policy mesa-vulkan-drivers
# doit montrer une installation depuis experimental ; sinon :
sudo apt install -t experimental mesa-vulkan-drivers libgl1-mesa-dri --reinstall
```

**Gouverneur inactif** (chemin alternatif cyan-skillfish-governor-smu) —

```bash
systemctl status cyan-skillfish-governor-smu
journalctl -u cyan-skillfish-governor-smu -f
sudo systemctl restart cyan-skillfish-governor-smu
```

> **Debian 14 « forky » :** non publiée (notes de version en chantier).
> À surveiller — dès sa sortie, forky devrait embarquer en dépôt principal un
> Mesa ≥ 25.1, ce qui supprimerait le passage par `experimental`. En attendant,
> rester sur trixie + experimental (ADR-001).

---

## 3. llama.cpp (hôte, hors conteneur — ADR-002)

```bash
# `VALIDÉ DEV` (build testé, cURL activé) · `REQUIS CIBLE`
./scripts/install/install-llama-cpp.sh
# → /opt/llama.cpp/build/bin/llama-server — Vulkan/RADV + fallback CPU
# Le script écrit le commit exact épinglé dans deploy/llama/VERSION

# Utilisateur dédié (reprendre les « prochaines étapes » du script) :
sudo useradd --system --home-dir /var/lib/prof-ai-engineer-llama --create-home --shell /usr/sbin/nologin llama
sudo usermod -aG render llama
sudo install -d -o llama -g llama /var/lib/prof-ai-engineer-llama/models
```

**Vérification :**

```bash
/opt/llama.cpp/build/bin/llama-server --version
VK_ICD_FILENAMES=/usr/share/vulkan/icd.d/radeon_icd.x86_64.json \
  /opt/llama.cpp/build/bin/llama-server -lv 5   # charge RADV sans erreur
```

---

## 4. Qwen2.5-7B-Instruct-Q6_K.gguf (génération — System 2)

```bash
# `VALIDÉ DEV` : téléchargé, SHA256 vérifié, campagne T0.-1 GREEN
sudo -u llama curl -L -o /var/lib/prof-ai-engineer-llama/models/Qwen2.5-7B-Instruct-Q6_K.gguf \
  "https://huggingface.co/bartowski/Qwen2.5-7B-Instruct-GGUF/resolve/main/Qwen2.5-7B-Instruct-Q6_K.gguf"
sudo -u llama sha256sum /var/lib/prof-ai-engineer-llama/models/Qwen2.5-7B-Instruct-Q6_K.gguf
# Doit afficher : 489138dfed4f04cd6dea56e5a8423e4aa05a0318cce2a4a72250fe1278e97cf8
# Taille exacte : 6 254 199 488 octets (6,254 Go)
# variante : llama-server -hf bartowski/Qwen2.5-7B-Instruct-GGUF:Q6_K.gguf
```

**Réseau Docker dédié + service systemd (ADR-003) :**

```bash
docker network create --driver bridge --subnet 172.30.50.0/24 --gateway 172.30.50.1 prof-ai-engineer-llama
sudo cp deploy/systemd/prof-ai-engineer-llama.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now prof-ai-engineer-llama
```

Le service lance `llama-server` sur `172.30.50.1:8081` avec `-ngl 999 -c 8192
-ctk q4_0 -ctv q4_0 -fa on -np 1 --jinja` ; ses `ExecStartPre` vérifient
réseau, gateway et présence du modèle — **fail-closed au démarrage**.

**Vérification :**

```bash
systemctl status prof-ai-engineer-llama                  # → active (running)
curl -sf http://172.30.50.1:8081/health        # → {"status":"ok",...}
curl -sf http://172.30.50.1:8081/v1/models | head -3
```

---

## 5. BGE-M3 et reranker (retrieval)

### Installation

Le chemin actif est **llama.cpp** (ADR-006 §3) : embeddings via un
llama-server dédié (`LLAMA_EMBEDDINGS_URL`, `:8082`), reranker via
`--rerank` (`:8083`, cible de l'étape 4 / gate G3).

```bash
# Embeddings — TITULAIRE depuis G6-T02 (2026-10-09) : Qwen3-Embedding-0.6B
# 1024-d, norme 1.0, marge translingue FR→EN 0,76 vs 0,72 (Q7.1).
# Qwen3-Embedding-0.6B-Q8_0.gguf : 639 Mo (répertoire de modèles de l'hôte)
llama-server -m Qwen3-Embedding-0.6B-Q8_0.gguf --embedding --port 8082
# NB (audit n°4) : pas de --pooling explicite — le GGUF porte last-token
# pooling dans ses métadonnées. Sanity (deux phrases proches, cosine attendu > 0,9) :
#   curl -s :8082/embedding -H 'Content-Type: application/json' \
#     -d '{"input":["GraphRAG generates community summaries","GraphRAG builds community summaries"]}' \
#     | python3 -c "import json,sys; a,b=[e['embedding'][0] for e in json.load(sys.stdin)]; print(sum(x*y for x,y in zip(a,b)))"
# Alternative mesurée (legacy G6-T01-B) : bge-m3-q8_0.gguf --pooling cls
# (Q7.1 : 0,724 — ne dépasse le seuil 0,72 que d'un cheveu)

# Reranker — cible de l'étape 4 : Qwen3-Reranker-0.6B (G6-T02, cohérence famille)
# qwen3-reranker-0.6b-q8_0.gguf : 639 Mo — support natif (llama-graph.cpp)
llama-server -m qwen3-reranker-0.6b-q8_0.gguf --rerank --port 8083
# Alternative mesurée : bge-reranker-v2-m3-Q4_K_M.gguf (438 Mo)
```

> **Instruction requête (Qwen3 uniquement)** : les requêtes embarquent le
> préfixe documenté `Instruct: {instruction}\nQuery: {texte}` — câblé dans
> `LlamaCppEmbeddings.encode_single` (réglage
> `LLAMA_EMBEDDINGS_QUERY_INSTRUCTION`). Le corpus s'embarque **nu**.
> bge-m3 : laisser le réglage vide.

### Dépendances Python restantes

- **Chunking (requis)** : le `DefaultChunker` mesure ses 400 tokens /
  80 de recouvrement avec le **tokenizer** BGE-M3 via `transformers`
  (décision XZ — les fichiers de tokenizer seulement, pas les poids) :

  ```bash
  pip install transformers
  huggingface-cli download BAAI/bge-m3   # le cache doit contenir le tokenizer
  ```

- **sentence-transformers (OPTIONNEL — legacy)** : uniquement pour le
  chemin de comparaison G6-T01-B (`LocalEmbeddingProvider`), **hors
  chemin actif** depuis l'étape 3. Installation dédiée :
  [sbert.net/docs/installation.html](https://sbert.net/docs/installation.html)

### Vérification

```bash
curl -sf http://127.0.0.1:8082/embedding \
  -H 'Content-Type: application/json' \
  -d '{"input": "vérification"}' \
  | python3 -c "import json,sys; v=json.load(sys.stdin)[0]['embedding'][0]; \
assert len(v) == 1024, len(v); print('BGE-M3 (llama-server) :', len(v), 'dimensions ✓')"
```

---

---

## 6. laya (System 1 — candidat Laya Router)

> Le **Laya Router** (planifie le retrieval avant l'embedding : intention,
> complexité, mode, top_k) est `CIBLE`. Le candidat retenu pour ce rôle est
> [convaiinnovations/laya](https://huggingface.co/convaiinnovations/laya) :
> modèle de décision non-autorégressif (ModernBERT-large, 421M), une seule
> passe avant (~33 ms), 100+ langues, Apache 2.0, poids ouverts.
> **Il ne remplace pas le Quality Gate** (§7) et n'est pas sur le chemin actif.

### Installation

```bash
# `CIBLE` — SDK Python, checkpoint (843 Mo) téléchargé au 1er usage
pip install laya
# ou serveur HTTP compatible Jev :
pip install "laya[serve]" && LAYA_PRELOAD=1 laya-serve   # :8000 — POST /v1/systemone
# poids bruts : huggingface-cli download convaiinnovations/laya
# conversion GGUF : enregistrée dans llama.cpp (conversion/bert.py — ModernBertDecisionModel)
```

### Vérification

```bash
python - <<'PY'
from laya import Router
r = Router()
out = r.predict("Je veux comprendre les réseaux de neurones.",
               {"matière": {"type": "choice",
                            "instructions": "Quelle matière ?",
                            "criteria": {"réseaux": "neurones, deep learning",
                                         "autre": "le reste"}}})
print(out["answers"]["matière"]["choice"])   # → réseaux
PY
```

---

## 7. Laya Quality Gate et l'évaluation hors-ligne

### Quality Gate — **construit, aucune installation**

Le Gate est du **code déterministe pur** (`backend/api/laya/gate.py`, ADR-005) :
C1-C6, statuts `proven`/`traced`/`unproven`, fail-closed. Il est câblé dans
`/chat` (`main.py` → `evaluate_raw`). Rien à installer ; vérifier par les tests :

```bash
# `VALIDÉ DEV` - 551 passed, 13 skipped (11 PostgreSQL, 1 E2E, 1 ruff)
cd backend && python -m pytest tests/test_laya_gate.py -q     # le Gate seul
cd backend && python -m pytest -q                              # toute la suite
```

### Judge + Devil's Advocate — hors chemin actif

Le code historique (`backend/api/evaluation.py`) est **désactivé par défaut** :
`AUTO_EVALUATE=False` (config.py:120). L'évaluation LLM ne s'exécute qu'en
hors-ligne, jamais dans `/chat`. Vérifier :

```bash
grep -n "AUTO_EVALUATE" backend/api/config.py    # → False
# et l'absence de .env qui l'active
```

---

## 8. PostgreSQL 16 + pgvector + FTS

> Automatisé par `sudo ./install.sh` **phase 9** : conteneur idempotent
> (`prof-ai-engineer-postgres`), mot de passe généré non interactivement dans
> `/root/prof-ai-engineer-db.env` (chmod 600), attente du healthcheck, version 16 et
> disponibilité de l'extension `vector` vérifiées, `DATABASE_URL` affichée
> pour `backend/.env`.

```bash
# `REQUIS CIBLE` — image vérifiée active sur Docker Hub (maj 2026-10-01)
docker run -d --name prof-ai-engineer-postgres \
  -e POSTGRES_DB=prof_ai_engineer \
  -e POSTGRES_USER=prof_ai_engineer \
  -e POSTGRES_PASSWORD="<openssl rand -base64 32>" \
  -e POSTGRES_HOST_AUTH_METHOD=scram-sha-256 \
  -p 127.0.0.1:5432:5432 \
  -v prof_ai_engineer_pgdata:/var/lib/postgresql/data \
  pgvector/pgvector:pg16
```

> Avant le premier démarrage du backend, l'extension n'est pas encore
> installée dans la base — elle est *disponible* dans l'image. Vérifier avec
> `pg_available_extensions` (c'est ce que fait install.sh) ; `CREATE
> EXTENSION` sera exécuté par `init_db`.

Le schéma est créé par le backend (`api/database.py:init_db`) :
`CREATE EXTENSION vector` + `uuid-ossp`, tables `conversations`,
`response_evaluations`, `response_issues`, `rag_chunks`
(`embedding vector(1024)` + index HNSW). **Aucun schéma à écrire à la main.**

**Vérification (après le premier démarrage du backend, `init_db` exécuté) :**

```bash
docker exec prof-ai-engineer-postgres psql -U prof_ai_engineer -d prof_ai_engineer -c "\dx" | grep -E "vector|uuid"
#   → vector, uuid-ossp
docker exec prof-ai-engineer-postgres psql -U prof_ai_engineer -d prof_ai_engineer -c "\d rag_chunks" | grep embedding
#   → embedding | vector(1024)
```

---

## 9. Backend FastAPI :8000 — **construit**

### Installation

```bash
# `VALIDÉ DEV` (chemin exact de la CI : Python 3.11 épinglé)
cd backend
python3.11 -m venv .venv && source .venv/bin/activate
python -m pip install --upgrade pip
pip install -r requirements.txt
```

### Configuration — `.env`

> `.env.example` arrive avec le compose au gate G1. En attendant, créer
> `backend/.env` à la main :

```bash
# mot de passe : openssl rand -base64 32
cat > backend/.env <<'EOF'
DATABASE_URL=postgresql://prof_ai_engineer:<mot_de_passe_généré>@localhost:5432/prof_ai_engineer
LLAMA_SERVER_URL=http://172.30.50.1:8081
AUTO_EVALUATE=false
EOF
```

| Variable | Valeur | Référence |
|---|---|---|
| `DATABASE_URL` | `postgresql://prof_ai_engineer:<mot_de_passe>@localhost:5432/prof_ai_engineer` — **obligatoire**, le backend refuse de démarrer sans elle | config.py:46 |
| `LLAMA_SERVER_URL` | `http://llama-host:8081` (Docker) ou `http://172.30.50.1:8081` (hôte) | config.py:63, ADR-003 |
| `AUTO_EVALUATE` | `false` (défaut) — Judge/Devil hors-ligne | config.py:120 |
| `EMBEDDING_MODEL` | `BAAI/bge-m3` (défaut) | config.py:111 |

### Vérification

```bash
uvicorn api.main:app --host 0.0.0.0 --port 8000 --workers 1   # = CMD du Dockerfile
curl -sf http://localhost:8000/health
python -m pytest -q      # 551 passed, 13 skipped — toujours « python -m pytest »
```

> En conteneur, le backend a besoin de `extra_hosts: ["llama-host:172.30.50.1"]`
> pour résoudre `llama-host` vers la gateway du réseau dédié (ADR-003).

---

## 10. Client — Odysseus via MCP (`CIBLE`)

Ce dépôt ne fournit **aucune interface graphique** (ADR-007). Le client est
Odysseus, via un serveur MCP qui reste à construire.

**Vérification du backend seul :**

```bash
docker compose ps                    # postgres, backend : healthy
docker exec prof-ai-engineer-backend curl -sf http://llama-host:8081/health   # hôte ↔ conteneur
getent hosts llama-host              # → 172.30.50.1
```

---

## 11. Nourrir le RAG — le dépôt ne livre aucune donnée

Chaque utilisateur apporte ses documents. Le dépôt fournit le format
([`knowledge/sources/TEMPLATE.md`](knowledge/sources/TEMPLATE.md)) et ce
guide ; la règle qui compte : un document **sans** `format` déclaré
(vocabulaire fermé `markdown|text|pdf|docx`) ne peut pas produire de
réponse prouvée — le Gate refuse (`claim_unproven`), c'est conçu ainsi.
L'original brut va dans `knowledge/raw/` (jamais versionné) ; la version
éditoriale OKF dans `knowledge/sources/`.

### Niveau 1 — fichier unique

```bash
curl -F "file=@mondoc.md" -F "metier=TSSR" \
  -H "Authorization: Bearer $API_TOKEN" \
  http://localhost:8001/documents/upload
# Formats réels : PDF, TXT, MD, DOCX, PPTX, XLSX, MP3/MP4/WAV (transcription)
```

### Niveau 2 — répertoire entier

```bash
curl -X POST http://localhost:8001/indexing/directory \
  -H "Authorization: Bearer $API_TOKEN" -H 'Content-Type: application/json' \
  -d '{"directory": "/chemin/vers/knowledge/sources/"}'
# Parallélisé côté serveur ; POST /indexing/status → statistiques
```

### Niveau 3 (option avancée) — pipeline llmwiki

[llm-wiki-compiler](https://github.com/atomicstrata/llm-wiki-compiler)
compile des sources brutes (URLs, PDF, transcripts YouTube, sessions
d'agent de code) en un wiki markdown sourcé et cité, **avec votre llama-server
comme LLM** (endpoint OpenAI-compatible) :

```bash
LLMWIKI_PROVIDER=openai \
OPENAI_BASE_URL=http://127.0.0.1:8081/v1 \
LLMWIKI_MODEL=Qwen2.5-7B-Instruct-Q6_K \
llmwiki ingest mes_sources/ && llmwiki compile
llmwiki export --target okf        # → wiki sourcé, frontmatter + citations
# puis Niveau 2 sur le répertoire exporté
```

> **Vigilance OKF** : le frontmatter exporté doit porter `format` dans le
> vocabulaire fermé — sinon le Gate refuse. Vérifier un export réel avant
> d'indexer en masse ; un mini-adaptateur (mapping kind llmwiki → format
> OKF) peut s'avérer nécessaire.

### Constituer SON golden set — par l'usage réel (recommandé)

Le golden set se construit **localement, par l'usage** — pas de question
pré-écrite :

1. chaque `POST /chat` renvoie un `conversation_id` ;
2. noter la réponse : `POST /feedback` avec `human_rating` (1-5) et
   `is_golden=true` pour les échanges exemplaires ;
3. les réponses golden s'accumulent dans `response_evaluations`
   (index `is_golden`) — matière de G6 (Recall@K, MRR) et de l'export SFT.

**Pourquoi l'usage réel plutôt qu'un générateur LLM** : des questions
générées depuis les chunks matchent par construction ce qui s'embarde bien
(scores gonflés par circularité) ; les questions d'étudiants réels n'ont
pas ce biais, et l'humain reste juge de ce qui est « golden » — la
philosophie du produit. Un générateur LLM reste disponible en **option de
bootstrap** au premier déploiement (outil MCP `generer_questions`,
étape 5) : il propose, **l'humain valide** dans Odysseus.

### Choix définitifs (mesurés — G6-T02, ne plus rouvrir sans nouvelle mesure)

| Élément | Choix définitif | Preuve |
|---|---|---|
| Chunking | **400 tokens / recouvrement 80** (tokenizer BGE-M3) | décision XZ, ROADMAP G3 |
| Embeddings | **Qwen3-Embedding-0.6B-Q8_0** (`:8082`) | G6-T02 : marge translingue FR→EN 0,76 vs 0,72 (bge-m3 ne tenait que de 0,004 au-dessus du seuil) |
| Reranker | **Qwen3-Reranker-0.6B-Q8_0** (`:8083`, câblage étape 4) | G6-T02 : neutre à 142 chunks, retenu pour sa famille et son support natif |

---

## 12. Vérification bout-en-bout (workflow `/chat`)

Une fois les sections 1-9 opérationnelles, le chemin complet du diagramme :

```bash
# 1. llama-server sert Qwen            (section 4)
curl -sf http://172.30.50.1:8081/health

# 2. le backend répond et refuse sans preuve   (sections 8-9)
curl -sf http://localhost:8000/health
curl -s http://localhost:8000/chat \
  -H 'Content-Type: application/json' \
  -d '{"query": "Explique les réseaux de neurones"}' | python3 -m json.tool
# → soit réponse + sources + confidence_level (Gate),
#   soit message de refus LAYA_REFUSAL_MESSAGE — jamais de claim non prouvée
```

Puis la campagne de preuve mémoire (T0.-1) :

```bash
sudo ./scripts/benchmark/run_matrix.sh --requests 10
FIT_LLAMA_BIN=/opt/llama.cpp/build/bin/llama-server \
FIT_MODEL_PATH=/var/lib/prof-ai-engineer-llama/models/Qwen2.5-7B-Instruct-Q6_K.gguf \
bash scripts/benchmark/fit_campaign.sh --label install_validation \
  --ctx 4096 --kv q8_0 --ngl 999 --requests 2 --port 18888
# GREEN attendu : offload_backend "GPU", gpu_layers ≈ 29,
# model_sha256 489138dfed4f04cd6dea56e5a8423e4aa05a0318cce2a4a72250fe1278e97cf8
```

---

## Annexe A — Dépannage

| Symptôme | Cause probable | Action |
|---|---|---|
| `vulkaninfo` montre llvmpipe | Mesa < 25.1 | réinstaller depuis `experimental` (§2) |
| Écran noir au boot | noyau 6.15.0-6.15.6 / 6.17.8-6.17.10 | passer en 6.18 LTS ; `nomodeset` temporaire |
| `llama-host` ne résout pas | réseau `prof-ai-engineer-llama` absent ou `extra_hosts` manquant | `docker network inspect prof-ai-engineer-llama` ; ADR-003 |
| `llama-server` ne démarre pas | ICD RADV absent ou kernel obsolète | vérifier `VK_ICD_FILENAMES`, `vulkaninfo`, 6.18+ |
| Modèle introuvable | `MODEL_DIR`/`MODEL_FILE` | `/var/lib/prof-ai-engineer-llama/models/Qwen2.5-7B-Instruct-Q6_K.gguf` |
| OOM / VRAM saturée | UMA ≠ 512 MiB, 40 CU non débloquées | reflasher (§1), `dmesg \| grep active_cu_number=40` |
| Backend refuse de démarrer | `DATABASE_URL` absente | config.py:46 — obligatoire |
| Audio DisplayPort perturbé | bug horloge DP, corrigé noyau ≥ 6.12.78 | mettre à jour le noyau |

## Annexe B — Références

- [`docs/architecture/prof-ai-engineer-v1.4-master.md`](docs/architecture/prof-ai-engineer-v1.4-master.md) — source de vérité
- [`docs/architecture/adr/`](docs/architecture/adr/) — ADR-001 (Debian), 002 (llama.cpp), 003 (réseau), 004 (Laya/OKF), 005 (Gate)
- [elektricM/amd-bc250-docs](https://elektricm.github.io/amd-bc250-docs/) — référence matériel BC-250 (BIOS, noyau, Mesa, gouverneur, capteurs)
- [Forbidden-Darkness/AMD-BC-250-UEFI-v2.2-Firmware-Menu-Script](https://github.com/Forbidden-Darkness/AMD-BC-250-UEFI-v2.2-Firmware-Menu-Script) — déblocage UEFI
- [filippor/cyan-skillfish-governor](https://github.com/filippor/cyan-skillfish-governor/releases) — gouverneur GPU
- Modèles : [bartowski/Qwen2.5-7B-Instruct-GGUF](https://huggingface.co/bartowski/Qwen2.5-7B-Instruct-GGUF) · [BAAI/bge-m3](https://huggingface.co/BAAI/bge-m3) · [BAAI/bge-reranker-v2-m3](https://huggingface.co/BAAI/bge-reranker-v2-m3) · [convaiinnovations/laya](https://huggingface.co/convaiinnovations/laya)
- [`deploy/systemd/prof-ai-engineer-llama.service`](deploy/systemd/prof-ai-engineer-llama.service) · [`scripts/install/install-llama-cpp.sh`](scripts/install/install-llama-cpp.sh) · [`scripts/benchmark/`](scripts/benchmark/)

---

**Fin du guide.** Ce document ne remplace pas la qualification sur BC-250
(campagne T0.-1 + gates G2+). Il distingue ce qui est validé sur dev, ce qui
est requis sur la cible, et ce qui reste à construire.
