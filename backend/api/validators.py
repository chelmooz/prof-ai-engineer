"""
Validators & ROCm env injection for Prof IA Engineer configuration.
=========================================================
Extrait de config.py (PR P2 — audit « Validateurs → validators.py »).

Responsabilité unique : valider les Settings et injecter les variables
d'environnement ROCm AVANT tout import torch/transformers.
"""

import os
import secrets
from typing import TYPE_CHECKING

from loguru import logger

if TYPE_CHECKING:
    from .config import Settings

_UNITES_OCTETS = {"": 1, "K": 1024, "M": 1024**2, "G": 1024**3}

# Préfixe des valeurs livrées dans `.env.example`. Un secret qui commence par
# `changeme` n'a jamais été généré : il est public (il est dans le dépôt), donc
# il n'authentifie rien. Le refuser au démarrage vaut mieux que démarrer avec
# une authentification factice que personne ne devinerait fausse.
_PLACEHOLDER_PREFIXE = "changeme"



def parse_size(texte: str) -> int:
    """Convertit une taille lisible (``50M``, ``50MB``, ``1024``) en octets.

    Sert à ``MAX_UPLOAD_SIZE`` dans ``.env.example`` : la valeur y est écrite en
    clair pour l'humain, le plafond doit être un entier pour le code.
    Lève ``ValueError`` sur toute forme non reconnue — jamais de 0 silencieux.
    """
    brut = texte.strip().upper().removesuffix("B")
    if not brut:
        raise ValueError(f"Taille vide ou invalide : {texte!r}")
    unite = brut[-1] if brut[-1] in _UNITES_OCTETS else ""
    nombre = brut[:-1] if unite else brut
    try:
        valeur = int(nombre.strip())
    except ValueError as erreur:
        raise ValueError(f"Taille illisible : {texte!r}") from erreur
    if valeur < 0:
        raise ValueError(f"Taille négative : {texte!r}")
    return valeur * _UNITES_OCTETS[unite]


def _est_placeholder(valeur: str) -> bool:
    """Vrai si la valeur vient de `.env.example` et n'a jamais été remplacée."""
    return valeur.strip().lower().startswith(_PLACEHOLDER_PREFIXE)


def _refuser_placeholder(nom: str, valeur: str) -> None:
    """Échoue au démarrage sur un secret livré tel quel.

    Un `changeme_*` est dans le dépôt : le refuser n'est pas une gêne, c'est la
    seule façon d'empêcher une API qui répond à `Bearer changeme_…` de tourner
    en croyant être protégée.
    """
    if _est_placeholder(valeur):
        raise ValueError(
            f"{nom} vaut encore un placeholder de `.env.example` ({valeur!r}). "
            f"Générez un secret réel : openssl rand -hex 32"
        )


def _validate_token_source(s: "Settings") -> None:
    _refuser_placeholder("API_TOKEN_SOURCE", s.API_TOKEN_SOURCE or "")
    if not s.API_TOKEN_SOURCE:
        s.API_TOKEN_SOURCE = secrets.token_urlsafe(32)
        logger.warning(
            "⚠️  API_TOKEN_SOURCE non défini dans .env — clé aléatoire générée. "
            "Les sessions seront invalidées au redémarrage. "
            "Ajoutez API_TOKEN_SOURCE=<votre_clé> dans .env pour la persistance."
        )


def _validate_database_url(s: "Settings") -> None:
    if not s.DATABASE_URL:
        raise ValueError(
            "DATABASE_URL obligatoire dans .env. "
            "Exemple : DATABASE_URL=postgresql://user:password@localhost:5432/prof_ai_engineer"
        )
    # Mot de passe de l'URL : refuse un placeholder (même politique que API_TOKEN).
    # Inspecte uniquement la partie credentials pour éviter les faux positifs
    # sur le nom d'hôte.
    from urllib.parse import unquote, urlsplit

    password = ""
    try:
        netloc = urlsplit(s.DATABASE_URL).netloc
        if "@" in netloc:
            creds = netloc.rsplit("@", 1)[0]
            password = unquote(creds.split(":", 1)[1]) if ":" in creds else ""
    except ValueError:
        password = ""
    if _est_placeholder(password):
        raise ValueError(
            "DATABASE_URL contient un mot de passe placeholder de `.env.example`. "
            "Remplacez-le par un secret réel (et alignez POSTGRES_PASSWORD)."
        )
    # POSTGRES_PASSWORD (conteneur) : réel, et identique à celui de l'URL.
    if s.POSTGRES_PASSWORD:
        _refuser_placeholder("POSTGRES_PASSWORD", s.POSTGRES_PASSWORD)
        if password and password != s.POSTGRES_PASSWORD:
            raise ValueError(
                "Le mot de passe de DATABASE_URL diffère de POSTGRES_PASSWORD : "
                "PostgreSQL n'a jamais créé celui de l'URL. Alignez-les dans .env."
            )


def _validate_api_token(s: "Settings") -> None:
    _refuser_placeholder("API_TOKEN", s.API_TOKEN or "")
    if not s.API_TOKEN:
        s.API_TOKEN = s.API_TOKEN_SOURCE
        if not s.API_TOKEN:
            s.API_TOKEN = secrets.token_urlsafe(32)
            logger.warning(
                "⚠️  API_TOKEN non défini dans .env — clé aléatoire générée. "
                "Ajoutez API_TOKEN=<votre_clé> dans .env pour la persistance."
            )


def _validate_cors(s: "Settings") -> None:
    if s.CORS_ORIGINS == "*" and not s.DEBUG:
        logger.warning(
            "⚠️  CORS_ORIGINS='*' en mode non DEBUG — restreignez les origines "
            "dans .env (ex: CORS_ORIGINS=http://localhost:3000) en production."
        )


def _validate_amd_cus(s: "Settings") -> None:
    if s.AMD_RDNA2_CUS not in (24, 40):
        logger.warning(
            f"⚠️  AMD_RDNA2_CUS={s.AMD_RDNA2_CUS} inhabituel (24=stock, 40=débloqué). "
            "Vérifiez votre .env."
        )
    if s.AMD_RDNA2_CUS == 40 and not s.AMD_CU_UNLOCK_APPLIED:
        logger.warning(
            "⚠️  AMD_RDNA2_CUS=40 mais AMD_CU_UNLOCK_APPLIED=False — "
            "si le module amdgpu patché (bc250-40cu-unlock) n'est pas chargé, "
            "cette valeur est juste un mensonge de config qui fausse "
            "PYTORCH_HIP_ALLOC_CONF et EMBEDDING_BATCH_SIZE. "
            "Vérifiez avec : sudo dmesg | grep active_cu_number"
        )
    if s.AMD_RDNA2_CUS == 24 and s.AMD_CU_UNLOCK_APPLIED:
        logger.warning(
            "⚠️  AMD_CU_UNLOCK_APPLIED=True mais AMD_RDNA2_CUS=24 — "
            "mettez AMD_RDNA2_CUS=40 dans .env pour que le calcul mémoire en profite."
        )


def _inject_rocm_env(s: "Settings") -> None:
    os.environ.setdefault("HSA_OVERRIDE_GFX_VERSION", s.HSA_OVERRIDE_GFX_VERSION)
    os.environ.setdefault(
        "PYTORCH_HIP_ALLOC_CONF",
        f"max_split_size_mb:{s.AMD_GTT_SIZE_MB // s.AMD_RDNA2_CUS}"
    )
