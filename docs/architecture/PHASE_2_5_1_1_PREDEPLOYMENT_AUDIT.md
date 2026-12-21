# PHASE 2.5.1.1 — Pre-Deployment Audit

**Repository:** `prof-ai-engineer`
**Branch:** `master` (local)
**Date:** 2026-12-21
**Environment:** Pré-déploiement, sans accès à la machine cible, sans Docker, sans PostgreSQL

---

## 1. État Initial du Dépôt

### 1.1 Git

| Élément | Valeur |
|---------|--------|
| Branche | `master` |
| Commit HEAD | `5050778` fix: reranker opt-in, health degrade et court-circuit sans contexte |
| Remote | `origin` https://github.com/chelmooz/prof-ai-engineer.git |
| Modifications locales (tracked) | 5 fichiers |
| Fichiers non suivis (untracked) | 30+ fichiers et dossiers |
| Commits non poussés | Aucun (push non effectué) |
| Destructive operations | Aucune (git reset/clean non exécutés) |

### 1.2 Fichiers Modifiés (avant cette phase)

| File | État |
|------|------|
| `backend/api/database.py` | Modifié (JSONB codec refactor — préexistant) |
| `backend/api/dependencies.py` | Modifié (DI container refactor — préexistant) |
| `backend/api/main.py` | Modifié (Laya gate wiring — préexistant) |
| `backend/api/rag_engine.py` | Modifié (retrieval/reranker — préexistant) |
| `backend/tests/test_evaluation.py` | Modifié (évaluation — préexistant) |
| `backend/tests/test_unit.py` | Modifié (tests indexeur — Phase 2.5.1) |

### 1.3 Fichiers Non Suivis (avant cette phase)

- `backend/api/document_components.py`
- `backend/api/embedding_clients.py`
- `backend/api/llm_clients.py`
- `backend/api/rag_engine/` (package modulaire : indexer, retriever, generator, facade, protocols, legacy_embeddings)
- Divers fichiers de test/debug temporaires (préservés, non supprimés)
- `docs/architecture/PHASE_2_3_*.md` (4 rapports Phase 2.3)
- `docs/architecture/PHASE_2_5_1_*.md` (4 rapports Phase 2.5.1)
- `fix_indexer.py`, `run_tests.py`

---

## 2. Audit du Code Avant Corrections (Phase 2.5.1.1)

### 2.1 Indexer (`backend/api/rag_engine/indexer.py`)

| Contrat | État | Preuve |
|---------|------|--------|
| `_validate_embeddings` — NaN/±inf | ✅ Corrigé | `non_finite_mask.any(axis=1)` |
| `_validate_embeddings` — dimension 1024 | ✅ | `EXPECTED_EMBEDDING_DIM = 1024` |
| `_validate_embeddings` — vide/1D/None | ✅ | ValueError explicite |
| `_build_index_records` — structure tuples | ✅ | 6-tuples (file_id, filename, chunk_index, content, metadata, embedding) |
| `index_chunks` — guard pool | ✅ | `RuntimeError` si `_pool` est None |
| `index_chunks` — ON CONFLICT DO NOTHING | ✅ | Préservé |
| `get_collection_stats` — guard pool | ✅ | `RuntimeError` si `_pool` est None |
| `reset_collection` — guard pool + doc destructive | ✅ | `TRUNCATE TABLE rag_chunks RESTART IDENTITY` |
| `check_db_health` — guard pool | ✅ | `RuntimeError` si `_pool` est None |

### 2.2 Retriever (`backend/api/rag_engine/retriever.py`)

| Contrat | État avant correction | État après correction |
|---------|----------------------|----------------------|
| `_search` — guard pool | ❌ Absent (`AttributeError` si None) | ✅ `RuntimeError` explicite |
| `check_db_health` — guard pool | ❌ Absent (`AttributeError` si None) | ✅ `RuntimeError` explicite |
| `_row_to_chunk` — fonction module | ✅ | Préservé |
| `to_laya_segment` — provenance | ✅ | Retourne None si chunk_id absent |

### 2.3 Generator (`backend/api/rag_engine/generator.py`)

| Contrat | État | Preuve |
|---------|------|--------|
| `generate()` | ✅ | Délègue au LLMClient injecté |
| `generate_claims()` | ✅ | `evaluate_raw` pour validation C6 |
| `evaluate_raw()` — declined par défaut | ✅ Corrigé (Phase 2.5.1) | `data.get("declined", False)` |

### 2.4 RAGEngine / Facade (`backend/api/rag_engine/facade.py`)

| Contrat | État avant correction | État après correction |
|---------|----------------------|----------------------|
| Imports Retriever/Indexer/Generator | ❌ `NameError` | ✅ Imports ajoutés |
| Import `get_laya_router` | ❌ `from .dependencies` (inexistant) | ✅ `from ..laya.router` |
| Import `get_db` dans `initialize()` | ❌ `from .database` (mauvais chemin) | ✅ `from ..database` (corrigé Phase 2.5.1.1) |
| Délégation Indexer/Retriever/Generator | ✅ | Préservé |

### 2.5 Dépendances (`backend/api/dependencies.py`)

| Contrat | État avant correction | État après correction |
|---------|----------------------|----------------------|
| `get_rag_engine()` singleton | ❌ Pas de `@lru_cache` | ✅ `@lru_cache` ajouté |
| `get_rag_engine().__wrapped__` | ❌ Absent | ✅ Présent via `@lru_cache` |
| `get_rag_engine().cache_clear` | ❌ Absent | ✅ Présent via `@lru_cache` |

### 2.6 Embedding Clients (`backend/api/embedding_clients.py`)

| Contrat | État avant correction | État après correction |
|---------|----------------------|----------------------|
| `get_bge_m3_tokenizer()` lit `BGE_M3_TOKENIZER_PATH` depuis settings | ❌ Uniquement depuis `os.environ` | ✅ Fallback sur `get_settings()` |

---

## 3. Trois Anomalies Identifiées et Corrigées

### 3.1 Anomalie A — `get_rag_engine()` pas de singleton

**Symptôme:** `test_get_rag_engine_est_un_singleton` échoue (`e1 is e2` — deux instances différentes)

**Cause racine:** `get_rag_engine()` n'est pas décoré avec `@lru_cache`, donc chaque appel construit une nouvelle `RAGEngine`.

**Correction:** Ajout de `@lru_cache` sur `get_rag_engine()` dans `backend/api/dependencies.py`.

**Effet de bord:** `__wrapped__` et `cache_clear` sont désormais disponibles (résout aussi l'anomalie B).

### 3.2 Anomalie B — `__wrapped__` absent sur `get_rag_engine`

**Symptôme:** `test_get_rag_engine_transmet_le_reranker` échoue (`AttributeError: 'function' object has no attribute '__wrapped__'`)

**Cause racine:** Même cause que l'anomalie A — pas de `@lru_cache`.

**Correction:** `@lru_cache` sur `get_rag_engine()`.

### 3.3 Anomalie C — Tokenizer BGE-M3 path mismatch

**Symptôme:** `test_tokenizer_complet_est_utilise_localement` échoue (`FileNotFoundError: BGE_M3_TOKENIZER_PATH vide`)

**Cause racine:** `get_bge_m3_tokenizer()` lit `BGE_M3_TOKENIZER_PATH` uniquement depuis `os.environ`, alors que le test le définit via `config.get_settings()` mock. Le chemin depuis settings n'était jamais consulté.

**Correction:** Fallback sur `get_settings().BGE_M3_TOKENIZER_PATH` quand la variable d'environnement est absente.

### 3.4 Anomalie D (découverte pendant l'audit) — Import erroné dans facade.py

**Symptôme:** `RAGEngine.initialize()` lève `ModuleNotFoundError: No module named 'api.rag_engine.database'`

**Cause racine:** `from .database import get_db` résout vers `api.rag_engine.database` qui n'existe pas. Le fichier `database.py` est à `api/database.py`.

**Correction:** `from ..database import get_db`.

---

## 4. État Après Corrections

| Élément | État | Preuve |
|---------|------|--------|
| Indexer | ✅ Opérationnel | Tous guards pool + validation embeddings |
| Retriever | ✅ Opérationnel | Guards pool ajoutés |
| Generator | ✅ Opérationnel | `evaluate_raw` corrigé |
| RAGEngine | ✅ Opérationnel | Imports corrigés, `initialize()` fonctionnel |
| Pool PostgreSQL | ❌ Non disponible | Aucun serveur PG dans l'environnement |
| Singleton `get_rag_engine()` | ✅ Opérationnel | `@lru_cache` actif |
| Imports historiques | ✅ Tous fonctionnels | Vérifié par import test |
| Tests unitaires | ✅ 649 passed, 0 failed | `pytest -q -m "not integration"` |
| Tests intégration | ❌ 12 deselected | Aucun serveur PostgreSQL/pgvector |
| Git | ✅ Préservé | Aucune suppression, aucun commit |

---

## 5. Infrastructure Manquante (Déclarée, Non Cachée)

**PostgreSQL/pgvector :** Aucun serveur disponible dans l'environnement de travail. Pas de Docker, pas d'installation PostgreSQL locale, pas de gestionnaire de paquets (choco/winget absents).

**Conséquence :** Le véritable round trip base de données (index → persist → retrieve → verify) ne peut pas être exécuté. Ce point est déclaré comme non validé, pas caché.
