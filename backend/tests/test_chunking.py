"""
Tests chunking — paramètres expérimentaux 400 tokens / overlap 80 tokens (BGE-M3).

Décision XZ (ticket chunking v1.4) : contrairement au reste de la suite
(conftest.py mocke `transformers`), ces tests utilisent le VRAI tokenizer
BGE-M3. Plafond et overlap sont mesurés en tokens du même tokenizer que
les embeddings — jamais via len(), jamais via un tokenizer factice.

400/80 sont des valeurs expérimentales (ROADMAP, non verrouillées). Le
mécanisme token-based doit être validé ; l'overlap effectif dépend de la
granularité des splits et est à caractériser, non garanti.
"""
import sys

# conftest.py mocke `transformers` pour alléger les imports des tests unitaires.
# Ce module a besoin du VRAI tokenizer BGE-M3 → on retire le mock transformers.
for _mocked in [m for m in list(sys.modules)
                if m == "transformers" or m.startswith("transformers.")]:
    del sys.modules[_mocked]

import pytest  # noqa: E402

pytest.importorskip("transformers", reason="vrai tokenizer BGE-M3 requis")
from transformers import AutoTokenizer  # noqa: E402

MODEL_NAME = "BAAI/bge-m3"  # tokenizer du CHUNKING (décision XZ) — épinglé,
# indépendant du modèle d'embeddings (:8082 = Qwen3 depuis G6-T02)
CHUNK_SIZE = 400
CHUNK_OVERLAP = 80


def _long_texte_technique(n_paragraphes: int = 40) -> str:
    """Texte technique FR structuré : ~2 400 tokens BGE-M3 (>> plafond 400)."""
    phrases = [
        "Le pare-feu applicatif inspecte les flux HTTP en profondeur.",
        "La segmentation réseau limite la propagation latérale des attaques.",
        "Un hameçonnage ciblé exploite la confiance des utilisateurs légitimes.",
        "Les journaux d'audit doivent être conservés au moins une année entière.",
        "Le principe du moindre privilège réduit la surface d'attaque globale.",
    ]
    paragraphes = [
        " ".join(f"[P{i}] {p}" for p in phrases) for i in range(n_paragraphes)
    ]
    return "\n\n".join(paragraphes)


def _overlap_textuel(precedent: str, suivant: str, max_chars: int = 800) -> str:
    """Plus long suffixe de `precedent` qui préfixe `suivant`.

    Le splitter reconstruit l'overlap à partir des splits finaux de
    `precedent` : il apparaît donc comme suffixe exact de l'un et
    préfixe exact de l'autre.
    """
    limite = min(len(precedent), len(suivant), max_chars)
    for k in range(limite, 0, -1):
        candidat = precedent[-k:]
        if suivant.startswith(candidat):
            return candidat
    return ""


@pytest.fixture(scope="module")
def tokenizer():
    """Vrai tokenizer BGE-M3 — même dépôt que le modèle d'embeddings."""
    return AutoTokenizer.from_pretrained(MODEL_NAME)


@pytest.fixture(scope="module")
def ntok(tokenizer):
    """Longueur en tokens BGE-M3 (sans tokens spéciaux) — même mesure que le splitter."""
    def _ntok(text: str) -> int:
        return len(tokenizer.encode(text, add_special_tokens=False))
    return _ntok


@pytest.fixture(scope="module")
def chunker(tokenizer):
    from api.dependencies import DefaultChunker

    return DefaultChunker(CHUNK_SIZE, CHUNK_OVERLAP, tokenizer=tokenizer)


@pytest.fixture(scope="module")
def chunks_longs(chunker):
    return chunker.chunk(_long_texte_technique(), "guide_securite.txt", "text")


class TestContratDeDecoupage:
    """Structure des chunks : forme stable consommée par Indexer._build_index_records."""

    def test_texte_court_reste_entier(self, chunker):
        chunks = chunker.chunk("Bonjour monde.", "test.txt", "text")
        assert len(chunks) == 1
        assert chunks[0]["text"] == "Bonjour monde."

    def test_texte_vide_retourne_liste_vide(self, chunker):
        assert chunker.chunk("", "test.txt", "text") == []
        assert chunker.chunk("   \n\n  ", "test.txt", "text") == []

    def test_forme_stable_pour_indexation(self, chunks_longs):
        # chunk_index est assigné par position à l'indexation (rag_engine) :
        # la forme du dict (text + metadata) doit rester inchangée.
        for chunk in chunks_longs:
            assert set(chunk.keys()) == {"text", "metadata"}
            assert isinstance(chunk["metadata"], dict)

    def test_metadata_conservees(self, chunks_longs, ntok):
        for chunk in chunks_longs:
            meta = chunk["metadata"]
            assert meta["source"] == "guide_securite.txt"
            assert meta["file_type"] == "text"
            assert meta["chunking_method"] == "recursive_token_bge_m3"
            # cible de découpage en tokens (≠ longueur mesurée)
            assert meta["chunk_size"] == CHUNK_SIZE
            # longueur RÉELLE, mesurée avec le même tokenizer que le splitter
            assert meta["chunk_tokens"] == ntok(chunk["text"])


class TestPlafondEtOverlap:
    """Preuves token-based : plafond 400, overlap ~80, continuité du contenu."""

    def test_decoupage_effectif(self, chunks_longs):
        assert len(chunks_longs) > 1

    def test_plafond_dur_400_tokens(self, chunks_longs, ntok):
        for chunk in chunks_longs:
            assert ntok(chunk["text"]) <= CHUNK_SIZE, (
                f"chunk de {ntok(chunk['text'])} tokens > plafond {CHUNK_SIZE}"
            )

    def test_vrai_overlap_en_tokens(self, chunks_longs, ntok):
        """Overlap mesuré en tokens BGE-M3 — comportement réel (caractérisation).

        Le splitter construit l'overlap uniquement à partir de splits entiers
        ≤ chunk_overlap (granularité des séparateurs). L'overlap peut donc
        être 0 selon la granularité. Si un overlap existe, il est borné par
        chunk_overlap et provient de splits entiers.
        """
        for precedent, suivant in zip(chunks_longs, chunks_longs[1:], strict=False):
            overlap = _overlap_textuel(precedent["text"], suivant["text"])
            if not overlap:
                # Caractérisation : absence possible selon granularité
                continue
            overlap_tokens = ntok(overlap)
            assert 0 < overlap_tokens <= CHUNK_OVERLAP
            assert overlap_tokens <= CHUNK_OVERLAP + 20

    def test_overlap_capacite_sur_structure_fine(self, tokenizer, ntok):
        """Capacité : si la granularité le permet, l'overlap est présent et raisonnable."""
        from api.dependencies import DefaultChunker

        # Structure très fine (phrases courtes) pour permettre overlap réel
        petit = DefaultChunker(120, 40, tokenizer=tokenizer)
        phrases = [
            "Alpha traite les logs de sécurité.",
            "Beta corrige les vulnérabilités connues.",
            "Gamma renforce les contrôles d'accès.",
            "Delta vérifie l'intégrité des fichiers.",
            "Epsilon limite les privilèges inutiles.",
        ]
        texte = "\n\n".join(f"[S{s}] {p}" for s, p in enumerate(phrases * 10))
        chunks = petit.chunk(texte, "fine.txt", "text")

        assert len(chunks) > 1
        for precedent, suivant in zip(chunks, chunks[1:], strict=False):
            overlap = _overlap_textuel(precedent["text"], suivant["text"])
            assert overlap
            ot = ntok(overlap)
            # Sur structure fine, l'overlap est dans une plage plausible
            assert ot >= 5 and ot <= 60, f"overlap inattendu {ot}"

    def test_aucune_perte_de_contenu(self, chunks_longs):
        joint = "\n".join(c["text"] for c in chunks_longs)
        # chaque paragraphe source est présent dans au moins un chunk
        for i in range(40):
            assert f"[P{i}]" in joint, f"paragraphe [P{i}] perdu au chunking"
        # continuité aux extrémités
        assert chunks_longs[0]["text"].startswith("[P0] Le pare-feu")
        assert chunks_longs[-1]["text"].endswith("surface d'attaque globale.")


class TestCablageEtFallback:
    """Voie A (production) et fallback DocumentProcessor : même logique token."""

    def test_parametres_contralent_le_decoupage(self, tokenizer, ntok):
        from api.dependencies import DefaultChunker

        petit = DefaultChunker(50, 10, tokenizer=tokenizer)
        chunks = petit.chunk(_long_texte_technique(10), "test.txt", "text")
        assert len(chunks) > 1
        for chunk in chunks:
            assert ntok(chunk["text"]) <= 50

    def test_get_chunker_branche_le_vrai_tokenizer(self):
        from api.dependencies import DefaultChunker, get_chunker

        chunker = get_chunker()
        assert isinstance(chunker, DefaultChunker)
        # voie A : tokenizer chargé depuis le dépôt des embeddings
        assert chunker._tokenizer.name_or_path.endswith("bge-m3")
        assert chunker._chunk_size == CHUNK_SIZE
        assert chunker._chunk_overlap == CHUNK_OVERLAP

    def test_fallback_document_processor_aligne(self, ntok):
        """Sans chunker injecté, _chunk_text applique la MÊME logique 400/80 tokens."""
        from api.document_processor import DocumentProcessor

        proc = DocumentProcessor.__new__(DocumentProcessor)
        proc._chunker = None
        chunks = proc._chunk_text(_long_texte_technique(10), "doc.pdf", "pdf")
        assert len(chunks) > 1
        for chunk in chunks:
            assert ntok(chunk["text"]) <= CHUNK_SIZE
            assert chunk["metadata"]["chunking_method"] == "recursive_token_bge_m3"
            assert chunk["metadata"]["source"] == "doc.pdf"
            assert chunk["metadata"]["file_type"] == "pdf"
