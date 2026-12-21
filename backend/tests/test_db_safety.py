"""Tests du véritable garde-fou PostgreSQL utilisé par la fixture db_url()."""

from unittest.mock import AsyncMock

import pytest

from api.database_safety import (
    _CAMPAIGN_OWNERSHIP_TOKEN,
    CampaignDatabaseOwnership,
    create_campaign_database,
    database_url_for_name,
    drop_campaign_database,
    inspect_database_identity,
    validate_test_database_url,
)


class TestValidationUrlReelle:
    def test_url_absente_refusee(self):
        with pytest.raises(ValueError, match="TEST_DATABASE_URL"):
            validate_test_database_url(None)

    def test_url_vide_refusee(self):
        with pytest.raises(ValueError, match="TEST_DATABASE_URL"):
            validate_test_database_url("  ")

    @pytest.mark.parametrize("scheme", ["postgres", "postgresql"])
    def test_schemas_postgresql_acceptes(self, scheme):
        target = validate_test_database_url(
            f"{scheme}://tester:secret@localhost:5432/projet_test"
        )
        assert target.database == "projet_test"
        assert target.host == "localhost"

    @pytest.mark.parametrize("host", ["localhost", "127.0.0.1", "::1"])
    def test_hotes_loopback_acceptes(self, host):
        target = validate_test_database_url(
            f"postgresql://tester:secret@[{host}]:5432/test_projet"
            if ":" in host
            else f"postgresql://tester:secret@{host}:5432/test_projet"
        )
        assert target.host == host

    @pytest.mark.parametrize(
        "host",
        ["10.0.0.1", "192.168.1.20", "8.8.8.8", "postgres.internal", "db.example.com"],
    )
    def test_hotes_distants_refuses(self, host):
        with pytest.raises(ValueError, match="Hôte PostgreSQL non local"):
            validate_test_database_url(
                f"postgresql://tester:secret@{host}:5432/projet_test"
            )

    def test_nom_production_refuse(self):
        with pytest.raises(ValueError, match="base de test"):
            validate_test_database_url(
                "postgresql://tester:secret@localhost:5432/prof_ai_engineer"
            )

    def test_nom_developpement_refuse(self):
        with pytest.raises(ValueError, match="base de test"):
            validate_test_database_url(
                "postgresql://tester:secret@localhost:5432/prof_ai_engineer_v5"
            )

    def test_nom_test_accepte(self):
        assert validate_test_database_url(
            "postgresql://tester:secret@localhost:5432/projet_test"
        ).database == "projet_test"

    def test_nom_e2e_accepte(self):
        assert validate_test_database_url(
            "postgresql://tester:secret@localhost:5432/projet_e2e"
        ).database == "projet_e2e"

    def test_parametre_host_de_redirection_refuse(self):
        with pytest.raises(ValueError, match="redirection"):
            validate_test_database_url(
                "postgresql://tester:secret@localhost:5432/test_db?host=remote.example"
            )

    @pytest.mark.parametrize("parameter", ["port", "user", "database", "dbname"])
    def test_parametres_connexion_de_redirection_refuses(self, parameter):
        with pytest.raises(ValueError, match="redirection"):
            validate_test_database_url(
                f"postgresql://tester:secret@localhost:5432/test_db?{parameter}=other"
            )

    def test_userinfo_ambigu_refuse(self):
        with pytest.raises(ValueError, match="non ambigus"):
            validate_test_database_url(
                "postgresql://evil.com@localhost:5432/test_db"
            )

    def test_fragment_refuse(self):
        with pytest.raises(ValueError, match="Fragment"):
            validate_test_database_url(
                "postgresql://tester:secret@localhost:5432/test_db#remote"
            )

    def test_schema_non_postgresql_refuse(self):
        with pytest.raises(ValueError, match="schéma"):
            validate_test_database_url("mysql://tester:secret@localhost:3306/test_db")

    def test_identifiant_base_malforme_refuse(self):
        with pytest.raises(ValueError, match="Nom de base"):
            validate_test_database_url(
                "postgresql://tester:secret@localhost:5432/test-db;DROP"
            )

    def test_optin_mutation_exige(self, monkeypatch):
        monkeypatch.delenv("TEST_DATABASE_ALLOW_MUTATION", raising=False)
        with pytest.raises(ValueError, match="TEST_DATABASE_ALLOW_MUTATION"):
            validate_test_database_url(
                "postgresql://tester:secret@localhost:5432/test_db",
                require_mutation_opt_in=True,
            )

    def test_instance_jetable_exigee_pour_mutation(self, monkeypatch):
        monkeypatch.setenv("TEST_DATABASE_ALLOW_MUTATION", "1")
        monkeypatch.delenv("TEST_DATABASE_DISPOSABLE", raising=False)
        with pytest.raises(ValueError, match="TEST_DATABASE_DISPOSABLE"):
            validate_test_database_url(
                "postgresql://tester:secret@localhost:5432/test_db",
                require_mutation_opt_in=True,
            )

    def test_optin_mutation_explicite(self, monkeypatch):
        monkeypatch.setenv("TEST_DATABASE_ALLOW_MUTATION", "1")
        monkeypatch.setenv("TEST_DATABASE_DISPOSABLE", "1")
        target = validate_test_database_url(
            "postgresql://tester:secret@localhost:5432/test_db",
            require_mutation_opt_in=True,
        )
        assert target.database == "test_db"


class TestIdentiteInstance:
    @pytest.fixture(autouse=True)
    def _system_identifier(self, monkeypatch):
        monkeypatch.setenv("TEST_DATABASE_SYSTEM_IDENTIFIER", "1234567890123456789")

    @pytest.mark.asyncio
    async def test_identite_pg16_locale_acceptee(self):
        conn = AsyncMock()
        conn.fetchrow.return_value = {
            "database_name": "projet_test",
            "database_user": "tester",
            "version_num": 160004,
            "server_address": "127.0.0.1",
            "server_port": 5432,
            "server_started_at": "2026-12-21 10:00:00+00",
            "vector_installed": True,
            "vector_version": "0.8.1",
            "system_identifier": "1234567890123456789",
        }
        identity = await inspect_database_identity(
            conn, expected_database="projet_test", require_vector=True
        )
        assert identity["version_num"] == 160004
        assert identity["vector_installed"] is True

    @pytest.mark.asyncio
    async def test_mauvaise_base_refusee(self):
        conn = AsyncMock()
        conn.fetchrow.return_value = {
            "database_name": "production",
            "database_user": "tester",
            "version_num": 160004,
            "server_address": "127.0.0.1",
            "server_port": 5432,
            "server_started_at": "2026-12-21 10:00:00+00",
            "vector_installed": True,
            "vector_version": "0.8.1",
            "system_identifier": "1234567890123456789",
        }
        with pytest.raises(RuntimeError, match="base courante inattendue"):
            await inspect_database_identity(conn, expected_database="projet_test")

    @pytest.mark.asyncio
    async def test_version_postgresql_non_16_refusee(self):
        conn = AsyncMock()
        conn.fetchrow.return_value = {
            "database_name": "projet_test",
            "database_user": "tester",
            "version_num": 150008,
            "server_address": "127.0.0.1",
            "server_port": 5432,
            "server_started_at": "2026-12-21 10:00:00+00",
            "vector_installed": True,
            "vector_version": "0.8.1",
            "system_identifier": "1234567890123456789",
        }
        with pytest.raises(RuntimeError, match="PostgreSQL 16 requis"):
            await inspect_database_identity(conn, expected_database="projet_test")

    @pytest.mark.asyncio
    async def test_port_serveur_inattendu_refuse(self):
        conn = AsyncMock()
        conn.fetchrow.return_value = {
            "database_name": "projet_test",
            "database_user": "tester",
            "version_num": 160004,
            "server_address": "127.0.0.1",
            "server_port": 5433,
            "server_started_at": "2026-12-21 10:00:00+00",
            "vector_installed": True,
            "vector_version": "0.8.1",
            "system_identifier": "1234567890123456789",
        }
        with pytest.raises(RuntimeError, match="Port serveur inattendu"):
            await inspect_database_identity(
                conn, expected_database="projet_test", expected_port=5432
            )

    @pytest.mark.asyncio
    async def test_adresse_pont_docker_acceptee_avec_marqueur(self):
        conn = AsyncMock()
        conn.fetchrow.return_value = {
            "database_name": "projet_test",
            "database_user": "tester",
            "version_num": 160004,
            "server_address": "10.0.0.12",
            "server_port": 5432,
            "server_started_at": "2026-12-21 10:00:00+00",
            "vector_installed": True,
            "vector_version": "0.8.1",
            "system_identifier": "1234567890123456789",
        }
        identity = await inspect_database_identity(
            conn, expected_database="projet_test"
        )
        assert identity["server_address"] == "10.0.0.12"

    @pytest.mark.asyncio
    async def test_pgvector_exige_et_absent_refuse(self):
        conn = AsyncMock()
        conn.fetchrow.return_value = {
            "database_name": "projet_test",
            "database_user": "tester",
            "version_num": 160004,
            "server_address": "127.0.0.1",
            "server_port": 5432,
            "server_started_at": "2026-12-21 10:00:00+00",
            "vector_installed": False,
            "vector_version": None,
            "system_identifier": "1234567890123456789",
        }
        with pytest.raises(RuntimeError, match="pgvector absente"):
            await inspect_database_identity(
                conn, expected_database="projet_test", require_vector=True
            )


    @pytest.mark.asyncio
    async def test_identifiant_cluster_absent_refuse(self, monkeypatch):
        monkeypatch.delenv("TEST_DATABASE_SYSTEM_IDENTIFIER", raising=False)
        conn = AsyncMock()
        conn.fetchrow.return_value = {
            "database_name": "projet_test",
            "database_user": "tester",
            "version_num": 160004,
            "server_address": "127.0.0.1",
            "server_port": 5432,
            "server_started_at": "2026-12-21 10:00:00+00",
            "vector_installed": True,
            "vector_version": "0.8.1",
            "system_identifier": "1234567890123456789",
        }
        with pytest.raises(RuntimeError, match="SYSTEM_IDENTIFIER absent"):
            await inspect_database_identity(conn, expected_database="projet_test")

    @pytest.mark.asyncio
    async def test_identifiant_cluster_incorrect_refuse(self):
        conn = AsyncMock()
        conn.fetchrow.return_value = {
            "database_name": "projet_test",
            "database_user": "tester",
            "version_num": 160004,
            "server_address": "127.0.0.1",
            "server_port": 5432,
            "server_started_at": "2026-12-21 10:00:00+00",
            "vector_installed": True,
            "vector_version": "0.8.1",
            "system_identifier": "wrong-system-id",
        }
        with pytest.raises(RuntimeError, match="Identifiant de cluster"):
            await inspect_database_identity(conn, expected_database="projet_test")


class TestProprieteCampagne:
    def test_url_base_campagne_preserve_parametres(self):
        url = database_url_for_name(
            "postgresql://tester:secret@localhost:5432/test_base?sslmode=require",
            "projet_e2e_0123456789ab",
        )
        assert url.endswith("/projet_e2e_0123456789ab?sslmode=require")

    @pytest.mark.asyncio
    async def test_creation_refuse_nom_sans_suffixe_uuid(self):
        with pytest.raises(ValueError, match="suffixe UUID"):
            await create_campaign_database(
                "postgresql://tester:secret@localhost:5432/test_base",
                "projet_e2e",
            )

    @pytest.mark.asyncio
    async def test_suppression_refuse_sans_preuve_propriete(self):
        with pytest.raises(RuntimeError, match="propriété de campagne"):
            await drop_campaign_database(
                "postgresql://tester:secret@localhost:5432/test_base",
                "projet_e2e_0123456789ab",
                {"created": False},
            )



    @pytest.mark.asyncio
    async def test_recu_ne_peut_pas_supprimer_une_autre_base(self):
        receipt = CampaignDatabaseOwnership(
            database_name="camp_e2e_0123456789ab",
            database_oid=12345,
            owner="tester",
            identity={},
            _token=_CAMPAIGN_OWNERSHIP_TOKEN,
        )
        with pytest.raises(RuntimeError, match="autre base"):
            await drop_campaign_database(
                "postgresql://tester:secret@localhost:5432/admin_test",
                "prof_ai_engineer_abcdef123456",
                receipt,
            )
