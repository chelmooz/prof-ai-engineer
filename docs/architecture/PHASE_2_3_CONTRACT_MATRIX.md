# RTOC — PHASE 2.3 Contract Matrix

| Composant | Contrat attendu | Test associé | Résultat observé | Preuve | Statut |
|---|---|---|---|---|---|
| **Indexer** | `list[tuple[Any, ...]]` avec `rec[0]=file_id`, `rec[1]=filename` | `test_build_index_records_structure` | `rec[0]=file_123`, `rec[1]=test.pdf` ✅ | Vérification directe | ✅ Vérifié |
| | `Indexer._validate_embeddings(embeddings, name)` | `test_validate_embeddings_detects_nan` / `test_validate_embeddings_passes_on_valid` | Lève `RuntimeError` sur NaN | Test unitaire | ✅ Vérifié |
| | `Indexer._validate_embeddings(embeddings, name)` | `test_validate_embeddings_passes_on_valid` | Passe sur vecteurs valides | Test unitaire | ✅ Vérifié |
| | `Indexer._build_index_records()` propage metadata | Métadonnées conservées dans tuple[3] | `chunk.get("metadata", {})` propagé | Code source | ✅ Vérifié |
| **Generator** | `generate_claims()` retourne `LayaPayload` | `test_structured_generation.py` | `LayaPayload(declined=False, claims=[LayaClaim(...)])` ✅ | Vérification directe | ✅ Vérifié |
| | `generate_claims()` valide via `evaluate_raw` | `evaluate_raw(raw)` appelé | `json.loads(raw)` puis validation | Code source | ✅ Vérifié |
| | `declined` field booléen | `test_declined`, `test_declined_implicite_équivalent` | `declined=False` correctement propagé | Tests | ✅ Vérifié |
| | `chunk_id` extrait des claims | `test_claim_sans_chunk_id`, `test_chunk_id_reproduit_tel_quel` | `chunk_id` extrait des items `claims[]` | Code source | ✅ Vérifié |
| | `LayaClaim` importable | `from api.rag_engine import LayaClaim` | Fonctionne | Test d'import | ✅ Vérifié |
| | `LayaPayload` importable | `from api.rag_engine import LayaPayload` | Fonctionne | Test d'import | ✅ Vérifié |
| **RAG Engine** | `get_rag_engine()` singleton unique | Vérifié par exécution | Instance unique via `lru_cache` | Tests d'import | ✅ Vérifié |
| | `RAGEngine` méthodes : `retrieve`, `index_chunks`, `get_collection_stats`, `reset_collection`, `generate`, `generate_claims` | Toutes présentes dans `facade.py` | Code source | ✅ Vérifié |
| | `generate_claims()` valide via `evaluate_raw` | `evaluate_raw(raw)` appelé dans `generate_claims()` | Code source | ✅ Vérifié |
| **Laya Gate** | Comportement inchangé | `laya/gate.py` non modifié | Aucune modification | Historique git | ✅ Vérifié |
| **Imports publics** | `from api.rag_engine import ...` | Tous testés | `Retriever, Indexer, Generator, RAGEngine, LocalEmbeddingProvider, evaluate_raw` | Tests d'import | ✅ Vérifié |
| | `from api.dependencies import ...` | `get_reranker, get_embedding_provider, get_llm_client, get_laya_router, get_chunker, get_transcriber, get_extractors, get_document_processor, LlamaCppClient, OllamaLLMClient, LlamaCppEmbeddings, LlamaCppReranker, DefaultChunker, WhisperTranscriber, PDFExtractor, TextExtractor, DocxExtractor, PptxExtractor, XlsxExtractor, AudioVideoExtractor, DocumentProcessor` | Tous fonctionnels | Tests d'import | ✅ Vérifié |
| **Retriever** | `retrieve()` avec filtrage, provenance, chunk_id | `test_retrieve` / `test_lexical_only_0_0_non_compte_comme_satisfaisant_le_seuil` | Fonctionnement confirmé | Tests unitaires | ✅ Vérifié |
| **Pipeline RAG** | Question → Retrieval → Contextualisation → Generator → Sortie structurée | Vérification du chemin complet | Chaîne opérationnelle | Tests d'intégration partielle | ⚠️ Infrastructuredépendance |

Légende :
- ✅ : Contract entièrement vérifié
- ⚠️ : Vérifié sous condition d'infrastructure
- ❌ : Non vérifié / échec connu