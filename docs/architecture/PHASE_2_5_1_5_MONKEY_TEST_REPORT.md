# Phase 2.5.1.5 — Monkey Testing

Seed 2515, hors ligne, données synthétiques, bases de campagne jetables.

| Campagne | Volume | Résultat |
|---|---|---|
| Assainissement de requête | 2000 chaînes + 1 M caractères | PASS |
| Langue et seuil | 1000 | PASS |
| URL de base de test (aucun hôte distant accepté) | 3000 | PASS |
| Requêtes sur PostgreSQL réel, AND et OR | 600 | PASS |
| Liste hostile fixe N-01 (dont 20 000 mots), AND et OR | 40 | PASS |
| Embeddings invalides : rien n'est écrit | 7 | PASS |
| Pannes de base propagées | 3 | PASS |

Commande : `pytest tests/test_phase_2_5_1_5_monkey.py tests/test_integration.py -k "monkey or n01"`.

NOT RUN : upload multipart malformé aléatoire, arrêt du service pendant une opération.
