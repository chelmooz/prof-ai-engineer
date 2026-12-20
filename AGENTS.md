# AGENTS.md - Prof IA Engineer

Point d'entrée pour tout agent ou humain qui travaille sur ce dépôt.
**Avant d'agir, lire `docs/architecture/prof-ai-engineer-v1.4-master.md`.**

## Hiérarchie documentaire

Seul le premier niveau fait autorité. Un niveau inférieur qui contredit un
niveau supérieur est un défaut, pas une variante.

| Niveau | Emplacement | Autorité |
|---|---|---|
| **1 — Normatif** | `docs/architecture/prof-ai-engineer-v1.4-master.md` | Source de vérité |
| **1 — Décisions** | `docs/architecture/adr/ADR-*.md` | Justifie le maître, ne le remplace pas |
| 2 — Cadre de travail | `knowledge/AGENTS.md` | Règles du bundle de connaissance |
| 3 — Suivi | `docs/project/ROADMAP.md` | Phases et état mesuré. **Ne fait pas autorité.** |

## Règles qui ne se négocient pas

1. **Vulkan uniquement, jamais CUDA.** Mesa/RADV écrit ses shaders en mémoire
   exécutable : `MemoryDenyWriteExecute=true` dans un service systemd **casse**
   l'initialisation Vulkan. Ne jamais l'ajouter.
2. **Jamais `172.17.0.1`.** L'adresse du bridge `docker0` n'est pas garantie.
   Utiliser le réseau déclaré `prof-ai-engineer-llama` et la résolution `host-gateway`.
3. **Mesurer, ne pas seuiller.** Aucun seuil de débit, mémoire ou température ne
   conditionne une décision. `scripts/benchmark/fit_campaign.sh` rend un verdict
   par configuration et **n'encode aucun seuil**.
4. **`confidence_level` est un enum de chaînes**, jamais un flottant présenté
   comme probabilité.
5. **Jamais de provenance inventée.** Une citation doit exister dans le contexte
   fourni et pointer vers une source traçable.
6. **Caractérisation = lecture seule.** Le banc ne modifie ni TTM, ni kernel,
   ni voltage, ni CU, ni `/sys`, ni `/proc`.

## Ce qui n'est pas établi

Le matériel **n'a pas été qualifié**. Ne pas traiter comme acquis :

- le noyau 6.18 (Debian 13 livre 6.12) et Mesa ≥ 25.1 (peut exiger
  backports/experimental) — voir [ADR-001](docs/architecture/adr/ADR-001-debian13.md) ;
- les 40 CU — à qualifier, le dépôt amont du patch noyau ayant été archivé ;
- le budget mémoire réel : 12,44 Go sur 16 Go est une **hypothèse**, pas une
  mesure. Voir l'annexe A du maître.

## État mesuré

| Élément | État |
|---|---|
| Backend FastAPI (`backend/api/`) | **construit** — 10 routes, 551 tests passent |
| Quality Gate C1–C6 (`laya/gate.py`) | **construit** — pur, sans E/S |
| Ingestion + plafond d'upload | **construit** |
| Lint (`ruff`) en CI | **construit** — 0 erreur |
| `docker compose up` | **jamais exécuté** — Docker absent de l'environnement de développement |
| Serveur MCP `prof_ai_engineer` | **absent** |
| `llama-server` Vulkan | **cible** — non compilé, non mesuré |
| Corpus | **vide** — `knowledge/` ne contient que les règles et le gabarit OKF |

Les commandes de test s'exécutent **depuis `backend/`** : le `pyproject.toml` qui
définit `asyncio_mode = "auto"` y est lu à cet emplacement.

## Ce qui reste à faire

Voir [`docs/project/ROADMAP.md`](docs/project/ROADMAP.md) : phases C (MCP),
D (comportement), E (purge legacy), F (doctrine), H (corpus).