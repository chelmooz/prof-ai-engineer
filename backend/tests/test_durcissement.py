"""Durcissement de la frontière HTTP — six défauts confirmés par l'audit n°2.

Chaque classe correspond à un défaut mesuré sur le dépôt, et non à une bonne
pratique générique :

1. **413 au lieu de 400** — un fichier trop gros levait `ValueError`, que
   `main.py` convertissait en 400 (« mauvaise requête »). Le code correct est
   413 (« contenu trop volumineux ») : le client n'a pas mal écrit sa requête,
   il a envoyé trop de données.
2. **Rien n'arrête le corps avant l'endpoint** — Starlette tamponne tout le
   multipart (sur disque au-delà de 1 Mo) *avant* d'appeler `/documents/upload`.
   Le plafond de `save_file` protège le volume applicatif, pas `/tmp`.
3. **`MAX_UPLOAD_SIZE` invalide détecté trop tard** — la valeur n'était parsée
   qu'à l'usage : une faute de frappe dans `.env` donnait une 500 à chaque
   upload au lieu d'un échec au démarrage.
4. **Drain plus long que le délai d'arrêt Docker** — 10 s de drainage pour 10 s
   de `stop_grace_period` par défaut : le conteneur est tué avant la fin.
5. **Bornes manquantes** — `session_id` sans longueur maximale alors que la
   colonne est `VARCHAR(255)`, `conversation_id` non validé comme UUID alors
   que la colonne est `UUID`, `human_feedback` non borné, `/chat/history?limit=`
   sans plafond.
6. **`ruff` absent de la CI** alors que `pyproject.toml` le configure — dont une
   erreur réelle (F821) laissée passer.

Aucun test ne dépend d'une base réelle, d'un réseau ou de Docker.
"""
from __future__ import annotations

import subprocess
import sys
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

RACINE_DEPOT = Path(__file__).resolve().parents[2]


# ── 1. Le plafond déclaré (Content-Length) est refusé avant lecture ───────────


class TestPlafondDeclare:
    """`Content-Length` est une promesse du client : on la vérifie avant de lire."""

    @pytest.mark.parametrize(
        ("entete", "plafond", "attendu"),
        [
            ("2048", 1024, True),
            ("1024", 1024, False),   # égalité acceptée : le plafond est inclusif
            ("1", 1024, False),
            ("0", 1024, False),
            (None, 1024, False),     # pas d'en-tête : on ne peut pas pré-vérifier
            ("", 1024, False),
            ("abc", 1024, False),    # en-tête illisible : ne pas bloquer sur un doute
            ("-5", 1024, False),
            (" 2048 ", 1024, True),  # espaces tolérés
        ],
    )
    def test_depasse_le_plafond(self, entete, plafond, attendu):
        from api.http_limits import depasse_le_plafond

        assert depasse_le_plafond(entete, plafond) is attendu


class TestMiddlewareRefus413:
    """Un corps trop gros reçoit 413 **sans que l'endpoint soit appelé**."""

    def test_corps_trop_gros_refuse_avant_l_endpoint(self, tmp_path, monkeypatch):
        from api import main

        monkeypatch.setattr(main.settings, "MAX_UPLOAD_SIZE", "1K")
        processeur = _FauxProcesseur(tmp_path)
        client = _client(processeur)

        reponse = client.post(
            "/documents/upload",
            files={"file": ("gros.txt", b"x" * 4096, "text/plain")},
            headers=_entete_auth(),
        )

        assert reponse.status_code == 413
        assert processeur.appele is False, "l'endpoint ne doit jamais s'exécuter"

    def test_corps_sous_le_plafond_atteint_l_endpoint(self, tmp_path, monkeypatch):
        from api import main

        monkeypatch.setattr(main.settings, "MAX_UPLOAD_SIZE", "1M")
        processeur = _FauxProcesseur(tmp_path)
        client = _client(processeur)

        reponse = client.post(
            "/documents/upload",
            files={"file": ("petit.txt", b"x" * 10, "text/plain")},
            headers=_entete_auth(),
        )

        assert reponse.status_code == 200
        assert processeur.appele is True


# ── 2. Un fichier trop gros rend 413, pas 400 ─────────────────────────────────


class TestCodeHttpDuPlafond:
    """Le plafond est un 413. Une extension refusée reste un 400."""

    def test_depassement_du_plafond_rend_413(self, tmp_path, monkeypatch):
        from api import main

        # Le middleware lit `settings` (plafond large), le processeur a le sien
        # (petit) : on isole ainsi la conversion d'exception de l'endpoint.
        monkeypatch.setattr(main.settings, "MAX_UPLOAD_SIZE", "50M")
        processeur = _FauxProcesseur(tmp_path, plafond=1024)
        client = _client(processeur)

        reponse = client.post(
            "/documents/upload",
            files={"file": ("gros.txt", b"x" * 2048, "text/plain")},
            headers=_entete_auth(),
        )

        assert reponse.status_code == 413
        assert "trop volumineux" in reponse.json()["detail"]

    def test_extension_refusee_reste_400(self, tmp_path, monkeypatch):
        from api import main

        monkeypatch.setattr(main.settings, "MAX_UPLOAD_SIZE", "50M")
        client = _client(_FauxProcesseur(tmp_path, plafond=1024))

        reponse = client.post(
            "/documents/upload",
            files={"file": ("script.exe", b"x", "application/octet-stream")},
            headers=_entete_auth(),
        )

        assert reponse.status_code == 400
        assert "Extension non autorisée" in reponse.json()["detail"]

    def test_exception_dediee_herite_de_valueerror(self):
        """Les appelants existants qui attrapent `ValueError` continuent de marcher."""
        from api.document_processor import FichierTropVolumineuxError

        assert issubclass(FichierTropVolumineuxError, ValueError)


# ── 3. MAX_UPLOAD_SIZE est validé au démarrage ────────────────────────────────


class TestValidationDemarrage:
    """Une taille illisible doit casser le démarrage, pas chaque upload."""

    @pytest.mark.parametrize("invalide", ["abc", "", "50X", "-1M", "M"])
    def test_taille_invalide_refusee_a_la_construction(self, invalide):
        from api.config import Settings

        with pytest.raises(ValidationError):
            Settings(MAX_UPLOAD_SIZE=invalide)

    @pytest.mark.parametrize(
        ("texte", "attendu"),
        [("50M", 50 * 1024 * 1024), ("1K", 1024), ("1024", 1024), ("2G", 2 * 1024**3)],
    )
    def test_taille_valide_acceptee(self, texte, attendu):
        from api.config import Settings

        assert Settings(MAX_UPLOAD_SIZE=texte).max_upload_bytes == attendu


# ── 4. L'arrêt Docker laisse le temps au drainage ─────────────────────────────


class TestDelaiArret:
    """`stop_grace_period` doit dépasser le drainage, sinon Docker tue le processus."""

    def test_compose_declare_un_delai_d_arret(self):
        import yaml

        compose = yaml.safe_load(
            (RACINE_DEPOT / "deploy" / "docker-compose.yml").read_text(encoding="utf-8")
        )
        delai = compose["services"]["backend"].get("stop_grace_period")

        assert delai == "30s", "sans stop_grace_period, Docker tue après 10 s"

    def test_drain_plus_court_que_le_delai_d_arret(self):
        from api import main

        assert main._DRAIN_TIMEOUT_S < 30, (
            "le drainage doit finir avant que Docker n'envoie SIGKILL"
        )


# ── 5. Bornes manquantes à la frontière ───────────────────────────────────────


class TestBornesManquantes:
    """Chaque borne reprend la contrainte réelle de la colonne PostgreSQL."""

    def test_session_id_trop_long_refuse(self):
        from api.schemas import ChatRequest

        with pytest.raises(ValidationError):
            ChatRequest(query="q", session_id="s" * 256)

    def test_session_id_a_la_longueur_de_la_colonne_accepte(self):
        from api.schemas import ChatRequest

        assert len(ChatRequest(query="q", session_id="s" * 255).session_id) == 255

    def test_session_id_vide_refuse(self):
        """`VARCHAR(255) NOT NULL` : une session vide n'identifie rien."""
        from api.schemas import ChatRequest

        with pytest.raises(ValidationError):
            ChatRequest(query="q", session_id="")

    def test_conversation_id_non_uuid_refuse(self):
        from api.schemas import FeedbackRequest

        with pytest.raises(ValidationError):
            FeedbackRequest(conversation_id="pas-un-uuid")

    def test_conversation_id_uuid_accepte(self):
        from api.schemas import FeedbackRequest

        identifiant = str(uuid.uuid4())
        assert FeedbackRequest(conversation_id=identifiant).conversation_id == identifiant

    def test_human_feedback_trop_long_refuse(self):
        from api.schemas import FeedbackRequest

        with pytest.raises(ValidationError):
            FeedbackRequest(conversation_id=str(uuid.uuid4()), human_feedback="x" * 5001)

    def test_human_rating_hors_bornes_refuse(self):
        from api.schemas import FeedbackRequest

        for hors_bornes in (0, 6):
            with pytest.raises(ValidationError):
                FeedbackRequest(conversation_id=str(uuid.uuid4()), human_rating=hors_bornes)

    def test_history_limit_borne(self):
        client = _client(_FauxProcesseur(Path(".")))

        for hors_bornes in (0, -1, 501):
            reponse = client.get(
                f"/chat/history?limit={hors_bornes}", headers=_entete_auth()
            )
            assert reponse.status_code == 422, f"limit={hors_bornes} doit être refusé"


# ── 6. ruff fait partie de la CI, et ne trouve rien ───────────────────────────


class TestLintEnCI:
    """`pyproject.toml` configure ruff ; la CI doit l'exécuter."""

    def test_la_ci_lance_ruff(self):
        import yaml

        workflow = yaml.safe_load(
            (RACINE_DEPOT / ".github" / "workflows" / "ci-backend.yml").read_text(
                encoding="utf-8"
            )
        )
        commandes = [
            etape.get("run", "")
            for job in workflow["jobs"].values()
            for etape in job["steps"]
        ]

        assert any("ruff" in commande for commande in commandes), (
            "aucune étape ne lance ruff"
        )

    def test_ruff_ne_trouve_rien_dans_le_backend(self):
        ruff = subprocess.run(
            [sys.executable, "-m", "ruff", "--version"], capture_output=True, text=True
        )
        if ruff.returncode != 0:
            pytest.skip("ruff absent de cet interpréteur (installé par la CI)")

        resultat = subprocess.run(
            [sys.executable, "-m", "ruff", "check", "backend"],
            capture_output=True,
            text=True,
            cwd=RACINE_DEPOT,
        )

        assert resultat.returncode == 0, resultat.stdout + resultat.stderr


class TestAnnotationResolvable:
    """F821 : l'annotation `"LayaRouter"` n'était définie nulle part."""

    def test_get_type_hints_resout_laya_router(self):
        import typing

        from api.dependencies import get_laya_router

        typing.get_type_hints(get_laya_router)  # NameError si le nom est absent


# ── Outillage ─────────────────────────────────────────────────────────────────


class _FauxProcesseur:
    """Processeur réel pour `save_file`, extraction neutralisée.

    On garde la vraie logique de plafond : c'est elle qu'on éprouve.
    """

    def __init__(self, tmp_path: Path, plafond: int | None = None):
        from api.document_processor import DocumentProcessor

        self.appele = False
        self._reel = DocumentProcessor(upload_dir=str(tmp_path), max_upload_bytes=plafond)

    async def save_file(self, file, file_id: str) -> str:
        self.appele = True
        return await self._reel.save_file(file, file_id)

    async def process_document(self, chemin: str, nom: str) -> list:
        return [{"text": "contenu", "metadata": {}}]


class _FauxRag:
    async def index_chunks(self, chunks, file_id, filename) -> int:
        return len(chunks)


def _entete_auth() -> dict[str, str]:
    from api import main

    return {"Authorization": f"Bearer {main.settings.API_TOKEN}"}


def _client(processeur) -> TestClient:
    """Client sans `with` : le lifespan n'est pas exécuté, donc pas de vraie base."""
    from api import main

    main.app.dependency_overrides[main.get_doc_processor_dep] = lambda: processeur
    main.app.dependency_overrides[main.get_rag_engine_dep] = lambda: _FauxRag()
    return TestClient(main.app)
