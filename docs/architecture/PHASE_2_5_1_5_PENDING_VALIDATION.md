# Phase 2.5.1.5 — Validations en attente

| Domaine | Statut |
|---|---|
| N-01, N-02, N-03, N-05 à N-09, N-11, N-13, N-14, DB-1 à DB-4 | GREEN (tests locaux) |
| N-10, N-15 | GREEN (revue) |
| N-12 | AMBER |
| RAG-1 à RAG-7 | GREEN (RAG-5 par revue) |
| Python 3.11 | GREEN |
| PostgreSQL round trip | GREEN (embeddings déterministes) |
| LAN sans WAN | AMBER (code et config ; non testé réseau coupé) |
| Chunking avec tokenizer réel | NOT VERIFIED |

**Validation technique faite** : voir TEST_REPORT.
**PostgreSQL réel** : fait avec pgvector 0.6.0 ; rejouer avec l'image de production.
**Python 3.11** : fait.
**Modèles locaux** : tokenizer BGE-M3 (25 cas), modèle d'embedding réel (trancher BGE-M3 ou Qwen3), reranker, LLM, Whisper.
**BC-250** : llama-server Vulkan, performances, mémoire, install.sh, compose.
**PENDING_REAL_CORPUS** : stratégie, taille et overlap des chunks, Recall@K, MRR, qualité des réponses, citations, seuils.
