# ADR-005 — Laya Quality Gate : haute déterministe, sémantique hors chemin actif

**Statut :** accepté · **Date :** 2026-10-08 · **Complète :** [ADR-004](ADR-004-laya-okf.md) (ne le remplace pas) · **Ne réécrit pas ADR-004.**

## Contexte

[ADR-004](ADR-004-laya-okf.md) §3 pose deux règles qui ne peuvent pas être lues
ensemble une fois le Quality Gate rendu déterministe :

1. « L'évaluation **sémantique** par modèle, si elle existe, intervient ensuite et
   **ne peut pas élever** le verdict au-dessus de ce qu'autorisent les contrôles
   déterministes. »
2. « **Règle fail-closed** : information manquante ⇒ jamais `high`. […] Si
   l'analyse sémantique est indisponible, **le plafond du verdict est abaissé**. »

Le contrat du Quality Gate définit `high` comme la preuve déterministe
`C1 ∧ C2 ∧ C3 ∧ C4` (citation dans le contexte, source traçable, format déclaré
vérifié, span verbatim) — **sans aucune évaluation sémantique**. Si l'absence
d'analyse sémantique abaissait le plafond, `high` serait inatteignable en
permanence : le palier disparaîtrait de l'artefact.

Le tension est donc terminologique : « ne peut pas élever » (une contrainte de
plafond) et « le plafond est abaissé » (une dégradation) ne produisent pas le
même résultat. C'est un point de vocabulaire, pas de conception : les deux règles
visent la même chose — un LLM ne décide pas de la qualité d'une affirmation.

## Décision

1. **En v1.4, l'évaluation sémantique est hors chemin actif.** Elle appartient à
   G6 (évaluation par lot, golden set). Le chemin actif est **100 %
   déterministe** : un seul passage de génération, aucun évaluateur, aucun
   RETRY.

2. **`high` est atteignable par la preuve déterministe C1–C4.** Aucune évaluation
   sémantique n'est requise pour l'atteindre, et son absence n'est pas une panne.

3. **L'absence d'évaluateur sémantique est normale en v1.4.** Elle n'est pas un
   échec de contrôle, ne déclenche pas C6, et n'abaisse pas le verdict. Un
   harness sémantique indisponible ne peut jamais transformer une réponse en
   refus.

4. **Une évaluation sémantique future ne pourra jamais promouvoir.** Elle ne
   dispose d'aucun pouvoir d'élévation : elle peut **abaisser** un verdict
   (fail-closed) et rien d'autre. Elle ne peut donc pas fabriquer un `high`, ni
   corriger un `proven` en `traced`.

5. **`confidence_level` est calculé par le Quality Gate**, jamais fourni par le
   modèle. Ce n'est pas une entrée, pas un paramètre, pas une donnée à valider :
   il n'existe aucune voie par laquelle une valeur extérieure entre dans le
   calcul. C'est un enum de chaînes `high | medium | low`, jamais un flottant
   (inchangé : maître §3 règle 4, ADR-004 §4). `low` implique toujours un refus.

6. **`reason` est un enum fermé.** Aucune chaîne libre ne porte la décision
   machine : la décision doit être comparable d'une exécution à l'autre.

7. **`status` et `stale_after` sont des métadonnées pesées, pas des conditions de
   validité** (conformément à `knowledge/AGENTS.md`). Ils n'entrent dans aucun
   contrôle du Gate et leur absence **ne peut pas empêcher `high`** : le corpus
   OKF étant vide, une règle qui les exigerait rendrait `high` inatteignable.

8. **Le Gate est une fonction pure.** Aucun E/S : ni base, ni HTTP, ni LLM, ni
   Ollama, ni llama.cpp, ni nouvelle passe de génération. Il est donc testable
   sans infrastructure — exigence qui a permis de livrer le cœur déterministe
   avant l'existence des contrats de retrieval.

9. **Le Gate mesure la provenance, pas la sûreté.** Un segment de contexte qui
   contient une injection documentaire et qui est cité verbatim est
   légitimement `proven` : la citation est bien là. La séparation
   données/instructions est une propriété du Context Builder, hors de ce
   périmètre.

## Portée et reports

- **Implémenté par ce contrat** : le cœur déterministe du Quality Gate
  (contrôles, statuts, règles de verdict, `confidence_level` calculée).
- **Reporté, car dépendant de contrats non construits** :
  - `chunk_id` dans le contexte (retrieval) ;
  - provenance éditoriale OKF `sources:` ;
  - `declared_format` / `format_verified`.
  Ces champs **ne sont pas inventés** : sans eux, C3 échoue en fail-closed et
  `high` reste inatteignable. C'est l'état correct tant que le contrat de
  provenance n'existe pas.
- **Reporté, décision distincte** : la migration du générateur vers une sortie
  structurée par schéma, puis le câblage du Gate dans le chemin actif `/chat`.
  Le générateur actuel produit du texte libre ; le Gate ne le modifie pas.
- **Hors périmètre** : l'évaluation sémantique (G6), l'évaluation par lot, le
  reranker, les extensions agentiques.

## Conséquences

- Le palier `high` a un sens en v1.4 : il signifie « chaque affirmation
  affichée est traçable jusqu'à une source vérifiable », pas « un modèle a jugé
  la réponse bonne ».
- Le Gate refuse plus souvent qu'un évaluateur sémantique ne le ferait. C'est le
  prix assumé d'un contrôle qui ne peut pas échouer silencieusement
  (ADR-004 §2), et la raison pour laquelle un Golden set mesurera le coût de ce
  refus (G6) au lieu d'un seuil de confiance inventé ici.
- Tant que le contrat de provenance n'est pas livré, le produit refuse les
  réponses `high`. Cette limitation est **visible dans les `checks` du verdict**,
  pas dissimulée par un repli tolérant.

## Relation à ADR-004

[ADR-004](ADR-004-laya-okf.md) n'est **ni réécrit ni annulé**. Ses décisions
(Laya juge unique en chemin actif, fail-closed, `confidence_level` en enum,
Judge et Devil's Advocate hors chemin actif, OKF v0.2 canonique) restent
valides. ADR-005 en clarifie **un seul** point : ce que « fail-closed » signifie
quand l'information manquante est l'évaluateur sémantique lui-même.