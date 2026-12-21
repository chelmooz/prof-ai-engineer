# PHASE 2.5.1.1 — Ghost, TDD & Monkey Test Report

**Repository:** `prof-ai-engineer`
**Date:** 2026-12-21
**Fichier de tests:** `backend/tests/test_monkey_ghost.py` (créé pour cette phase)

---

## 1. Méthodologie Appliquée

### 1.1 TDD (Test-Driven Development)

Pour chacune des trois anomalies identifiées, le cycle TDD a été respecté :

| Anomalie | Test reproduisant le défaut | Avant correction | Après correction |
|----------|---------------------------|------------------|------------------|
| Singleton `get_rag_engine()` | `test_get_rag_engine_est_un_singleton` | FAILED (`e1 is e2`) | PASSED |
| `__wrapped__` sur `get_rag_engine` | `test_get_rag_engine_transmet_le_reranker` | FAILED (`AttributeError`) | PASSED |
| Tokenizer BGE-M3 | `test_tokenizer_complet_est_utilise_localement` | FAILED (`FileNotFoundError`) | PASSED |

Les tests existants ont été exécutés **avant** correction (capturés dans le rapport Phase 2.5.1), puis **après** correction (cette phase).

### 1.2 Ghost Testing (dépendances externes mockées)

Les mocks sont utilisés UNIQUEMENT pour les dépendances externes :
- Fournisseur d'embeddings (`_FakeEmbeddingProvider`)
- Client LLM (`_FakeLLMClient`)
- Pool de base de données (`SimpleNamespace` avec `AsyncMock`)
- `api.database.get_db` (mocké via `patch`)

**Aucun composant interne n'est mocké** : Indexer, Retriever, Generator, RAGEngine sont testés avec leurs vraies implémentations.

### 1.3 Monkey Testing (entrées synthétiques et comportements imprévus)

Campagne de tests avec données synthétiques couvrant :

| Catégorie | Scénarios testés |
|-----------|-----------------|
| Embeddings | None, vide, 1D, dim 1023, dim 1024, dim 1025, NaN, +Inf, -Inf, NaN partiel, valeurs extrêmes, cardinalité incohérente |
| Chunks | Liste vide, chunk sans métadonnées, métadonnées complexes, Unicode, doublons |
| Pool | Pool absent (Indexer + Retriever), pool attaché, `RuntimeError` explicite (pas `AttributeError`) |
| Generator | `declined: true`, `declined` absent, une claim, JSON invalide, fournisseur indisponible, texte libre |
| `evaluate_raw` (C6) | `declined` absent, `declined: false` + claims vide, `declined: true`, entrée vide, JSON invalide, claim sans chunk_id, champ inconnu |
| Imports | Indexer, Retriever, Generator, RAGEngine, `get_rag_engine`, singleton, `__wrapped__`, `cache_clear` |
| Provenance | Conservation `source_id`, `chunk_id`, métadonnées JSONB, `to_laya_segment` avec/sans chunk_id |
| Contrat SQL | `INSERT INTO rag_chunks`, `ON CONFLICT`, `$6::vector`, `executemany`, schéma `vector(1024)`, dimension provider, constante Indexer |

---

## 2. Résultats des Tests

### 2.1 Fichier `tests/test_monkey_ghost.py`

| Métrique | Valeur |
|----------|--------|
| Tests collectés | 52 |
| Tests passés | 52 |
| Tests échoués | 0 |
| Tests ignorés | 0 |
| Durée | ~3.3s |
| Commande | `python -m pytest -v tests/test_monkey_ghost.py` |
| Répertoire | `L:\201226\prof-ai-engineer\backend` |
| Code de retour | 0 |

### 2.2 Suite Complète (Unitaires + Monkey/Ghost)

| Métrique | Valeur |
|----------|--------|
| Tests collectés | 653 |
| Tests passés | 649 |
| Tests échoués | 0 |
| Tests ignorés | 4 |
| Deselected (`-m "not integration"`) | 12 |
| Durée | ~55s |
| Commande | `python -m pytest -q -m "not integration"` |
| Répertoire | `L:\201226\prof-ai-engineer\backend` |
| Code de retour | 0 |

---

## 3. Preuves Individuelles — Trois Anomalies Corrigées

### 3.1 Anomalie A — Singleton

**Commande:** `python -m pytest -v tests/test_llama_client.py::TestUsineCanonique::test_get_rag_engine_est_un_singleton`

**Résultat:** PASSED

**Preuve:** `get_rag_engine()` décoré avec `@lru_cache` → `e1 is e2` retourne `True`.

### 3.2 Anomalie B — `__wrapped__`

**Commande:** `python -m pytest -v tests/test_llama_client.py::TestUsineReranker::test_get_rag_engine_transmet_le_reranker`

**Résultat:** PASSED

**Preuve:** `get_rag_engine.__wrapped__` existe (fourni par `@lru_cache`), `cache_clear()` disponible.

### 3.3 Anomalie C — Tokenizer

**Commande:** `python -m pytest -v tests/test_correctifs_audit.py::test_tokenizer_complet_est_utilise_localement`

**Résultat:** PASSED

**Preuve:** `get_bge_m3_tokenizer()` lit `BGE_M3_TOKENIZER_PATH` depuis `get_settings()` quand la variable d'environnement est absente.

---

## 4. Preuves Monkey — Embeddings

| Scénario | Résultat | Vérification |
|----------|----------|--------------|
| `None` | ✅ `ValueError` | "embeddings None" |
| Tableau vide (0,0) | ✅ `ValueError` | "embeddings vides" |
| Tableau 1D | ✅ `ValueError` | "2D" |
| Dimension 1023 | ✅ `ValueError` | "1023" |
| Dimension 1024 | ✅ Pass | Aucune exception |
| Dimension 1025 | ✅ `ValueError` | "1025" |
| NaN complet | ✅ `RuntimeError` | "non finis" |
| +Inf complet | ✅ `RuntimeError` | "non finis" |
| -Inf complet | ✅ `RuntimeError` | "non finis" |
| NaN partiel (1 composant) | ✅ `RuntimeError` | "non finis" |
| Toutes valides | ✅ Pass | Aucune exception |
| Valeurs extrêmes finies (±1e308) | ✅ Pass | Aucune exception |
| Cardinalité incohérente (2 chunks, 1 emb) | ✅ `ValueError` | `zip(strict=True)` |

---

## 5. Preuves Monkey — Pool Lifecycle

| Scénario | Résultat | Vérification |
|----------|----------|--------------|
| Indexer sans pool — `index_chunks` | ✅ `RuntimeError` | "non initialisé" |
| Indexer sans pool — `get_collection_stats` | ✅ `RuntimeError` | "non initialisé" |
| Indexer sans pool — `reset_collection` | ✅ `RuntimeError` | "non initialisé" |
| Indexer sans pool — `check_db_health` | ✅ `RuntimeError` | "non initialisé" |
| Indexer — aucun `AttributeError` | ✅ | Vérifié explicitement |
| Indexer `attach_pool` | ✅ | `_pool` défini |
| Retriever sans pool — `check_db_health` | ✅ `RuntimeError` | "non initialisé" |
| Retriever sans pool — `_search` | ✅ `RuntimeError` | "non initialisé" |
| Retriever `attach_pool` | ✅ | `_pool` défini |

---

## 6. Preuves Ghost — Generator

| Scénario | Résultat | Vérification |
|----------|----------|--------------|
| `declined: true` + claims vide | ✅ | `payload.declined is True` |
| `declined` absent | ✅ | `payload.declined is False` |
| Une claim avec chunk_id/quote | ✅ | Champs recopiés tel quel |
| JSON invalide | ✅ | `StructuredOutputError` |
| Fournisseur indisponible | ✅ | `StructuredOutputError` (fail-closed) |
| Texte libre (`generate`) | ✅ | Retour de chaîne brute |

---

## 7. Preuves Ghost — `evaluate_raw` (C6)

| Scénario | Résultat | Vérification |
|----------|----------|--------------|
| `{"claims": []}` (declined absent) | ✅ | `data.get("declined", False) is False` |
| `{"declined": false, "claims": []}` | ✅ | Accepté (pas de contradiction) |
| `{"declined": true, "claims": []}` | ✅ | `data["declined"] is True` |
| Entrée vide | ✅ | `StructuredOutputError` |
| JSON invalide | ✅ | `StructuredOutputError` |
| Claim sans chunk_id | ✅ | `StructuredOutputError` |
| Champ inconnu à la racine | ✅ | `StructuredOutputError` |

---

## 8. Preuves Ghost — RAGEngine / Dépendances

| Scénario | Résultat | Vérification |
|----------|----------|--------------|
| `get_rag_engine()` singleton | ✅ | `e1 is e2` |
| `get_rag_engine().__wrapped__` | ✅ | Attribut présent |
| `get_rag_engine().cache_clear()` | ✅ | Méthode présente |
| `RAGEngine.initialize()` avec pool mocké | ✅ | Pool attaché à Retriever + Indexer |
| Délégation Indexer/Retriever/Generator | ✅ | Instances non None |
| Imports historiques | ✅ | Tous fonctionnels |

---

## 9. Provenance (Indexer → Retriever)

| Scénario | Résultat | Vérification |
|----------|----------|--------------|
| `source_id` préservé dans records | ✅ | `meta["source_id"]` |
| `chunk_id` préservé dans records | ✅ | `meta["chunk_id"]` |
| Métadonnées JSONB enrichies | ✅ | `source`, `chunking_method`, clés originales |
| `to_laya_segment` sans chunk_id | ✅ | Retourne `None` (fail-closed) |
| `to_laya_segment` avec chunk_id | ✅ | Segment valide avec tous les champs |
| `_row_to_chunk` préserve métadonnées | ✅ | `chunk["metadata"]["source_id"]` |

---

## 10. Contrat SQL (Vérification Statique)

| Élément | Présent | Fichier |
|---------|---------|---------|
| `INSERT INTO rag_chunks` | ✅ | `indexer.py` |
| `ON CONFLICT ON CONSTRAINT rag_chunks_file_chunk_unique DO NOTHING` | ✅ | `indexer.py` |
| `$6::vector` | ✅ | `indexer.py` |
| `executemany()` | ✅ | `indexer.py` |
| `vector(1024)` | ✅ | `database.py` |
| `UNIQUE (file_id, chunk_index)` | ✅ | `database.py` |
| `LlamaCppEmbeddings.DIMENSION == 1024` | ✅ | `embedding_clients.py` |
| `EXPECTED_EMBEDDING_DIM == 1024` | ✅ | `indexer.py` |

---

## 11. Conclusion

Tous les tests Ghost, TDD et Monkey passent (52/52). Les trois anomalies identifiées sont corrigées. Aucun mock ne remplace un composant interne. Le seul point non validé est l'intégration PostgreSQL/pgvector réelle (aucune infrastructure disponible dans cet environnement).
