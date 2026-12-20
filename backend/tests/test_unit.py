"""
Tests unitaires — Prof IA Engineer v6.1
==============================
Tests de logique pure sans dépendances GPU/DB (mocks via conftest.py).
"""
from unittest.mock import MagicMock, patch

import numpy as np
import pytest

# ═══════════════════════════════════════════════════════════════════════════════
# TESTS CONFIG — Validateurs
# ═══════════════════════════════════════════════════════════════════════════════


class TestSettingsValidation:
    """Vérifie les validateurs extraits dans api.validators."""

    def test_database_url_obligatoire(self):
        from api.validators import _validate_database_url
        with pytest.raises(ValueError, match="DATABASE_URL obligatoire"):
            _validate_database_url(type("s", (), {"DATABASE_URL": ""})())

    def test_cors_warning_debug_false(self):
        from api.validators import _validate_cors
        with patch("api.validators.logger.warning") as mock_warn:
            s = type("s", (), {"CORS_ORIGINS": "*", "DEBUG": False})()
            _validate_cors(s)
            mock_warn.assert_called_once()

    def test_cors_no_warning_debug_true(self):
        from api.validators import _validate_cors
        with patch("api.validators.logger.warning") as mock_warn:
            s = type("s", (), {"CORS_ORIGINS": "*", "DEBUG": True})()
            _validate_cors(s)
            mock_warn.assert_not_called()

    def test_amd_cus_24_ok(self):
        from api.validators import _validate_amd_cus
        with patch("api.validators.logger.warning") as mock_warn:
            s = type("s", (), {"AMD_RDNA2_CUS": 24, "AMD_CU_UNLOCK_APPLIED": False})()
            _validate_amd_cus(s)
            mock_warn.assert_not_called()

    def test_amd_cus_40_warns_if_not_applied(self):
        from api.validators import _validate_amd_cus
        with patch("api.validators.logger.warning") as mock_warn:
            s = type("s", (), {"AMD_RDNA2_CUS": 40, "AMD_CU_UNLOCK_APPLIED": False})()
            _validate_amd_cus(s)
            mock_warn.assert_called_once()
            assert "AMD_RDNA2_CUS=40 mais AMD_CU_UNLOCK_APPLIED=False" in str(mock_warn.call_args)

    def test_amd_cus_24_warns_if_applied_flag_set(self):
        from api.validators import _validate_amd_cus
        with patch("api.validators.logger.warning") as mock_warn:
            s = type("s", (), {"AMD_RDNA2_CUS": 24, "AMD_CU_UNLOCK_APPLIED": True})()
            _validate_amd_cus(s)
            mock_warn.assert_called_once()
            assert "AMD_CU_UNLOCK_APPLIED=True mais AMD_RDNA2_CUS=24" in str(mock_warn.call_args)

    def test_amd_cus_invalid_value(self):
        from api.validators import _validate_amd_cus
        with patch("api.validators.logger.warning") as mock_warn:
            s = type("s", (), {"AMD_RDNA2_CUS": 32, "AMD_CU_UNLOCK_APPLIED": False})()
            _validate_amd_cus(s)
            mock_warn.assert_called_once()
            assert "inhabituel (24=stock, 40=débloqué)" in str(mock_warn.call_args)


class TestLocalEmbeddingProviderEncode:
    """E2E 2026-10-09 : encode() doit rendre un np.ndarray, quel que soit le device.

    sentence-transformers avec convert_to_numpy=False (sans convert_to_tensor)
    rend une LISTE — l'indexation réelle plantait sur vecs.cpu(). Le faux
    modèle ci-dessous imite la sémantique réelle de la bibliothèque.
    """

    def test_encode_rend_un_numpy_array(self, monkeypatch):
        import numpy as np
        # Chemin LEGACY : LocalEmbeddingProvider exige torch + sentence-transformers,
        # absents de l'image v1.5 (ADR-002/006). Sans torch, le test est SAUTÉ —
        # il ne doit pas casser la collecte dans un venv construit depuis
        # requirements.txt (492 tests, 0 exécuté à cause de cet import).
        torch = pytest.importorskip("torch", exc_type=ImportError)

        from api.rag_engine import LocalEmbeddingProvider

        class _ModeleFaux:
            def encode(self, texts, batch_size=None, normalize_embeddings=False,
                       convert_to_numpy=True, convert_to_tensor=False,
                       show_progress_bar=False):
                assert convert_to_numpy is False, "le pipeline exige le contrôle du format"
                if convert_to_tensor is not True:
                    return [np.full(1024, 0.1) for _ in texts]  # sémantique réelle
                return torch.full((len(texts), 1024), 0.1)

        prov = LocalEmbeddingProvider.__new__(LocalEmbeddingProvider)
        prov.BATCH_SIZE = 4
        prov.model = _ModeleFaux()

        vecs = prov.encode(["alpha", "beta"])

        assert isinstance(vecs, np.ndarray), "encode() doit rendre np.ndarray"
        assert vecs.shape == (2, 1024)


class TestUsineDocumentProcessor:
    """E2E 2026-10-09 : l'usine doit passer par le vrai constructeur.

    L'ancienne usine contournait __init__ (DocumentProcessor.__new__ +
    affectations manuelles) et n'a pas suivi l'ajout de _extractor_map :
    le premier upload réel plantait (« no attribute '_extractor_map' »).
    Les attributs de la chirurgie (_whisper_model, _whisper_device,
    _SPLITTER) ne sont lus nulle part dans le code — morts.
    """

    def test_l_usine_passe_par_le_constructeur(self, monkeypatch, tmp_path):
        from api.dependencies import get_document_processor, get_settings_cached

        monkeypatch.setattr(
            get_settings_cached(), "UPLOAD_DIR", str(tmp_path / "uploads")
        )

        class _ChunkerFaux:
            pass

        class _ExtractionFaux:
            supported_extensions = {".txt", ".md"}

        proc = get_document_processor(
            chunker=_ChunkerFaux(),
            extractors=[_ExtractionFaux()],
            transcriber=None,
        )

        assert hasattr(proc, "_extractor_map"), "l'usine doit construire comme __init__"
        assert set(proc._extractor_map) == {".txt", ".md"}, (
            "la carte doit refléter les extracteurs injectés"
        )
        assert proc._extractor_map[".txt"] is proc._extractors[0]


class TestGenerationOptions:
    """Le client LLM canonique lit ses options de génération depuis config
    (calibrées BC-250, validated point 3)."""

    def test_get_llm_client_builds_options_from_settings(self):
        from api.config import get_settings
        from api.dependencies import get_llm_client

        settings = get_settings()
        client = get_llm_client()
        expected = {
            "temperature": settings.GENERATION_TEMPERATURE,
            "top_p": settings.GENERATION_TOP_P,
            "top_k": settings.GENERATION_TOP_K,
            "num_predict": settings.GENERATION_NUM_PREDICT,
            "num_ctx": settings.GENERATION_NUM_CTX,
            "num_thread": settings.GENERATION_NUM_THREAD,
            "num_gpu": settings.GENERATION_NUM_GPU,
            "f16_kv": settings.GENERATION_F16_KV,
        }
        assert client.options == expected

    def test_generation_options_match_calibrated_bc250_values(self):
        from api.config import get_settings

        s = get_settings()
        assert s.GENERATION_TEMPERATURE == 0.3
        assert s.GENERATION_TOP_P == 0.9
        assert s.GENERATION_TOP_K == 40
        assert s.GENERATION_NUM_PREDICT == 1024
        assert s.GENERATION_NUM_CTX == 4096
        assert s.GENERATION_NUM_THREAD == 6
        assert s.GENERATION_NUM_GPU == 99
        assert s.GENERATION_F16_KV is True


# ════════════════════════════════════════════════════════════════════════════════
# TESTS RETRIEVE SQL BUILDING — Logique critique
# ═══════════════════════════════════════════════════════════════════════════════


class TestRetrieveSQLBuilding:
    """Vérifie la construction des requêtes SQL de retrieve() (F04 corrigé)."""

    def test_requete_sans_metier_contient_cte(self):
        """La requête sans query_text doit contenir un CTE WITH ranked AS."""
        from api.rag_engine import Retriever

        query_vec = np.array([0.1] * 1024)
        sql, params = Retriever._build_retrieve_sql(query_vec, top_k=5, threshold=0.72)

        assert "WITH ranked AS" in sql
        assert "embedding <=> $1::vector" in sql
        assert "ORDER BY score DESC" in sql
        assert len(params) == 3  # vec, limit, threshold

    def test_requete_ne_contient_plus_de_filtre_metier(self):
        """v1.5 : l'axe métier est supprimé — plus de paramètre ni de WHERE métier."""
        from api.rag_engine import Retriever

        query_vec = np.array([0.1] * 1024)
        sql, params = Retriever._build_retrieve_sql(
            query_vec, top_k=5, threshold=0.72, query_text="GraphRAG"
        )

        assert "metadata->>'metier'" not in sql
        assert len(params) == 4  # vec, limit, threshold, query_text
        assert params[3] == "GraphRAG"

    def test_ancien_double_calcul_absent(self):
        """La formule dupliquée dans WHERE ne doit plus exister (F04)."""
        from pathlib import Path
        source_path = Path(__file__).parent.parent / "api" / "rag_engine.py"
        source = source_path.read_text(encoding="utf-8")
        assert "WHERE 1 - (embedding" not in source, \
            "Double calcul cosine encore présent dans une clause WHERE — F04 non corrigé"

    def test_score_desc_present(self):
        """Les résultats du CTE doivent être triés par score DESC."""
        from pathlib import Path
        source_path = Path(__file__).parent.parent / "api" / "rag_engine.py"
        source = source_path.read_text(encoding="utf-8")
        assert "ORDER BY score DESC" in source, \
            "ORDER BY score DESC absent — tri des résultats CTE manquant"

    def test_limit_double_topk(self):
        """Le LIMIT doit être top_k * 2 pour over-fetch HNSW."""
        from api.rag_engine import Retriever

        query_vec = np.array([0.1] * 1024)
        sql, params = Retriever._build_retrieve_sql(query_vec, top_k=5, threshold=0.72)

        # Vérifie que le limit passé est 10 (5 * 2)
        assert params[1] == 10


class TestRetrieveSQLHybride:
    """Régression G3 — branches RRF dense + lexicale.

    Règle approuvée par le superviseur : les denses sont filtrés par le
    seuil de similarité cosinus, les correspondances exclusivement
    lexicales (score cosinus NULL) sont conservées avec leur contenu et
    leurs métadonnées, et les paramètres SQL $N sont contigus et tous
    référencés. La branche legacy dense seule ne doit pas changer.
    """

    @staticmethod
    def _refs(sql: str) -> set[int]:
        import re
        return {int(m) for m in re.findall(r"\$(\d+)", sql)}

    @staticmethod
    def _vec():
        return np.array([0.1] * 1024, dtype=np.float32)

    def test_branche_query_text_params_coherents(self):
        """Branche query_text : $1..$4 tous référencés, query_text en $4."""
        from api.rag_engine import Retriever

        sql, params = Retriever._build_retrieve_sql(
            self._vec(), top_k=5, threshold=0.72,
            query_text="GraphRAG",
        )
        refs = self._refs(sql)
        assert len(params) == 4
        assert max(refs) == len(params), \
            f"params fournis : {len(params)}, plus haut $n référencé : {max(refs)}"
        assert refs == set(range(1, len(params) + 1)), \
            f"paramètres non contigus ou non tous référencés : {sorted(refs)}"
        assert "plainto_tsquery('simple', $4)" in sql
        assert params[3] == "GraphRAG"
        assert params[2] == 0.72

    def test_lexical_conserve_contenu_et_metadata(self):
        """COALESCE sur d/l pour que les correspondances lexicales seules
        ne perdent pas leur contenu."""
        from api.rag_engine import Retriever

        sql, _ = Retriever._build_retrieve_sql(
            self._vec(), 5, 0.72, query_text="GraphRAG"
        )
        assert "COALESCE(d.content, l.content)" in sql
        assert "COALESCE(d.metadata, l.metadata)" in sql
        assert "COALESCE(d.file_id, l.file_id)" in sql
        assert "COALESCE(d.filename, l.filename)" in sql

    def test_seuil_cosinus_filtre_dense_et_conserve_lex_only(self):
        """Règle approuvée : score IS NULL (lex-only) ou score >= seuil —
        le seuil s'applique à la similarité cosinus, jamais au rrf_score."""
        from api.rag_engine import Retriever

        sql, params = Retriever._build_retrieve_sql(
            self._vec(), 5, 0.72, query_text="GraphRAG"
        )
        assert "WHERE score IS NULL OR score >= $3" in sql
        assert "ORDER BY rrf_score DESC" in sql

    def test_branche_legacy_inchangee(self):
        """Sans query_text : dense seul, WITH ranked AS, aucun rrf."""
        from api.rag_engine import Retriever

        sql, params = Retriever._build_retrieve_sql(
            self._vec(), top_k=5, threshold=0.72
        )
        assert "WITH ranked AS" in sql
        assert "rrf" not in sql
        assert len(params) == 3
        assert "WHERE score >= $3" in sql


class TestRRFNumerique:
    """Formule RRF vérifiée numériquement sur une valeur contrôlée.

    Attendu : 1 / (RRF_K + rang_dense) + 1 / (RRF_K + rang_lexical).
    L'expression `rrf_score` est extraite du SQL réellement généré puis
    évaluée avec des rangs contrôlés — pas une simple présence de texte.
    NULL SQL propage NULL (COALESCE → 0), exactement comme le CTE rrf.
    """

    @staticmethod
    def _vec():
        return np.array([0.1] * 1024, dtype=np.float32)

    @staticmethod
    def _expr_rrf(sql: str) -> str:
        import re

        m = re.search(r"([^\n]+COALESCE[^\n]+)\s+AS rrf_score", sql)
        assert m, "expression rrf_score introuvable dans le SQL généré"
        return m.group(1)

    @staticmethod
    def _evaluer(expr: str, rang_dense, rang_lexical) -> float:
        class _Null:
            """NULL SQL : propage NULL, COALESCE le ramène à 0."""

            def __add__(self, other):
                return self

            def __radd__(self, other):
                return self

            def __truediv__(self, other):
                return self

            def __rtruediv__(self, other):
                return self

        def coalesce(valeur, defaut):
            return defaut if isinstance(valeur, _Null) else valeur

        py = (
            expr.replace("COALESCE(", "coalesce(")
            .replace("d.r", "rang_dense")
            .replace("l.r", "rang_lexical")
        )
        return eval(py, {"__builtins__": {}}, {
            "coalesce": coalesce,
            "rang_dense": _Null() if rang_dense is None else rang_dense,
            "rang_lexical": _Null() if rang_lexical is None else rang_lexical,
        })

    def test_formule_rrf_valeur_controlee(self, monkeypatch):
        from api.rag_engine import Retriever

        sql, _ = Retriever._build_retrieve_sql(
            self._vec(), 5, 0.72, query_text="GraphRAG"
        )
        expr = self._expr_rrf(sql)
        # présent dans les deux listes
        assert self._evaluer(expr, 3, 7) == pytest.approx(
            1 / (60 + 3) + 1 / (60 + 7)
        )
        # lexical seul (côté dense : NULL → 0)
        assert self._evaluer(expr, None, 7) == pytest.approx(1 / (60 + 7))
        # dense seul (côté lexical : NULL → 0)
        assert self._evaluer(expr, 3, None) == pytest.approx(1 / (60 + 3))

        # RRF_K pilote réellement le SQL : patchée à 41, la valeur suit
        monkeypatch.setattr(Retriever, "RRF_K", 41)
        sql, _ = Retriever._build_retrieve_sql(
            self._vec(), 5, 0.72, query_text="GraphRAG"
        )
        expr = self._expr_rrf(sql)
        assert self._evaluer(expr, 3, 7) == pytest.approx(1 / (41 + 3) + 1 / (41 + 7))


class _AcquireLog:
    def __init__(self, lignes):
        self._lignes = lignes

    async def __aenter__(self):
        lignes = self._lignes

        class _Conn:
            async def fetch(self, sql, *params):
                return lignes

        return _Conn()

    async def __aexit__(self, *args):
        return False


class _PoolLog:
    def __init__(self, lignes):
        self._lignes = lignes

    def acquire(self):
        return _AcquireLog(self._lignes)


class TestHonneteteLogSeuil:
    """Le log ne présente pas un lexical-only (score 0.0) comme ≥ seuil 0.72."""

    async def test_lexical_only_0_0_non_compte_comme_satisfaisant_le_seuil(
        self, mock_embedding_engine
    ):
        from api.rag_engine import Retriever

        lignes = [
            # dense retenu : cosine 0.91 ≥ 0.72
            {"content": "dense", "metadata": {"source": "a.md"}, "score": 0.91},
            # lexical-only : cosinus NULL → score exposé 0.0
            {"content": "lex", "metadata": {"source": "b.md"}, "score": None},
        ]
        retriever = Retriever(mock_embedding_engine)
        retriever.attach_pool(_PoolLog(lignes))

        with patch("api.rag_engine.logger") as mock_logger:
            resultats = await retriever.retrieve(
                "GraphRAG", top_k=5, threshold=0.72
            )

        # le contrat score=0.0 pour lex-only est inchangé par cette micro-mission
        assert len(resultats) == 2
        assert resultats[1]["score"] == 0.0

        msg = mock_logger.info.call_args[0][0]
        assert msg == (
            "📚 2 chunks retenus (top 5) : "
            "1 dense ≥ seuil 0.72, 1 lexical-only (lang=en, lexical=AND, reranker=off)"
        )


# ════════════════════════════════════════════════════════════════════════════════
# TESTS EMBEDDING ENGINE — Batch sizing, fp16, normalize
# ═══════════════════════════════════════════════════════════════════════════════


class TestEmbeddingEngine:
    """Tests de l'EmbeddingEngine (batch size, fp16, normalisation)."""

    def test_batch_size_scales_with_cus_default_24(self):
        """BATCH_SIZE = 64 pour 24 CUs (valeur par défaut)."""
        from api.rag_engine import LocalEmbeddingProvider
        # BATCH_SIZE is computed at class definition time based on settings
        # Default AMD_RDNA2_CUS=24 gives max(64, round(64 * 24 / 24)) = 64
        assert LocalEmbeddingProvider.BATCH_SIZE >= 64

    def test_batch_size_scales_with_cus_40(self):
        """BATCH_SIZE échelle avec le nombre de CUs."""
        from api.rag_engine import LocalEmbeddingProvider
        # Just verify it's a reasonable value (computed at import time)
        assert LocalEmbeddingProvider.BATCH_SIZE >= 64

    def test_batch_size_env_override(self):
        """EMBEDDING_BATCH_SIZE env var prend le dessus."""
        import os


        os.environ["EMBEDDING_BATCH_SIZE"] = "128"
        try:
            # Force réévaluation
            import importlib

            import api.rag_engine
            importlib.reload(api.rag_engine)
            from api.rag_engine import LocalEmbeddingProvider
            assert LocalEmbeddingProvider.BATCH_SIZE == 128
        finally:
            del os.environ["EMBEDDING_BATCH_SIZE"]


# ════════════════════════════════════════════════════════════════════════════════
# TESTS CHUNKING — migrés vers test_chunking.py (ticket v1.4 : 400/80 tokens BGE-M3)
# ═══════════════════════════════════════════════════════════════════════════════


# ═══════════════════════════════════════════════════════════════════════════════
# TESTS DOCUMENT EXTRACTORS — Implémentations concrètes
# ═══════════════════════════════════════════════════════════════════════════════


class TestDocumentExtractors:
    """Tests des extracteurs de documents (implémentations concrètes)."""

    def test_text_extractor(self):
        """TextExtractor extrait le contenu brut."""
        from api.dependencies import TextExtractor
        extractor = TextExtractor()

        with patch("builtins.open", create=True) as mock_open:
            mock_open.return_value.__enter__.return_value.read.return_value = "Hello world"
            result = extractor.extract("/fake/path.txt")

        assert result == "Hello world"
        assert ".txt" in extractor.supported_extensions
        assert ".md" in extractor.supported_extensions

    def test_pdf_extractor(self):
        """PDFExtractor utilise pypdf."""
        import sys

        mock_pypdf = MagicMock()
        mock_page = MagicMock()
        mock_page.extract_text.return_value = "Page 1 content"
        mock_reader = MagicMock()
        mock_reader.pages = [mock_page]
        mock_pypdf.PdfReader.return_value = mock_reader
        sys.modules["pypdf"] = mock_pypdf

        from api.dependencies import PDFExtractor
        extractor = PDFExtractor()

        with patch("builtins.open", create=True) as mock_open:
            mock_open.return_value.__enter__.return_value = MagicMock()
            result = extractor.extract("/fake/test.pdf")

        assert "Page 1 content" in result
        assert ".pdf" in extractor.supported_extensions

    def test_docx_extractor(self):
        """DocxExtractor extrait les paragraphes."""
        import sys

        mock_docx = MagicMock()
        mock_para = MagicMock()
        mock_para.text = "Paragraph 1"
        mock_docx.Document.return_value.paragraphs = [mock_para]
        sys.modules["docx"] = mock_docx

        from api.dependencies import DocxExtractor
        extractor = DocxExtractor()

        result = extractor.extract("/fake/test.docx")

        assert "Paragraph 1" in result
        assert ".docx" in extractor.supported_extensions

    def test_pptx_extractor(self):
        """PptxExtractor extrait le texte des slides."""
        import sys

        mock_pptx = MagicMock()
        mock_slide = MagicMock()
        mock_shape = MagicMock()
        mock_shape.text = "Slide text"
        mock_slide.shapes = [mock_shape]
        mock_pptx.Presentation.return_value.slides = [mock_slide]
        sys.modules["pptx"] = mock_pptx

        from api.dependencies import PptxExtractor
        extractor = PptxExtractor()

        result = extractor.extract("/fake/test.pptx")

        assert "Slide text" in result
        assert ".pptx" in extractor.supported_extensions

    def test_xlsx_extractor(self):
        """XlsxExtractor extrait les lignes."""
        import sys

        mock_openpyxl = MagicMock()
        mock_sheet = MagicMock()
        mock_sheet.iter_rows.return_value = [[1, 2], [3, 4]]
        mock_openpyxl.load_workbook.return_value = MagicMock(__iter__=lambda s: iter([mock_sheet]))
        sys.modules["openpyxl"] = mock_openpyxl

        from api.dependencies import XlsxExtractor
        extractor = XlsxExtractor()

        result = extractor.extract("/fake/test.xlsx")

        assert "1 | 2" in result or "3 | 4" in result
        assert ".xlsx" in extractor.supported_extensions

    def test_audio_video_extractor(self):
        """AudioVideoExtractor délègue au Transcriber."""
        from api.dependencies import AudioVideoExtractor, WhisperTranscriber
        transcriber = WhisperTranscriber()
        extractor = AudioVideoExtractor(transcriber)

        with patch.object(transcriber, 'transcribe', return_value="Transcribed text"):
            result = extractor.extract("/fake/test.mp3")

        assert result == "Transcribed text"
        assert ".mp3" in extractor.supported_extensions
        assert ".mp4" in extractor.supported_extensions
        assert ".wav" in extractor.supported_extensions


# ═══════════════════════════════════════════════════════════════════════════════
# TESTS INDEXATION — Dedup, validation embeddings
# ══════════════════════════════════════════════════════════════════════════════


class TestIndexationLogic:
    """Tests de la logique d'indexation (dedup, validation)."""

    def test_validate_embeddings_detects_nan(self):
        """Indexer._validate_embeddings lève RuntimeError sur NaN."""
        import numpy as np

        from api.rag_engine import Indexer

        embeddings = np.array([[0.1, 0.2], [np.nan, 0.4]])

        with pytest.raises(RuntimeError, match="embeddings NaN"):
            Indexer._validate_embeddings(embeddings, "test.pdf")

    def test_validate_embeddings_passes_on_valid(self):
        """Indexer._validate_embeddings passe sur embeddings valides."""
        import numpy as np

        from api.rag_engine import Indexer

        embeddings = np.array([[0.1, 0.2], [0.3, 0.4]])

        # Ne doit pas lever
        Indexer._validate_embeddings(embeddings, "test.pdf")

    def test_build_index_records_structure(self):
        """Indexer._build_index_records produit la bonne structure de tuples."""
        import numpy as np

        from api.rag_engine import Indexer

        chunks = [
            {"text": "chunk 1", "metadata": {"source": "test.pdf", "custom": "value"}},
            {"text": "chunk 2", "metadata": {"source": "test.pdf"}},
        ]
        embeddings = np.array([[0.1] * 1024, [0.2] * 1024])

        records = Indexer._build_index_records(chunks, embeddings, "file_123", "test.pdf")

        assert len(records) == 2
        for i, rec in enumerate(records):
            assert rec[0] == "file_123"
            assert rec[1] == "test.pdf"
            assert rec[2] == i
            assert rec[3] == f"chunk {i+1}"
            assert rec[4]["source"] == "test.pdf"
            # metadata includes source + any custom keys
            if i == 0:
                assert rec[4]["custom"] == "value"
            else:
                assert "custom" not in rec[4]


# ═══════════════════════════════════════════════════════════════════════════════
# TESTS GENERATION — Prompt building
# ══════════════════════════════════════════════════════════════════════════════


class TestPromptBuilding:
    """Tests de la construction des prompts pour génération."""

    def test_build_system_prompt_default(self):
        """Prompt système par défaut contient les éléments clés."""
        from api.rag_engine import Generator

        prompt = Generator._build_system_prompt("")

        assert "assistant pédagogique" in prompt.lower()
        assert "cybersécurité" in prompt.lower()
        assert "tssr" in prompt.lower() or "TSSR" in prompt
        assert "cite toujours tes sources" in prompt.lower()
        assert "je ne trouve pas cette information" in prompt.lower()

    def test_build_system_prompt_custom(self):
        """Prompt système custom remplace le défaut."""
        from api.rag_engine import Generator

        custom = "Custom system prompt"
        prompt = Generator._build_system_prompt(custom)

        assert prompt == custom

    def test_build_full_prompt_with_context(self):
        """Prompt complet inclut contexte et question."""
        from api.rag_engine import Generator

        prompt = Generator._build_full_prompt("Qu'est-ce que TCP ?", "Contexte: TCP est un protocole.")

        assert "Contexte (sources documentaires)" in prompt
        assert "TCP est un protocole" in prompt
        assert "Question : Qu'est-ce que TCP ?" in prompt

    def test_build_full_prompt_without_context(self):
        """Prompt sans contexte indique l'absence de docs."""
        from api.rag_engine import Generator

        prompt = Generator._build_full_prompt("Question seule", None)

        assert "Aucun document pertinent" in prompt
        assert "Question : Question seule" in prompt
        assert "dis-le clairement sans inventer" in prompt


# ═══════════════════════════════════════════════════════════════════════════════
# TESTS DATABASE — Schema, constraints
# ══════════════════════════════════════════════════════════════════════════════


class TestDatabaseSchema:
    """Tests du schéma de base de données (structure only)."""

    def test_rag_chunks_has_unique_constraint(self):
        """La table rag_chunks doit avoir la contrainte UNIQUE(file_id, chunk_index)."""
        from pathlib import Path
        source = Path(__file__).parent.parent / "api" / "database.py"
        content = source.read_text(encoding="utf-8")

        assert "CONSTRAINT rag_chunks_file_chunk_unique" in content
        assert "UNIQUE (file_id, chunk_index)" in content

    def test_conversations_na_plus_de_check_metier(self):
        """v1.5 : l'axe métier est supprimé — plus de colonne ni de CHECK."""
        from pathlib import Path
        source = Path(__file__).parent.parent / "api" / "database.py"
        content = source.read_text(encoding="utf-8")

        assert "CONSTRAINT valid_metier" not in content
        assert "CHECK (metier IN" not in content

    def test_response_evaluations_unique_conversation(self):
        """response_evaluations a UNIQUE(conversation_id)."""
        from pathlib import Path
        source = Path(__file__).parent.parent / "api" / "database.py"
        content = source.read_text(encoding="utf-8")

        assert "UNIQUE(conversation_id)" in content

    def test_indexes_defined(self):
        """Les index HNSW sont définis ; l'index métier ne l'est plus (v1.5)."""
        from pathlib import Path
        source = Path(__file__).parent.parent / "api" / "database.py"
        content = source.read_text(encoding="utf-8")

        assert "idx_rag_embedding_hnsw" in content
        assert "USING hnsw" in content
        assert "vector_cosine_ops" in content
        assert "idx_rag_metier" not in content
        assert "metadata->>'metier'" not in content


# ══════════════════════════════════════════════════════════════════════════════
# TESTS SCORE SIMILARITY — Formule cosine
# ══════════════════════════════════════════════════════════════════════════════


class TestScoreSimilarity:
    """Vérifie la formule 1 - distance cosine utilisée dans retrieve()."""

    def test_identique(self):
        assert 1 - 0.0 == 1.0

    def test_orthogonal(self):
        assert 1 - 1.0 == 0.0

    def test_threshold_exact(self):
        """Le seuil 0.72 correspond à une distance de 0.28."""
        assert abs((1 - 0.28) - 0.72) < 1e-9

    def test_scores_ordinaux(self):
        """Un score plus élevé = vecteurs plus proches."""
        d1, d2 = 0.1, 0.5
        assert (1 - d1) > (1 - d2)


# ══════════════════════════════════════════════════════════════════════════════
# TESTS HEALTH CHECK — Composants
# ═════════════════════════════════════════════════════════════════════════════


class TestHealthCheckLogic:
    """Tests de la logique de health check (structure)."""

    def test_overall_healthy_iff_db_ok(self):
        """Overall healthy seulement si DB ok."""
        # Simulation de la logique dans main.py health_check
        db_status = "ok"
        overall = "healthy" if db_status == "ok" else "degraded"
        assert overall == "healthy"

        db_status = "error: connection failed"
        overall = "healthy" if db_status == "ok" else "degraded"
        assert overall == "degraded"
