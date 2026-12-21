# Phase 2.5.1.5.1 — B. Découverte

## Archive reçue
- Fichier : `3d44f9f1-prof-ai-engineer-phase-2.5.1.5-corrected.tar` (nom attendu précédé d'un préfixe de téléversement).
- 1 884 160 octets ; SHA-256 `5e4a76ae9f8c13ee1f25a53034deba28377229f1a033645c3f88f12792a7c58f`.
- Lisible, aucun chemin absolu ni `..`, aucun lien ; racine unique `prof-ai-engineer/`.

## Architecture
Backend FastAPI (`backend/api/`), PostgreSQL 16 + pgvector (1024), inférence hors conteneur (llama-server).

| Élément | Fichier |
|---|---|
| Points d'entrée | `api/main.py` (10 routes), `backend/index_all.py` (script) |
| Injection | `api/dependencies.py` |
| Façade | `api/rag_engine/facade.py` → `retriever.py`, `indexer.py`, `generator.py` |
| Adaptateur historique | `PGVectorStore` (`api/rag_engine/__init__.py`) |
| Clients LLM / embeddings | `api/llm_clients.py`, `api/embedding_clients.py` |
| Extraction, chunking, Whisper | `api/document_components.py`, `api/document_processor.py` |
| Schéma SQL | `api/database.py` (pas de migrations séparées) |
| Verdict | `api/laya/gate.py` |

## Flux
- **Upload** : `/documents/upload` → `save_file` (`<uuid><ext>`) → `process_document` (extracteur → chunker → identité) → `index_chunks` (embeddings → verrou consultatif, DELETE, INSERT en une transaction).
- **Audio** : `AudioVideoExtractor` → `WhisperTranscriber.transcribe` → même chaîne.
- **Répertoire** : `/indexing/directory` → `index_directory` ; `file_id` stable par chemin : c'est le **seul chemin de réindexation** dans l'API.
- **Requête** : `/chat` → `retrieve` → segments → `Generator.generate_claims` → Quality Gate. `Generator.generate` (texte libre) n'est appelé par aucune route.

## Écarts entre la mission et le code
- La chaîne « Erreur lors de la génération » venait de `LLMClient.generate`, hors du chemin `/chat`. Sur `/chat`, le défaut réel était autre : toute panne devenait un **refus en HTTP 200**.
- `rag_engine.py` n'existe plus (remplacé par le paquet).
- L'image Docker n'embarque pas Whisper : la chaîne de remplacement était le comportement **nominal** d'un upload audio.

## Fichiers concernés
`api/{protocols,llm_clients,main,document_components,document_processor}.py`,
`api/rag_engine/{generator,indexer}.py`, `README.md`, 5 fichiers de tests.
