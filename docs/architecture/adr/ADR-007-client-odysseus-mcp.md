# ADR-007 — Client Odysseus via MCP (remplace React + nginx)

**Statut :** accepté (cible, implémentation au serveur MCP — gate G1+) · **Date :** 2026-10-09 · **Remplace :** la cible « Frontend React + Nginx :8080 » du master v1.4 §stack. · **Ne touche pas :** [ADR-003](ADR-003-network-host-gateway.md) (le réseau dédié prof-ai-engineer-llama reste).

## Contexte

Le master v1.4 cible un frontend React derrière Nginx :8080 — jamais
construit (gate G1+, « cible » dans tous les diagrammes). L'audit du
2026-10-09 compte cette absence parmi ses bloquants : aucun chemin étudiant
n'existe.

Décision utilisateur : le poste étudiant sera **[Odysseus](https://github.com/odysseus-dev/odysseus)**
(self-hosted AI workspace, 92,4k étoiles, AGPL-3.0, support **MCP natif**,
modèles locaux/API, Docker, port 7011) comme harnais client. Prof IA Engineer n'a
plus d'interface à construire : il expose ses capacités par MCP.

## Décision

1. **Aucun frontend custom.** Odysseus tourne côté client/étudiant et se
   branche à Prof IA Engineer via MCP. React et Nginx sortent du périmètre.

2. **Prof IA Engineer expose un serveur MCP** dont l'outil principal enveloppe
   `/chat` : question → réponse + sources + `confidence_level` du
   [Quality Gate](ADR-005-laya-gate-clarification.md). Un refus transmet
   `LAYA_REFUSAL_MESSAGE` — **jamais le texte brut non vérifié**.

3. **Le Gate reste souverain.** L'outil MCP est une transcription fidèle du
   verdict : aucun contournement, aucune régénération silencuse côté client
   (une réponse non prouvée n'est pas « une autre question »).

4. **`docker-compose.yml` se réduit** à backend + postgres (+ volume HF) ;
   nginx disparaît. `LLAMA_SERVER_URL` et le réseau dédié (ADR-003) sont
   inchangés.

5. **Sécurité** : `API_TOKEN` reste la porte du backend ; Odysseus porte le
   token dans sa configuration MCP. Aucun port de service exposé au-delà
   de ce que la doc Odysseus préconise (`AUTH_ENABLED=true`, pas d'exposition
   brute des ports modèles).

## Conséquences

- Le chantier « frontend » devient un petit serveur MCP (FastMCP ou
  équivalent) autour de l'API existante — bien plus petit qu'une UI React.
- Documents à aligner lors de l'implémentation : `README.md` (stack, Vue
  d'ensemble Mermaid : les nœuds React/Nginx deviennent « client MCP
  Odysseus »), `INSTALLATION.md` §10, et la table rôles/services.
- Odysseus (AGPL-3.0) est un composant **client** distinct : le backend
  Prof IA Engineer ne lien pas son code ; l'AGPL reste confinée au poste client.
- Le test E2E du chemin étudiant passe par l'outil MCP une fois celui-ci livré.
