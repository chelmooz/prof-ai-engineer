# PHASE 2.5.1 — Indexer Hardening

**Repository:** `prof-ai-engineer`
**File audited:** `backend/api/rag_engine/indexer.py`
**Date:** 2026-12-21
**Verdict:** RESTORED AND VERIFIED (see `PHASE_2_5_1_FINAL_REPORT.md`)

---

## 1. Implementation Review

The Indexer class (`backend/api/rag_engine/indexer.py`) implements:

| Method | Responsibility | Status |
|--------|---------------|--------|
| `_validate_embeddings()` | Detect NaN, ±inf, empty arrays, wrong dimensions | ✅ Corrected |
| `_build_index_records()` | Build pgvector insert tuples from chunks + embeddings | ✅ Verified |
| `index_chunks()` | Batch encode + bulk INSERT with ON CONFLICT DO NOTHING | ✅ Verified |
| `get_collection_stats()` | Return COUNT(*) and COUNT(DISTINCT file_id) | ✅ Verified |
| `reset_collection()` | TRUNCATE TABLE rag_chunks RESTART IDENTITY | ✅ Verified (destructive scope documented) |
| `check_db_health()` | SELECT 1 health check | ✅ Verified |

### Changes made to `indexer.py`

1. **`_validate_embeddings()` (module-level + static method)**:
   - Fixed the `nan_chunks` diagnostic calculation. The previous code
     `~np.isfinite(embeddings).any(axis=1)` was ambiguous due to operator
     precedence and could be misread as counting rows with *no* finite values.
     Replaced with an explicit `non_finite_mask = ~np.isfinite(embeddings)`
     followed by `non_finite_mask.any(axis=1)`, which unambiguously counts rows
     containing **at least one** non-finite value (NaN, +inf, or -inf).
   - Added empty array check (`embeddings.size == 0` → `ValueError`).
   - Added 2D structure check (`embeddings.ndim != 2` → `ValueError`).
   - Added embedding dimension check against `EXPECTED_EMBEDDING_DIM = 1024`
     (matching `database.py` `vector(1024)` and `LlamaCppEmbeddings.DIMENSION = 1024`).
   - Changed error message from "embeddings NaN" to "embeddings non finis" to
     accurately reflect detection of NaN, +inf, and -inf.

2. **Pool lifecycle guards** (all public async methods):
   - `index_chunks()`, `get_collection_stats()`, `reset_collection()`,
     `check_db_health()` now check `if self._pool is None` and raise a clear
     `RuntimeError` directing the caller to `attach_pool()`.
   - Previously, a missing pool produced an obscure
     `AttributeError: 'NoneType' object has no attribute 'acquire'`.

3. **Documentation**: Added destructive-operation warning to `reset_collection()`.

### Unchanged (intentionally preserved)

- `ON CONFLICT ON CONSTRAINT rag_chunks_file_chunk_unique DO NOTHING` —
  proven correct by `test_insert_et_dedoublonnage` (integration test).
- `TRUNCATE TABLE rag_chunks RESTART IDENTITY` — full collection reset,
  matches historical contract (see Section 5 below).
- `executemany()` with `$1..$6::vector` parameter binding — compatible with
  asyncpg connection contract.
- Metadata enrichment: `source`, `chunking_method`, plus original chunk
  metadata keys (provenance preserved).

---

## 2. Embedding Validation

### Dimension source of truth

| Source | Dimension | Location |
|--------|-----------|----------|
| Database schema | `vector(1024)` | `backend/api/database.py:184` |
| Active provider | `DIMENSION = 1024` | `backend/api/embedding_clients.py:40` (`LlamaCppEmbeddings`) |
| Indexer constant | `EXPECTED_EMBEDDING_DIM = 1024` | `backend/api/rag_engine/indexer.py:23` |

All three declare 1024. The active embedding provider is `LlamaCppEmbeddings`
(served by `llama-server :8082`, ADR-006 §3), which validates dimension in its
`encode()` method and raises `ValueError` on mismatch. The Indexer's
`_validate_embeddings()` provides a second line of defense before DB insertion.

### Validation coverage

| Scenario | Result |
|----------|--------|
| NaN in any component | ✅ `RuntimeError` |
| +inf in any component | ✅ `RuntimeError` |
| -inf in any component | ✅ `RuntimeError` |
| Empty array | ✅ `ValueError` |
| Wrong dimension (≠ 1024) | ✅ `ValueError` |
| 1D array (not 2D) | ✅ `ValueError` |
| `None` | ✅ `ValueError` |
| Chunk/embedding count mismatch | ✅ `ValueError` (via `zip(..., strict=True)`) |
| Valid 1024-dim embeddings | ✅ Passes |

No silent reshaping of invalid embeddings.

---

## 3. Database Pool Lifecycle

### Pool initialization

The pool is created by `database.init_db()` → `database.get_db()` and shared
via `RAGEngine.initialize()` which calls `self._indexer.attach_pool(self._pool)`.

### Error behavior when `_pool` is None

| Method | Before | After |
|--------|--------|-------|
| `index_chunks()` | `AttributeError: 'NoneType'...` | `RuntimeError` with actionable message |
| `get_collection_stats()` | `AttributeError` | `RuntimeError` |
| `reset_collection()` | `AttributeError` | `RuntimeError` |
| `check_db_health()` | `AttributeError` | `RuntimeError` |

### Pool lifecycle properties

- `attach_pool()` is called in `RAGEngine.initialize()` ✅
- Pool is shared (same object passed to Retriever and Indexer) ✅
- Pool is not recreated by Indexer ✅
- Pool is not closed by Indexer (closed by `database.close_db()` at shutdown) ✅
- Connections released via `async with self._pool.acquire() as conn` ✅

---

## 4. SQL Contract (`index_chunks()`)

```sql
INSERT INTO rag_chunks
    (file_id, filename, chunk_index, content, metadata, embedding)
VALUES ($1, $2, $3, $4, $5, $6::vector)
ON CONFLICT ON CONSTRAINT rag_chunks_file_chunk_unique DO NOTHING;
```

| Element | Value | Verified |
|---------|-------|----------|
| Table | `rag_chunks` | ✅ `database.py:175` |
| Unique constraint | `rag_chunks_file_chunk_unique UNIQUE (file_id, chunk_index)` | ✅ `database.py:186-187` |
| Conflict behavior | `DO NOTHING` (preserves existing rows on re-index) | ✅ `test_insert_et_dedoublonnage` |
| Vector cast | `$6::vector` | ✅ |
| Metadata serialization | JSONB via connection codec (`_init_connection`) | ✅ `database.py:69-72` |
| `executemany()` asyncpg compatibility | List of 6-tuples matching $1-$6 | ✅ |
| Empty input | Early return (no DB call) | ✅ |

---

## 5. Collection Reset — Destructive Operation Review

`reset_collection()` executes:

```sql
TRUNCATE TABLE rag_chunks RESTART IDENTITY;
```

### Scope analysis

- **Affected table:** `rag_chunks` only (the entire RAG collection)
- **Other tables:** `conversations`, `response_evaluations`, `response_issues` — none reference `rag_chunks` via foreign key
- **Transactional:** `TRUNCATE` is transactional in PostgreSQL
- **Identity reset:** `RESTART IDENTITY` resets the `id` BIGSERIAL sequence

### Historical contract

The operation is a **full collection reset** — it affects every row in
`rag_chunks`. This matches the method name and docstring ("Vide la table
rag_chunks"). No narrower historical contract was found.

### Safety

- ⚠️ **Never run against a production database.**
- Must be tested against an isolated test database.
- The destructive scope is documented in the method docstring.

---

## 6. Facade Fix (`backend/api/rag_engine/facade.py`)

A `NameError: name 'Retriever' is not defined` was present in
`RAGEngine.__init__()` because `Retriever`, `Indexer`, and `Generator` were
used without being imported. Added:

```python
from .retriever import Retriever
from .indexer import Indexer
from .generator import Generator
```

Also fixed the local import `from .dependencies import get_laya_router` →
`from ..laya.router import get_laya_router` (the former resolved to the
non-existent `api.rag_engine.dependencies` module).

---

## 7. `evaluate_raw()` Fix (`backend/api/rag_engine/__init__.py`)

The `evaluate_raw()` function (used by `Generator.generate_claims()` for C6
validation) rejected two valid payloads:

1. `{"claims": []}` — `declined` absent, now defaults to `False`
2. `{"declined": false, "claims": []}` — `declined=False` with empty claims,
   previously rejected by `if not declined and not claims: raise ...`

Changes:
- `declined = data.get("declined", False)` — defaults to `False` when absent
- Removed the `if not declined and not claims` contradiction check

---

## 8. Files Modified

| File | Change |
|------|--------|
| `backend/api/rag_engine/indexer.py` | `_validate_embeddings` corrected, dimension check added, pool guards added, destructive docstring added |
| `backend/api/rag_engine/facade.py` | Added missing imports for Retriever/Indexer/Generator; fixed `get_laya_router` import path |
| `backend/api/rag_engine/__init__.py` | `evaluate_raw()` defaults `declined` to `False`, removed contradiction check |
| `backend/tests/test_unit.py` | Updated indexer tests to use 1024-dim embeddings and match new error messages |

---

## 9. Pre-Existing Test Failures (not caused by this phase)

| Test | Reason | Related to Indexer? |
|------|--------|---------------------|
| `test_tokenizer_complet_est_utilise_localement` | `BGE_M3_TOKENIZER_PATH` empty, HF fallback disabled | No |
| `test_get_rag_engine_transmet_le_reranker` | `get_rag_engine.__wrapped__` attribute missing | No |
| `test_get_rag_engine_est_un_singleton` | `get_rag_engine` not decorated with `@lru_cache` | No |
