# Prof IA Engineer

**Système RAG 100 % local, avec vérification déterministe des réponses, sur AMD BC-250.**

Chaque affirmation produite par le modèle est confrontée au contexte réellement récupéré
avant d'être rendue. Une citation absente, une source non traçable ou un contexte
insuffisant donnent un **refus explicite**, jamais une réponse non vérifiée.

<p align="center">
  <img src="docs/architecture/prof-ai-engineer-architecture.svg" alt="Architecture de Prof IA Engineer" width="100%">
</p>

> **Le schéma ci-dessus est la référence visuelle du projet.** Il est mesuré sur le
> dépôt, pas dessiné d'intention : chaque composant y porte son état réel.

---

## Le problème

Un RAG classique rend la réponse du modèle sans preuve. Sur un corpus technique,
cela produit des affirmations plausibles et fausses, avec une source qui *ressemble*
à une source. Le lecteur n'a aucun moyen de distinguer une réponse vérifiée d'une
reformulation approximative.

Prof IA Engineer déplace la garantie : le modèle propose des *claims* accompagnées de
citations, puis un **Quality Gate déterministe** vérifie chacune d'elles contre les
segments effectivement récupérés. Aucun LLM n'intervient dans la vérification.

**La garantie est « chaque affirmation porte une citation traçable et présente dans
le contexte »** — pas « le texte est vrai ». C'est une promesse plus faible, mais
mesurable, et c'est la seule qui tienne sans juge automatique.

---

## Architecture

| Couche | Choix | État |
|---|---|---|
| Génération | `Qwen2.5-7B-Instruct` Q6_K via **llama.cpp + Vulkan/RADV** | cible — non qualifié |
| Embeddings | `Qwen3-Embedding-0.6B` (1024-d), `:8082` | construit |
| Reranker | `:8083` | construit (client), modèle non servi |
| Vector store | PostgreSQL 16 + **pgvector** (HNSW) + FTS, fusion RRF | construit |
| API | FastAPI + asyncpg + Pydantic v2 | construit, 10 routes |
| Quality Gate | `backend/api/laya/gate.py` — **pur, sans E/S** | construit |
| Client | Odysseus via **MCP** (ADR-007) | à construire |
| Inférence | **hors conteneur**, `llama-server` systemd sur l'hôte | cible |

**Aucun cloud, aucun appel sortant en régime nominal.** L'API n'expose aucun port :
elle vit sur un réseau Docker privé et n'est joignable que par le client MCP.
Une seule exception, non levée à ce jour : le tokenizer de chunking
(`BGE_M3_TOKENIZER_PATH`) n'est monté par aucun volume, si bien que le code
retombe sur le dépôt HuggingFace au premier démarrage. Voir « Limites connues ».

### Le parcours d'une question

```
question → MCP → POST /chat → embedding → retrieval (HNSW + FTS + RRF)
        → rerank → génération JSON structurée → Laya Gate → answer | refuse
```

Le Gate applique six contrôles dans un ordre **fail-closed** : information
manquante ⇒ jamais `high`.

| Contrôle | Vérifie |
|---|---|
| C6 | le Gate a-t-il pu statuer ? (sinon refus immédiat) |
| C5 | le contexte est-il exploitable ? |
| C1 | la citation existe-t-elle dans le contexte fourni ? |
| C2 | la source est-elle traçable (SHA-256 du contenu) ? |
| C3 | le format déclaré correspond-il au contenu ? |
| C4 | la citation est-elle un extrait verbatim ? |

`proven` = C1 ∧ C2 ∧ C3 ∧ C4 · `traced` = C1 ∧ C2 ∧ C3, sans C4 ·
`unproven` = sinon.

| Verdict | Condition | `confidence_level` |
|---|---|---|
| `refuse` | C6 (payload non conforme), C5 (contexte inutilisable), aucune claim, ou une claim `unproven` | `low` |
| `answer` | toutes `proven` | `high` |
| `answer` | toutes `traced` ou `proven`, au moins une `traced` | `medium` |

Une claim `traced` reste donc rendue — mais elle n'est jamais présentée comme
`high`.

---

## Démarrage rapide

```bash
git clone https://github.com/chelmooz/prof-ai-engineer.git
cd prof-ai-engineer

cp .env.example .env          # renseigner DATABASE_URL et API_TOKEN
```

Le token et le mot de passe de `.env.example` sont des **placeholders** : ils doivent
être remplacés. Une valeur `changeme_*` n'est pas un secret.

```bash
cd deploy
docker compose up -d --build
```

Deux services seulement (`postgres`, `backend`), aucun port publié.
L'inférence tourne hors Docker, sur l'hôte — voir [INSTALLATION.md](INSTALLATION.md).

### Tests

```bash
cd backend
python -m pytest -q
```

```
551 passed · 13 skipped · 0 failed   (564 collectés)
ruff check . → All checks passed!
```

Les 13 tests ignorés ne dépendent pas du code applicatif : 11 exigent une instance
PostgreSQL réelle, 1 exige un backend E2E sur `localhost:8001`, et 1 exige `ruff`
dans l'interpréteur courant — il tourne en CI.

La suite passe **avec et sans** `torch` installé : `torch` n'est plus une dépendance
du projet.

---

## API

Dix routes, toutes derrière `Authorization: Bearer <API_TOKEN>`, sauf `/health`,
`/docs`, `/openapi.json` et `/redoc`.

| Méthode | Route | Rôle |
|---|---|---|
| `GET` | `/health` | `healthy` / `degraded` (reranker) en 200, `unavailable` (DB, LLM, embeddings) en 503 |
| `POST` | `/chat` | question → réponse vérifiée ou refus |
| `GET` | `/chat/history` | historique (`limit` ∈ [1, 100]) |
| `POST` | `/feedback` | note humaine, marquage `is_golden` |
| `POST` | `/documents/upload` | ingestion (plafond 50 Mo → **413**) |
| `GET` | `/documents/list` | documents indexés |
| `DELETE` | `/documents/{file_id}` | suppression |
| `GET` | `/indexing/status` | progression |
| `POST` | `/indexing/directory` | indexation d'un répertoire |
| `POST` | `/indexing/reset` | purge de l'index |

Bornes d'entrée, appliquées à la frontière : `query` 1–4 000 caractères (espaces
de bord retirés), `top_k` ∈ [1, 50], `threshold` ∈ [0, 1], `session_id` ≤ 255,
`conversation_id` au format UUID.

### Contrat d'erreur (ingestion et génération)

Un échec technique n'est jamais rendu comme une réponse ni comme un succès.
`detail` vaut `{"code": …, "message": …}`.

| Route | Situation | HTTP | `code` |
|---|---|---|---|
| `/chat` | délai de génération dépassé | 504 | `generation_timeout` |
| `/chat` | LLM injoignable, interrompu ou 5xx | 503 | `generation_unavailable` |
| `/chat` | réponse vide, illisible, autre échec | 502 | `generation_failed` |
| `/documents/upload` | aucun contenu indexable | 422 | `no_indexable_content` |
| `/documents/upload` | extraction en échec | 422 | `extraction_failed` |
| `/documents/upload` | audio illisible | 422 | `invalid_audio` |
| `/documents/upload` | Whisper, modèle ou ffmpeg absent | 503 | `transcription_unavailable` |
| `/documents/upload` | transcription en échec | 500 | `transcription_failed` |

Un modèle qui répond **hors du schéma** reste un refus du Quality Gate (200, C6),
de même qu'un refus explicite (`declined`). Un upload en échec ne laisse aucun
fichier. `Indexer.index_chunks` refuse une liste vide ou un chunk sans contenu et
ne touche pas à l'index existant ; la suppression passe par
`DELETE /documents/{file_id}`.

---

## Structure du dépôt

```
prof-ai-engineer/
├── backend/
│   ├── api/
│   │   ├── main.py               # 10 routes FastAPI
│   │   ├── laya/
│   │   │   ├── gate.py           # Quality Gate — pur, sans E/S, fail-closed
│   │   │   └── router.py         # planification du retrieval (déterministe)
│   │   ├── rag_engine/           # facade, retriever HNSW + FTS + RRF, indexer, generator
│   │   ├── llm_clients.py        # clients llama.cpp / Ollama
│   │   ├── embedding_clients.py  # embeddings, reranker, tokenizer
│   │   ├── document_processor.py # ingestion multi-formats, plafond d'upload
│   │   ├── document_format.py    # détection de format sur les octets
│   │   ├── http_limits.py        # refus 413 avant lecture (ASGI)
│   │   ├── evaluation.py         # Judge + Devil's Advocate (hors chemin actif)
│   │   ├── schemas.py · config.py · protocols.py · validators.py
│   │   └── database.py
│   ├── tests/                    # unitaires, Ghost, Monkey, intégration PG
│   ├── Dockerfile
│   └── pyproject.toml
├── deploy/
│   ├── docker-compose.yml        # 2 services, aucun port publié
│   └── systemd/prof-ai-engineer-llama.service
├── docs/
│   ├── architecture/
│   │   ├── prof-ai-engineer-architecture.svg   # schéma de référence
│   │   ├── prof-ai-engineer-v1.4-master.md     # source de vérité
│   │   └── adr/                                # 7 ADR
│   └── project/
│       └── ROADMAP.md                          # phases et état mesuré
├── knowledge/                    # bundle OKF v0.2 (règles + gabarit)
├── scripts/
│   ├── install/install-llama-cpp.sh
│   ├── benchmark/                # protocole de caractérisation mémoire
│   ├── corpus/build_okf_corpus.py
│   └── hardware/profile_bc250_cus.py
└── install.sh
```

---

## Décisions d'architecture

Sept ADR, dans `docs/architecture/adr/`. Les cinq qui structurent le projet :

| ADR | Décision |
|---|---|
| [001](docs/architecture/adr/ADR-001-debian13.md) | Debian 13, noyau et Mesa à qualifier — **le matériel n'est pas qualifié** |
| [002](docs/architecture/adr/ADR-002-llama-cpp-vulkan.md) | llama.cpp + Vulkan/RADV, **jamais CUDA** ; `MemoryDenyWriteExecute` casse Vulkan |
| [003](docs/architecture/adr/ADR-003-network-host-gateway.md) | Réseau `prof-ai-engineer-llama`, gateway `172.30.50.1` — **jamais `172.17.0.1`** |
| [004](docs/architecture/adr/ADR-004-laya-okf.md) | Laya : Router, Gate et évaluation **jamais fusionnés** |
| [007](docs/architecture/adr/ADR-007-client-odysseus-mcp.md) | Le client est Odysseus via MCP ; l'API n'expose aucun port |

---

## État du projet

**Stade pré-déploiement.** Le backend est construit et testé ; le déploiement ne
l'est pas encore.

| Composant | État |
|---|---|
| Backend FastAPI, 10 routes | **construit** — 551 tests passent |
| Quality Gate (C1–C6) | **construit**, pur, testé |
| Ingestion + plafond d'upload | **construit** |
| Lint en CI | **construit** — ruff 0 erreur |
| `docker compose up` | **jamais exécuté** — Docker absent de l'environnement de développement |
| Serveur MCP `prof_ai_engineer` | **absent** — seul P0 ouvert |
| `llama-server` Vulkan | **cible** — non compilé, non mesuré |
| Corpus | **vide** — `knowledge/` ne contient que les règles et le gabarit OKF |

### Limites connues

- **Le matériel n'a pas été qualifié.** Les 40 CU, le noyau 6.18, Mesa ≥ 25.1 et le
  budget de 12,44 Go sont des **hypothèses**, pas des mesures.
- **Aucun build Docker n'a été exécuté.** Le compose est validé par lecture et par
  les tests, pas par une image construite.
- **Le corpus est vide.** Les mesures de chunking portent sur un corpus externe
  (20 625 837 caractères), pas sur un corpus livré.
- **Le tokenizer n'est monté par aucun volume.** `BGE_M3_TOKENIZER_PATH` vaut
  `/app/tokenizer/bge-m3`, absent de l'image et du compose : `get_bge_m3_tokenizer()`
  retombe alors sur le dépôt HuggingFace, ce qui exige un accès Internet au premier
  démarrage. À corriger avec le déploiement.
- **`deploy/llama/VERSION` est absent** : le script de build retombe sur `b4177`.

Ce qui est **écarté volontairement**, et ne doit pas être lu comme de la dette :
authentification multi-utilisateurs, RBAC, RGPD multi-comptes, métriques Prometheus.
Le cadre est l'**autoformation mono-utilisateur** (décision A6).

---

## Documentation

| Document | Contenu |
|---|---|
| [Schéma d'architecture](docs/architecture/prof-ai-engineer-architecture.svg) | référence visuelle, mesurée sur le dépôt |
| [Document maître](docs/architecture/prof-ai-engineer-v1.4-master.md) | source de vérité |
| [ADR](docs/architecture/adr/) | décisions et justifications |
| [ROADMAP](docs/project/ROADMAP.md) | phases, état mesuré, blocages |
| [INSTALLATION](INSTALLATION.md) | installation sur BC-250 |
| [AGENTS](AGENTS.md) | règles pour agents et humains |

---

## Licence

Distribué sous licence **MIT**. Voir [LICENSE](LICENSE).

Copyright (c) 2026 chelmooz
