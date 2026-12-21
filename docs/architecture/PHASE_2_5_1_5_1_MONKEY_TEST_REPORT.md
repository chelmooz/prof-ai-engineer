# Phase 2.5.1.5.1 — E. Monkey Testing

Fichier : `backend/tests/test_p1_contrats_monkey.py`, écrit après correction. Graine `25151`. 20 cas, 20 PASS (`evidence/monkey.txt`), avec substituts.

| Domaine | Volume | Couverture |
|---|---|---|
| Génération | 2 × 1 000 enveloppes aléatoires ; 9 statuts HTTP ; 201 pannes consécutives puis reprise ; annulation | texte utile ou erreur typée |
| Upload | 600 tentatives (16 noms, 6 contenus, 20 % de pannes base) ; 100 concurrentes de même nom ; 20 Mio au plafond et 20 Mio + 1 | après chaque tentative : un fichier par succès, fichiers voisins intacts |
| Transcription | 2 × 2 000 chaînes ; 300 résultats aléatoires ; 100 passes sans Whisper | aucun chunk issu d'un échec ou d'un blanc |
| Réindexation | 1 500 opérations sur 5 documents contre un modèle | base identique au modèle à chaque pas |

Contrôles complémentaires (hors pytest) :
- `harness/real_extractors_check.py`, vraies bibliothèques : 4 × 53 fichiers corrompus → 212 `ExtractionError` ; documents valides vides → texte vide.
- `harness/run_pg16.sh`, PostgreSQL 16.15 réel : 8 PASS (rejet vide, rollback au 2e INSERT, remplacement, 50 répétitions, suppression).

Les exceptions d'écriture, d'extraction et d'indexation, l'extension invalide et l'interruption sont aussi couvertes par le fichier Ghost.

## NOT RUN
| Scénario | Raison |
|---|---|
| Arrêt réel d'un llama-server pendant une génération | pas de serveur ni de httpx ; simulé par `RemoteProtocolError` |
| Audio réellement corrompu décodé par Whisper/ffmpeg | Whisper absent ; simulé |
| Coupure réelle de connexion pendant COMMIT, `SIGKILL` du processus | non exécuté |
| Scénarios HTTP via ASGI | FastAPI et httpx absents |
