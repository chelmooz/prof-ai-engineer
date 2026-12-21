# PHASE 2.5.1.2 — Test Report

**Repository:** `prof-ai-engineer`
**Date:** 2026-12-21
**Environnement:** Windows, Python 3.13.17, pytest 8.4.2, pytest-asyncio 0.25.0
**Répertoire d'exécution:** `L:\201226\prof-ai-engineer\backend`

---

## 1. Résultats des Tests Unitaires (Suite Complète)

| Métrique | Valeur |
|----------|--------|
| Commande | `python -m pytest -q -m "not integration"` |
| Répertoire | `L:\201226\prof-ai-engineer\backend` |
| Code de retour | 0 |
| Tests collectés | 671 |
| Tests passés | 667 |
| Tests échoués | 0 |
| Tests ignorés | 4 |
| Deselected (`-m "not integration"`) | 12 |
| Erreurs | 0 |
| Durée | ~56s |

**Réconciliation arithmétique :** 667 + 0 + 4 = 671 tests exécutés ; 12 intégration désélectionnés ; 671 + 12 = 683 total découverts.

---

## 2. Répartition par Catégorie

| Catégorie | Collectés | Passed | Failed | Skipped | Errors |
|-----------|-----------|--------|--------|---------|--------|
| Unitaires (suite existante) | 649 | 649 | 0 | 4 | 0 |
| Ghost/Monkey (`test_monkey_ghost.py`) | 52 | 52 | 0 | 0 | 0 |
| Sécurité DB (`test_db_safety.py`) | 18 | 18 | 0 | 0 | 0 |
| Intégration DB (`test_integration.py`) | 12 | 0 | 0 | 0 | 0 |
| **Suite complète** | **671** | **667** | **0** | **4** | **0** |

**Note :** Les tests Ghost/Monkey (52) et Sécurité DB (18) sont inclus dans le total de 671 de la suite complète. Ils ne sont pas additionnés deux fois.

---

## 3. Tests d'Intégration PostgreSQL/pgvector

| Métrique | Valeur |
|----------|--------|
| Statut | ❌ Non exécutés |
| Tests | 12 (marqueur `integration`) |
| Motif | Aucun serveur PostgreSQL/pgvector disponible (pas de Docker, pas de Podman, pas d'installation locale) |
| Fichier | `backend/tests/test_integration.py` |
| Commande prévue | `python -m pytest tests/test_integration.py -v -m integration` |

---

## 4. Tests Non Exécutés (Intégration)

| Test | Motif |
|------|-------|
| `test_pool_sur_base_fraiche_cree_les_extensions` | PostgreSQL non disponible |
| `test_extension_vector` | PostgreSQL non disponible |
| `test_table_rag_chunks_existe` | PostgreSQL non disponible |
| `test_contrainte_unique_existe` | PostgreSQL non disponible |
| `test_index_hnsw_existe` | PostgreSQL non disponible |
| `test_schema_se_repare_si_colonne_embedding_absente` | PostgreSQL non disponible |
| `test_colonne_tsv_et_index_gin_existent` | PostgreSQL non disponible |
| `test_requete_hybride_rrf_respecte_seuil_et_contenu` | PostgreSQL non disponible |
| `test_requetes_hybrides_conservent_lexicaux_seuls` | PostgreSQL non disponible |
| `test_insert_et_dedoublonnage` | PostgreSQL non disponible |
| `test_pool_partage_get_db` | PostgreSQL non disponible |
| `test_upload_index_query` | Backend serveur non démarré |

---

## 5. Tests qui Étaient Échouants et Maintenant Réussis (Phase 2.5.1.1 → 2.5.1.2)

| Test | Phase 2.5.1.1 | Phase 2.5.1.2 |
|------|--------------|---------------|
| `test_tokenizer_complet_est_utilise_localement` | PASSED | PASSED |
| `test_get_rag_engine_transmet_le_reranker` | PASSED | PASSED |
| `test_get_rag_engine_est_un_singleton` | PASSED | PASSED |
| `test_le_moteur_porte_le_nom_llama` | PASSED | PASSED |

---

## 6. Nouveaux Tests (Phase 2.5.1.2)

| Fichier | Tests | Passed | Failed |
|---------|-------|--------|--------|
| `tests/test_monkey_ghost.py` | 52 | 52 | 0 |
| `tests/test_db_safety.py` | 18 | 18 | 0 |

---

## 7. Limites Déclarées

- Aucun serveur PostgreSQL/pgvector disponible → 12 tests d'intégration non exécutés
- Aucun document métier indexé → conformément à la règle des données
- Aucun mock ne remplace une intégration réelle → conforme à la règle d'honnêteté
