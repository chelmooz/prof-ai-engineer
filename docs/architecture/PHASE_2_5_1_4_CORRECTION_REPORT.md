# Phase 2.5.1.4 — Correctifs après peer review

## Statut

**CORRECTIONS APPLIQUÉES — VALIDATION PARTIELLE — PAS DE PROMOTION**

Cette archive corrige les défauts de code identifiés par la peer review. Elle ne constitue
pas une qualification PostgreSQL réelle ni une autorisation de fusion.

## Correctifs DB

- Le reçu `CampaignDatabaseOwnership` contient maintenant le nom exact de la base,
  son OID PostgreSQL, son propriétaire et l'identité du cluster.
- `drop_campaign_database()` refuse un reçu associé à un autre nom, un autre OID,
  un autre rôle ou une autre identité de cluster.
- La suppression exige un nom de campagne UUID.
- Les opérations mutantes exigent `TEST_DATABASE_ALLOW_MUTATION=1` ET
  `TEST_DATABASE_DISPOSABLE=1`.
- L'identité du cluster est contrôlée via `pg_control_system()` et comparée à
  `TEST_DATABASE_SYSTEM_IDENTIFIER`. Ce contrôle est distinct d'un GUC de session
  que le client pourrait modifier.
- Le port interne Docker peut être précisé par `TEST_DATABASE_SERVER_PORT`.
- Les paramètres URL capables de remplacer hôte, port, utilisateur ou base sont refusés.

## Isolation des tests

- La fixture `pool` crée désormais une base UUID dédiée à chaque test.
- Les opérations DDL sont exécutées uniquement dans cette base de campagne.
- Le test de dédoublonnage utilise un `file_id` UUID et ne cible plus un identifiant fixe.
- Les tests hybrides GraphRAG créent leurs propres données synthétiques.
- Le test E2E HTTP exige loopback et opt-in. Le serveur vérifie sa propre `DATABASE_URL`
  et son identifiant de cluster avant `init_db()`. `/health` expose alors
  `X-Test-Database-Campaign`, vérifié par le test client. Le nettoyage est dans `finally`.

## Correctifs RAG

- `RAGEngine.check_llama_health()` utilise `self.llm_client`.
- `RAGEngine.close()` ferme le client LLM injecté sans fermer le pool partagé.
- Le lifespan ferme le pool DB même si la fermeture de la façade échoue ; un échec
  de startup déclenche également le nettoyage des ressources ouvertes.
- `PGVectorStore` est réexporté depuis le package modulaire et restaure
  `dependencies.get_vector_store()`.
- Les tests statiques inspectent le véritable module `retriever.py`.
- L'ancien `backend/api/rag_engine.py`, masqué par le package `backend/api/rag_engine/`,
  a été retiré pour supprimer la double source de vérité.
- Le reranker lit la clé réelle `text`.
- Le seuil explicitement fourni par l'appelant, y compris `0.0`, est respecté ;
  le seuil linguistique est utilisé lorsque le seuil est omis.

## SVG et hygiène Git

- Les assertions historiques « 649 tests passés / 0 échec / ruff 0 » ont été retirées.
- La légende SVG « IMPLLEMENTE » a été corrigée.
- Les fichiers de diagnostic locaux ont été ajoutés à des règles `.gitignore` ciblées.
  Ils sont conservés dans l'archive et n'ont pas été supprimés.
- Les modules requis et rapports restent non committés ; aucun staging, commit ou push
  n'a été effectué.

## Preuves exécutées dans cet environnement

| Vérification | Résultat |
|---|---:|
| `tests/test_db_safety.py` sans stub asyncpg | 40 passed |
| `tests/test_rag_facade_regressions.py` avec stub import asyncpg | 7 passed |
| `tests/test_unit.py` avec stub import asyncpg | 43 passed |
| `tests/test_monkey_ghost.py` avec stub import asyncpg | 52 passed |
| Campagne ciblée combinée | 142 passed |
| `compileall -q api tests` | OK |
| Collecte `tests/test_integration.py` | 13 collectés |
| XML SVG | Valide |

Le stub `asyncpg` n'implémente aucune connexion et n'est pas utilisé comme preuve
d'intégration. Il permet uniquement de charger les modules pour les tests unitaires.
Les 142 tests ciblés ne sont pas la suite complète.

## Non vérifié / bloquant

- Aucun vrai `asyncpg` n'est installé dans cet environnement.
- Aucun serveur PostgreSQL 16 + pgvector n'a été démarré.
- Le round trip Indexer → PostgreSQL → Retriever reste `NOT VERIFIED`.
- Les 13 tests d'intégration ont été collectés, mais pas exécutés sur PostgreSQL.
- Ruff n'est pas installé dans cet environnement ; `ruff check` n'a pas été exécuté.
- Le rendu visuel du SVG n'a pas été vérifié.
- La suite complète n'a pas été exécutée.

Un script `backend/scripts/run_isolated_pgvector_tests.sh` est fourni pour exécuter
la campagne d'intégration dans un conteneur Docker éphémère possédé par la campagne.
Il n'a pas été lancé ici.

## Git

- Branche : `master`
- HEAD : `5050778f48fd1ec1526c3949b1edb91648388759`
- Aucun commit ni push.
- Les changements préexistants et fichiers non suivis sont conservés.
- Les fichiers de diagnostic sont ignorés par Git mais conservés physiquement.

## Décision

**NO-GO pour promotion vers `master` ou `main`.**

Les défauts critiques de code identifiés sont corrigés dans cette archive, mais la
qualification PostgreSQL réelle, Ruff et la suite complète restent à exécuter.
La prochaine étape est d'exécuter le script Docker isolé, puis une revue indépendante
des résultats et du diff final.
