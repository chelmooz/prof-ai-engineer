"""Plafond de corps HTTP — refus avant lecture.

Starlette tamponne tout le corps multipart (sur disque au-delà de 1 Mo) *avant*
d'appeler l'endpoint. Le plafond de `DocumentProcessor.save_file` protège donc le
volume applicatif, pas `/tmp` : un client peut remplir le disque temporaire du
conteneur avant qu'une seule ligne de l'endpoint ne s'exécute.

`Content-Length` est une promesse du client, pas une garantie. Ce module s'en
sert pour refuser tôt, sans jamais faire confiance à la valeur pour autre chose
que ce refus anticipé : `save_file` reste le plafond qui fait foi.
"""
from __future__ import annotations

import json
from collections.abc import Awaitable, Callable

Portee = dict
Message = dict
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]


def depasse_le_plafond(entete: str | None, plafond: int) -> bool:
    """Vrai si `Content-Length` annonce plus que `plafond` octets.

    Toute valeur illisible (absente, vide, non numérique, négative) rend faux :
    on refuse sur une certitude, jamais sur un doute. Un en-tête menteur sera
    arrêté plus loin par `save_file`, qui compte les octets réellement lus.
    """
    if not entete:
        return False

    try:
        annonce = int(entete.strip())
    except ValueError:
        return False

    if annonce < 0:
        return False
    return annonce > plafond


class PlafondCorpsMiddleware:
    """Middleware ASGI pur : refuse un corps trop gros avant de le lire.

    Pur ASGI plutôt que `BaseHTTPMiddleware` : ce dernier encapsule le flux et
    annulerait justement l'intérêt de refuser avant lecture.
    """

    def __init__(self, app, plafond_octets: Callable[[], int]) -> None:
        self.app = app
        self._plafond_octets = plafond_octets

    async def __call__(self, scope: Portee, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            brut = dict(scope["headers"]).get(b"content-length")
            entete = brut.decode("latin-1") if brut is not None else None
            plafond = self._plafond_octets()
            if depasse_le_plafond(entete, plafond):
                await _refuser(send, plafond)
                return

        await self.app(scope, receive, send)


async def _refuser(send: Send, plafond: int) -> None:
    corps = json.dumps(
        {"detail": f"Contenu trop volumineux : plafond {plafond} octets"}
    ).encode("utf-8")
    await send(
        {
            "type": "http.response.start",
            "status": 413,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(corps)).encode("ascii")),
            ],
        }
    )
    await send({"type": "http.response.body", "body": corps})
