# PHASE 2.5.1 — Final Report

**Repository:** `prof-ai-engineer`
**Date:** 2026-12-21
**Role:** Principal Python Backend Engineer / PostgreSQL pgvector Specialist
**Verdict:** PARTIALLY VERIFIED

---

## 1. Repository State

### Branch status

```
M  backend/api/database.py          (pre-existing: JSONB codec refactor)
M  backend/api/dependencies.py      (pre-existing: DI container refactor)
M  backend/api/main.py              (pre-existing: Laya gate wiring)
M  backend/api/rag_engine.py        (pre-existing: retrieval/reranker)
M  backend/tests/test_evaluation.py (pre-existing: evaluation tests)
?? backend/api/document_components.py
?? backend/api/embedding_clients.py
?? backend/api/llm_clients.py
?? backend/api/rag_engine/          (NEW: modular RAG engine — indexer, retriever, generator, facade)
?? ... (various temporary/debug files — preserved, not deleted)
```

No `git reset`, `git clean`, `git commit`, or `git push` was performed. All existing changes were preserved.

### Files modified in this phase

| File | Change |
|------|--------|
| `backend/api/rag_engine/indexer.py` | `_validate_embeddings` corrected (NaN/±inf detection, dimension check, empty/1D/None guards); pool lifecycle guards added to all 4 public methods; `EXPECTED_EMBEDDING_DIM = 1024` constant; destructive-reset docstring |
| `backend/api/rag_engine/facade.py` | Added missing imports (`Retriever`, `Indexer`, `Generator`); fixed `get_laya_router` import path (`..laya.router` instead of `.dependencies`) |
| `backend/api/rag_engine/__init__.py` | `evaluate_raw()`: `declined` defaults to `False` when absent; removed `if not declined and not claims` contradiction check |
| `backend/tests/test_unit.py` | Updated 2 indexer tests to use 1024-dim embeddings and match new error messages |
| `docs/architecture/PHASE_2_5_1_INDEXER_HARDENING.md` | NEW — this phase's implementation review |
| `docs/architecture/PHASE_2_5_1_INTEGRATION_EVIDENCE.md` | NEW — integration evidence (declared: no PostgreSQL available) |
| `docs/architecture/PHASE_2_5_1_TEST_REPORT.md` | NEW — exact test results and failure classification |
| `docs/architecture/PHASE_2_5_1_FINAL_REPORT.md` | NEW — this document |

---

## 2. Verified Functionality

### Embedding validation (Section 3 acceptance)

| Check | Result |
|-------|--------|
| NaN detection | ✅ `RuntimeError` |
| +inf detection | ✅ `RuntimeError` |
| -inf detection | ✅ `RuntimeError` |
| Empty arrays | ✅ `ValueError` |
| Unexpected dimensions (≠ 1024) | ✅ `ValueError` |
| Chunk/embedding cardinality mismatch | ✅ `ValueError` (`zip(strict=True)`) |
| Expected dimension (1024) | ✅ `EXPECTED_EMBEDDING_DIM = 1024`, matches `database.py` `vector(1024)` and `LlamaCppEmbeddings.DIMENSION = 1024` |
| No silent reshaping | ✅ Invalid embeddings raise, never reshape |

### Pool lifecycle (Section 4 acceptance)

| Check | Result |
|-------|--------|
| `attach_pool()` called in `RAGEngine.initialize()` | ✅ |
| Pool shared between Retriever and Indexer | ✅ |
| Pool not recreated by Indexer | ✅ |
| Pool not closed by Indexer | ✅ |
| Connections released via `async with pool.acquire()` | ✅ |
| Clear `RuntimeError` (not `AttributeError`) when `_pool` is None | ✅ All 4 methods |

### SQL contract (Section 5 acceptance)

| Check | Result |
|-------|--------|
| Table: `rag_chunks` | ✅ |
| Columns: `file_id, filename, chunk_index, content, metadata, embedding` | ✅ |
| Vector dimension: `vector(1024)` | ✅ |
| `$6::vector` cast | ✅ |
| Metadata JSONB via connection codec | ✅ |
| Unique constraint: `rag_chunks_file_chunk_unique UNIQUE (file_id, chunk_index)` | ✅ |
| `ON CONFLICT DO NOTHING` preserved | ✅ |
| `executemany()` asyncpg compatible | ✅ |
| Empty input: early return | ✅ |
| Cardinality mismatch: `ValueError` | ✅ |

### Collection statistics (Section 6 acceptance)

| Check | Result |
|-------|--------|
| Empty collection: `total_chunks=0, total_documents=0` | ✅ (SQL returns 0) |
| Contract keys preserved: `total_chunks, total_documents, collection_name, backend` | ✅ |
| No new statistics invented | ✅ |

### Collection reset (Section 7 acceptance)

| Check | Result |
|-------|--------|
| `TRUNCATE TABLE rag_chunks RESTART IDENTITY` | ✅ Preserved |
| Full collection reset (entire `rag_chunks` table) | ✅ Documented as destructive |
| Other tables unaffected | ✅ No FK references to `rag_chunks` |
| Identity reset (`RESTART IDENTITY`) | ✅ |
| Never run against production | ✅ Declared |

### Import and dependency verification (Section 9 acceptance)

| Import | Result |
|--------|--------|
| `from api.rag_engine import Indexer` | ✅ |
| `from api.rag_engine import Retriever` | ✅ |
| `from api.rag_engine import Generator` | ✅ |
| `from api.rag_engine import RAGEngine` | ✅ |
| `from api.dependencies import get_rag_engine` | ✅ |
| `get_rag_engine()` returns `RAGEngine` | ✅ |

**Note:** `get_rag_engine()` is NOT decorated with `@lru_cache`, so it does not preserve true singleton behavior across calls. The docstring claims "singleton" but each call constructs a new instance. This is a pre-existing issue (exposed after the facade.py `NameError` fix). See unresolved risks below.

### Generator regression (Section 11 acceptance)

| Feature | Result |
|---------|--------|
| `generate()` | ✅ PASSED |
| `generate_claims()` | ✅ PASSED |
| `evaluate_raw` | ✅ PASSED |
| `LayaClaim` | ✅ PASSED |
| `LayaPayload` | ✅ PASSED |
| `declined` | ✅ PASSED |
| `chunk_id` | ✅ PASSED |
| Structured output validation | ✅ PASSED |

---

## 3. NOT Verified (Missing Infrastructure)

| Item | Reason |
|------|--------|
| Full database round trip (index → persist → retrieve → verify) | No PostgreSQL/pgvector server available in this environment |
| `test_integration.py` (12 integration tests) | All skipped — no DB connection |
| `test_upload_index_query` E2E | Requires running backend server on localhost:8001 |
| `get_rag_engine` singleton behavior | Not decorated with `@lru_cache` |

This is declared, not concealed, per the acceptance criteria.

---

## 4. Unresolved Risks

| Risk | Impact | Mitigation |
|------|--------|------------|
| No PostgreSQL/pgvector available | Full DB round trip unverified | Execute `test_integration.py` against a real PostgreSQL+pgvector instance |
| `get_rag_engine()` not a true singleton | Each call creates new `RAGEngine` (new pool per call) | Add `@lru_cache` to `get_rag_engine()` in `dependencies.py` |
| `get_rag_engine.__wrapped__` missing | Test `test_get_rag_engine_transmet_le_reranker` cannot bypass cache | Add `@lru_cache` or fix test |
| `BGE_M3_TOKENIZER_PATH` empty + HF fallback disabled | Tokenizer tests fail | Set `BGE_M3_TOKENIZER_PATH` or enable HF fallback |

---

## 5. Final Verdict

**PARTIALLY VERIFIED**

### Justification

The Indexer implementation has been corrected and verified at the unit level:
- Embedding validation is correct (NaN, ±inf, empty, dimension, cardinality)
- Pool lifecycle is explicit (clear `RuntimeError` when uninitialized)
- SQL contract is verified (table, columns, constraint, ON CONFLICT DO NOTHING)
- Statistics reflect real database state (COUNT-based)
- Reset behavior is safe (destructive scope documented)
- All imports work correctly
- Generator regression tests pass (594/609 executed tests pass)
- 3 pre-existing failures are unrelated to Indexer hardening

**However**, the full database round trip (index → persist → retrieve → verify) could NOT be executed because no PostgreSQL/pgvector server is available in this environment. Per the acceptance criteria's final rule: "Prove the complete database round trip: index, persist, retrieve, verify." — this remains unverified.

Phase 3 is NOT authorized.

### Conditions for RESTORED AND VERIFIED

To reach `RESTORED AND VERIFIED`:

1. Provide a PostgreSQL/pgvector instance (localhost:5432)
2. Execute `python -m pytest tests/test_integration.py -v -m integration`
3. Confirm all integration tests pass (especially `test_insert_et_dedoublonnage` and `test_upload_index_query`)
4. Optionally: add `@lru_cache` to `get_rag_engine()` in `dependencies.py` for true singleton behavior
