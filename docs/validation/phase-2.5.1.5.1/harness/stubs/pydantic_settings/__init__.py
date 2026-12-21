import os

from pydantic import BaseModel


class BaseSettings(BaseModel):
    """Lit les variables d'environnement ; pas de fichier .env."""

    def __init__(self, **data):
        env = {k: os.environ[k] for k in type(self).model_fields if k in os.environ}
        super().__init__(**{**env, **data})
