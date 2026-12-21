"""Guardrails for explicitly authorized, local PostgreSQL integration tests.

This module is intentionally separate from the application's normal database
connection path. It must never silently authorize a remote or shared server.

Limit: ``TEST_DATABASE_DISPOSABLE=1`` is an operator statement, not a proof.
``system_identifier`` identifies the cluster; it says nothing about whether that
cluster is disposable. The actual protections are the explicit opt-in, the
dedicated campaign database, and the name/OID/owner checks before any DROP.
"""

from __future__ import annotations

import ipaddress
import os
import re
from dataclasses import dataclass
from urllib.parse import parse_qsl, unquote, urlsplit, urlunsplit

_ALLOWED_HOSTS = {"localhost", "127.0.0.1", "::1"}
_TEST_DB_PATTERN = re.compile(
    r"(?:^|[._-])test(?:$|[._-])|(?:^|[._-])e2e(?:$|[._-])|"
    r"(?:^|[._-])bootstrap(?:$|[._-])|(?:^|[._-])heal(?:$|[._-])",
    re.IGNORECASE,
)
_SAFE_DB_IDENTIFIER = re.compile(r"^[a-zA-Z_][a-zA-Z0-9_]{0,62}$")


@dataclass(frozen=True)
class TestDatabaseTarget:
    url: str
    host: str
    database: str
    port: int | None


@dataclass(frozen=True)
class CampaignDatabaseOwnership:
    """In-process receipt bound to one exact database on one marked instance."""

    database_name: str
    database_oid: int
    owner: str
    identity: dict[str, str | int | bool | None]
    _token: object


_CAMPAIGN_OWNERSHIP_TOKEN = object()
# Seuls les reçus émis par ce processus, comparés par identité, autorisent un DROP.
_OWNED_DATABASES: dict[str, CampaignDatabaseOwnership] = {}


def validate_test_database_url(
    url: str | None,
    *,
    require_mutation_opt_in: bool = False,
) -> TestDatabaseTarget:
    """Validate the actual TEST_DATABASE_URL used by integration fixtures.

    Remote hosts and connection parameters capable of redirecting the
    connection are rejected. Mutating integration tests additionally require
    TEST_DATABASE_ALLOW_MUTATION=1 as an explicit operator opt-in.
    """
    if not url or not url.strip():
        raise ValueError("TEST_DATABASE_URL non définie")
    try:
        parsed = urlsplit(url.strip())
        host = (parsed.hostname or "").lower().rstrip(".")
        database = unquote(parsed.path[1:]) if parsed.path.startswith("/") else ""
        port = parsed.port
    except ValueError as exc:
        raise ValueError(f"TEST_DATABASE_URL malformée : {exc}") from exc

    if parsed.scheme not in {"postgres", "postgresql"}:
        raise ValueError("TEST_DATABASE_URL doit utiliser le schéma postgres/postgresql")
    if (
        not host or not parsed.username
        or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,62}", unquote(parsed.username))
        or not database or "/" in database
    ):
        raise ValueError("TEST_DATABASE_URL doit préciser hôte local, utilisateur et base non ambigus")
    if host not in _ALLOWED_HOSTS:
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            address = None
        if address is None or not address.is_loopback:
            raise ValueError(f"Hôte PostgreSQL non local refusé : {host}")
    if not _SAFE_DB_IDENTIFIER.fullmatch(database):
        raise ValueError("Nom de base PostgreSQL invalide")
    if not _TEST_DB_PATTERN.search(database):
        raise ValueError(f"Nom de base non reconnu comme base de test : {database}")

    forbidden_query_keys = {
        "host", "hostaddr", "service", "passfile", "options",
        "port", "user", "username", "database", "dbname",
    }
    query_keys = {key.lower() for key, _ in parse_qsl(parsed.query, keep_blank_values=True)}
    if forbidden_query_keys.intersection(query_keys):
        raise ValueError("Paramètre de redirection PostgreSQL interdit dans l'URL")
    if parsed.fragment:
        raise ValueError("Fragment URL interdit")
    if require_mutation_opt_in:
        if os.getenv("TEST_DATABASE_ALLOW_MUTATION") != "1":
            raise ValueError(
                "Opérations d'intégration mutantes interdites : définir explicitement "
                "TEST_DATABASE_ALLOW_MUTATION=1"
            )
        if os.getenv("TEST_DATABASE_DISPOSABLE") != "1":
            raise ValueError(
                "TEST_DATABASE_DISPOSABLE=1 requis : instance PostgreSQL jetable non attestée"
            )

    return TestDatabaseTarget(url=url.strip(), host=host, database=database, port=port)


async def inspect_database_identity(
    conn,
    *,
    expected_database: str,
    expected_port: int | None = None,
    require_vector: bool = False,
    require_system_identifier: bool = True,
) -> dict[str, str | int | bool | None]:
    """Verify PostgreSQL version, endpoint and an operator-provisioned instance marker.

    A PostgreSQL cluster system identifier is checked against an explicit
    operator-provided value. Unlike a custom GUC, it cannot be spoofed by
    issuing SET in the client session. A loopback address alone is not proof
    of disposability (SSH tunnels can appear local from the server side).
    """
    row = await conn.fetchrow(
        """
        SELECT current_database() AS database_name,
               current_user AS database_user,
               current_setting('server_version_num')::integer AS version_num,
               inet_server_addr()::text AS server_address,
               inet_server_port() AS server_port,
               pg_postmaster_start_time()::text AS server_started_at,
               EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'vector') AS vector_installed,
               (SELECT extversion FROM pg_extension WHERE extname = 'vector') AS vector_version,
               (SELECT system_identifier::text FROM pg_control_system()) AS system_identifier
        """
    )
    if row["database_name"] != expected_database:
        raise RuntimeError("Identité PostgreSQL refusée : base courante inattendue")
    version_num = int(row["version_num"])
    if version_num // 10000 != 16:
        raise RuntimeError(
            f"Version PostgreSQL non qualifiée : {version_num}; PostgreSQL 16 requis"
        )
    server_address = row["server_address"]
    server_port = row["server_port"]
    system_identifier = str(row["system_identifier"])
    expected_system_identifier = os.getenv("TEST_DATABASE_SYSTEM_IDENTIFIER")
    if require_system_identifier:
        if not expected_system_identifier:
            raise RuntimeError(
                "TEST_DATABASE_SYSTEM_IDENTIFIER absent : instance jetable non identifiée"
            )
        import hmac
        if not hmac.compare_digest(system_identifier, expected_system_identifier):
            raise RuntimeError("Identifiant de cluster PostgreSQL incorrect")
    if expected_port is not None and server_port is not None and int(server_port) != expected_port:
        # Docker may publish host_port -> container_port. In that case the
        # server-side port is validated only when explicitly configured.
        configured_server_port = os.getenv("TEST_DATABASE_SERVER_PORT")
        if not configured_server_port or int(server_port) != int(configured_server_port):
            raise RuntimeError("Port serveur inattendu (configurer TEST_DATABASE_SERVER_PORT pour Docker)")
    vector_installed = bool(row["vector_installed"])
    if require_vector and not vector_installed:
        raise RuntimeError("Extension pgvector absente de l'instance vérifiée")
    return {
        "database": str(row["database_name"]),
        "user": str(row["database_user"]),
        "version_num": version_num,
        "server_address": server_address,
        "server_port": int(server_port) if server_port is not None else None,
        "server_started_at": str(row["server_started_at"]),
        "vector_installed": vector_installed,
        "vector_version": row["vector_version"],
        "system_identifier": system_identifier,
    }


async def create_campaign_database(
    admin_url: str, database_name: str
) -> CampaignDatabaseOwnership:
    """Create a uniquely named campaign database and return ownership evidence."""
    if not _SAFE_DB_IDENTIFIER.fullmatch(database_name):
        raise ValueError("Identifiant de base de campagne invalide")
    if not re.search(r"_[0-9a-f]{12}$", database_name):
        raise ValueError("La base de campagne doit porter un suffixe UUID de 12 caractères")

    import asyncpg

    target = validate_test_database_url(admin_url, require_mutation_opt_in=True)
    conn = await asyncpg.connect(target.url)
    try:
        identity = await inspect_database_identity(
            conn,
            expected_database=target.database,
            expected_port=int(os.environ["TEST_DATABASE_SERVER_PORT"])
            if os.getenv("TEST_DATABASE_SERVER_PORT") else None,
        )
        exists = await conn.fetchval(
            "SELECT EXISTS (SELECT 1 FROM pg_database WHERE datname = $1)",
            database_name,
        )
        if exists:
            raise RuntimeError("Refus : la base de campagne existe déjà et n'appartient pas à ce test")
        await conn.execute(f'CREATE DATABASE "{database_name}"')
        created = await conn.fetchrow(
            "SELECT oid, pg_get_userbyid(datdba) AS owner "
            "FROM pg_database WHERE datname = $1",
            database_name,
        )
        if created is None:
            raise RuntimeError("Base de campagne non retrouvée après CREATE DATABASE")
        receipt = CampaignDatabaseOwnership(
            database_name=database_name,
            database_oid=int(created["oid"]),
            owner=str(created["owner"]),
            identity=identity,
            _token=_CAMPAIGN_OWNERSHIP_TOKEN,
        )
        _OWNED_DATABASES[database_name] = receipt
        return receipt
    finally:
        await conn.close()


async def drop_campaign_database(
    admin_url: str,
    database_name: str,
    ownership: CampaignDatabaseOwnership,
) -> None:
    """Drop only a database proven to have been created by this campaign."""
    if (
        not isinstance(ownership, CampaignDatabaseOwnership)
        or ownership._token is not _CAMPAIGN_OWNERSHIP_TOKEN
    ):
        raise RuntimeError("Refus de suppression : propriété de campagne non démontrée")
    if not _SAFE_DB_IDENTIFIER.fullmatch(database_name):
        raise ValueError("Identifiant de base de campagne invalide")
    if not re.search(r"_[0-9a-f]{12}$", database_name):
        raise ValueError("La base de campagne doit porter un suffixe UUID de 12 caractères")
    if ownership.database_name != database_name:
        raise RuntimeError(
            "Refus de suppression : le reçu appartient à une autre base de campagne"
        )
    if _OWNED_DATABASES.get(database_name) is not ownership:
        raise RuntimeError("Refus de suppression : propriété de campagne non démontrée")

    import asyncpg

    target = validate_test_database_url(admin_url, require_mutation_opt_in=True)
    conn = await asyncpg.connect(target.url)
    try:
        current_identity = await inspect_database_identity(
            conn,
            expected_database=target.database,
            expected_port=int(os.environ["TEST_DATABASE_SERVER_PORT"])
            if os.getenv("TEST_DATABASE_SERVER_PORT") else None,
        )
        original_identity = ownership.identity
        for key in (
            "database", "user", "version_num", "server_address", "server_port",
            "server_started_at", "vector_installed", "vector_version",
            "system_identifier",
        ):
            if current_identity.get(key) != original_identity.get(key):
                raise RuntimeError("Refus de suppression : identité du serveur différente")
        database_record = await conn.fetchrow(
            "SELECT oid, pg_get_userbyid(datdba) AS owner "
            "FROM pg_database WHERE datname = $1",
            database_name,
        )
        if database_record is None:
            raise RuntimeError("Refus de suppression : base de campagne introuvable")
        if int(database_record["oid"]) != ownership.database_oid:
            raise RuntimeError("Refus de suppression : OID de base différent du reçu")
        if database_record["owner"] != ownership.owner:
            raise RuntimeError("Refus de suppression : propriétaire de base inattendu")
        await conn.execute(f'DROP DATABASE "{database_name}" WITH (FORCE)')
        del _OWNED_DATABASES[database_name]
    finally:
        await conn.close()


def database_url_for_name(url: str, database_name: str) -> str:
    """Return the same local connection URL targeting a campaign database."""
    if not _SAFE_DB_IDENTIFIER.fullmatch(database_name):
        raise ValueError("Identifiant de base invalide")
    if not re.search(r"_[0-9a-f]{12}$", database_name):
        raise ValueError("La base cible doit porter un suffixe UUID de 12 caractères")
    parsed = urlsplit(url)
    return urlunsplit((parsed.scheme, parsed.netloc, f"/{database_name}", parsed.query, ""))
