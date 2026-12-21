"""Tests de non-régression des correctifs issus de l'audit (v6).

Chaque test protège un défaut MESURÉ :

- routeur : mutation des défauts de classe par un singleton ;
- validateurs : mots de passe PostgreSQL placeholder ou désalignés ;
- tokenizer : repli silencieux sur HuggingFace en réseau privé ;
- install.sh : `download_gguf` plantait (`set -u`, SC2318) et le ghost, qui ne
  fait que des `grep`, ne le voyait pas -> la fonction est exécutée pour de vrai ;
- hygiène : CRLF réintroduit par un éditeur Windows, sequences `\\uXXXX` dans
  le source, reranker installé alors qu'aucun code ne l'appelle.
"""
from __future__ import annotations

import contextlib
import os
import re
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

RACINE = Path(__file__).resolve().parents[2]
INSTALL_SH = RACINE / "install.sh"
COMPOSE = RACINE / "deploy" / "docker-compose.yml"


# ── Routeur : les défauts de classe ne doivent jamais bouger ────────────────


def _routeur_avec(intent, complexity):
    from api.laya.router import LayaRouter

    r = LayaRouter()
    r.classify_intent = lambda q: (intent, 0.9)  # type: ignore[method-assign]
    r.estimate_complexity = lambda q: (complexity, 0.9)  # type: ignore[method-assign]
    r.detect_language = lambda q: "fr"  # type: ignore[method-assign]
    return r


def test_route_ne_mute_pas_les_defauts_de_classe():
    import copy

    from api.laya.router import LayaRouter, QueryComplexity, QueryIntent

    avant = copy.deepcopy(LayaRouter.DEFAULTS_BY_COMPLEXITY)
    for intent in (QueryIntent.EXPLORATOIRE, QueryIntent.COMPARATIF):
        for _ in range(5):  # plafonné à 10 : une fuite cumulative se verrait
            _routeur_avec(intent, QueryComplexity.MOYEN).route("question")
    assert copy.deepcopy(LayaRouter.DEFAULTS_BY_COMPLEXITY) == avant


def test_une_requete_exploratoire_n_influence_pas_la_suivante():
    from api.laya.router import QueryComplexity, QueryIntent

    r = _routeur_avec(QueryIntent.EXPLORATOIRE, QueryComplexity.MOYEN)
    r.route("etat de l'art")
    r.classify_intent = lambda q: (QueryIntent.FACTUEL, 0.9)  # type: ignore[method-assign]
    plan = r.route("definition")
    assert plan.top_k == 8, "top_k hérité d'une requête précédente"
    assert plan.lexical_variant == "AND", "variante lexicale héritée d'une requête précédente"


# ── Validateurs : mots de passe PostgreSQL ──────────────────────────────────


def _settings(url: str, pg: str = ""):
    return SimpleNamespace(DATABASE_URL=url, POSTGRES_PASSWORD=pg)


def test_database_url_placeholder_refuse():
    from api.validators import _validate_database_url

    with pytest.raises(ValueError, match="placeholder"):
        _validate_database_url(_settings("postgresql://user:changeme_secure_password@postgres:5432/db"))


def test_database_url_sans_identifiants_accepte():
    from api.validators import _validate_database_url

    _validate_database_url(_settings("postgresql://localhost:5432/db"))


def test_hote_nomme_changeme_n_est_pas_un_faux_positif():
    from api.validators import _validate_database_url

    _validate_database_url(_settings("postgresql://user:secret-reel@changeme-host:5432/db"))


def test_postgres_password_placeholder_refuse():
    from api.validators import _validate_database_url

    with pytest.raises(ValueError, match="POSTGRES_PASSWORD"):
        _validate_database_url(_settings("postgresql://user:secret-reel@postgres:5432/db", "changeme_x"))


def test_postgres_password_desaligne_refuse():
    from api.validators import _validate_database_url

    with pytest.raises(ValueError, match="diffère"):
        _validate_database_url(_settings("postgresql://user:aaaa@postgres:5432/db", "bbbb"))


def test_postgres_password_aligne_accepte_meme_encode():
    from api.validators import _validate_database_url

    _validate_database_url(_settings("postgresql://user:p%40ss@postgres:5432/db", "p@ss"))


# ── Tokenizer : pas de repli silencieux en réseau privé ─────────────────────


def _charger_tokenizer(monkeypatch, chemin, repli):
    import transformers

    from api import config, dependencies

    appels: list[str] = []
    fake = SimpleNamespace(from_pretrained=lambda p: appels.append(str(p)) or f"tok:{p}")
    monkeypatch.setattr(transformers, "AutoTokenizer", fake, raising=False)
    monkeypatch.setattr(
        config,
        "get_settings",
        lambda: SimpleNamespace(BGE_M3_TOKENIZER_PATH=str(chemin), BGE_M3_ALLOW_HF_FALLBACK=repli),
    )
    fn = dependencies.get_bge_m3_tokenizer
    fn = getattr(fn, "__wrapped__", fn)  # contourne lru_cache
    return fn, appels


def test_tokenizer_dossier_vide_sans_repli_leve_une_erreur(monkeypatch, tmp_path):
    fn, appels = _charger_tokenizer(monkeypatch, tmp_path, repli=False)
    with pytest.raises(FileNotFoundError, match="tokenizer.json"):
        fn()
    assert appels == [], "aucun accès réseau/HF ne doit être tenté"


def test_tokenizer_dossier_vide_avec_repli_passe_par_huggingface(monkeypatch, tmp_path):
    fn, appels = _charger_tokenizer(monkeypatch, tmp_path, repli=True)
    fn()
    assert appels and appels[0] != str(tmp_path)


def test_tokenizer_complet_est_utilise_localement(monkeypatch, tmp_path):
    (tmp_path / "tokenizer.json").write_text("{}", encoding="utf-8")
    fn, appels = _charger_tokenizer(monkeypatch, tmp_path, repli=False)
    fn()
    assert appels == [str(tmp_path)]


def test_compose_interdit_le_repli_huggingface():
    texte = COMPOSE.read_text(encoding="utf-8")
    assert re.search(r"BGE_M3_ALLOW_HF_FALLBACK:\s*\"?false\"?", texte)


# ── install.sh : download_gguf exécuté pour de vrai ─────────────────────────


def _bloc(texte: str, motif: str) -> str:
    m = re.search(motif, texte, re.S | re.M)
    assert m, f"bloc introuvable : {motif}"
    return m.group(0)


def _bash_path(p: Path) -> str:
    s = str(p).replace("\\", "/")
    if len(s) >= 2 and s[1] == ":":
        s = "/" + s[0].lower() + s[2:]
    return s


def _harnais(tmp: Path, taille_attendue: int, taille_reelle: int, appels: int = 1) -> subprocess.CompletedProcess[str]:
    """Exécute download_gguf extraite d'install.sh dans un bac à sable bash."""
    src = tmp / "src.gguf"
    src.write_bytes(b"x" * taille_reelle)
    models = tmp / "models"
    models.mkdir()
    texte = INSTALL_SH.read_text(encoding="utf-8")
    download = _bloc(texte, r"^  download_gguf\(\) \{.*?^  \}")
    script = f"""set -euo pipefail
log()   {{ echo "INFO $*"; }}
warn()  {{ echo "WARN $*" >&2; }}
error() {{ echo "ERR $*" >&2; exit 1; }}
RED=''; NC=''
runuser() {{ shift 3; "$@"; }}   # runuser -u llama -- cmd
chown() {{ :; }}
SKIP_MODELS=0
MODEL_DIR="{_bash_path(models)}"
verify_size() {{
  local f="$1" attendu="$2" sz
  [ -s "$f" ] || {{ echo "ERR fichier absent ou vide : $f" >&2; return 1; }}
  sz="$(wc -c < "$f" | tr -d '[:space:]')"
  [ "$sz" -eq "$attendu" ] || {{ echo "ERR $f : $sz octets, attendu $attendu" >&2; return 1; }}
  return 0
}}
{download}
for _ in $(seq 1 {appels}); do
  download_gguf "fake.gguf" "file://{_bash_path(src)}" "{taille_attendue}" ""
done
"""
    return subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30)


@pytest.mark.skipif(os.name != "posix", reason="harnais bash : exécuté en CI Linux (shellcheck/ghost)")
def test_download_gguf_telecharge_et_verifie_la_taille(tmp_path):
    r = _harnais(tmp_path, 1000, 1000)
    assert r.returncode == 0, r.stderr
    assert (tmp_path / "models" / "fake.gguf").stat().st_size == 1000


@pytest.mark.skipif(os.name != "posix", reason="harnais bash : exécuté en CI Linux (shellcheck/ghost)")
def test_download_gguf_est_idempotent(tmp_path):
    r = _harnais(tmp_path, 1000, 1000, appels=2)
    assert r.returncode == 0, r.stderr
    assert r.stdout.count("déjà en place") == 1, r.stdout


@pytest.mark.skipif(os.name != "posix", reason="harnais bash : exécuté en CI Linux (shellcheck/ghost)")
def test_download_gguf_rejette_une_taille_non_conforme(tmp_path):
    r = _harnais(tmp_path, 1000, 999)
    assert r.returncode != 0
    assert "taille" in r.stderr.lower()


def test_download_gguf_ne_plante_pas_sous_set_u(tmp_path):
    """Régression : `local cible="$MODEL_DIR/$nom"` dans le même `local` que `nom`."""
    r = _harnais(tmp_path, 10, 10)
    assert "unbound variable" not in r.stderr


# ── Hygiène du dépôt ────────────────────────────────────────────────────────


def test_gitattributes_impose_lf():
    texte = (RACINE / ".gitattributes").read_text(encoding="utf-8")
    assert "eol=lf" in texte


def test_aucun_fichier_source_en_crlf():
    fautifs = []
    for motif in ("*.py", "*.sh", "*.service", "*.yml"):
        for chemin in RACINE.rglob(motif):
            if any(p in chemin.parts for p in (".git", "__pycache__", "node_modules", ".venv", "venv")):
                continue
            if b"\r\n" in chemin.read_bytes():
                fautifs.append(str(chemin.relative_to(RACINE)))
    assert not fautifs, f"fins de ligne CRLF : {fautifs}"


def test_install_sh_sans_sequences_unicode_echappees():
    assert not re.search(r"\\u[0-9a-fA-F]{4}", INSTALL_SH.read_text(encoding="utf-8"))


def test_reranker_installe_seulement_en_opt_in():
    texte = INSTALL_SH.read_text(encoding="utf-8")
    assert "WITH_RERANKER=0" in texte
    assert "--with-reranker" in texte
    # Aucun appel inconditionnel de téléchargement du reranker.
    for ligne in texte.splitlines():
        if 'download_gguf "$RER_FILE"' in ligne and "grep" not in ligne and "gcheck" not in ligne:
            assert ligne.startswith("    "), "download du reranker hors bloc conditionnel"


# ── Génération : budget dédié, pas celui du juge ────────────────────────────


@pytest.mark.asyncio
async def test_generate_claims_utilise_le_timeout_de_generation():
    """Défaut mesuré : la génération /chat héritait de EVAL_TIMEOUT_S (15 s)."""
    from api.config import get_settings
    from api.rag_engine import Generator

    recu: dict = {}

    class _Client:
        async def generate_structured(self, prompt, system, schema, **kwargs):
            recu.update(kwargs)
            return "{}"  # invalide : seul le paramètre transmis nous intéresse

        async def generate(self, prompt, system):
            return ""

    with contextlib.suppress(Exception):  # sortie invalide volontaire
        await Generator(_Client()).generate_claims(query="q", context="c")
    s = get_settings()
    assert recu.get("timeout") == s.GENERATION_TIMEOUT_S
    assert s.GENERATION_TIMEOUT_S > s.EVAL_TIMEOUT_S


# ── Units systemd : l'utilisateur `llama` ne parle jamais à Docker ──────────


@pytest.mark.parametrize(
    "unit",
    [
        "prof-ai-engineer-llama.service",
        "prof-ai-engineer-llama-embeddings.service",
        "prof-ai-engineer-llama-reranker.service",
    ],
)
def test_unit_sans_appel_docker_dans_execstartpre(unit):
    texte = (RACINE / "deploy" / "systemd" / unit).read_text(encoding="utf-8")
    for ligne in texte.splitlines():
        if ligne.startswith("ExecStartPre="):
            assert "docker " not in ligne, f"{unit} : accès au socket Docker (équivalent root)"
    assert "ip -4 addr show" in texte, "le contrôle de la gateway doit rester"


def test_build_llama_detecte_les_headers_par_le_preprocesseur():
    """Un chemin /usr/include/curl/curl.h figé est faux sur Debian (multiarch)."""
    texte = (RACINE / "scripts" / "install" / "install-llama-cpp.sh").read_text(encoding="utf-8")
    assert "cc -E" in texte
    assert '"/usr/include/${hdr}"' not in texte
