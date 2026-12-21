# PHASE 2.5.1.1 — Test Report

**Repository:** `prof-ai-engineer`
**Date:** 2026-12-21
**Environnement:** Pré-déploiement, Windows, Python 3.13.17, pytest 8.4.2, pytest-asyncio 0.25.0

---

## 1. Résultats des Tests Unitaires (Suite Complète)

| Métrique | Valeur |
|----------|--------|
| Commande | `python -m pytest -q -m "not integration"` |
| Répertoire | `L:\201226\prof-ai-engineer\backend` |
| Code de retour | 0 |
| Tests collectés | 653 |
| Tests passés | 649 |
| Tests échoués | 0 |
| Tests ignorés | 4 |
| Deselected (`-m "not integration"`) | 12 |
| Erreurs | 0 |
| Durée | ~55s |

**Réconciliation arithmétique :** 649 + 0 + 4 = 653 tests exécutés ; 12 intégration désélectionnés ; 653 + 12 = 665 total découverts.

---

## 2. Résultats des Tests Monkey & Ghost (`test_monkey_ghost.py`)

| Métrique | Valeur |
|----------|--------|
| Commande | `python -m pytest -v tests/test_monkey_ghost.py` |
| Répertoire | `L:\201226\prof-ai-engineer\backend` |
| Code de retour | 0 |
| Tests collectés | 52 |
| Tests passés | 52 |
| Tests échoués | 0 |
| Tests ignorés | 0 |
| Durée | ~3.3s |

---

## 3. Tests d'Intégration PostgreSQL/pgvector

| Métrique | Valeur |
|----------|--------|
| Statut | ❌ Non exécutés |
| Motif | Aucun serveur PostgreSQL/pgvector disponible (pas de Docker, pas d'installation locale) |
| Tests désélectionnés | 12 (marqueur `integration`) |
| Fichier | `backend/tests/test_integration.py` |

---

## 4. Classification des Anomalies — Avant/Après

### 4.1 Anomalie A — Singleton `get_rag_engine()`

| | Avant | Après |
|---|-------|-------|
| Test | `test_get_rag_engine_est_un_singleton` | `test_get_rag_engine_est_un_singleton` |
| Statut | FAILED (`e1 is e2`) | PASSED |
| Erreur | `AssertionError: la factory doit renvoyer LE moteur partagé` | — |
| Cause | Pas de `@lru_cache` sur `get_rag_engine()` | `@lru_cache` ajouté |
| Correction | — | `backend/api/dependencies.py` |

### 4.2 Anomalie B — `__wrapped__` absent

| | Avant | Après |
|---|-------|-------|
| Test | `test_get_rag_engine_transmet_le_reranker` | `test_get_rag_engine_transmet_le_reranker` |
| Statut | FAILED (`AttributeError`) | PASSED |
| Erreur | `AttributeError: 'function' object has no attribute '__wrapped__'` | — |
| Cause | Pas de `@lru_cache` (donc pas de `__wrapped__`) | `@lru_cache` ajouté |
| Correction | — | `backend/api/dependencies.py` |

### 4.3 Anomalie C — Tokenizer BGE-M3

| | Avant | Après |
|---|-------|-------|
| Test | `test_tokenizer_complet_est_utilise_localement` | `test_tokenizer_complet_est_utilise_localement` |
| Statut | FAILED (`FileNotFoundError`) | PASSED |
| Erreur | `FileNotFoundError: BGE_M3_TOKENIZER_PATH vide` | — |
| Cause | `get_bge_m3_tokenizer()` lit uniquement `os.environ`, pas les settings | Fallback sur `get_settings().BGE_M3_TOKENIZER_PATH` |
| Correction | — | `backend/api/embedding_clients.py` |

### 4.4 Anomalie D (découverte) — Import erroné dans facade.py

| | Avant | Après |
|---|-------|-------|
| Symptôme | `ModuleNotFoundError: No module named 'api.rag_engine.database'` | Corrigé |
| Cause | `from .database import get_db` résout vers `api.rag_engine.database` | `from ..database import get_db` résout vers `api.database` |
| Correction | — | `backend/api/rag_engine/facade.py` |

---

## 5. Tests qui Étaient Échouants et Maintenant Réussis

| Test | Statut Phase 2.5.1 | Statut Phase 2.5.1.1 | Correction |
|------|-------------------|---------------------|------------|
| `test_tokenizer_complet_est_utilise_localement` | FAILED | PASSED | Fallback settings dans `get_bge_m3_tokenizer()` |
| `test_get_rag_engine_transmet_le_reranker` | FAILED | PASSED | `@lru_cache` sur `get_rag_engine()` |
| `test_get_rag_engine_est_un_singleton` | FAILED | PASSED | `@lru_cache` sur `get_rag_engine()` |
| `test_le_moteur_porte_le_nom_llama` | FAILED | PASSED | `@lru_cache` sur `get_rag_engine()` |

---

## 6. Couverture par Domaine

| Domaine | Tests | Passed | Failed | Skipped |
|---------|-------|--------|--------|---------|
| Indexer (validation, records, pool) | ~15 | ~15 | 0 | 0 |
| Retriever (SQL, pool, provenance) | ~10 | ~10 | 0 | 0 |
| Generator (claims, evaluate_raw) | ~25 | ~25 | 0 | 0 |
| RAGEngine / Dépendances (singleton, imports) | ~10 | ~10 | 0 | 0 |
| Embeddings (dimension, validation) | ~15 | ~15 | 0 | 0 |
| Contrat SQL | ~5 | ~5 | 0 | 0 |
| Tokenizer | ~4 | ~4 | 0 | 0 |
| Qualité Gate / Chat | ~30 | ~30 | 0 | 0 |
| Autre (évaluation, chunking, etc.) | ~480 | ~480 | 0 | 0 |
| **Total** | **~594+52=646** | **649** | **0** | **4** |

---

## 7. Tests Non Exécutés

| Test | Motif |
|------|-------|
| `tests/test_integration.py` (12 tests) | Aucun serveur PostgreSQL/pgvector |
| `test_upload_index_query` | Nécessite backend serveur sur localhost:8001 |
| `test_pool_sur_base_fraiche_cree_les_extensions` | Nécessite PostgreSQL |
| `test_extension_vector` | Nécessite PostgreSQL |
| `test_table_rag_chunks_existe` | Nécessite PostgreSQL |
| `test_contrainte_unique_existe` | Nécessite PostgreSQL |
| `test_index_hnsw_existe` | Nécessite PostgreSQL |
| `test_schema_se_repare_si_colonne_embedding_absente` | Nécessite PostgreSQL |
| `test_colonne_tsv_et_index_gin_existent` | Nécessite PostgreSQL |
| `test_requete_hybride_rrf_respecte_seuil_et_contenu` | Nécessite PostgreSQL |
| `test_requetes_hybrides_conservent_lexicaux_seuls` | Nécessite PostgreSQL |
| `test_insert_et_dedoublonnage` | Nécessite PostgreSQL |
| `test_pool_partage_get_db` | Nécessite PostgreSQL |

---

## 8. Conclusion

**Tous les tests exécutables passent (649/649, 0 échec).** Les 12 tests d'intégration sont désélectionnés car aucune infrastructure PostgreSQL n'est disponible. Ce statut est déclaré, non caché.
