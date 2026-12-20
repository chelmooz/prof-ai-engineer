# log.md — Journal du bundle

## 2026-10-09 (décision)

- **Le corpus sort du dépôt.** Le dépôt livre l'outil, pas la donnée :
  chaque utilisateur apporte ses documents (`sources/README.md` + `TEMPLATE.md`).
  L'échantillon de test (8 chapitres *Essential GraphRAG*, Bratanic & Hane,
  Manning 2025 — et son golden set de 16 questions) reste un **actif local
  de la machine de dev** : trop petit pour valeur constitutive, et son
  contenu est protégé par le droit d'auteur de l'éditeur. Les mesures G6
  restent valides comme protocole, mais ne sont pas livrées.
- **Choix définitifs inscrits (mesurés)** : chunking 400/80 (tokenizer
  BGE-M3, décision XZ), embeddings Qwen3-Embedding-0.6B (G6-T02 : marge
  translingue FR→EN 0,76 vs 0,72), reranker Qwen3-Reranker-0.6B (G6-T02,
  câblage = étape 4).

## 2026-10-09 (matin)

- Premier corpus de test ingéré localement (Essential GraphRAG, 8 chapitres,
  142 chunks après réparation des paragraphes) via
  `scripts/corpus/build_okf_corpus.py` — sert aux mesures G6-T01-B/T02.
  Retiré du dépôt le même jour (décision ci-dessus).
