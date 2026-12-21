"""
Laya Router — Planification de la récupération (G3/G4)

Décide de la stratégie de retrieval avant exécution :
- Intent classification (factuel, procédural, comparatif, exploratoire, hors-sujet)
- Complexity scoring (simple, moyen, complexe)
- RetrievalPlan : top_k, threshold, lexical_variant, use_reranker

Architecture : déterministe, testable, extensible.

NOTE v1.5 : l'axe « métier » (TSSR/AIS/DevOps) est SUPPRIMÉ. Il était mesuré
faux : absent sur 71 % des fichiers, et en contradiction avec `source` dans
64 % des cas où il était présent. La pertinence vient du score de retrieval et
du Quality Gate, pas d'une étiquette posée à l'ingestion.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum


class QueryIntent(StrEnum):
    """Classification de l'intention de la requête."""
    FACTUEL = "factuel"           # "Qu'est-ce que...", "Définition de..."
    PROCEDURAL = "procedural"     # "Comment faire...", "Étapes pour..."
    COMPARATIF = "comparatif"     # "Différence entre...", "Avantages/inconvénients..."
    EXPLORATOIRE = "exploratoire" # "Quelles stratégies...", "État de l'art sur..."
    HORS_SUJET = "hors_sujet"     # Rien à voir avec le corpus


class QueryComplexity(StrEnum):
    """Niveau de complexité estimé."""
    SIMPLE = "simple"         # 1 fait, réponse directe
    MOYEN = "moyen"           # 2-3 faits, synthèse nécessaire
    COMPLEXE = "complexe"     # Multi-sources, raisonnement, comparatif


class RetrievalMode(StrEnum):
    """Mode de récupération."""
    DENSE_SEUL = "dense_seul"           # Vector only (legacy)
    HYBRIDE_AND = "hybride_and"         # Dense + Lexical (AND) - défaut
    HYBRIDE_OR = "hybride_or"           # Dense + Lexical (OR) - exploratoire
    HYBRIDE_RRF = "hybride_rrf"         # Fusion RRF complète


@dataclass(frozen=True)
class RetrievalPlan:
    """Plan d'exécution pour le retriever."""
    # Paramètres de base
    top_k: int = 5
    threshold: float = 0.72

    # Variantes lexicales
    lexical_variant: str = "AND"        # "AND" | "OR"

    # Reranker
    use_reranker: bool = True

    # Métadonnées du plan
    intent: QueryIntent = QueryIntent.FACTUEL
    complexity: QueryComplexity = QueryComplexity.SIMPLE
    mode: RetrievalMode = RetrievalMode.HYBRIDE_AND
    confidence: float = 1.0

    # Raisonnement (pour audit/débogage)
    reasoning: str = ""

    def to_retriever_params(self) -> dict:
        """Convertit en paramètres pour Retriever.retrieve()."""
        return {
            "top_k": self.top_k,
            "threshold": self.threshold,
            "lexical_variant": self.lexical_variant,
            "use_reranker": self.use_reranker,
        }


class LayaRouter:
    """
    Routeur Laya - Décide du plan de retrieval avant exécution.

    Pipeline :
    1. Analyser la requête (mots-clés, structure, entités)
    2. Classifier l'intention
    2. Estimer la complexité
    4. Construire le RetrievalPlan
    5. Retourner le plan + métadonnées pour traçabilité

    Design : déterministe, sans LLM, basé sur règles heuristiques.
    Le LLM n'intervient qu'APRÈS (génération), pas AVANT (planification).
    """

    # Mots-clés par intention
    INTENT_PATTERNS = {
        QueryIntent.FACTUEL: [
            r"\b(qu['’]est[- ]ce que|what is|define|definition|définition|qui est|qu['’]est)\b",
            r"\b(c['’]est quoi|signification|meaning|veut dire)\b",
        ],
        QueryIntent.PROCEDURAL: [
            r"\b(comment|how to|procédure|procédure|étapes|steps|tutoriel|tutorial)\b",
            r"\b(installer|configurer|déployer|config|setup|déployer)\b",
            r"\b(pourquoi|why|raison|cause|because)\b",
        ],
        QueryIntent.COMPARATIF: [
            r"\b(différence|différence|vs|versus|comparer|compare|avantages|inconvénients)\b",
            r"\b(mieux|meilleur|pire|supérieur|inférieur|choisir|choix)\b",
            r"\b(plutôt|préférer|alternative|option)\b",
        ],
        QueryIntent.EXPLORATOIRE: [
            r"\b(quelles|which|stratégies|strategies|méthodes|methods|approches|approaches)\b",
            r"\b(état de l['’]art|state of the art|panorama|overview|survey)\b",
            r"\b(exemples|examples|cas d['’]usage|use cases|implémentations)\b",
        ],
    }

    # Indicateurs de complexité
    COMPLEXITY_INDICATORS = {
        QueryComplexity.COMPLEXE: [
            r"\b(et|and|ou|or|mais|however|cependant|toutefois)\b",  # Conjonctions complexes
            r"\b(plusieurs|multiple|various|divers|différents)\b",
            r"\b(comparer|analyser|évaluer|évaluer|synthétiser)\b",
        ],
        QueryComplexity.MOYEN: [
            r"\b(quelles|which|les|les|toutes|all|chaque|each)\b",
            r"\b(expliquer|explain|décrire|describe|détail|detail)\b",
        ],
    }

    # Seuils par défaut selon complexité
    DEFAULTS_BY_COMPLEXITY = {
        QueryComplexity.SIMPLE: {
            "top_k": 5,
            "threshold": 0.72,
            "lexical_variant": "AND",
            "use_reranker": True,
        },
        QueryComplexity.MOYEN: {
            "top_k": 8,
            "threshold": 0.68,
            "lexical_variant": "AND",
            "use_reranker": True,
        },
        QueryComplexity.COMPLEXE: {
            "top_k": 10,
            "threshold": 0.65,
            "lexical_variant": "OR",
            "use_reranker": True,
        },
    }

    # Seuils par langue (FR plus bas car embeddings moins discriminants)
    THRESHOLD_BY_LANG = {
        "fr": {QueryComplexity.SIMPLE: 0.60, QueryComplexity.MOYEN: 0.56, QueryComplexity.COMPLEXE: 0.52},
        "en": {QueryComplexity.SIMPLE: 0.72, QueryComplexity.MOYEN: 0.68, QueryComplexity.COMPLEXE: 0.65},
        "default": {QueryComplexity.SIMPLE: 0.72, QueryComplexity.MOYEN: 0.68, QueryComplexity.COMPLEXE: 0.65},
    }

    def __init__(self):
        self._compile_patterns()

    def _compile_patterns(self):
        """Pré-compile les regex pour performance."""
        self._intent_patterns = {
            intent: [re.compile(p, re.IGNORECASE) for p in patterns]
            for intent, patterns in self.INTENT_PATTERNS.items()
        }
        self._complexity_patterns = {
            complexity: [re.compile(p, re.IGNORECASE) for p in patterns]
            for complexity, patterns in self.COMPLEXITY_INDICATORS.items()
        }

    def detect_language(self, query: str) -> str:
        """Détection heuristique FR/EN (réutilise Retriever.detect_language)."""
        from ..rag_engine import Retriever
        return Retriever.detect_language(query)

    def classify_intent(self, query: str) -> tuple[QueryIntent, float]:
        """Classifie l'intention de la requête."""
        if not query:
            return QueryIntent.HORS_SUJET, 0.0

        scores = {}
        for intent, patterns in self._intent_patterns.items():
            score = sum(1 for p in patterns if p.search(query))
            scores[intent] = score

        if not scores or max(scores.values()) == 0:
            return QueryIntent.HORS_SUJET, 0.0

        best_intent = max(scores, key=scores.get)
        confidence = min(scores[best_intent] / 3.0, 1.0)  # Normalisé
        return best_intent, confidence

    def estimate_complexity(self, query: str) -> tuple[QueryComplexity, float]:
        """Estime la complexité de la requête."""
        if not query:
            return QueryComplexity.SIMPLE, 1.0

        scores = {}
        for complexity, patterns in self._complexity_patterns.items():
            score = sum(1 for p in patterns if p.search(query))
            scores[complexity] = score

        # Facteurs additionnels
        word_count = len(query.split())
        if word_count > 15:
            scores[QueryComplexity.COMPLEXE] = scores.get(QueryComplexity.COMPLEXE, 0) + 1
        elif word_count > 8:
            scores[QueryComplexity.MOYEN] = scores.get(QueryComplexity.MOYEN, 0) + 1

        # Nombre de questions/points d'interrogation
        question_marks = query.count('?') + query.count('？')
        if question_marks > 1:
            scores[QueryComplexity.COMPLEXE] = scores.get(QueryComplexity.COMPLEXE, 0) + 1

        if not scores or max(scores.values()) == 0:
            return QueryComplexity.SIMPLE, 1.0

        best = max(scores, key=scores.get)
        confidence = min(scores[best] / 2.0, 1.0)
        return best, confidence

    def route(self, query: str) -> RetrievalPlan:
        """
        Point d'entrée principal : route une requête vers un RetrievalPlan.
        """
        if not query or not query.strip():
            return RetrievalPlan(
                reasoning="Requête vide — plan par défaut"
            )

        # 1. Détection langue
        lang = self.detect_language(query)

        # 2. Classification intention
        intent, intent_conf = self.classify_intent(query)

        # 3. Estimation complexité
        complexity, complexity_conf = self.estimate_complexity(query)

        # 4. Hors-sujet détecté → refus préventif
        if intent == QueryIntent.HORS_SUJET:
            return RetrievalPlan(
                intent=intent,
                complexity=complexity,
                confidence=min(intent_conf, complexity_conf),
                reasoning=f"Hors-sujet détecté (lang={lang}, intent={intent.value}, complexity={complexity.value})",
                mode=RetrievalMode.DENSE_SEUL,  # Minimal retrieval
                top_k=3,
                threshold=0.8,  # Très strict
                use_reranker=False,
            )

        # 5. Récupérer défauts selon complexité
        # Copie : le routeur est un singleton, et les ajustements ci-dessous
        # (EXPLORATOIRE, COMPARATIF) ne doivent pas muter les défauts de classe.
        defaults = dict(self.DEFAULTS_BY_COMPLEXITY[complexity])
        lang_thresholds = self.THRESHOLD_BY_LANG.get(lang, self.THRESHOLD_BY_LANG["default"])
        threshold = lang_thresholds[complexity]

        # 6. Ajustement selon intention
        if intent == QueryIntent.EXPLORATOIRE:
            defaults["lexical_variant"] = "OR"
            defaults["top_k"] = min(defaults["top_k"] + 2, 10)
            mode = RetrievalMode.HYBRIDE_OR
        elif intent == QueryIntent.COMPARATIF:
            defaults["top_k"] = min(defaults["top_k"] + 1, 10)
            mode = RetrievalMode.HYBRIDE_RRF
        else:
            mode = RetrievalMode.HYBRIDE_AND

        # 7. Construire le plan final
        plan = RetrievalPlan(
            top_k=defaults["top_k"],
            threshold=threshold,
            lexical_variant=defaults["lexical_variant"],
            use_reranker=defaults["use_reranker"],
            intent=intent,
            complexity=complexity,
            mode=mode,
            confidence=min(intent_conf, complexity_conf),
            reasoning=(
                f"lang={lang}, intent={intent.value} ({intent_conf:.2f}), "
                f"complexity={complexity.value} ({complexity_conf:.2f}), "
                f"mode={mode.value}"
            ),
        )

        return plan


# Instance singleton pour injection de dépendances
_laya_router: LayaRouter | None = None


def get_laya_router() -> LayaRouter:
    """Factory pour le routeur Laya (singleton)."""
    global _laya_router
    if _laya_router is None:
        _laya_router = LayaRouter()
    return _laya_router
