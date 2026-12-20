"""Configuration pytest pour Prof IA Engineer v6.0 — Mocks pour tests unitaires.

torch N'EST PAS mocké globalement : le vrai torch est utilisé.
Seuls transformers et les dépendances lourdes sont mockées.
Les tests qui ont besoin du vrai tokenizer (test_chunking.py, test_integration_provenance_format.py)
suppriment le mock transformers au niveau module.
"""
import os
import sys
from unittest.mock import MagicMock

os.environ.setdefault("DATABASE_URL", "postgresql://test:test@localhost:5432/test")
os.environ.setdefault("API_TOKEN_SOURCE", "test-token-source-123456789012345678901234")
os.environ.setdefault("API_TOKEN", "test-token")
os.environ.setdefault("OLLAMA_HOST", "http://localhost:11434")
os.environ.setdefault("HSA_OVERRIDE_GFX_VERSION", "10.1.3")
os.environ.setdefault("PYTORCH_HIP_ALLOC_CONF", "max_split_size_mb:512")

import numpy as np

mock_st = MagicMock()
mock_st.encode.return_value = np.array([[0.1] * 1024, [0.2] * 1024])
mock_st.half.return_value = mock_st

sys.modules["sentence_transformers"] = MagicMock(SentenceTransformer=lambda *a, **kw: mock_st)
sys.modules["transformers"] = MagicMock()
sys.modules["transformers.configuration_utils"] = MagicMock(PretrainedConfig=MagicMock)
sys.modules["transformers.utils.import_utils"] = MagicMock()
sys.modules["whisper"] = MagicMock(load_model=lambda *a, **kw: MagicMock(transcribe=lambda *a, **kw: {"text": "mocked"}))
sys.modules["openpyxl"] = MagicMock()
sys.modules["docx"] = MagicMock()
sys.modules["pptx"] = MagicMock()
sys.modules["pypdf"] = MagicMock()

# Imports after sys.modules mocking (required for heavy dependency mocking)
import asyncio  # noqa: E402
from unittest.mock import AsyncMock, patch  # noqa: E402

import pytest  # noqa: E402
import pytest_asyncio  # noqa: E402


@pytest.fixture(scope="session")
def event_loop():
    policy = asyncio.get_event_loop_policy()
    loop = policy.new_event_loop()
    yield loop
    loop.close()

pytest_asyncio.mode = "auto"

@pytest.fixture(autouse=True)
def mock_torch_cuda(monkeypatch):
    """Neutralise le GPU pour des tests déterministes.

    v1.5 : `torch` n'est PLUS une dépendance (ADR-002/006 — l'inférence tourne
    hors conteneur, dans llama-server). Cette fixture était autouse et patcheait
    `torch.cuda.is_available` sans condition : dans un venv propre construit
    depuis `requirements.txt`, l'import de `torch` échoue et la COLLECTE entière
    casse (492 tests, 0 exécuté). La CI `pip install -r requirements.txt && pytest`
    était donc rouge par construction.

    Correctif : si torch est absent — le cas nominal — on ne patche rien et on
    laisse passer. Les variables d'environnement restent posées car `config.py`
    les lit encore (résidus de la purge Phase E).
    """
    monkeypatch.setenv("HSA_OVERRIDE_GFX_VERSION", "10.1.3")
    monkeypatch.setenv("PYTORCH_HIP_ALLOC_CONF", "max_split_size_mb:512")
    try:
        import torch  # noqa: F401
    except ImportError:
        yield  # torch absent : rien à patcher, comportement nominal v1.5
        return
    with patch("torch.cuda.is_available", return_value=False):
        yield

@pytest.fixture(autouse=True)
def mock_asyncpg_pool(monkeypatch):
    mock_pool = AsyncMock()
    mock_conn = AsyncMock()
    mock_pool.acquire.return_value.__aenter__.return_value = mock_conn
    mock_pool.close = AsyncMock()

    async def mock_get_db():
        return mock_pool

    monkeypatch.setattr("api.database.get_db", mock_get_db)
    # rag_engine imports get_db locally in initialize(), so patch database.get_db is enough
    yield mock_pool, mock_conn

@pytest.fixture(autouse=True)
def mock_httpx_client(monkeypatch):
    """Mock du client HTTP Ollama via OllamaLLMClient."""
    mock_client = AsyncMock()
    mock_response = MagicMock()
    mock_response.raise_for_status = MagicMock()
    mock_response.json.return_value = {"response": "Mocked Ollama response"}
    mock_client.post.return_value = mock_response
    mock_client.get.return_value = mock_response
    mock_client.aclose = AsyncMock()

    # Patch OllamaLLMClient._client (lazy import inside class)
    monkeypatch.setattr("api.dependencies.OllamaLLMClient._client", mock_client, raising=False)
    yield mock_client

@pytest.fixture(autouse=True)
def mock_sentence_transformer(monkeypatch):
    """Mock SentenceTransformer pour LocalEmbeddingProvider.

    Depuis v1.5, `torch` et `sentence-transformers` ne sont plus dans l'image :
    l'import est PARESSEUX, dans `LocalEmbeddingProvider.__init__`. Il n'existe
    donc plus d'attribut module `api.rag_engine.SentenceTransformer` à patcher.
    `raising=False` garde ce fixture valable si l'import redevient global.
    """
    mock_model = MagicMock()
    mock_model.encode.return_value = np.array([[0.1] * 1024, [0.2] * 1024])
    mock_model.half.return_value = mock_model

    # LocalEmbeddingProvider importe SentenceTransformer dans __init__ (lazy)
    monkeypatch.setattr("api.rag_engine.LocalEmbeddingProvider.__init__",
                        lambda self, model_name="BAAI/bge-m3": setattr(self, 'model', mock_model) or None)
    monkeypatch.setattr("api.rag_engine.SentenceTransformer",
                        lambda *args, **kwargs: mock_model, raising=False)
    yield mock_model

@pytest.fixture(autouse=True)
def isoler_taches_arriere_plan():
    """Empêche une tâche d'arrière-plan de `/chat` de fuir d'un test à l'autre.

    `api.main` lance `_persist_conversation` et `_eval_after_persist` par
    `asyncio.create_task` et les conserve dans le set module `_bg_tasks`.
    Aucun test ne les attend : la tâche survit au test qui l'a créée et
    s'exécute dans la boucle du test SUIVANT, où elle appelle alors
    `save_auto_evaluation` et pollue les assertions de `test_evaluation.py`
    (observed sous Python 3.11 + pytest-asyncio 0.25, cf. ticket de fiabilisation).

    En production ces tâches DOIVENT s'exécuter : on ne les annule qu'ici, à la
    frontière de chaque test, pour que l'ordre d'exécution n'altère aucun
    résultat. C'est de l'hygiène de test, pas un masquage de défaut produit.
    """
    yield
    from api import main

    for tache in list(getattr(main, "_bg_tasks", ())):
        tache.cancel()
    if hasattr(main, "_bg_tasks"):
        main._bg_tasks.clear()


@pytest.fixture
def mock_embedding_engine():
    mock = MagicMock()
    mock.encode.return_value = np.array([[0.1] * 1024])
    mock.encode_single.return_value = np.array([0.1] * 1024)
    mock.BATCH_SIZE = 64
    return mock

@pytest.fixture
def mock_rag_engine(mock_embedding_engine):
    mock = MagicMock()
    mock.embedding_engine = mock_embedding_engine
    mock.retrieve = AsyncMock(return_value=[
        {"text": "chunk 1", "metadata": {"source": "test.pdf"}, "score": 0.85, "rank": 1}
    ])
    mock.generate = AsyncMock(return_value="Mocked response")
    mock.index_chunks = AsyncMock()
    mock.get_collection_stats = AsyncMock(return_value={
        "total_chunks": 10, "total_documents": 2, "backend": "pgvector"
    })
    mock.reset_collection = AsyncMock()
    mock.check_llama_health = AsyncMock()
    mock.check_db_health = AsyncMock()
    mock.close = AsyncMock()
    return mock
