# PHASE 2.5.1 — Integration Evidence

**Repository:** `prof-ai-engineer`
**Date:** 2026-12-21

---

## Executive Summary

**PostgreSQL/pgvector integration test: NOT EXECUTED.**

No PostgreSQL server is available in this environment. Connection attempts to
`localhost:5432` time out. All integration tests requiring a real database are
skipped (pytest marker `integration`).

---

## What Could Not Be Verified

Per the acceptance criteria (Section 8 of the task), the following requires an
isolated PostgreSQL/pgvector test database:

1. Insert a document with multiple chunks via `index_chunks()`
2. Generate or provide valid embeddings (1024-dim)
3. Query the actual stored rows
4. Verify `file_id`, `filename`, chunk indices, metadata, provenance
5. Retrieve inserted chunks through `Retriever`
6. Verify retrieved content and identifiers (full database round trip)

---

## Integration Test Fixture (for future execution)

The existing test suite provides the integration test infrastructure:

- **File:** `backend/tests/test_integration.py`
- **Marker:** `@pytest.mark.integration`
- **Fixtures:** `pool` (creates real asyncpg pool with pgvector codecs + schema),
  `db_url`, `base_url`, `api_token`
- **Skip behavior:** Skips if PostgreSQL is unreachable; raises on schema errors
  (no false greens)

### How to execute

```bash
# From backend/
docker compose up -d postgres   # or equivalent PostgreSQL+pgvector instance
export TEST_DATABASE_URL="postgresql://user:user@localhost:5432/prof_ai_engineer_v5"
python -m pytest tests/test_integration.py -v -m integration
```

### What the integration tests cover

| Test | What it verifies |
|------|-----------------|
| `test_extension_vector` | pgvector extension installed |
| `test_table_rag_chunks_existe` | `rag_chunks` table exists |
| `test_contrainte_unique_existe` | `rag_chunks_file_chunk_unique` constraint exists |
| `test_index_hnsw_existe` | HNSW index present |
| `test_colonne_tsv_et_index_gin_existent` | FTS column + GIN index |
| `test_insert_et_dedoublonnage` | ON CONFLICT DO NOTHING dedup |
| `test_pool_partage_get_db` | `get_db()` returns same pool (singleton) |
| `test_upload_index_query` | E2E: upload → index → query → chunks_retrieved > 0 |

---

## What Was Verified Without a Database

All unit-level Indexer functionality was verified against mocked dependencies:

| Verification | Method | Result |
|-------------|--------|--------|
| `_validate_embeddings` — NaN detection | Unit test | ✅ Pass |
| `_validate_embeddings` — +inf detection | Unit test | ✅ Pass |
| `_validate_embeddings` — -inf detection | Unit test | ✅ Pass |
| `_validate_embeddings` — empty array | Unit test | ✅ Pass |
| `_validate_embeddings` — wrong dimension | Unit test | ✅ Pass |
| `_validate_embeddings` — 1D array | Unit test | ✅ Pass |
| `_validate_embeddings` — None input | Unit test | ✅ Pass |
| `_build_index_records` — tuple structure | Unit test | ✅ Pass |
| `_build_index_records` — metadata enrichment | Unit test | ✅ Pass |
| `_build_index_records` — cardinality mismatch | Unit test | ✅ Pass (`zip(strict=True)`) |
| Pool not initialized — all 4 methods | Direct invocation | ✅ `RuntimeError` (not `AttributeError`) |
| `attach_pool` sets `_pool` | Direct invocation | ✅ |
| Import: `Indexer`, `Retriever`, `Generator`, `RAGEngine` | Import test | ✅ |
| Import: `get_rag_engine` | Import test | ✅ |
| `evaluate_raw` — `{"claims": []}` defaults declined to False | Unit test | ✅ |
| `evaluate_raw` — `{"declined": false, "claims": []}` accepted | Unit test | ✅ |

---

## Declaration of Missing Infrastructure

**PostgreSQL/pgvector is not available in this environment.** The full database
round trip (index → persist → retrieve → verify) could not be executed. This is
declared, not concealed, per the acceptance criteria.

The integration test suite (`test_integration.py`) is ready to execute against a
real PostgreSQL/pgvector instance when one becomes available.
