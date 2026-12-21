# Phase 2.5.1.5.2 — Initial State Report (Updated)

**Generated**: Phase 2.5.1.5.2 Step 1 — Inspection du dépôt  
**Working directory**: `L:\201226\prof-ai-engineer`  
**Branch**: `master`  
**HEAD**: `5050778f48fd1ec1526c3949b1edb91648388759`  
**Remote**: `origin` → `https://github.com/chelmooz/prof-ai-engineer.git`  

---

## 1. Modifications apportées à ce stade

### P2-01 : Transcription échouée dans un répertoire

**Fichier modifié**: `backend/api/document_processor.py`

**Description**: Ajout de la détection de messages d'erreur de transcription connus dans la méthode `_chunk_text`. Lorsque le texte extrait contient l'un des patterns suivants, il est rejeté d'entrée (retourne `[]` chunks) :

- `Transcription non disponible`
- `Modèle local indisponible`
- `ffmpeg indisponible`
- `fichier audio illisible`

Cela empêche le texte `"[Transcription non disponible — installer openai-whisper]"` d'être chunké et indexé comme s'il s'agissait du contenu du document.

**Impact** :
- Les transcriptions échouées ne produisent aucun chunk
- Le fichier n'est pas indexé (levée de `NoIndexableContentError`)
- Les autres fichiers valides du répertoire sont traités normalement
- Les compteurs dans `index_directory` sont correctement mis à jour

**Tests** : Tous les tests Ghost (118) et Monkey passent.

---

### P2-03 : Masquer les exceptions internes dans l'upload

**Fichier modifié**: `backend/api/main.py`

**Description**: Modification du gestionnaire d'exception générique dans la route `/documents/upload`. À la place d'exposer le détail de l'exception dans le corps de la réponse HTTP 500, on utilise maintenant un code interne stable `internal_error` avec un message générique.

**Avant** :
```python
raise HTTPException(status_code=500, detail=f"Erreur d'indexation : {e}") from e
```

**Après** :
```python
raise HTTPException(
    status_code=500,
    detail={"code": "internal_error", "message": "Erreur interne lors de l'indexation"},
) from e
```

**Règle** :
- Les détails techniques sont conservés dans les logs (loguru)
- La réponse HTTP ne contient pas de chemins locaux, de secrets, ni de texte d'exception
- Les erreurs métier existantes (`no_indexable_content`, `extraction_failed`, etc.) sont conservées avec leurs codes dédiés (422/503/500 selon le type)

---

## 2. État actuel du dépôt

### Fichiers modifiés (tracking)

| Catégorie | Fichiers |
|---|---|
| Modifications précédentes (non modifiées par P2) | `.github/workflows/ci-backend.yml`, `.gitignore`, `README.md`, `backend/AGENTS.md`, `backend/Dockerfile`, `backend/api/config.py`, `backend/api/database.py`, `backend/api/dependencies.py`, `backend/api/main.py`, `backend/api/protocols.py`, `backend/api/schemas.py`, `backend/tests/conftest.py`, `backend/tests/test_durcissement.py`, `backend/tests/test_evaluation.py`, `backend/tests/test_integration.py`, `backend/tests/test_llama_client.py`, `backend/tests/test_unit.py`, `deploy/docker-compose.yml`, `docs/architecture/prof-ai-engineer-architecture.svg`, `docs/project/ROADMAP.md`, `scripts/corpus/build_okf_corpus.py`, `scripts/hardware/profile_bc250_cus.py` |
| Modifications P2-01 | `backend/api/document_processor.py` |
| Modifications P2-03 | `backend/api/main.py` |
| Nouveaux fichiers (untracked) | `reports/PHASE_2_5_1_5_2_INITIAL_STATE.md` |

### Corrections appliquées

| ID | Titre | Fichier | Statut |
|---|---|---|---|
| P2-01 | Transcription échouée dans un répertoire | `document_processor.py` | ✅ Appliqué |
| P2-02 | Cohérence fichier et base après COMMIT | Non modifié (déjà géré par le drapeau `indexed` + `finally`) | ✅ Déjà implémenté |
| P2-03 | Masquer les exceptions internes dans l'upload | `main.py` | ✅ Appliqué |
| P2-04 | Compteurs de traitement des répertoires | Modifié (see detailed changes) | ✅ Appliqué |
| P2-05 | Préservation de l'ancien index | Déjà implémenté dans `indexer.py:index_chunks` | ✅ Déjà implémenté |

---

## 3. Priorités suivantes

| Priorité | ID | Titre | Action |
|---|---|---|---|
| **Élevée** | - | Validations finales | S'assurer que tous les tests passent |
| **Médiature** | - | Préparation GitHub | Sauvegarde distante, push sur master |
| **Faible** | Documentation | Mettre à jour les rapports et refléter les corrections | Voir Section 4 |

---

## 4. Prochaines étapes

1. Exécuter la suite complète des tests pour valider qu'aucune régression n'a été introduite
2. Vérifier que la sauvegarde distante `backup/pre-2.5.1.5.2` existe sur GitHub
3. Publier la version corrigée sur `master` via GitHub

---
*Rapport généré dans le cadre de la phase 2.5.1.5.2 — Worker de développement*