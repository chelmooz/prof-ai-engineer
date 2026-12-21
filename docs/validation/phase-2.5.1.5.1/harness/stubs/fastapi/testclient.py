import pytest


class TestClient:
    __test__ = False

    def __init__(self, *a, **k):
        pytest.skip("NOT RUN: TestClient exige FastAPI et httpx réels")
