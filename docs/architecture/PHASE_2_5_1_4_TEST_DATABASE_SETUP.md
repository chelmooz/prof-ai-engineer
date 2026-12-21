# Phase 2.5.1.4 — Instance PostgreSQL de test isolée

## Principe

Les tests d'intégration n'écrivent plus dans la base fournie par
`TEST_DATABASE_URL`. Cette URL désigne uniquement une base d'administration
jetable. Chaque test utilisant la fixture `pool` crée sa propre base de campagne,
avec suffixe UUID, reçu de propriété (nom + OID + rôle + identité du cluster),
puis supprime exclusivement cette base.

Les mutations exigent simultanément :

- `TEST_DATABASE_ALLOW_MUTATION=1` ;
- `TEST_DATABASE_DISPOSABLE=1` ;
- une URL locale dont le nom contient un marqueur de test ;
- `TEST_DATABASE_SYSTEM_IDENTIFIER` égal à l'identifiant réel retourné par
  `pg_control_system()` ;
- PostgreSQL 16 ;
- un rôle autorisé à créer et supprimer des bases.

Le contrôle `pg_control_system()` exige un rôle PostgreSQL suffisamment
privilégié (le rôle `postgres` de l'image officielle de test convient).
L'identifiant de cluster est plus fort qu'un GUC de session : le client ne peut
pas le falsifier par un simple `SET`.

## Exécution recommandée avec Docker

Depuis `backend/` :

```bash
./scripts/run_isolated_pgvector_tests.sh
```

Le script :

1. crée un conteneur PostgreSQL 16 + pgvector avec un nom unique ;
2. ne publie le port que sur `127.0.0.1` ;
3. crée une base d'administration `prof_ai_test_admin` ;
4. lit l'identifiant du cluster depuis PostgreSQL ;
5. exécute les 13 tests d'intégration ;
6. supprime uniquement le conteneur créé par cette invocation.

Il n'utilise aucun volume persistant. Il ne supprime aucune base ou aucun
conteneur préexistant. Il nécessite Docker, Python, les dépendances du projet
et l'image `pgvector/pgvector:pg16` (téléchargée si absente).

Le test E2E HTTP reste ignoré tant qu'un serveur API de test n'est pas démarré
sur loopback et explicitement configuré pour une base de campagne.

## E2E HTTP

Pour autoriser ce test, le processus serveur ET le processus pytest doivent
être configurés explicitement :

- `TEST_API_ALLOW_MUTATION=1` ;
- `TEST_DATABASE_ALLOW_MUTATION=1` ;
- `TEST_DATABASE_DISPOSABLE=1` ;
- `TEST_DATABASE_SYSTEM_IDENTIFIER` ;
- `DATABASE_URL` côté serveur pointant vers une base dédiée avec suffixe UUID ;
- `TEST_API_DATABASE_CAMPAIGN` côté pytest égal au nom exact de cette base ;
- `TEST_API_BASE_URL` limité à `localhost`, `127.0.0.1` ou `::1`.

En mode E2E, le lifespan du serveur valide `DATABASE_URL`, PostgreSQL 16 et
l'identifiant du cluster AVANT `init_db()`. Le endpoint `/health` expose alors
`X-Test-Database-Campaign`; le test refuse d'envoyer un upload si cet en-tête
ne correspond pas au nom attendu.

Ne pas utiliser ce mode avec une base partagée, de développement ou de
production.

## Limites

L'identifiant de cluster identifie le cluster ; l'attestation
`TEST_DATABASE_DISPOSABLE=1` exprime l'intention explicite de l'opérateur.
Le script Docker ci-dessus apporte la preuve opérationnelle la plus forte :
le processus crée et possède le conteneur éphémère, puis le détruit à la fin.
