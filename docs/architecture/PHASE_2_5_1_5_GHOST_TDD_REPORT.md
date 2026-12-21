# Phase 2.5.1.5 — Ghost TDD

Les tests N-01, N-02, N-03, N-06, N-07, N-08 (réindexation), N-09, N-13, N-14, RAG-2, RAG-6 et repli HF ont été écrits et exécutés **avant** correction : 31 échecs.

Écrits **après** le correctif (non prouvés rouges) : identité de fichier par répertoire, Whisper sans modèle local, 503 tokenizer.

Trois cas `reranker_defaillant` figurent dans les rouges ; la cause de ce rouge n'a pas été isolée, ne pas les compter comme reproduction d'un défaut. N-10, N-12, N-15 : vérifiés par revue et exécution, sans test rouge.

## Sortie rouge
```
>               raise OSError(err, f'Connect call failed {address}')
E               ConnectionRefusedError: [Errno 111] Connect call failed ('127.0.0.1', 5432)
FAILED tests/test_integration.py::TestDatabaseIntegration::test_requetes_hybrides_conservent_lexicaux_seuls
FAILED tests/test_integration.py::TestRechercheLexicale::test_n01_aucune_requete_utilisateur_ne_leve[AND]
FAILED tests/test_integration.py::TestRechercheLexicale::test_n01_aucune_requete_utilisateur_ne_leve[OR]
FAILED tests/test_integration.py::TestRechercheLexicale::test_n01_variante_or_reste_un_ou
FAILED tests/test_integration.py::TestRechercheHybride::test_n03_lexical_sous_le_seuil_conserve
FAILED tests/test_integration.py::TestRechercheHybride::test_seuil_maximal_ne_garde_que_le_lexical
FAILED tests/test_integration.py::TestReindexation::test_n08_meme_contenu - a...
FAILED tests/test_integration.py::TestReindexation::test_n08_contenu_different_remplace
FAILED tests/test_phase_2_5_1_5_ghost.py::test_n02_health_reflete_les_dependances[etats1-degraded-200]
FAILED tests/test_phase_2_5_1_5_ghost.py::test_n02_health_reflete_les_dependances[etats2-unavailable-503]
FAILED tests/test_phase_2_5_1_5_ghost.py::test_n02_health_reflete_les_dependances[etats3-unavailable-503]
FAILED tests/test_phase_2_5_1_5_ghost.py::test_n02_health_reflete_les_dependances[etats4-unavailable-503]
FAILED tests/test_phase_2_5_1_5_ghost.py::test_n02_health_reflete_les_dependances[etats5-unavailable-503]
FAILED tests/test_phase_2_5_1_5_ghost.py::test_n02_health_reflete_les_dependances[etats6-unavailable-503]
FAILED tests/test_phase_2_5_1_5_ghost.py::test_n02_health_reflete_les_dependances[etats7-unavailable-503]
FAILED tests/test_phase_2_5_1_5_ghost.py::test_n02_health_reflete_les_dependances[etats8-unavailable-503]
FAILED tests/test_phase_2_5_1_5_ghost.py::test_n06_store_ne_ferme_pas_le_pool_partage
FAILED tests/test_phase_2_5_1_5_ghost.py::test_n07_tous_les_clients_fermes_meme_si_un_echoue
FAILED tests/test_phase_2_5_1_5_ghost.py::test_n07_fermeture_repetee_sans_double_close
FAILED tests/test_phase_2_5_1_5_ghost.py::test_rag2_lifespan_libere_tout[startup]
FAILED tests/test_phase_2_5_1_5_ghost.py::test_rag2_lifespan_libere_tout[fermeture]
FAILED tests/test_phase_2_5_1_5_ghost.py::test_rag2_lifespan_libere_tout[les deux]
FAILED tests/test_phase_2_5_1_5_ghost.py::test_rag2_lifespan_libere_tout[service]
FAILED tests/test_phase_2_5_1_5_ghost.py::test_n09_recu_copie_refuse - Connec...
FAILED tests/test_phase_2_5_1_5_ghost.py::test_n13_import_de_la_facade_non_masque
FAILED tests/test_phase_2_5_1_5_ghost.py::test_n14_une_seule_implementation
FAILED tests/test_phase_2_5_1_5_ghost.py::test_rag6_scores_du_reranker_reassocies_par_index
FAILED tests/test_phase_2_5_1_5_ghost.py::test_rag_reranker_defaillant_conserve_l_ordre[comportement0]
FAILED tests/test_phase_2_5_1_5_ghost.py::test_rag_reranker_defaillant_conserve_l_ordre[comportement1]
FAILED tests/test_phase_2_5_1_5_ghost.py::test_rag_reranker_defaillant_conserve_l_ordre[comportement2]
FAILED tests/test_phase_2_5_1_5_ghost.py::test_lan_pas_de_repli_huggingface_par_defaut
31 failed, 22 passed, 1 skipped, 2 warnings in 5.21s
```
