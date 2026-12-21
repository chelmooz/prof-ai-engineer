# Phase 2.5.1.5.1 — F. Validation, G. Git, H. Limites, verdict

## Environnement
Conteneur Linux isolé, sans réseau pour les paquets, sans Docker. Python **3.13.18** (référence : 3.11), PostgreSQL **16.15** sans pgvector, ruff **0.16.9** (référence : 0.15.14).

**Absents** : fastapi, httpx, asyncpg, pgvector, loguru, pydantic-settings, pytest-asyncio, pytest-timeout, langchain-text-splitters, transformers, whisper.
Des substituts minimaux (`docs/validation/phase-2.5.1.5.1/harness/stubs/`) remplacent fastapi, httpx, asyncpg, loguru, pydantic-settings, pytest-asyncio et langchain-text-splitters ; `transformers` et `whisper` sont simulés par les tests ou manquent. **Les résultats pytest sont donc une validation simulée de la pile, pas une validation réelle.** `tests/conftest.py` mocke en outre pypdf, docx, pptx et openpyxl.

## Résultats
Depuis `backend/`, avec `PYTHONPATH=<stubs>` :

| Contrôle | Commande | Statut | Détail |
|---|---|---|---|
| Suite complète, source intacte | `python3 -m pytest -p pytest_asyncio -q -rfE` | référence | 700 pass, 5 fail, 11 erreurs, 44 ignorés |
| Suite complète, corrigée | idem | PASS hors causes ci-dessous | **786 pass, 5 fail, 11 erreurs, 44 ignorés** ; liste d'échecs identique à la référence |
| Ghost + Monkey | `… tests/test_p1_contrats_*.py` | PASS (simulé) | 66 + 20 |
| Indexer (unit, monkey, façade) | inclus dans la suite | PASS (simulé) | |
| Generator, clients LLM, Gate sur `/chat` | `test_structured_generation`, `test_llama_client`, `test_chat_gate_integration` | PASS (simulé) | 39, 27, 19 |
| Upload / transcription / réindexation | appels directs des routes | PASS (simulé) | dans Ghost et Monkey |
| Tests HTTP (TestClient) | inclus | **NOT RUN** | 15 ignorés |
| Intégration PostgreSQL + E2E du projet | `test_integration.py` | **NOT RUN** | 27 ignorés |
| Transactions de l'Indexer sur PG16 | `harness/run_pg16.sh backend <stubs>` | PASS | 8/8 ; pilote libpq/ctypes, `vector` remplacé |
| pgvector (dimension, HNSW, recherche) | — | **NOT VERIFIED** | extension absente |
| Extracteurs réels | `harness/real_extractors_check.py` | PASS | pypdf 6.17.0, python-docx 1.2.0 (≠ versions épinglées) |
| `ruff check .` (`backend/`) | ruff 0.16.9 | PASS | 0.15.14 : NOT VERIFIED |
| `ruff check` racine, hors dossier de validation | idem | FAIL préexistant | 4 signalements dans `scripts/`, identiques avant |
| Compilation 3.11 de `api/` et `tests/` | `compile()` sous `/usr/bin/python3.11` | PASS | 53 fichiers ; `backend/check_crlf.py` (brouillon préexistant) ne compile pas en 3.11 |
| Imports et façades historiques | import des modules et réexports | PASS (simulé) | |
| Tokenizer BGE-M3 | 5 fail, 11 erreurs, 1 ignoré | **PENDING_LOCAL_MODEL** | `transformers` absent |
| llama-server / Ollama, Whisper réels | — | **PENDING_LOCAL_MODEL** | |
| Corpus métier | — | **PENDING_REAL_CORPUS** | |

## G. Git
- Branche `master`, HEAD `5050778f48fd1ec1526c3949b1edb91648388759` (inchangés).
- L'archive source contenait **déjà** de nombreux changements non commités et non suivis ; ils sont conservés (`evidence/git_initial.txt`).
- Changements de cette phase : `evidence/changes.patch` (code et tests existants) et les nouveaux fichiers ci-dessous. Plusieurs fichiers modifiés étaient non suivis : `git diff` ne les montre pas.
  - Modifiés : `README.md`, `backend/api/{protocols,llm_clients,main,document_components,document_processor}.py`, `backend/api/rag_engine/{generator,indexer}.py`, `backend/tests/{test_llama_client,test_durcissement,test_phase_2_5_1_5_ghost}.py`
  - Ajoutés : `backend/tests/test_p1_contrats_{ghost,monkey}.py`, `docs/architecture/PHASE_2_5_1_5_1_*.md`, `docs/validation/phase-2.5.1.5.1/`
- Aucun commit, add, reset, clean, push ni action distante. Le dossier `.git/` livré est celui de l'archive source.

## H. Limites restantes
1. Validation avec la vraie pile à faire (voir « Rejouer »).
2. Données déjà en base : la correction ne purge rien. Rechercher les faux contenus :
   `SELECT DISTINCT file_id, filename FROM rag_chunks WHERE content LIKE '[Transcription non disponible%';`
3. L'image Docker sans Whisper répondra désormais 503 aux uploads audio/vidéo.
4. Si la connexion échoue ou la requête est annulée pendant ou juste après le COMMIT, le fichier est supprimé alors que les chunks peuvent être écrits.
5. `SIGKILL` ou coupure électrique : fichier orphelin possible (pas de balayage au démarrage).
6. `/indexing/directory` ne rend que des compteurs ; le détail d'un échec est dans les journaux.
7. Préexistant, hors périmètre : le 500 générique d'upload expose le texte de l'exception ; `WhisperTranscriber._get_model` recharge le modèle à chaque appel ; les brouillons de `backend/` restent dans l'archive.
8. Cette auto-vérification n'est **pas** une peer review indépendante.

## Rejouer avec la vraie pile (sans les substituts)
```bash
cd backend && pip install -r requirements.txt ruff==0.15.14
pytest -q && ruff check .
./scripts/run_isolated_pgvector_tests.sh   # image pgvector/pgvector:pg16 déjà chargée
```

## Verdict : CONDITIONAL GO
Les cinq défauts sont reproduits puis corrigés, sans régression observée par rapport à la référence. Pas de `GO` : tests HTTP, intégration pgvector, Python 3.11 à l'exécution et ruff 0.15.14 restent à exécuter. Une erreur d'intégration avec FastAPI, httpx ou asyncpg réels ne serait pas détectée par le banc actuel.
