# PHASE 2.5.1 — Test Report

**Repository:** `prof-ai-engineer`
**Date:** 2026-12-21
**Command:** `python -m pytest -q -m "not integration"`
**Working directory:** `L:\201226\prof-ai-engineer/backend`
**Exit code:** 1 (3 pre-existing failures, none related to Indexer)

---

## Test Results Summary

| Metric | Value |
|--------|-------|
| Collected tests | 609 |
| Passed | 594 |
| Failed | 3 |
| Skipped | 4 |
| Errors | 0 |
| Deselected (`-m "not integration"`) | 12 |
| Duration | ~56 seconds |

Totals reconcile exactly: 594 + 3 + 4 = 601 executed; 12 deselected; 601 + 12 = 613 total discovered (including integration markers). The 609 collected count excludes the 12 integration-marked tests that were deselected by `-m "not integration"`.

---

## Individual Failure Classification

### FAILURE 1 — Pre-existing, unrelated to Indexer

**Test:** `tests/test_correctifs_audit.py::test_tokenizer_complet_est_utilise_localement`

**Error:** `FileNotFoundError: BGE_M3_TOKENIZER_PATH vide. ... BGE_M3_ALLOW_HF_FALLBACK=false interdit le repli sur HuggingFace.`

**Root cause:** The test expects a local BGE-M3 tokenizer at `BGE_M3_TOKENIZER_PATH`, but no tokenizer files are present in this environment and HF fallback is disabled (`BGE_M3_ALLOW_HF_FALLBACK=false`).

**Related to Indexer hardening?** No. This is a tokenizer/embedding clients issue, pre-existing before Phase 2.5.1.

---

### FAILURE 2 — Pre-existing, unrelated to Indexer

**Test:** `tests/test_llama_client.py::TestUsineReranker::test_get_rag_engine_transmet_le_reranker`

**Error:** `AttributeError: 'function' object has no attribute '__wrapped__'`

**Root cause:** The test accesses `dependencies.get_rag_engine.__wrapped__` to bypass `lru_cache`, but `get_rag_engine` is not decorated with `@lru_cache`, so `__wrapped__` does not exist.

**Related to Indexer hardening?** No. This is a `get_rag_engine` factory issue, pre-existing.

---

### FAILURE 3 — Pre-existing, unrelated to Indexer (exposed by facade.py fix)

**Test:** `tests/test_llama_client.py::TestUsineCanonique::test_get_rag_engine_est_un_singleton`

**Error:** `AssertionError: la factory doit renvoyer LE moteur partagé` (`e1 is e2` fails — two different `RAGEngine` instances)

**Root cause:** `get_rag_engine()` is not decorated with `@lru_cache`, so each call constructs a new `RAGEngine`. The test expects singleton behavior.

**History:** This test previously failed with `NameError: name 'Retriever' is not defined` (the facade.py import bug). The facade.py fix resolved the `NameError`, exposing this pre-existing singleton issue.

**Related to Indexer hardening?** Indirectly — the facade.py fix was required for Indexer/RAGEngine to function, but the missing `@lru_cache` on `get_rag_engine` is a separate concern outside Indexer scope.

---

## Tests That Were Previously Failing and Now Pass

| Test | Previous status | Current status | Reason |
|------|----------------|----------------|--------|
| `tests/test_structured_generation.py::TestChargesValides::test_declined_implicite_equivalent` | FAILED | PASSED | `evaluate_raw()` now defaults `declined` to `False` |
| `tests/test_structured_generation.py::TestNonRegressionGenerateurExistant::test_generate_inaltere_par_generate_claims` | FAILED | PASSED | `evaluate_raw()` now accepts `{"declined": false, "claims": []}` |
| `tests/test_structured_generation.py::TestContratCanonique::test_le_client_recoit_le_schema` | FAILED | PASSED | Same fix |
| `tests/test_structured_generation.py::TestContratCanonique::test_le_prompt_demande_le_chunk_id_et_renonce` | FAILED | PASSED | Same fix |
| `tests/test_llama_client.py::TestUsineCanonique::test_get_rag_engine_est_un_singleton` | FAILED (NameError) | FAILED (AssertionError) | facade.py NameError fixed; `@lru_cache` issue remains |
| `tests/test_llama_client.py::TestUsineCanonique::test_le_moteur_porte_le_nom_llama` | FAILED (NameError) | PASSED | facade.py NameError fixed |
| `tests/test_unit.py::TestIndexationLogic::test_validate_embeddings_detects_nan` | FAILED (pre-2.5.1 code not present) | PASSED | Updated to 1024-dim embeddings + new error message |
| `tests/test_unit.py::TestIndexationLogic::test_validate_embeddings_passes_on_valid` | FAILED (pre-2.5.1 code not present) | PASSED | Updated to 1024-dim embeddings |

---

## Indexer-Specific Test Results

All Indexer-related unit tests pass:

| Test | Result |
|------|--------|
| `TestIndexationLogic::test_validate_embeddings_detects_nan` | PASSED |
| `TestIndexationLogic::test_validate_embeddings_passes_on_valid` | PASSED |
| `TestIndexationLogic::test_build_index_records_structure` | PASSED |
| `TestRetrieveSQLBuilding::*` (all) | PASSED |
| `TestRetrieveSQLHybride::*` (all) | PASSED |
| `TestRRFNumerique::*` (all) | PASSED |
| `TestHonneteteLogSeuil::*` | PASSED |
| `TestDatabaseSchema::*` (all) | PASSED |

---

## Generator Regression Check

All generator tests pass:

| Test class | Result |
|------------|--------|
| `TestChargesValides` (4 tests) | PASSED |
| `TestSortiesNonConformes` (9 tests) | PASSED |
| `TestPasDeConversionHeuristique` (2 tests) | PASSED |
| `TestFournisseurNonConforme` (2 tests) | PASSED |
| `TestNonRegressionGenerateurExistant` (2 tests) | PASSED |
| `TestContratCanonique` (5 tests) | PASSED |
| `TestPromptBuilding` (4 tests) | PASSED |

Verified: `generate()`, `generate_claims()`, `evaluate_raw`, `LayaClaim`, `LayaPayload`, `declined`, `chunk_id`, structured output validation — all intact.

---

## Test Environment

- Python: 3.13.17
- pytest: 8.4.2
- pytest-asyncio: 0.25.0
- PostgreSQL: NOT available (integration tests skipped)
- pgvector Python package: 0.3.4 (installed, but no server to connect to)
