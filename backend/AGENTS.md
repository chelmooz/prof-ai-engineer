# Backend — Prof IA Engineer RAG Engine

**Rôle :** implémente le cœur de retrieval vectoriel et le RAG qui sert les requêtes.

## Structure réelle

```
backend/
├── api/                    # modules Python
│   ├── main.py             # point d'entrée FastAPI, 10 routes
│   ├── rag_engine/         # facade, retriever (RRF), indexer, generator
│   ├── llm_clients.py      # clients llama.cpp / Ollama
│   ├── embedding_clients.py # embeddings, reranker, tokenizer
│   ├── document_processor.py
│   ├── document_format.py
│   ├── database.py         # SQL brut via asyncpg
│   ├── laya/gate.py        # Quality Gate C1–C6, pur, sans E/S
│   └── laya/router.py      # planification du retrieval
├── tests/                  # unitaires, Ghost, Monkey, intégration PG
├── Dockerfile
└── pyproject.toml          # ruff + pytest (asyncio_mode = "auto")
```

## Où regarder

| Tâche | Emplacement |
|---|---|
| Ajouter un format d'ingestion | `backend/api/document_processor.py` + `document_format.py` |
| Étendre le retrieval | `backend/api/rag_engine/retriever.py` |
| Modifier le contrat d'API | `backend/api/schemas.py` |
| Toucher au verdict de qualité | `backend/api/laya/gate.py` — **le Gate reste pur** |
| Ajouter un test | `backend/tests/` |

## Conventions

- Pydantic v2 pour la validation des requêtes et des réponses.
- Journalisation structurée.
- SQL **brut** via `asyncpg` avec paramètres numérotés (`$1`, `$2`, …) — les
  paramètres restent contigus et tous référencés.
- Bornes d'entrée à la frontière (Pydantic `Field`, `field_validator`, `Query`).

## Anti-patrons

- Fuite de connexion : toujours passer par le pool, jamais de connexion nue.
- Champs d'entrée non bornés : une colonne `VARCHAR(255)` impose 255 côté schéma.
- Faire entrer une E/S dans `laya/gate.py` : il doit rester testable sans base.

## Commandes

```bash
# Depuis backend/ — le pyproject.toml y est lu
python -m pytest -q
ruff check .
```
