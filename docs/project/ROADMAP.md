> Les mentions de `rag_engine.py` ci-dessous sont historiques : le module est devenu le paquet `backend/api/rag_engine/`.

# Feuille de route — Prof IA Engineer v1.5

État **mesuré** sur ce dépôt, pas déclaré. Chaque case porte sa preuve.
Le schéma de référence est
[`prof-ai-engineer-architecture.svg`](../architecture/prof-ai-engineer-architecture.svg),
qui décrit la même architecture que ce document.

**Ligne de base (2026-12-20)**

| Mesure | Valeur |
|---|---|
| Tests | **551 passed · 13 skipped · 0 failed** (564 collectés) |
| Tests **sans torch** | **551 passed · 13 skipped · 0 failed** — le cas de la CI |
| Lint | `ruff check .` (depuis `backend/`) : `All checks passed!` — **0 erreur** |
| Compose | **2 services** (`postgres`, `backend`) · **aucun port publié** |
| Routes | **10** · 9 derrière `verify_api_token` · `/health` public (`PUBLIC_PATHS`) |
| Docker | **absent de l'environnement de développement** → aucun build exécuté |

> Les commandes de test s'exécutent **depuis `backend/`** : le `pyproject.toml` qui
> définit `asyncio_mode = "auto"` y est lu à cet emplacement. Lancée depuis la
> racine, la suite produit des faux échecs.

---

## Tableau d'avancement

| Phase | Sujet | État | Preuve |
|---|---|---|---|
| **A** | Arbitrages A1–A6 | **CLOSED** | appliqués dans le code |
| **B** | Stack Docker debout (P0) | **FAIT** | 2 services, aucun port publié |
| **B′** | Purge de l'axe `metier` | **FAIT** | 0 occurrence active |
| **B″** | Garde-fous d'entrée et d'arrêt | **FAIT** | 36 tests |
| **B‴** | Durcissement de la frontière HTTP | **FAIT** | 36 tests, ruff 61 → 0 |
| **C** | Serveur MCP + reranker explicite | **À FAIRE** | MCP absent du dépôt |
| **D** | P1 comportement | **À FAIRE** | 7 défauts restants |
| **E** | Purge du code legacy Ollama/ROCm | **PARTIEL** | 11 propriétés `OLLAMA_*` supprimées |
| **F** | Doctrine et documentation v1.5 | **À FAIRE** | maître v1.4 encore en vigueur |
| **H** | Reprise du corpus | **À FAIRE** | corpus cible mesuré |

---

## Phase B — Stack Docker debout (P0)

Objectif : un artefact **déployable** avant toute fonctionnalité. Décision A5.

- [x] `COPY api/ /app/api/` actif dans `backend/Dockerfile`
- [x] `build.context: ../backend` dans `deploy/docker-compose.yml`
- [x] `backend/.dockerignore` réécrit pour le contexte `backend/`
- [x] Compose réduit à `postgres` + `backend` ; `frontend`, `nginx`, `ollama` retirés
- [x] Aucun port publié — accès par `prof-ai-engineer-internal` uniquement (A4)
- [x] `POSTGRES_DB: prof_ai_engineer`, volume neuf (A3)
- [x] Bloc ROCm/torch retiré de l'image ; dépendances mortes sorties de `requirements.txt`
- [x] Imports `torch` rendus **paresseux** (`rag_engine.py`, `/health`)
- [x] `BGE_M3_TOKENIZER_PATH` dans `config.py`, repli HuggingFace avec avertissement
- [ ] **`docker compose build` puis `up`** — **BLOQUÉ** : Docker absent de l'environnement
- [ ] `/health` répond, une requête `/chat` aboutit (même en refus)

> Le tokenizer local (`BGE_M3_TOKENIZER_PATH`) n'est monté par aucun volume :
> volontaire, hors périmètre « construction du repo ». À traiter avec le déploiement.

---

## Phase B′ — Purge de l'axe `metier`

L'étiquette `metier` contredisait `source` dans **1 034 / 1 620** cas (64 %).
La pertinence vient du score de retrieval et de C5, pas d'un champ posé à
l'ingestion.

- [x] `laya/router.py` : `enum Metier`, `METIER_KEYWORDS`, `detect_metier()`, `metier_filter`
- [x] `rag_engine.py` : 2 branches SQL sur 4 supprimées, paramètre `metier_filter` retiré
- [x] `schemas.py`, `protocols.py`, `dependencies.py` : champ et paramètre retirés
- [x] `main.py` : `/chat/history`, formulaire de `/documents/upload`, `/documents/list`
- [x] `database.py` : colonne `metier`, `CONSTRAINT valid_metier`, index retirés
- [x] `deploy/init-db.sh` : `idx_rag_metier` retiré — puis script supprimé (audit n°3)
- [x] `scripts/corpus/build_okf_corpus.py` : option `--metier` retirée
- [x] Tests réécrits — paramètres `$N` toujours **contigus et tous référencés**
- [x] `laya/gate.py` **intact** (`laya-gate-v1`, C1–C6)

**Effet de bord traité :** la variante lexicale passe de `$5` à `$4`. Les assertions
`len(params) == 5` deviennent `== 4`.

---

## Phase B″ — Garde-fous d'entrée et d'arrêt

Quatre défauts **hors numérotation P0/P1**, relevés par revue tierce et vérifiés
sur le code. Tous corrigés en TDD : le test a été vu rouge avant le correctif.

- [x] **G-1 — `ChatRequest` sans borne** : `query: str` nu, `top_k` et `threshold`
      non validés. Une requête vide atteignait le retrieval, un `top_k` négatif le
      `LIMIT` SQL. → `query` borné 1–4 000 et strippé, `top_k` ∈ [1, 50],
      `threshold` ∈ [0, 1]
- [x] **G-2 — `or` confond `0.0` et `None`** :
      `threshold = request.threshold or settings.RAG_THRESHOLD` imposait 0,72 à un
      client demandant explicitement `0.0`. → `if … is not None else`, idem `top_k`
- [x] **G-3 — tâches d'arrière-plan jamais attendues** : `lifespan` fermait le pool
      sans drainer `_bg_tasks` ; un `SIGTERM` pendant une persistance perdait la
      conversation en silence. → `_drain_bg_tasks()` **avant** `rag.close()` et
      `close_db()`, annulation des tâches bloquées pour garder un arrêt borné
- [x] **G-4 — `MAX_UPLOAD_SIZE` inexistant dans `Settings`** : `save_file` bouclait
      par blocs de 8 Mo sans comparer le cumul. → `parse_size()` lit `50M`/`50MB`/`1024`,
      plafond appliqué **pendant** l'écriture, fichier partiel supprimé au refus
- [x] **Deux défauts de test qui rendaient la CI rouge** : `conftest.py` patchait
      `torch.cuda.is_available` sans condition (torch absent → **collecte entière en
      échec**) et un test lisait un fichier UTF-8 sans `encoding` (`UnicodeDecodeError`
      en cp1252 sous Windows). Corrigés à la source, pas contournés par un `skipif`

**Preuve :** `backend/tests/test_garde_fous.py`, 36 tests.

---

## Phase B‴ — Durcissement de la frontière HTTP

Six défauts relevés par un second audit et revérifiés sur le code.

- [x] **D-1 — 413 au lieu de 400** : `FichierTropVolumineuxError(ValueError)` dédiée ;
      un fichier trop gros n'est pas une « mauvaise requête ». L'extension refusée reste 400
- [x] **D-2 — `/tmp` non protégé** : `PlafondCorpsMiddleware` en **ASGI pur** (pas
      `BaseHTTPMiddleware`, qui encapsulerait le flux et annulerait le refus anticipé).
      Refuse sur `Content-Length` avant lecture ; une valeur illisible ne bloque pas
- [x] **D-3 — `MAX_UPLOAD_SIZE` invalide** : `@field_validator` → échec **au démarrage**,
      plus une 500 au premier upload
- [x] **D-4 — arrêt borné** : `_DRAIN_TIMEOUT_S` 10 → **25 s** et `stop_grace_period: 30s`
      dans le compose, pour que Docker laisse le drainage finir
- [x] **D-5 — bornes manquantes** : `session_id` 1–255 (`VARCHAR(255)`), `conversation_id`
      validé UUID **en gardant `str`** (pas de propagation vers `save_feedback`),
      `human_feedback` ≤ 5 000, `human_rating` ∈ [1, 5], `limit` ∈ [1, 100]
- [x] **D-6 — `ruff` en CI** : étape épinglée `ruff==0.15.14` ; **61 → 0 erreur**, dont
      purge des 11 propriétés `OLLAMA_*` mortes, `StrEnum`, `LayaRouter` importé

**Preuve :** `backend/tests/test_durcissement.py`, 36 tests.

**Hors périmètre** (déploiement, non traité) : unification
`install.sh`/compose, `deploy/llama/VERSION`, units 8082/8083, `ipam` du réseau,
tokenizer non monté, cache HuggingFace en CI.

---

## Phase C — Serveur MCP et câblage RAG

- [ ] **P0 #3** — serveur MCP `prof_ai_engineer` : outil principal enveloppant `/chat`
- [ ] Verdict Laya transmis **tel quel** ; refus = `LAYA_REFUSAL_MESSAGE`, jamais de texte non vérifié
- [ ] `confidence_level` reste un **enum** `high | medium | low`
- [ ] Endpoint MCP authentifié (`API_TOKEN`) et restreint au réseau privé (A4)
- [ ] Nom de serveur explicite → noms `mcp__prof_ai_engineer__*` lisibles dans Odysseus
- [ ] **Reranker explicite** : `RERANKER_ENABLED`, distinguer « off » de « échec silencieux »
  - aujourd'hui `LlamaCppReranker.rerank()` rend `[]` sur exception, sans le dire
- [ ] FTS + RRF vérifiés de bout en bout sur PostgreSQL réel

> Le reranker **est câblé** (`get_reranker()` → `RAGEngine`). Ce qui manque n'est pas
> le câblage mais le **diagnostic**.

---

## Phase D — P1 comportement

Trois défauts ont disparu avec la purge `metier` (#8 enum `DEVOPS`/`DevOps`,
#9 mots-clés faux, #11 `confidence` à 0). **Sept restent.**

- [ ] **#10** mutation d'un dict de classe — `defaults["lexical_variant"] = "OR"` sur
      `DEFAULTS_BY_COMPLEXITY` : après une requête exploratoire, **toutes** les
      suivantes restent en OR. `router.py` → `defaults = dict(...)`
- [ ] **#12** `HORS_SUJET` par défaut — toute requête sans mot-clé d'intention reconnu
      part en hors-sujet (seuil 0,8, `top_k` 3)
- [ ] **#13** quatre tables de seuils concurrentes — `config.RAG_THRESHOLD=0.72`,
      `Retriever.THRESHOLD_BY_LANG`, `LayaRouter.THRESHOLD_BY_LANG`, `.env.example` ;
      `get_threshold_for_query` ignore `default_threshold` pour le FR. Unifier, calibrer
- [ ] **#14** reranker muet en échec (voir Phase C)
- [ ] **#15** appel LLM inutile quand le contexte est vide — `generate_claims` appelé
      alors que `_build_context` a rendu `context=None`. Court-circuiter en refus
      `declined` **avant** l'appel
- [ ] **#16** `/health` : n'importe plus torch, mais déclare encore `overall = healthy`
      si **seule** la DB répond, même llama down. Exposer `llama`, `db`, `embed`,
      `rerank` séparément ; `overall` sain seulement si tous ok
- [ ] **#17** `ENABLE_LOGGING` défini et **jamais lu** — câbler ou assumer la base
      comme journal (A6)

---

## Phase E — Purge du code legacy

Le **service** est retiré du compose. Le **code** reste partiellement.

- [x] Service `ollama`, son volume et 8 variables `OLLAMA_*` du compose
- [x] `torch`, `sentence-transformers`, `accelerate`, `peft`, `datasets`, `trl`,
      `openai-whisper`, `ffmpeg-python`, `scikit-learn`, `pandas` sortis de `requirements.txt`
- [x] `transformers` conservé pour le **seul** tokenizer BGE-M3
- [x] `config.py` : **11 propriétés `OLLAMA_*` supprimées** (Phase B‴) — aucune n'était lue
- [ ] `OllamaLLMClient` (`dependencies.py`) et le paramètre `ollama_host` : encore présents
- [ ] `LocalEmbeddingProvider`, `_get_device` (`rag_engine.py`)
- [ ] `HSA_OVERRIDE_*`, `AMD_GTT_SIZE_MB`, `AMD_RDNA2_CUS` dans `config.py`
- [ ] Docstrings de `/chat` et de `rag_engine.py` qui parlent encore d'Ollama

---

## Phase F — Doctrine et documentation

- [ ] **Créer `prof-ai-engineer-v1.5-master.md`** (successeur du v1.4) ; mettre à jour les renvois
- [ ] Inscrire la doctrine d'autoformation mono-utilisateur (A6) : public, mode d'usage,
      absence de formateur distinct, `-np 1`, journalisation optionnelle
- [ ] `ADR-008-methode-pedagogique.md` : deux phases + gestion des blocages,
      séparation claim / non-claim
- [ ] `docs/architecture/prof-ai-engineer-v1.4-master.md` §4 : BGE-M3 →
      Qwen3-Embedding-0.6B + Qwen3-Reranker-0.6B + RRF
- [ ] `deploy/llama/VERSION` : **ne pas créer** — `scripts/install/install-llama-cpp.sh`
      l'écrit lui-même après `git checkout`

---

## Phase H — Reprise du corpus

**Corpus cible mesuré le 2026-12-20** — 33 fichiers, 0,67 Go :

| Catégorie | Compte | Mesure |
|---|---|---|
| PDF | 18 | 8 246 pages · **13 923 638** caractères · 18/18 extractibles |
| EPUB | 12 | **6 702 199** caractères |
| Total texte | — | **20 625 837** caractères |
| Chunks visés | — | **~16 962** (fenêtre 400 tokens, overlap 80) |
| `.torrent` | 3 | hors corpus |

- [ ] Schéma canonique : un seul schéma racine, un seul schéma de chunk, validé par `pydantic`
- [ ] Normalisation des métadonnées — **sans** axe `metier` (supprimé)
- [ ] Déduplication par `file_hash` et par texte exact
- [ ] Nettoyage : boilerplate copyright, traductions automatiques, OCR d'images
- [ ] Licences : fichiers sous licence douteuse à sortir ou documenter
- [ ] `ebooklib` à installer ; `document_processor.py` `SUPPORTED_FORMATS` n'accepte pas `.epub`
- [ ] Figures : filtre **≥ 200–250 px** obligatoire. Mesuré sur le corpus complet :
      **453 618 images déclarées → 2 998 figures réelles** après filtre et déduplication
      (2 380 PDF + 618 EPUB)
- [ ] OCR CPU (`rapidocr-onnxruntime`) — pas de GPU disponible. Coût mesuré :
      2 998 figures × 1,57 s ≈ **78 min**
- [ ] Rechunking 400/80 en **tokens BGE-M3**, pas en caractères
- [ ] Embeddings Qwen3-Embedding-0.6B via `:8082` ; indexation en `halfvec(1024)`
- [ ] Tranche verticale : quelques centaines de chunks → question via Odysseus →
      mesurer latence, mémoire, taux réponse/refus sur 30–50 questions
- [ ] Golden set 100 questions, Recall@K, rapport de régression

---

## Ordre d'exécution

| # | Étape | Bloque |
|---|---|---|
| 1 | **Phase B** — `docker compose build` / `up` sur une machine avec Docker | la preuve que l'artefact existe |
| 2 | **Phase C** — MCP + reranker explicite | le client Odysseus |
| 3 | **Phase D** — P1 comportement | la qualité des réponses |
| 4 | **Phase E** — purge legacy | la cohérence du code |
| 5 | **Phase F** — doctrine + docs v1.5 | la lisibilité du projet |
| 6 | **Phase H** — corpus + tranche verticale | la démonstration de valeur |

---

## Blocages et limites connues

1. **Docker absent de l'environnement de développement** — aucune validation par
   build. Tout ce qui précède est vérifié par lecture et par la suite de tests,
   pas par une image construite.
2. **Matériel non qualifié** — 40 CU, noyau 6.18, Mesa ≥ 25.1, budget mémoire
   12,44 Go : hypothèses, pas mesures. Voir ADR-001 et l'annexe A du maître.
3. **Aucun serveur MCP** — seul P0 ouvert.

## Ce qui n'est pas un défaut

La doctrine A6 (autoformation mono-utilisateur) rend **non pertinents** : rôles,
isolation multi-utilisateurs, RGPD multi-comptes, journalisation obligatoire. Ne pas
les traiter comme dette.
