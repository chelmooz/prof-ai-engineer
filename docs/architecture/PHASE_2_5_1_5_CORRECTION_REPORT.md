# Phase 2.5.1.5 — Corrections

Source : `prof-ai-engineer-phase-2_5_1_4-corrected.tar`, SHA-256 `229235010ff1552d9dee1807894c9335c0911039912f23eee92d1fea351cc03d`.
Verdict : **CONDITIONAL GO**. Exécutant = auditeur : la peer review indépendante reste due.

## À arbitrer avant promotion
1. **Modèle d'embedding** : le RTOC dit BGE-M3 ; le dépôt sert Qwen3-Embedding-0.6B (décision G6-T02, `config.py`, `.env.example`, `/health`) et découpe avec le tokenizer BGE-M3. Les deux sont en 1024-d. Non modifié.
2. **`/health`** renvoie désormais 503 si DB, LLM ou embeddings manquent : le conteneur passe `unhealthy`.
3. **Réindexation** : même `file_id` = remplacement transactionnel.
4. **`BGE_M3_ALLOW_HF_FALLBACK`** vaut `false` par défaut ; la CI le repasse à `true`.

## Corrections
Tests : G = `tests/test_phase_2_5_1_5_ghost.py`, I = `tests/test_integration.py`.

| Anomalie | Fichier | Changement | Test (repro / non-régression) | Résultat | Limite |
|---|---|---|---|---|---|
| N-01 tsquery | retriever.py | `plainto_tsquery` seul ; OR = `&` remplacé par `\|` ; NUL et surrogates retirés, 4000 car. max, requête vide = `[]` | I `TestRechercheLexicale`, monkey PG | PASS | `simple` : `TCP/IP` reste un seul token ; en OR les mots vides matchent |
| N-02 health | main.py, facade.py, schemas.py, embedding_clients.py | résultat des sondes exploité, bornées à 6 s ; healthy / degraded / unavailable | G `test_n02_*`, smoke HTTP | PASS | llama-server factice |
| N-03 hybride | retriever.py | seuil appliqué dans la CTE dense seule ; score NaN exclu ; tri `rrf_score, id` | I `TestRechercheHybride` | PASS | `score` = 0.0 pour un résultat lexical seul (contrat inchangé) |
| N-05 Ruff | api, tests, scripts | 0 erreur, racine et backend, ruff 0.15.14 (version CI) | `ruff check .` | PASS | — |
| N-06 pool | rag_engine/__init__.py, database.py | `PGVectorStore.close()` détache sans fermer | G `test_n06_*` | PASS | — |
| N-07 clients | facade.py, main.py | LLM, embeddings, reranker fermés une fois ; cache DI vidé | G `test_n07_*`, `test_rag2_*` | PASS | — |
| RAG-2 lifespan | main.py | libération sur toute sortie, erreur d'origine préservée | G `test_rag2_*` | PASS | — |
| N-08 réindexation | indexer.py, document_processor.py | verrou + DELETE + INSERT en transaction ; retourne le nombre écrit ; id de répertoire dérivé du chemin complet | I `TestReindexation`, G `test_n08_*` | PASS | anciens ids `stem` non migrés ; liste vide = aucun changement |
| N-09 reçu | database_safety.py | registre en mémoire, comparaison par identité | G `test_n09_*`, test_db_safety | PASS | protège d'un accident, pas d'un code hostile |
| N-10 jetabilité | database_safety.py | limite de `TEST_DATABASE_DISPOSABLE=1` documentée | revue | — | déclaratif |
| N-11 skip | test_integration.py | opt-in actif : toute panne = échec, E2E compris | campagne PG injoignable | PASS (aucun skip d'infrastructure) | — |
| N-12 Docker | run_isolated_pgvector_tests.sh | TCP loopback, port publié, PG16 et pgvector vérifiés, `--pull=never`, suppression par ID | shellcheck, faux docker | flot PASS | vrai Docker NOT VERIFIED |
| N-13 ImportError | rag_engine/__init__.py | `try/except` supprimé | G `test_n13_*` | PASS | — |
| N-14 doublons | indexer.py | une implémentation, alias statiques | G `test_n14_*` | PASS | `evaluate_raw` existe aussi dans `laya/gate.py`, non traité |
| N-15 doc | README, backend/AGENTS.md, ROADMAP, docstrings | paquet `rag_engine/` | grep | PASS | mentions historiques conservées |

## Défauts hors liste, corrigés
- Reranker : scores réassociés par `index` (llama-server trie par pertinence, les scores allaient aux mauvais chunks).
- Whisper : plus de `load_model("base")` (téléchargement) ; `WHISPER_MODEL_PATH` local requis.
- Tokenizer absent : 503 explicite au lieu d'un 500 opaque.
- Vecteur nul : score NaN passait tout seuil.
- `HF_HUB_OFFLINE` et télémétrie coupée dans Dockerfile et compose.

## Constatés, non corrigés
- `generate()` renvoie le texte de l'erreur comme réponse.
- Échec d'indexation à l'upload : le fichier reste sur disque.
- Upload vide : `status: indexed`, 0 chunk.
- Transcription en échec : chaîne vide ou texte de remplacement indexable.

## Tests existants modifiés
- `test_unit.py` : l'assertion exigeait la règle SQL défectueuse (N-03).
- `test_monkey_ghost.py` : contrat `ON CONFLICT DO NOTHING` remplacé (N-08) ; un nom de test en minuscules.
- `conftest.py` : mock de transaction et nouvelles sondes. `test_rag_facade_regressions.py` : nouvelles sondes.
- `test_integration.py` : skips devenus échecs, cas ajoutés. Imports réordonnés par Ruff ailleurs.

## Git
HEAD `5050778` ; `.git` identique octet pour octet à la source ; stash conservé ; aucun commit, push, reset ni clean. Rien n'est promu sur `master`. L'arbre était déjà non committé à la réception (dont `rag_engine/` non suivi et `rag_engine.py` supprimé). Fichiers ignorés (`fix_init*.py`, `test_*.txt`, etc.) conservés, non modifiés. Ajoutés : deux fichiers de tests et ces rapports.
