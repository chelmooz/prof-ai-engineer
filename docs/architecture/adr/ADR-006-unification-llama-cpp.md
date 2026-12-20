# ADR-006 — Unification de l'inférence sous llama.cpp

**Statut :** accepté · **Date :** 2026-10-09 · **Étend :** [ADR-002](ADR-002-llama-cpp-vulkan.md) (génération → toute l'inférence) · **Ne remplace pas ADR-002.**

## Contexte

L'audit GO/NO-GO du 2026-10-09 (58/100) a révélé un bloquant : le backend
appelait **Ollama** (`OllamaLLMClient`, POST `/api/generate`) alors que toute
la chaîne d'installation — service systemd `prof-ai-engineer-llama`, réseau Docker
dédié, `install.sh` — livre **llama.cpp**. `LLAMA_SERVER_URL` était déclaré
« endpoint canonique » dans `config.py` sans être consommé par qui que ce
soit.

Parallèlement, les embeddings passaient par sentence-transformers/torch —
une seconde pile d'inférence — alors que :

- la BC-250 est RDNA2 **gfx1013**, non prise en charge par ROCm, et la
  sentence-transformers en souffre (failover CPU documenté dans le v6) ;
- le benchmark G6-T01-B a déjà fait tourner `bge-m3-q8_0.gguf` via
  `llama-embedding` (**gagnant**, Hit@1 0,706) ;
- le build llama.cpp local expose `--embedding`, `--pooling {…,rank}` et
  `--rerank` (vérifiés dans `llama-server --help`) ;
- la conversion laya (`convaiinnovations/laya`) est enregistrée en amont
  (`conversion/bert.py` — `ModernBertDecisionModel`, token types
  `choice/score/noul`).

Faire tourner deux systèmes quand un seul suffit double les dépendances,
les épinglages et les surfaces de panne.

## Décision

1. **llama-server est l'unique runtime d'inférence**, en processus séparés :
   - génération `:8081` — Qwen2.5-7B-Instruct-Q6_K (service systemd
     `prof-ai-engineer-llama`, inchangé) ;
   - embeddings `:8082` — `Qwen3-Embedding-0.6B-Q8_0.gguf` (G6-T02, 2026-10-09)
     depuis `bge-m3-q8_0.gguf` : marge translingue FR→EN 0,76 vs 0,72 sur Q7.1
     (bge-m3 ne dépassait le seuil que d'un cheveu) ; les requêtes portent l'instruction documentée
     (`LLAMA_EMBEDDINGS_QUERY_INSTRUCTION`), le corpus reste nu ; bge-m3
     demeure le tokenizer du chunking (décision XZ) et le chemin legacy
     G6-T01-B ;
   - reranker `:8083` — `Qwen3-Reranker-0.6B-Q8_0` GGUF, `--rerank`
     (**choix définitif G6-T02**, 2026-10-10 ; support natif
     `llama-graph.cpp` — softmax qwen3 reranker ; alternative mesurée :
     `bge-reranker-v2-m3-Q4_K_M`, neutre à 142 chunks) — câblage = étape 4
     (gate G3).

2. **`LlamaCppClient` est le client LLM canonique** de l'application
   (`get_llm_client`) : `/v1/chat/completions`, sortie contrainte par
   `response_format: json_schema`, échec = `StructuredOutputError`
   (fail-closed, capacité D1 inchangée).
   `OllamaLLMClient` reste en legacy de contrat ; son retrait complet
   (settings `OLLAMA_*`, paramètres `ollama_host`) est un ticket dédié.

3. **sentence-transformers/torch sortent du chemin actif du backend** :
   `LocalEmbeddingProvider` sera remplacé par un client HTTP
   `llama-server --embedding`. Le contrat `EmbeddingProvider` ne change pas.

4. **laya (System 1)** : la conversion GGUF est acquise ; la sémantique de
   décisions typées via llama.cpp reste **à valider** avant tout câblage du
   Laya Router. Fallback accepté : `laya-serve` (HTTP compatible Jev). Le
   Quality Gate reste déterministe (ADR-005) — ce modèle n'y participe pas.

5. **Le contrat `/health` dit la vérité** : `HealthResponse.llama` (le champ
   `ollama` est renommé), sonde `GET /health` du serveur, modèle affiché =
   `LLAMA_MODEL`.

## Conséquences

- Une seule dépendance d'inférence à épingler, builder et surveiller ; le
  fardeau torch/ROCm disparaît du backend.
- Les réglages serveur (contexte `-c`, couches GPU `-ngl`, threads)
  appartiennent aux drapeaux CLI de llama-server, pas au corps de requête.
- L'E2E réel (Postgres + llama-server + backend) devient la preuve
  obligatoire du chemin actif — les tests mockés ne pouvaient pas détecter
  la divergence Ollama/llama.cpp (leçon de l'audit).
- Preuves d'appui : `tests/test_llama_client.py` (10 tests, TDD rouge puis
  vert), suite 454 verts / 7 skips, Ruff à la baseline de 7 (zéro nouvelle).
