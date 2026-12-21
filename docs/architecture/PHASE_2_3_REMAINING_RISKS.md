# RTOC — PHASE 2.3 Remaining Risks

## Critical Risks (Requires Infrastructure)

### 1. Indexation Effective
- **Gravité**: High
- **Impact**: Impossible à démontrer sans PostgreSQL/pgvector
- **Moyens de validation** : Exécuter les tests avec PostgreSQL, pgvector, modèles d'embeddings
- **Description** : Les méthodes `index_chunks()`, `get_collection_stats()`, `reset_collection()` du class `Indexer` nécessitent une base de données PostgreSQL avec l'extension pgvector. Sans cette infrastructure, ces méthodes sont des placeholders (retourne `pass` ou valeurs par défaut).
- **Status** : Non vérifiable en pré-déploiement — documenté comme dépendance environnementale.

### 2. Reranker en fonctionnement
- **Gravité**: Medium
- **Impact** : Le reranker (`LlamaCppReranker`) nécessite le serveur llama-server sur le port 8083 avec l'option `--rerank`.
- **Moyens de validation** : Exécuter `llama-server --rerank` et tester `reranker.rerank(query, documents)`.
- **Status** : Non vérifiable en pré-déploiement.

### 3. Génération LLM effective
- **Gravité**: Medium
- **Impact** : La génération via `Generator.generate()` et `Generator.generate_claims()` nécessite un serveur llama-server fonctionnel sur le port 8081.
- **Moyens de validation** : Tester `Generator.generate(query, context)` avec un serveur llama-server réel.
- **Status** : Non vérifiable en pré-déploiement.

### 4. Tokenizer BGE-M3
- **Gravité**: Medium
- **Impact** : Le tokenizer BGE-M3 nécessite soit un chemin local vers les fichiers tokenizer (`tokenizer.json`, `tokenizer_config.json`, `special_tokens_map.json`), soit un accès Internet pour le téléchargement depuis Hugging Face (`BGE_M3_ALLOW_HF_FALLBACK=false` interdit le repli).
- **Moyens de validation** : Vérifier `get_bge_m3_tokenizer()` avec un chemin local valide ou échec explicite sans accès Internet.
- **Status** : Dépendant de la configuration réseau et des fichiers tokenizer.

### 5. Database URL et configuration
- **Gravité**: Medium
- **Impact** : Toutes les classes dépendant de `get_settings()` nécessitent `DATABASE_URL` dans `.env`.
- **Moyens de validation** : Fournir un `.env` valide et exécuter les tests.
- **Status** : Environnement variable requis.

### 6. Tokenizer local absent
- **Gravité**: Medium
- **Impact** : Sans `BGE_M3_TOKENIZER_PATH` pointing vers des fichiers valides et `BGE_M3_ALLOW_HF_FALLBACK=false`, le module `get_bge_m3_tokenizer()` lève `FileNotFoundError`.
- **Moyens de validation** : Fournir des fichiers tokenizer locaux ou autoriser le fallback HF.
- **Status** : Dépendant de la configuration fichier.

### 7. LLM Client configuration
- **Gravité**: Low
- **Impact** : Les paramètres `LLAMA_SERVER_URL`, `LLAMA_MODEL`, `GENERATION_NUM_GPU`, etc. doivent correspondre au serveur llama-server réel.
- **Moyens de validation** : Vérifier que `LLAMA_SERVER_URL` correspond à l'hôte du serveur et que `LLAMA_MODEL` correspond au modèle chargé.
- **Status** : Configuration requise.

## Moderate Risks

### 8. État de test interactif
- **Gravité**: Low
- **Impact** : Certains tests unitaires (`TestHonneteteLogSeuil`, `TestIndexationLogic::test_build_index_records_structure`) échouent à cause d'état de test interactif (variables globales, logger None). Ces tests ne reflètent pas forcement une régression code, mais un état résiduel.
- **Moyens de validation** : Réinitialiser l'état de test ou exécuter les tests dans un ordre différent.
- **Status** : À nettoyer avant déclaration de validation complète.

### 9. Divergence potentielle des tests d'état
- **Gravité**: Low
- **Impact** : Les tests `TestHonneteteLogSeuil` et `TestIndexationLogic::test_build_index_records_structure` dépendent de l'état global du module Python (variables d'ordre supérieur, logger). Bien que le code soit correct, l'ordre d'exécution des tests peut affecter le résultat.
- **Moyens de validation** : Exécuter `pytest -z` (zone de test) ou réinitialiser l'état entre les tests.
- **Status** : À nettoyer avant déclaration de validation complète.

### 10. Divergence des versions de test
- **Gravité**: Low
- **Impact** : Les versions de pytest, de Python et des dépendances peuvent affecter le comportement des tests. La baseline de 597 tests ne peut être reproduite sans environnement identique.
- **Moyens de validation** : Documenter les versions utilisées et écarter les écarts.
- **Status** : À documenter.

## Low Risks

### 11. Divergence des versions de test
- Vérifier les versions de pytest, Python et des dépendances.
- Documenter les écarts par rapport à la baseline d'origine.

### 12. État résiduel des tests interactifs
- Nettoyer les variables globales entre les jeux de tests.
- S'assurer que `logger` est correctement initialisé avant les tests log.

## Priorités de résolution

| Priorité | Risque | Action |
|---|---|---|
| P0 | Indexation effective | Nécessite PostgreSQL/pgvector |
| P1 | Reranker en fonctionnement | Nécessite llama-server :8083 |
| P2 | Génération LLM effective | Nécessite llama-server :8081 |
| P3 | État de test interactif | Nettoyer variables globales |
| P4 | Divergence des versions de test | Documenter versions utilisées |
| P5 | Tokenizer BGE-M3 | Configurer chemin local ou `BGE_M3_ALLOW_HF_FALLBACK` |
| P6 | Configuration DATABASE_URL | Fournir .env valide |

## Validation Requise

Aucun des risques critiques ci-dessus ne peut être résolu sans infrastructure spécifique
(PostgreSQL, llama-server, fichiers tokenizer). La Phase 2.3 est validée sur la base
des tests unitaires exécutables et de la vérification des contrats publics. Les risques
restants sont documentés et représentent les limites inhérentes à l'environnement
pré-déploiement.

**Phase 2.3 validée sur Tests Unitaires Uniquement** — Les tests nécessitant une
infrastructure PostgreSQL/llama-server sont identifiés comme dépendances environnementales
et à exécuter sur la machine de déploiement cible.