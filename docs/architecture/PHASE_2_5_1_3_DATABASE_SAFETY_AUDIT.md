# Phase 2.5.1.3 — Database Safety Audit

**Projet :** prof-ai-engineer  
**Date :** 2026-12-21  
**Statut :** PARTIALLY VERIFIED — PRE-DEPLOYMENT

## Périmètre inspecté

- `backend/api/database_safety.py` (nouveau)
- `backend/tests/test_integration.py`
- `backend/tests/test_db_safety.py`
- `backend/tests/conftest.py`
- `backend/api/database.py` (lecture, aucun changement)
- `backend/api/rag_engine/indexer.py` (lecture, aucun changement)
- `backend/api/rag_engine/retriever.py` (lecture, aucun changement)
- rapports Phase 2.5.1.2 et SVG d'architecture

## Corrections apportées

1. La validation d'URL est centralisée dans `api.database_safety.validate_test_database_url()`.
2. La fixture `db_url()` de `test_integration.py` appelle directement cette fonction. Le test ne conserve plus de regex de validation parallèle.
3. Les hôtes sont limités à `localhost`, `127.0.0.1`, `::1` ou une adresse IP loopback. Les DNS et IP distants, y compris les IP privées distantes, sont refusés.
4. Les paramètres URL susceptibles de rediriger la connexion (`host`, `hostaddr`, `service`, `passfile`, `options`) sont refusés.
5. Toute suite d'intégration mutante exige `TEST_DATABASE_ALLOW_MUTATION=1` en plus de `TEST_DATABASE_URL`.
6. Avant le DDL, l'instance effective est contrôlée : base courante, utilisateur, PostgreSQL 16, adresse et port serveur, heure de démarrage du postmaster, présence et version de pgvector.
7. Les bases temporaires utilisent un suffixe UUID de 12 caractères. La création refuse une base déjà existante. La preuve de propriété n'est créée qu'après le succès de `CREATE DATABASE`.
8. La suppression exige la preuve de création par la campagne, le même propriétaire, la même identité serveur et le même état/version de pgvector. Aucun `DROP DATABASE IF EXISTS` n'est utilisé.
9. Le test round trip Indexer → PostgreSQL → Retriever a été ajouté. Son nettoyage cible uniquement le `file_id` généré par le test.
10. `conftest.py` laisse les tests purs s'exécuter lorsque `asyncpg` n'est pas installé, sans prétendre que les tests qui importent réellement l'API sont valides.

## Limites

- Aucun serveur PostgreSQL/pgvector local n'est disponible dans l'environnement de cette campagne.
- `asyncpg` n'est pas installé dans l'environnement d'exécution.
- La connexion réelle, l'identité de l'instance, la création/suppression d'une base de campagne et le round trip RAG n'ont donc pas été exécutés.
- La protection d'instance est testée unitairement avec des connexions simulées ; elle n'est pas une preuve d'identité PostgreSQL réelle.
- Le SVG n'a pas été modifié, car le total global des tests n'est pas réconcilié.

## Risque résiduel

L'opt-in `TEST_DATABASE_ALLOW_MUTATION=1` est une autorisation opérateur explicite, pas une preuve autonome que le serveur est jetable. Le garde-fou limite l'hôte au loopback et vérifie l'identité, mais l'opérateur doit encore s'assurer que le service local est dédié à cette campagne et ne contient aucune donnée à préserver.
