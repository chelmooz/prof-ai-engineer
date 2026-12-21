# Phase 2.5.1.3 — RAG Round Trip Evidence

**Statut :** NOT VERIFIED — PostgreSQL indisponible

## Test ajouté

`backend/tests/test_integration.py::TestEndToEnd::test_indexer_postgresql_retriever_round_trip`

Le test utilise les composants réels `Indexer` et `Retriever` avec un fournisseur d'embeddings déterministe de dimension 1024 :

1. Appel de `Indexer.index_chunks()`.
2. Vérification de la ligne persistée dans `rag_chunks`.
3. Vérification du contenu, de `metadata.chunk_id` et de `vector_dims(embedding) == 1024`.
4. Appel du véritable `Retriever.retrieve()`.
5. Vérification que le chunk indexé est retrouvé avec sa provenance.
6. Suppression limitée au `file_id` UUID créé par ce test.

## Preuve disponible

- Le test est collecté par pytest : oui.
- Il est marqué par le `pytestmark = pytest.mark.integration` du module : oui.
- Il a été exécuté contre PostgreSQL/pgvector : non.
- Résultat de round trip : non établi.

**Verdict :** l'implémentation du test est présente, mais C6 reste `NOT VERIFIED`. Une collecte pytest n'est pas une preuve d'intégration.
