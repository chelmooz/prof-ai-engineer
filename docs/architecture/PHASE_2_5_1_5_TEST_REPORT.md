# Phase 2.5.1.5 — Tests

Environnement : bac à sable, Python 3.11.15, PostgreSQL 16.16, pgvector 0.6.0 (paquet Ubuntu, pas l'image `pgvector/pgvector:pg16`), dépendances de `requirements.txt`, mode HF hors ligne. `torch` absent.

| Campagne | PASS | FAIL | ERROR | SKIP |
|---|---|---|---|---|
| Base 2.5.1.4, suite complète sans PG | 674 | 4 | 22 | 13 |
| Base 2.5.1.4, intégration PG réel | 11 | 1 | 0 | 1 |
| **2.5.1.5, suite complète avec PG** (3 passages identiques) | **745** | **3** | **22** | **1** |

Le FAIL d'intégration de la base était la reproduction N-03 déjà présente dans le dépôt.

Par fichier : db_safety 40, facade_regressions 7, ghost 31, monkey 13, monkey_ghost 52, unit 43, integration 26 (+1 skip E2E).

**3 FAIL + 22 ERROR = NOT VERIFIED** : `test_chunking.py` et `test_integration_provenance_format.py` exigent le vrai tokenizer BGE-M3, absent et non téléchargeable ici. Le découpage réel n'est donc pas validé.

Autres contrôles
- E2E API `test_upload_index_query` : PASS à part (uvicorn réel, PG réel, LLM et embeddings factices, tokenizer jouet).
- Smoke HTTP : `healthy` 200, puis LLM arrêté `unavailable` 503 ; chat vide 422 ; extension interdite 400 ; arrêt propre.
- Sans opt-in : 27 skips contrôlés. Opt-in avec PG injoignable : FAIL/ERROR.
- `ruff check .` (racine et backend, 0.15.14) : PASS. `compileall` : PASS. shellcheck du script modifié : PASS.

NOT RUN / NOT VERIFIED : CI GitHub, Docker (build, compose, script réel), `install.sh --ghost`, Python 3.12, llama-server réel, BC-250.
