"""Garde-fous d'entrée et d'arrêt — contrat de robustesse v1.5.

Quatre défauts mesurés dans l'audit du 2026-12-20, chacun avec son test :

1. `ChatRequest` n'avait AUCUNE contrainte : une requête vide partait jusqu'au
   retrieval, un `top_k` négatif jusqu'au `LIMIT` SQL, un `threshold` hors
   [0, 1] jusqu'au calcul cosinus.
2. `main.py` utilisait `request.threshold or settings.RAG_THRESHOLD` : un client
   qui demande explicitement `0.0` (tout accepter) se voyait imposer 0,72.
3. Les tâches d'arrière-plan (`_bg_tasks`) n'étaient jamais attendues à l'arrêt :
   un `SIGTERM` pendant une persistance perdait la conversation en silence.
4. `save_file` bouclait par blocs de 8 Mo sans jamais comparer le cumul à un
   plafond : `MAX_UPLOAD_SIZE` figurait dans `.env.example` mais n'était lu par
   personne, et un fichier trop gros remplissait le disque.

Aucun de ces tests ne dépend d'une base réelle ni d'un réseau.
"""
from __future__ import annotations

import asyncio
import io

import pytest
from pydantic import ValidationError

from api.schemas import ChatRequest

# ── 1. Contrat d'entrée : ChatRequest ─────────────────────────────────────────


class TestContratChatRequest:
    """`ChatRequest` refuse ce qui n'a pas de sens métier, à la frontière."""

    def test_query_vide_refusee(self):
        with pytest.raises(ValidationError):
            ChatRequest(query="")

    def test_query_blanche_refusee(self):
        """`"   "` n'est pas une question : le strip précède la longueur."""
        with pytest.raises(ValidationError):
            ChatRequest(query="   ")

    def test_query_trop_longue_refusee(self):
        with pytest.raises(ValidationError):
            ChatRequest(query="a" * 4001)

    def test_query_normale_acceptee(self):
        assert ChatRequest(query="Que fait le pare-feu ?").query == "Que fait le pare-feu ?"

    def test_query_est_stripee(self):
        assert ChatRequest(query="  question  ").query == "question"

    def test_top_k_zero_refuse(self):
        """`LIMIT 0` ne renvoie rien : ce n'est pas une requête, c'est un vide."""
        with pytest.raises(ValidationError):
            ChatRequest(query="q", top_k=0)

    def test_top_k_negatif_refuse(self):
        with pytest.raises(ValidationError):
            ChatRequest(query="q", top_k=-1)

    def test_top_k_trop_grand_refuse(self):
        """Au-delà de 50, on ne retrieve plus : on noie le contexte du 7B."""
        with pytest.raises(ValidationError):
            ChatRequest(query="q", top_k=51)

    def test_top_k_borne_accepte(self):
        assert ChatRequest(query="q", top_k=1).top_k == 1
        assert ChatRequest(query="q", top_k=50).top_k == 50

    def test_threshold_hors_bornes_refuse(self):
        """Un cosinus vit dans [-1, 1] ; un seuil hors de là ne peut rien filtrer."""
        for hors_bornes in (-0.1, 1.1):
            with pytest.raises(ValidationError):
                ChatRequest(query="q", threshold=hors_bornes)

    def test_threshold_borne_accepte(self):
        assert ChatRequest(query="q", threshold=0.0).threshold == 0.0
        assert ChatRequest(query="q", threshold=1.0).threshold == 1.0

    def test_absence_de_valeur_reste_permissive(self):
        """Non fourni = défaut du serveur, pas une contrainte."""
        requete = ChatRequest(query="q")
        assert requete.top_k is None
        assert requete.threshold is None


# ── 2. Les valeurs explicites du client ne sont pas écrasées ──────────────────


class _RagEnregistreur:
    """Faux moteur RAG : enregistre les paramètres de retrieval reçus."""

    def __init__(self):
        self.recu: dict | None = None

    async def retrieve(self, query, top_k=5, threshold=0.72):
        self.recu = {"query": query, "top_k": top_k, "threshold": threshold}
        return []

    async def generate_claims(self, query, context=None):
        from api.schemas import LayaPayload

        return LayaPayload(declined=True, claims=[])


class TestValeursExplicitesRespectees:
    """`or` confond `0.0` et `None` : les deux n'ont pas le même sens."""

    async def test_threshold_zero_est_honore(self):
        from api.config import get_settings
        from api.main import chat

        rag = _RagEnregistreur()
        await chat(ChatRequest(query="q", threshold=0.0), rag, None)

        assert rag.recu["threshold"] == 0.0
        assert rag.recu["threshold"] != get_settings().RAG_THRESHOLD

    async def test_top_k_explicite_est_honore(self):
        from api.main import chat

        rag = _RagEnregistreur()
        await chat(ChatRequest(query="q", top_k=1), rag, None)

        assert rag.recu["top_k"] == 1

    async def test_absence_de_valeur_prend_le_defaut_serveur(self):
        from api.config import get_settings
        from api.main import chat

        settings = get_settings()
        rag = _RagEnregistreur()
        await chat(ChatRequest(query="q"), rag, None)

        assert rag.recu["top_k"] == settings.RAG_TOP_K
        assert rag.recu["threshold"] == settings.RAG_THRESHOLD


# ── 3. Drainage des tâches d'arrière-plan à l'arrêt ───────────────────────────


class TestDrainageArret:
    """Un arrêt ne doit pas couper une persistance en cours."""

    async def test_attend_la_tache_en_cours(self):
        from api import main

        termine = asyncio.Event()

        async def travail():
            await asyncio.sleep(0.01)
            termine.set()

        main._track_bg(asyncio.create_task(travail()))
        await main._drain_bg_tasks(timeout=5.0)

        assert termine.is_set(), "la tâche doit être attendue, pas abandonnée"

    async def test_lifespan_draine_avant_de_fermer_la_base(self):
        """L'ordre compte : fermer le pool sous une tâche active la fait échouer."""
        from api import main

        ordre: list[str] = []

        async def init_db():
            ordre.append("init")

        async def close_db():
            ordre.append("close_db")

        class _Rag:
            async def initialize(self):
                ordre.append("rag_init")

            async def close(self):
                ordre.append("rag_close")

        async def persistance():
            await asyncio.sleep(0.01)
            ordre.append("persistee")

        main._track_bg(asyncio.create_task(persistance()))

        monkey = pytest.MonkeyPatch()
        monkey.setattr(main, "init_db", init_db)
        monkey.setattr(main, "close_db", close_db)
        monkey.setattr(main, "get_rag_engine_dep", lambda: _Rag())
        try:
            async with main.lifespan(main.app):
                pass
        finally:
            monkey.undo()

        assert "persistee" in ordre, "la persistance doit aboutir avant la fermeture"
        assert ordre.index("persistee") < ordre.index("close_db")

    async def test_tache_recalcitrante_annulee_apres_delai(self):
        """Un arrêt borné : on n'attend pas indéfiniment une tâche bloquée."""
        from api import main

        annulee = asyncio.Event()

        async def sans_fin():
            try:
                await asyncio.sleep(60)
            except asyncio.CancelledError:
                annulee.set()
                raise

        main._track_bg(asyncio.create_task(sans_fin()))
        await main._drain_bg_tasks(timeout=0.05)

        assert annulee.is_set(), "une tâche bloquée doit être annulée, pas attendue"

    async def test_aucune_tache_ne_bloque_pas_l_arret(self):
        from api import main

        await main._drain_bg_tasks(timeout=0.05)  # ne doit pas lever


# ── 4. Plafond réel de l'upload ───────────────────────────────────────────────


class _FauxUpload:
    """Reproduit l'interface lue par `save_file` : `filename` + `read(n)`."""

    def __init__(self, filename: str, contenu: bytes):
        self.filename = filename
        self._flux = io.BytesIO(contenu)

    async def read(self, taille: int) -> bytes:
        return self._flux.read(taille)


def _processeur(tmp_path, plafond: int):
    from api.document_processor import DocumentProcessor

    return DocumentProcessor(upload_dir=str(tmp_path), max_upload_bytes=plafond)


class TestPlafondUpload:
    """`MAX_UPLOAD_SIZE` doit exister dans `Settings` ET être appliqué."""

    async def test_fichier_sous_le_plafond_accepte(self, tmp_path):
        proc = _processeur(tmp_path, plafond=1024)

        chemin = await proc.save_file(_FauxUpload("petit.txt", b"x" * 100), "id-1")

        assert (tmp_path / "id-1.txt").exists()
        assert chemin.endswith("id-1.txt")

    async def test_fichier_au_dela_du_plafond_refuse(self, tmp_path):
        proc = _processeur(tmp_path, plafond=1024)

        with pytest.raises(ValueError, match="trop volumineux"):
            await proc.save_file(_FauxUpload("gros.txt", b"x" * 2048), "id-2")

    async def test_fichier_refuse_ne_laisse_aucun_residu(self, tmp_path):
        """Le refus doit nettoyer : sinon le disque se remplit quand même."""
        proc = _processeur(tmp_path, plafond=1024)

        with pytest.raises(ValueError):
            await proc.save_file(_FauxUpload("gros.txt", b"x" * 2048), "id-3")

        assert list(tmp_path.iterdir()) == []

    async def test_extension_inchangee_reste_refusee(self, tmp_path):
        proc = _processeur(tmp_path, plafond=1024)

        with pytest.raises(ValueError, match="Extension non autorisée"):
            await proc.save_file(_FauxUpload("script.exe", b"x"), "id-4")

    def test_plafond_lu_dans_settings(self):
        """La valeur de `.env.example` (`50M`) doit être interprétable."""
        from api.config import get_settings

        assert get_settings().max_upload_bytes == 50 * 1024 * 1024


class TestLectureTaille:
    """`50M`, `50MB`, `52428800` : une seule lecture, testée."""

    @pytest.mark.parametrize(
        ("texte", "attendu"),
        [
            ("50M", 50 * 1024 * 1024),
            ("50m", 50 * 1024 * 1024),
            ("50MB", 50 * 1024 * 1024),
            ("1024", 1024),
            ("1K", 1024),
            ("2G", 2 * 1024 * 1024 * 1024),
            (" 50 M ", 50 * 1024 * 1024),
        ],
    )
    def test_formes_acceptees(self, texte, attendu):
        from api.validators import parse_size

        assert parse_size(texte) == attendu

    @pytest.mark.parametrize("texte", ["", "abc", "50X", "-1M", "M"])
    def test_formes_refusees(self, texte):
        from api.validators import parse_size

        with pytest.raises(ValueError):
            parse_size(texte)
