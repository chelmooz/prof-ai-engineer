# Phase 2.5.1.5.1 — D. Ghost TDD

Fichier : `backend/tests/test_p1_contrats_ghost.py` (66 cas). Écrit et exécuté **avant** toute modification du code.
Seul changement ultérieur : renommage d'une classe interne (règle ruff N818). La preuve rouge a été rejouée avec le fichier final sur une extraction neuve de la source.

Commande, depuis `backend/` :
```bash
PYTHONPATH=../docs/validation/phase-2.5.1.5.1/harness/stubs \
python3 -m pytest -p pytest_asyncio -q tests/test_p1_contrats_ghost.py --tb=short
```

| Sujet | Scénario reproduit | Avant | Après |
|---|---|---|---|
| P1-01 | panne/vide rendus comme texte ; `/chat` 200 | 29 FAIL, 2 PASS | 31 PASS |
| P1-02 | fichier restant après échec, écrasement | 7 FAIL, 2 PASS | 9 PASS |
| P1-03 | `indexed` avec 0 chunk | 7 FAIL | 7 PASS |
| P1-04 | chaîne de remplacement indexée | 10 FAIL, 1 PASS | 11 PASS |
| P1-05 | ancien index remplacé ou faux succès | 5 FAIL, 3 PASS | 8 PASS |
| **Total** | | **58 FAIL, 8 PASS** | **66 PASS** |

Les 8 verts initiaux sont des comportements déjà corrects, conservés en non-régression et **non** comptés comme preuves. Aucun rouge n'est dû à une infrastructure absente.
Sorties : `evidence/ghost_red.txt`, `evidence/ghost_green.txt`.
