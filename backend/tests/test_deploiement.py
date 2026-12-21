"""Cohérence des fichiers de déploiement — le `.env` livré doit fonctionner tel quel.

Défaut mesuré (audit n°3, N-1) : `.env.example` annonçait `password` dans
`DATABASE_URL` et `changeme_secure_password` dans `POSTGRES_PASSWORD`. Copier le
fichier ne donnait donc pas une base accessible mais une base **fermée** : le
backend se serait authentifié avec un mot de passe que PostgreSQL n'a jamais
créé. L'échec survenait après le `cp`, sans message utile.

Les tests comparent les fichiers entre eux, jamais à une valeur littérale :
changer le placeholder reste possible, le désaligner ne l'est plus.
"""
from __future__ import annotations

from pathlib import Path
from urllib.parse import urlsplit

import pytest
import yaml

RACINE_DEPOT = Path(__file__).resolve().parents[2]
ENV_EXEMPLE = RACINE_DEPOT / ".env.example"
COMPOSE = RACINE_DEPOT / "deploy" / "docker-compose.yml"


def _lire_env_exemple() -> dict[str, str]:
    """Analyse `.env.example` en texte : jamais de `source` d'un fichier non fiable."""
    valeurs: dict[str, str] = {}
    for brute in ENV_EXEMPLE.read_text(encoding="utf-8").splitlines():
        ligne = brute.strip()
        if not ligne or ligne.startswith("#") or "=" not in ligne:
            continue
        cle, _, valeur = ligne.partition("=")
        valeurs[cle.strip()] = valeur.strip().strip('"')
    return valeurs


@pytest.fixture(scope="module")
def env_exemple() -> dict[str, str]:
    return _lire_env_exemple()


@pytest.fixture(scope="module")
def compose() -> dict:
    return yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))


class TestEnvExempleCoherent:
    """`DATABASE_URL` doit désigner la base que le conteneur crée réellement."""

    def test_mot_de_passe_identique_a_postgres_password(self, env_exemple):
        url = urlsplit(env_exemple["DATABASE_URL"])

        assert url.password == env_exemple["POSTGRES_PASSWORD"], (
            "DATABASE_URL et POSTGRES_PASSWORD divergent : le backend "
            "s'authentifierait avec un mot de passe que PostgreSQL n'a pas créé"
        )

    def test_utilisateur_identique_a_postgres_user(self, env_exemple):
        url = urlsplit(env_exemple["DATABASE_URL"])

        assert url.username == env_exemple["POSTGRES_USER"]

    def test_base_identique_a_postgres_db(self, env_exemple):
        url = urlsplit(env_exemple["DATABASE_URL"])

        assert url.path.lstrip("/") == env_exemple["POSTGRES_DB"]


class TestEnvExempleAligneSurLeCompose:
    """`environment` écrase `env_file` : les deux doivent concorder."""

    def test_utilisateur_du_service_postgres(self, env_exemple, compose):
        environnement = compose["services"]["postgres"]["environment"]

        assert environnement["POSTGRES_USER"] == env_exemple["POSTGRES_USER"]

    def test_base_du_service_postgres(self, env_exemple, compose):
        environnement = compose["services"]["postgres"]["environment"]

        assert environnement["POSTGRES_DB"] == env_exemple["POSTGRES_DB"]

    def test_hote_resolvable_depuis_le_backend(self, env_exemple, compose):
        """Le nom d'hôte doit être un service du compose, pas un nom d'hôte public."""
        url = urlsplit(env_exemple["DATABASE_URL"])

        assert url.hostname in compose["services"], (
            f"{url.hostname!r} n'est pas un service du compose : "
            "aucun conteneur ne peut le résoudre"
        )


class TestSchemaSansInitDb:
    """`database.py` crée le schéma : un script SQL d'init serait une seconde source.

    L'audit n°3 a montré que `deploy/init-db.sh` ne pouvait pas fonctionner
    (`psql -U postgres` alors que l'image ne crée que `POSTGRES_USER`, puis
    `CREATE ROLE user` où `user` est un mot réservé). Il n'apportait en plus que
    `pg_trgm`, dont le backend ne fait aucun usage : le supprimer ne retire
    aucune capacité et élimine le premier point de rupture du démarrage.
    """

    def test_le_script_n_existe_plus(self):
        assert not (RACINE_DEPOT / "deploy" / "init-db.sh").exists(), (
            "le script d'init doit rester supprimé : `database.py` est la seule "
            "source du schéma"
        )

    def test_le_compose_ne_monte_aucun_script_d_init(self, compose):
        volumes = compose["services"]["postgres"].get("volumes", [])

        assert not any("initdb.d" in str(volume) for volume in volumes), (
            "un montage dans /docker-entrypoint-initdb.d réintroduit un second "
            "créateur de schéma"
        )


class TestTokensNeutralisesParLeCompose:
    """`environment` écrase `env_file` : une interpolation vide efface le secret.

    Défaut mesuré (audit n°3, point 3) : le compose déclarait
    `API_TOKEN: ${API_TOKEN}`. L'interpolation se résout dans `deploy/.env` (ou
    l'environnement du shell), pas dans `../.env` chargé par `env_file` — le
    fichier est un frère du compose, hors du répertoire projet. Variable
    absente → `${API_TOKEN}` vaut la chaîne vide → **écrase** le token lu par
    `env_file`. `_validate_api_token` acceptait ensuite n'importe quelle chaîne
    non vide, sans refuser les placeholders `changeme_*`.
    """

    def test_api_token_n_est_pas_declare_en_clair(self, compose):
        environnement = compose["services"]["backend"].get("environment", {})

        assert "API_TOKEN" not in environnement, (
            "env_file fournit déjà API_TOKEN : le redéclarer en `environment` "
            "l'écrase par une interpolation vide"
        )

    def test_api_token_source_n_est_pas_declare_en_clair(self, compose):
        environnement = compose["services"]["backend"].get("environment", {})

        assert "API_TOKEN_SOURCE" not in environnement

    def test_le_backend_charge_bien_le_env_racine(self, compose):
        fichiers = compose["services"]["backend"].get("env_file", [])
        if isinstance(fichiers, str):
            fichiers = [fichiers]

        assert any(str(f).endswith("../.env") for f in fichiers), (
            "le service doit charger le ../.env qui porte DATABASE_URL et les tokens"
        )


class TestPlaceholdersRefuses:
    """Un secret laissé à `changeme_*` doit casser au démarrage, pas passer."""

    @pytest.mark.parametrize(
        "placeholder",
        [
            "changeme_generate_with_openssl_rand_hex_32",
            "changeme_secure_password",
            "changeme_",
            "changeme",
        ],
    )
    def test_api_token_placeholder_refuse(self, placeholder):
        from api.validators import _validate_api_token

        with pytest.raises(ValueError, match="changeme"):
            _validate_api_token(
                type("s", (), {"API_TOKEN": placeholder, "API_TOKEN_SOURCE": "x"})()
            )

    @pytest.mark.parametrize("placeholder", ["changeme_generate_with_openssl_rand_hex_32"])
    def test_api_token_source_placeholder_refuse(self, placeholder):
        from api.validators import _validate_token_source

        with pytest.raises(ValueError, match="changeme"):
            _validate_token_source(
                type("s", (), {"API_TOKEN_SOURCE": placeholder})()
            )

    def test_token_aleatoire_accepte(self):
        from api.validators import _validate_api_token

        cible = type("s", (), {"API_TOKEN": "a3f9" * 8, "API_TOKEN_SOURCE": "x"})()
        _validate_api_token(cible)

        assert cible.API_TOKEN == "a3f9" * 8


class TestProprietaireUnique:
    """Une seule ressource, un seul propriétaire — sinon le démarrage se dispute.

    Défaut mesuré (audit n°3, P0) : `install.sh` créait PostgreSQL avec
    `docker run` (utilisateur `prof_ai_engineer`, port publié) **et** le compose
    déclarait le même conteneur (utilisateur `user`, aucun port). Les deux
    revendiquaient le même nom de conteneur et le même volume : le second
    démarrage échouait, et le volume restait initialisé avec l'autre identité.
    """

    def test_install_sh_ne_cree_pas_postgres(self):
        script = (RACINE_DEPOT / "install.sh").read_text(encoding="utf-8")

        assert "docker run" not in script, (
            "PostgreSQL appartient au compose : `docker run` dans install.sh "
            "recrée un second propriétaire du même conteneur"
        )

    def test_install_sh_ne_declare_pas_d_utilisateur_postgres(self):
        script = (RACINE_DEPOT / "install.sh").read_text(encoding="utf-8")

        assert "PG_USER=" not in script, (
            "l'utilisateur PostgreSQL est défini une seule fois, dans `.env`"
        )

    def test_le_reseau_llama_appartient_a_install_sh(self, compose):
        """`install.sh` crée le réseau pour systemd ; le compose le consomme."""
        reseau = compose["networks"]["prof-ai-engineer-llama"]

        assert reseau.get("external") is True, (
            "le réseau est créé par install.sh (systemd en dépend) : le compose "
            "doit le déclarer `external: true` au lieu de le recréer"
        )


class TestTokenizerLocal:
    """Le chunking doit fonctionner sans Internet (A4, réseau privé)."""

    def test_le_tokenizer_est_monte_dans_le_backend(self, compose):
        volumes = compose["services"]["backend"].get("volumes", [])
        montages = [str(v) for v in volumes]

        assert any("/app/tokenizer/bge-m3" in m for m in montages), (
            "sans montage, `get_bge_m3_tokenizer()` retombe sur HuggingFace "
            "et exige un accès Internet au premier démarrage"
        )

    def test_le_chemin_monte_correspond_a_la_configuration(self, compose):
        from api.config import Settings

        volumes = compose["services"]["backend"].get("volumes", [])
        chemin = Settings(MAX_UPLOAD_SIZE="1K").BGE_M3_TOKENIZER_PATH

        assert any(chemin in str(v) for v in volumes), (
            f"le montage doit pointer vers {chemin} (BGE_M3_TOKENIZER_PATH)"
        )

    def test_le_tokenizer_est_en_lecture_seule(self, compose):
        volumes = compose["services"]["backend"].get("volumes", [])
        montage = next(v for v in volumes if "/app/tokenizer/bge-m3" in str(v))

        assert str(montage).endswith(":ro"), (
            "le tokenizer est une donnée d'entrée : montage en lecture seule"
        )


class TestDocumentationApiProtegee:
    """`/docs` ouvert sans token expose tout le contrat en production."""

    def test_swagger_desactive_hors_debug(self):
        from api import main

        assert main.app.docs_url is None
        assert main.app.redoc_url is None
        assert main.app.openapi_url is None

    def test_docs_absente_des_chemins_publics(self):
        from api import main

        assert "/docs" not in main.PUBLIC_PATHS
        assert "/redoc" not in main.PUBLIC_PATHS
        assert "/openapi.json" not in main.PUBLIC_PATHS

    def test_health_reste_public(self):
        """Le HEALTHCHECK Docker ne porte pas de token : /health doit rester ouvert."""
        from api import main

        assert "/health" in main.PUBLIC_PATHS


class TestUnitsLlamaCompletes:
    """Le backend appelle trois ports ; une seule unité n'en sert qu'un."""

    def test_trois_unites_pour_trois_ports(self):
        units = sorted(p.name for p in (RACINE_DEPOT / "deploy" / "systemd").glob("*.service"))

        assert len(units) == 3, f"attendu 3 units (8081/8082/8083), trouvé {units}"

    def test_chaque_port_du_backend_a_son_unite(self):
        from api.config import Settings

        settings = Settings(MAX_UPLOAD_SIZE="1K")
        ports = {
            settings.LLAMA_SERVER_URL.rsplit(":", 1)[-1],
            settings.LLAMA_EMBEDDINGS_URL.rsplit(":", 1)[-1],
            settings.LLAMA_RERANKER_URL.rsplit(":", 1)[-1],
        }
        textes = " ".join(
            p.read_text(encoding="utf-8")
            for p in (RACINE_DEPOT / "deploy" / "systemd").glob("*.service")
        )

        for port in sorted(ports):
            assert f"LLAMA_PORT={port}" in textes, f"aucune unité ne sert le port {port}"

