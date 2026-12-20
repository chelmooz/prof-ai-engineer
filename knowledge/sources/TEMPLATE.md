---
type: reference
format: markdown
sources:
  - uri: raw/mon-document-source.pdf
    author: Auteur du document original
status: stable
title: "Titre lisible du document"
---

# Titre du document

Prose du document. Chaque affirmation que le RAG pourra citer doit se
trouver **mot pour mot** dans ce corps : le Quality Gate vérifie les
citations verbatim (C1) et exige le format déclaré ci-dessus (C3).

## Règles du frontmatter

| Champ | Règle |
|---|---|
| `type` | non vide — règle de conformité principale d'OKF |
| `format` | **déclaration explicite**, vocabulaire fermé : `markdown` \| `text` \| `pdf` \| `docx` — absent = le Gate refuse les claims de ce document |
| `sources` | provenance traçable (uri du fichier brut dans `raw/`, auteur) |
| `status` | `stable` \| `draft` — signal de confiance, jamais une condition de validité |

- Le PDF brut va dans `knowledge/raw/` (jamais modifié, jamais versionné).
- Ce fichier (la version éditoriale OKF) vit dans `knowledge/sources/`.
- PostgreSQL n'est que l'index : Git local reste la vérité éditoriale.
