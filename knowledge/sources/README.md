# sources/ — construire SON corpus, hors du dépôt

**Ce répertoire ne contient volontairement aucun contenu.** Le dépôt livre
l'outil, pas la donnée : chacun apporte ses documents. Les sources vivent
sur votre machine, indexées dans **votre** PostgreSQL — jamais versionnées
ici (règle OKF v0.2 : `raw/` non versionné, `knowledge/` = votre vérité
éditoriale locale).

## Constituer son corpus (après installation)

1. **Préparer les documents** au format OKF : Markdown UTF-8 + frontmatter.
   Partir de [`TEMPLATE.md`](TEMPLATE.md). La règle qui compte : un document
   **sans** `format` déclaré (vocabulaire fermé `markdown|text|pdf|docx`)
   ne peut pas produire de réponse prouvée — le Quality Gate refuse
   (`claim_unproven`), c'est conçu ainsi.

2. **Indexer** — trois niveaux, guide complet dans
   [INSTALLATION.md §12](../../INSTALLATION.md) :
   - fichier unique : `POST /documents/upload` ;
   - répertoire entier : `POST /indexing/directory` ;
   - option avancée : pipeline [llmwiki](https://github.com/atomicstrata/llm-wiki-compiler)
     (compile des sources brutes en wiki sourcé, exporte en OKF).

3. **Constituer SON golden set** — par l'usage réel (recommandé) :
   chaque question posée via `/chat` renvoie un `conversation_id` ;
   noter la réponse via `POST /feedback` (`human_rating` 1-5, et
   `is_golden=true` pour les échanges exemplaires). Le golden set grandit
   avec l'usage, **localement**.
   Un générateur de questions LLM existe en option de bootstrap (une fois
   le serveur MCP livré, étape 5) : il propose, **l'humain valide**.

> État de ce répertoire : un corpus de test local (8 chapitres) a servi aux
> mesures G6. Il n'est PAS livré : un échantillon
> de 16 questions n'a pas valeur d'élément constitutif, seul le guide en a.
