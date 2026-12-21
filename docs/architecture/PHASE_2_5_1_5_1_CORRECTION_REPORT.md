# Phase 2.5.1.5.1 — C. Corrections

Preuves : `docs/validation/phase-2.5.1.5.1/evidence/` (`ghost_red.txt`, `ghost_green.txt`, `changes.patch`).
Résultats ci-dessous obtenus avec le banc de substitution (voir rapport de validation).

## P1-01 — Génération
- **Constaté** : `LlamaCppClient.generate` et `OllamaLLMClient.generate` rendaient `Erreur lors de la génération : …` (Ollama aussi `Erreur : réponse Ollama vide`) ; `/chat` transformait toute panne en refus 200, persisté comme conversation.
- **Cause** : `except Exception` qui rend du texte ; `_generate_laya_raw` qui avale tout.
- **Correction** : `GenerationError` → `GenerationTimeoutError`, `GenerationUnavailableError`, `InvalidGenerationResponseError`. Elles dérivent de `StructuredOutputError`, donc les `except` existants restent valides. Vide ou non textuel = erreur. `/chat` : 504 / 503 / 502, sans détail interne, sans persistance.
- **Contrat** : réponse vide interdite ; le vide légitime est `declined: true`. Sortie hors schéma = refus du Gate en 200 (C6, inchangé).
- **Fichiers** : `protocols.py`, `llm_clients.py`, `rag_engine/generator.py`, `main.py`.
- **Tests** : 29 rouges → verts (31 au total).

## P1-02 — Fichiers orphelins
- **Constaté** : aucun nettoyage après échec d'extraction ou d'indexation ; l'annulation pendant l'écriture laissait un fichier partiel ; ouverture en `wb` (écrasement possible).
- **Correction** : `finally` piloté par un drapeau de succès ; `except BaseException` dans `save_file` ; création exclusive `xb` (un fichier préexistant n'est ni écrasé ni supprimé) ; nom absent → 400.
- **Contrat** : le fichier n'est conservé que si l'indexation aboutit. Seul le chemin `<uuid><ext>` créé par l'opération est supprimé ; le nom fourni par le client ne sert qu'à l'extension.
- **Fichiers** : `main.py`, `document_processor.py`.
- **Tests** : 7 rouges → verts (9).

## P1-03 — Upload vide
- **Constaté** : `status: indexed`, `chunks_created: 0` ; un BOM seul produisait un chunk ; les extracteurs rendaient `""` sur panne (PDF : texte partiel) ; répertoire : fichier vide compté `processed`.
- **Correction** : 422 `no_indexable_content` ; 422 `extraction_failed` ; `has_indexable_content` ignore blancs, contrôles et caractères de format ; `chunks_created` = nombre rendu par l'Indexer.
- **Fichiers** : `protocols.py`, `document_components.py`, `document_processor.py`, `main.py`.
- **Tests** : 7 rouges → verts (7).

## P1-04 — Transcription
- **Constaté** : Whisper absent → `[Transcription non disponible — installer openai-whisper]` **indexé** ; autre échec → `""`.
- **Correction** : `""` réservé à une transcription réussie ; sinon `TranscriptionUnavailableError` (503), `InvalidAudioError` (422), `TranscriptionError` (500). `whisper.load_audio` est appelé avant `transcribe` pour distinguer l'audio illisible.
- **Fichiers** : `document_components.py`, `protocols.py`, `main.py`.
- **Tests** : 10 rouges → verts (11).

## P1-05 — Réindexation vide
- **Constaté** : `index_chunks([])` rendait 0 (ancien index intact mais appelant trompé) ; des chunks blancs **remplaçaient** l'ancien index ; avec Whisper absent, la réindexation d'un répertoire **remplaçait** l'ancien contenu par la chaîne de remplacement.
- **Contrat retenu** : liste vide ou chunk sans contenu = `NoIndexableContentError` avant tout accès base. Jamais une suppression. Suppression = `DELETE /documents/{file_id}` (existant, inchangé). Remplacement = une transaction.
- **Fichiers** : `rag_engine/indexer.py`, `document_processor.py`.
- **Tests** : 5 rouges → verts (8).

## Changements de contrat et appelants
| Changement | Appelants | Effet |
|---|---|---|
| `/chat` : 502/503/504 au lieu d'un refus 200 | clients HTTP ; `tests/test_integration.py` (E2E) | une panne LLM est désormais visible |
| `LLMClient.generate` lève | `Generator.generate` → façade | aucune route ne l'utilise |
| `index_chunks([])` lève au lieu de rendre 0 | upload, `index_directory`, `index_all.py`, `PGVectorStore` | `index_all.py` affiche ❌ |
| extracteurs et `transcribe` lèvent | `process_document` | gérés par les routes |
| `/documents/upload` : 422/503 nouveaux | clients HTTP, `scripts/corpus/build_okf_corpus.py` | à traiter comme échecs |

## Tests existants modifiés
- `test_llama_client.py` : exigeait la chaîne d'erreur (le défaut P1-01).
- `test_phase_2_5_1_5_ghost.py` : exigeait `""` quand le modèle manque (défaut P1-04) ; vérifie toujours qu'aucun téléchargement n'a lieu.
- `test_durcissement.py` : doubles attendant un 200 avec zéro chunk (défaut P1-03). **Ces tests HTTP n'ont pas été exécutés** (TestClient indisponible).
Aucun test supprimé.
