# PHASE 2.5.1.2 — RAG Round Trip Evidence

**Repository:** `prof-ai-engineer`
**Date:** 2026-12-21
**Verdict sur l'intégration PostgreSQL/pgvector : NON EXÉCUTÉE**

---

## 1. Résumé Exécutif

Le véritable round trip **Indexer → PostgreSQL → Retriever** n'a pas pu être exécuté dans cet environnement de pré-déploiement.

**Cause :** Aucun serveur PostgreSQL/pgvector n'est accessible. Pas de Docker, pas de Podman, pas d'installation PostgreSQL locale, connexion à `localhost:5432` en `TimeoutError`.

Ce statut est **déclaré, non caché**, conformément à la règle d'honnêteté des tests de la Phase 2.5.1.2.

---

## 2. Ce Qui N'A Pas Pu Être Vérifié

| Étape du round trip | Statut | Motif |
|---------------------|--------|-------|
| 1. Construction des chunks synthétiques | ✅ Vérifié (unitaire) | `Indexer._build_index_records()` |
| 2. Embeddings synthétiques 1024-d déterministes | ✅ Vérifié (unitaire) | `_FakeEmbeddingProvider` |
| 3. Appel du véritable `index_chunks()` | ✅ Vérifié (ghost) | Guards pool, validation embeddings |
| 4. Insertion dans PostgreSQL | ❌ Non exécuté | Aucun serveur PG |
| 5. Lecture directe des lignes stockées | ❌ Non exécuté | Aucun serveur PG |
| 6. Vérification `file_id`, `filename` | ❌ Non exécuté | Aucun serveur PG |
| 7. Vérification `chunk_index` | ❌ Non exécuté | Aucun serveur PG |
| 8. Vérification métadonnées JSONB | ❌ Non exécuté | Aucun serveur PG |
| 9. Vérification provenance | ✅ Vérifié (ghost) | `TestMonkeyProvenance` |
| 10. Interrogation du véritable `Retriever` | ❌ Non exécuté | Aucun serveur PG |
| 11. Vérification contenu et identifiants récupérés | ❌ Non exécuté | Aucun serveur PG |
| 12. Déduplication (`ON CONFLICT DO NOTHING`) | ✅ Vérifié (statique) | Contrat SQL vérifié |
| 13. `reset_collection()` (destructive) | ❌ Non exécuté | Aucun serveur PG de test isolé |

---

## 3. Ce Qui A Été Vérifié Sans Base Réelle

### 3.1 Contrat SQL d'insertion (vérification statique)

```sql
INSERT INTO rag_chunks
    (file_id, filename, chunk_index, content, metadata, embedding)
VALUES ($1, $2, $3, $4, $5, $6::vector)
ON CONFLICT ON CONSTRAINT rag_chunks_file_chunk_unique DO NOTHING;
```

- Table : `rag_chunks` ✅
- Colonnes : `file_id`, `filename`, `chunk_index`, `content`, `metadata`, `embedding` ✅
- Dimension vecteur : `vector(1024)` ✅
- Cast : `$6::vector` ✅
- Contrainte unique : `rag_chunks_file_chunk_unique UNIQUE (file_id, chunk_index)` ✅
- Comportement conflit : `DO NOTHING` (préservé, pas modifié) ✅
- `executemany()` compatible asyncpg ✅

### 3.2 Dimension des embeddings

| Source | Dimension | Fichier |
|--------|-----------|---------|
| `LlamaCppEmbeddings.DIMENSION` | 1024 | `embedding_clients.py:40` |
| `EXPECTED_EMBEDDING_DIM` (Indexer) | 1024 | `indexer.py:23` |
| `database.py` schéma | `vector(1024)` | `database.py:184` |

Les trois déclarations sont cohérentes.

### 3.3 Provenance (Indexer → Retriever)

| Vérification | Résultat | Test |
|--------------|----------|------|
| `source_id` préservé dans les records | ✅ | `TestMonkeyProvenance` |
| `chunk_id` préservé dans les records | ✅ | `TestMonkeyProvenance` |
| Métadonnées JSONB enrichies | ✅ | `TestMonkeyProvenance` |
| `to_laya_segment` sans `chunk_id` → `None` | ✅ | `TestMonkeyProvenance` |
| `to_laya_segment` avec `chunk_id` | ✅ | `TestMonkeyProvenance` |
| `_row_to_chunk` préserve les métadonnées | ✅ | `TestMonkeyProvenance` |

### 3.4 Pool lifecycle

| Vérification | Résultat | Test |
|--------------|----------|------|
| Indexer sans pool → `RuntimeError` | ✅ | `TestMonkeyPool` |
| Retriever sans pool → `RuntimeError` | ✅ | `TestMonkeyPool` |
| Aucun `AttributeError` obscur | ✅ | `TestMonkeyPool` |
| `attach_pool()` définit `_pool` | ✅ | `TestMonkeyPool` |

### 3.5 Déduplication (statique)

Le contrat `ON CONFLICT ON CONSTRAINT rag_chunks_file_chunk_unique DO NOTHING` est préservé dans le code. Aucun changement n'a été apporté à ce comportement.

---

## 4. Document Synthétique (Non Créé)

Conformément à la règle des données : aucun document métier n'a été utilisé. Aucun document synthétique n'a été indexé dans une base PostgreSQL, car aucune instance n'est disponible.

---

## 5. Commande pour Reproduire (Infrastructure Future)

Lorsque PostgreSQL/pgvector sera disponible :

```bash
# 1. Démarrer PostgreSQL avec pgvector (ex: conteneur temporaire)
# 2. Créer une base isolée et jetable
export TEST_DATABASE_URL="postgresql://user:pass@localhost:5432/test_projet_abc123"
# 3. Exécuter les tests d'intégration
cd backend
python -m pytest tests/test_integration.py -v -m integration
```

---

## 6. Déclaration

**L'intégration PostgreSQL/pgvector reste non vérifiée.** Aucun mock n'a été utilisé pour simuler une intégration réelle. Le verdict de cette phase ne peut pas être `RESTORED AND VERIFIED — PRE-DEPLOYMENT` tant que le véritable round trip base de données n'aura pas été exécuté sur une instance isolée.
