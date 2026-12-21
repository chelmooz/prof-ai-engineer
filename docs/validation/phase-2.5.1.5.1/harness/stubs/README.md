# Banc de SUBSTITUTION (validation simulée)
Modules minimaux remplaçant des dépendances absentes de l'environnement du Worker.
Ne JAMAIS les placer sur le PYTHONPATH d'un environnement qui a les vraies dépendances.
Un résultat vert obtenu avec ce banc n'est PAS une validation avec la pile réelle.
  PYTHONPATH=<ce dossier> python3 -m pytest -p pytest_asyncio -q
