# PHASE 2.5.1.1 — Integration Evidence

**Repository:** `prof-ai-engineer`
**Date:** 2026-12-21

---

## 1. Résumé Exécutif

**Intégration PostgreSQL/pgvector : NON EXÉCUTÉE.**

Aucune instance PostgreSQL/pgvector n'est disponible dans l'environnement de travail. Pas de Docker, pas d'installation PostgreSQL locale, pas de gestionnaire de paquets (choco/winget absents).

Ce statut est **déclaré, non caché**, conformément à la règle d'honnêteté des tests de la Phase 2.5.1.1.

---

## 2. Tentatives d'Infrastructure

| Élément | Résultat | Preuve |
|---------|----------|--------|
| Docker | ❌ Non disponible | `which docker` — commande introuvable |
| Docker Compose | ❌ Non disponible | Aucun fichier `docker-compose.yml` dans le dépôt |
| PostgreSQL local | ❌ Non installé | `Get-Command postgres` — aucun résultat |
| `pg_ctl` / `initdb` | ❌ Non disponibles | Aucun résultat |
| Service Windows PostgreSQL | ❌ Aucun | `Get-Service postgresql*` — aucun résultat |
| Gestionnaire de paquets | ❌ Absent | `choco` et `winget` introuvables |
| Connexion TCP localhost:5432 | ❌ Timeout | `asyncpg.connect()` — `TimeoutError` |

---

## 3. Ce Qui N'A Pas Pu Être Vérifié

Per la Section 5 de la Phase 2.5.1.1, le test de vérité (Indexer → PostgreSQL → Retriever) n'a pu être exécuté :

| Étape | Statut | Motif |
|-------|--------|-------|
| 1. Construire les chunks synthétiques | ✅ Vérifié (tests unitaires) | `Indexer._build_index_records()` |
| 2. Fournir des embeddings synthétiques 1024-d | ✅ Vérifié (tests unitaires) | `_FakeEmbeddingProvider` |
| 3. Appeler le véritable `index_chunks()` | ✅ Vérifié (ghost) | Guards pool, validation |
| 4. Insérer dans PostgreSQL | ❌ Non exécuté | Aucun serveur PG |
| 5. Relire les lignes stockées | ❌ Non exécuté | Aucun serveur PG |
| 6. Vérifier `file_id`, `filename` | ❌ Non exécuté | Aucun serveur PG |
| 7. Vérifier `chunk_index` | ❌ Non exécuté | Aucun serveur PG |
| 8. Vérifier métadonnées JSONB | ❌ Non exécuté | Aucun serveur PG |
| 9. Vérifier provenance | ✅ Vérifié (ghost) | `TestMonkeyProvenance` |
| 10. Interroger le véritable `Retriever` | ❌ Non exécuté | Aucun serveur PG |
| 11. Vérifier contenu et identifiants récupérés | ❌ Non exécuté | Aucun serveur PG |
| 12. Déduplication (`ON CONFLICT DO NOTHING`) | ✅ Vérifié (statique) | Contrat SQL vérifié |
| 13. `reset_collection()` (destructive) | ❌ Non exécuté | Aucun serveur PG de test isolé |

---

## 4. Ce Qui A Été Vérifié Sans Base Réelle

| Élément | Méthode | Résultat |
|---------|---------|----------|
| Contrat SQL d'insertion | Vérification statique du code source | ✅ `INSERT INTO rag_chunks ... $6::vector ... ON CONFLICT DO NOTHING` |
| Schéma `vector(1024)` | Vérification statique de `database.py` | ✅ |
| Contrainte `UNIQUE (file_id, chunk_index)` | Vérification statique de `database.py` | ✅ |
| Dimension provider == dimension schéma | Comparaison `LlamaCppEmbeddings.DIMENSION` vs `EXPECTED_EMBEDDING_DIM` | ✅ 1024 == 1024 |
| `executemany()` compatibilité asyncpg | Analyse du code (liste de 6-tuples) | ✅ |
| Gestion des doublons | Analyse statique du `ON CONFLICT` | ✅ Préservé |
| Provenance (métadonnées) | Tests Ghost `TestMonkeyProvenance` | ✅ 4 tests passés |
| Pool lifecycle | Tests Monkey `TestMonkeyPool` | ✅ 4 tests passés |
| `get_rag_engine` singleton | Tests Monkey `TestMonkeyImports` | ✅ 2 tests passés |

---

## 5. Document Synthétique (Non Créé — Pas de Données Métier)

Conformément à la règle 1.2 des Données : aucun document métier n'a été utilisé. Aucun document synthétique `synthetic_predeployment_document.md` n'a été créé dans le dépôt, car aucune indexation réelle n'a pu être effectuée sans base de données.

---

## 6. Commande pour Reproduire l'Intégration (Infrastructure Future)

Lorsque PostgreSQL/pgvector sera disponible :

```bash
# 1. Démarrer PostgreSQL avec extension pgvector
# (ex: docker run -d --name pgvector -e POSTGRES_PASSWORD=test -p 5432:5432 pgvector/pgvector:pg16)

# 2. Configurer l'URL de test
export TEST_DATABASE_URL="postgresql://postgres:test@localhost:5432/test"

# 3. Exécuter les tests d'intégration
cd backend
python -m pytest tests/test_integration.py -v -m integration
```

Les tests d'intégration existants dans `test_integration.py` couvrent :
- `test_extension_vector` — extension pgvector installée
- `test_table_rag_chunks_existe` — table `rag_chunks` présente
- `test_contrainte_unique_existe` — contrainte `UNIQUE(file_id, chunk_index)`
- `test_index_hnsw_existe` — index HNSW
- `test_insert_et_dedoublonnage` — `ON CONFLICT DO NOTHING`
- `test_pool_partage_get_db` — `get_db()` singleton
- `test_upload_index_query` — E2E upload → index → query

---

## 7. Déclaration

**L'intégration PostgreSQL/pgvector reste non vérifiée.** Aucun mock n'a été utilisé pour simuler une intégration réelle. Le verdict de cette phase ne peut pas être `RESTORED AND VERIFIED` tant que le véritable round trip base de données n'aura pas été exécuté sur une instance isolée.
