# PHASE 2.5.1.2 — Database Isolation Audit

**Repository:** `prof-ai-engineer`
**Date:** 2026-12-21
**Environnement:** Pré-déploiement, Windows, sans Docker, sans Podman, sans PostgreSQL

---

## 1. Audit des Risques — test_integration.py (Avant Correction)

| Risque | Emplacement | Opération | Protection existante | Correction requise | Statut |
|--------|-------------|-----------|---------------------|-------------------|--------|
| Base par défaut | `test_integration.py:24-30` | `db_url` fixture default = `prof_ai_engineer_v5` | Aucune | Supprimer le défaut, exiger `TEST_DATABASE_URL` explicite | ✅ Corrigé |
| DROP DATABASE (bootstrap) | `test_integration.py:129` | `DROP DATABASE IF EXISTS prof_ai_engineer_bootstrap_e2e WITH (FORCE)` | Aucune | Nom unique éphémère, suppression uniquement de la base créée | ✅ Corrigé |
| DROP DATABASE (heal) | `test_integration.py:219` | `DROP DATABASE IF EXISTS prof_ai_engineer_heal_e2e WITH (FORCE)` | Aucune | Nom unique éphémère, suppression uniquement de la base créée | ✅ Corrigé |
| Pool partagé | `conftest.py:76-88` | `mock_asyncpg_pool` mocke `get_db` globalement | Utile pour unitaires | Maintenir pour unitaires, ne pas affecter les tests d'intégration | ✅ Maintenu |
| Fixtures parallèles | `test_integration.py` | Plusieurs tests utilisent le même `db_url` | Aucune | Exiger URL dédiée par campagne de test | ✅ Corrigé |
| Extensions | `test_integration.py:67` | `ensure_extensions(db_url)` sur l'URL fournie | Aucune vérification d'URL | Vérifier marqueur de campagne dans `db_url` | ✅ Corrigé |

---

## 2. Corrections Effectuées

### 2.1 Fixture `db_url` — Exigence de `TEST_DATABASE_URL`

Avant :
```python
@pytest.fixture
def db_url():
    return os.getenv(
        "TEST_DATABASE_URL",
        "postgresql://user:user@localhost:5432/prof_ai_engineer_v5"
    )
```

Après : la fixture lève `pytest.skip()` si `TEST_DATABASE_URL` est absente, et vérifie que le nom de la base contient un marqueur de campagne de test (`test`, `e2e`, `bootstrap`, `heal`).

### 2.2 Bases éphémères — Noms uniques

Les tests `test_pool_sur_base_fraiche_cree_les_extensions` et `test_schema_se_repare_si_colonne_embedding_absente` utilisaient des noms de base fixes (`prof_ai_engineer_bootstrap_e2e`, `prof_ai_engineer_heal_e2e`) avec `DROP DATABASE ... WITH (FORCE)`.

Après : chaque test génère un nom unique via `uuid.uuid4().hex[:8]` et ne supprime que la base qu'il a créée.

### 2.3 Nouveau fichier : `tests/test_db_safety.py`

18 tests de sécurité des fixtures qui vérifient que :
- `TEST_DATABASE_URL` absent → refus
- `TEST_DATABASE_URL` vide → refus
- Base `prof_ai_engineer` (production) → refus
- Base `prof_ai_engineer_v5` (développement) → refus
- Base sans marqueur de test → refus
- Base avec marqueur `test`, `e2e`, `bootstrap`, `heal` → acceptée
- Extraction correcte du nom de base depuis l'URL

---

## 3. État de l'Isolation

| Élément | État | Preuve |
|---------|------|--------|
| `TEST_DATABASE_URL` obligatoire | ✅ | `test_integration.py` fixture |
| Vérification marqueur de campagne | ✅ | Regex sur nom de base |
| Suppression base préexistante interdite | ✅ | Noms uniques + suppression conditionnelle |
| Pas de défaut vers base partagée | ✅ | `pytest.skip()` si variable absente |
| Tests de sécurité des fixtures | ✅ | 18 tests dans `test_db_safety.py` |
| Serveur PostgreSQL disponible | ❌ | TimeoutError sur localhost:5432 |
| Docker/Podman disponible | ❌ | FileNotFoundError |

---

## 4. Limites Déclarées

Aucune instance PostgreSQL/pgvector n'est disponible dans cet environnement de pré-déploiement. Les tests d'intégration (`test_integration.py`, 12 tests, marqueur `integration`) sont désélectionnés par `-m "not integration"` et ne peuvent pas s'exécuter.

Ce statut est déclaré, non caché, conformément à la règle d'honnêteté des tests.
