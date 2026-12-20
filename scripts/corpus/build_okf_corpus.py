#!/usr/bin/env python3
"""Construction du corpus OKF depuis le livre GraphRAG — étape 10 du PLAN.

Pipeline (autonome, à lancer de votre côté) :

  PDF ──► détection des chapitres (running heads « CHAPTER N »)
      ──► titres depuis la table des matières
      ──► nettoyage (numéros de page, en-têtes répétés, pages TOC)
      ──► knowledge/sources/graphrag/ch-NN-slug.md  (frontmatter OKF v0.2)
      ──► (--index)    envoi au backend /documents/upload
      ──► (--golden N) gabarit de golden set (G6 : Recall@K / MRR)

Le chunking 400/80 et l'embedding BGE-M3 ne sont PAS faits ici : ils
appartiennent au backend à l'indexation (décision XZ, G3). Ce script
produit la connaissance éditoriale canonique — Git reste la vérité.

Usage :
  python3 build_okf_corpus.py livre.pdf                        # dry-run : plan seulement
  python3 build_okf_corpus.py livre.pdf --write                # écrit les .md
  python3 build_okf_corpus.py livre.pdf --write --index        # + indexation backend
  python3 build_okf_corpus.py livre.pdf --write --golden 3     # + golden set

Le PDF brut va dans knowledge/raw/ (jamais modifié, non versionné) ;
un simple --copy-raw chemin/vers/livre.pdf le recopie.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from pathlib import Path

import fitz  # PyMuPDF

CHAPTER_HEAD = re.compile(r"^\s*CHAPTER\s+(\d+)\s*$", re.I)
TOC_ENTRY = re.compile(r"^\s*(\d{1,2})\s+([A-Z].{3,80}?)\s*\.{0,3}\s*\d{0,4}\s*$")
PAGE_NUM = re.compile(r"^\s*\d{1,3}\s*$")
OKF_TYPE = "reference"          # concepts/howtos/references/decisions/sources


def slugify(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    text = re.sub(r"[^a-zA-Z0-9]+", "-", text).strip("-").lower()
    return text[:60].rstrip("-")


def page_lines(page) -> list[str]:
    return [l.strip() for l in page.get_text("text").splitlines()]


def detect_toc_titles(doc, max_page: int = 15) -> dict[int, str]:
    """Titres de chapitres depuis la TOC (« 3 Advanced vector retrieval strategies »)."""
    titres: dict[int, str] = {}
    for i in range(min(max_page, len(doc))):
        for ligne in page_lines(doc[i]):
            m = TOC_ENTRY.match(ligne)
            if m and int(m.group(1)) not in titres:
                titres[int(m.group(1))] = m.group(2).strip().rstrip(".")
    return titres


def detect_chapters(doc) -> dict[int, list[int]]:
    """Pages par chapitre via les running heads « CHAPTER N » (robuste : présent sur chaque page)."""
    chapitres: dict[int, list[int]] = {}
    for i, page in enumerate(doc):
        for ligne in page_lines(page):
            m = CHAPTER_HEAD.match(ligne)
            if m:
                chapitres.setdefault(int(m.group(1)), []).append(i + 1)  # 1-based
                break
    return chapitres


STRUCTURE = re.compile(
    r"^(#{1,4}\s|[-*•▪◦]\s|\d+[.)]\s|[a-zA-Z][.)]\s|Figure \d|Listing \d|Table \d"
    r"|def |class |import |from |http|NOTE\b|TIP\b|WARNING\b)"
)


def nettoyer(doc, pages: list[int], numero: int) -> str:
    """Contenu des pages, paragraphes RECONSTRUITS (audit G6 2026-10-09).

    Le premier passage collait chaque ligne PDF en un paragraphe (\n\n par
    ligne) : 83-95 % des paragraphes faisaient ≤ 14 mots et le chunker —
    qui coupe d'abord sur \\n\\n — héritait de fragments. On fusionne les
    lignes en prose continue et on ne casse un paragraphe que sur les
    frontières structurelles (titres, listes, code, légendes).
    """
    paragraphes: list[str] = []
    courant: list[str] = []

    def flush():
        if courant:
            paragraphes.append(" ".join(courant))
            courant.clear()

    for p in pages:
        for ligne in page_lines(doc[p - 1]):
            if not ligne or CHAPTER_HEAD.match(ligne) or PAGE_NUM.match(ligne):
                continue
            if STRUCTURE.match(ligne):
                flush()
                paragraphes.append(ligne)
            else:
                courant.append(ligne)
        flush()  # fin de page = fin de paragraphe (les pages changent de contexte)
    return "\n\n".join(paragraphes).strip()


def frontmatter(titre: str, numero: int, pages: list[int], uri_source: str, auteur: str) -> str:
    return "\n".join([
        "---",
        f"type: {OKF_TYPE}",
        "format: markdown",
        "sources:",
        f"  - uri: {uri_source}",
        f"    author: {auteur}",
        "status: stable",
        f'title: "{titre}"',
        f"chapter: {numero}",
        f"pages: {pages[0]}-{pages[-1]}",
        "---",
    ])


def main() -> int:
    ap = argparse.ArgumentParser(description="Corpus OKF depuis PDF (étape 10 du PLAN)")
    ap.add_argument("pdf", type=Path)
    ap.add_argument("--out", type=Path, default=Path("knowledge/sources/graphrag"))
    ap.add_argument("--raw", type=Path, default=Path("knowledge/raw"))
    ap.add_argument("--author", default="Unknown")
    ap.add_argument("--uri", default=None, help="URI de source (défaut : raw/<nom du pdf>)")
    ap.add_argument("--write", action="store_true", help="écrire les .md (sinon dry-run)")
    ap.add_argument("--copy-raw", action="store_true", help="copier le PDF dans knowledge/raw/")
    ap.add_argument("--index", action="store_true", help="indexer via le backend après écriture")
    ap.add_argument("--api", default="http://127.0.0.1:8001")
    ap.add_argument("--token", default="test-token")
    ap.add_argument("--golden", type=int, default=0, metavar="N",
                    help="générer un gabarit de golden set : N questions par chapitre")
    args = ap.parse_args()

    if not args.pdf.exists():
        raise SystemExit(f"PDF introuvable : {args.pdf}")
    uri = args.uri or f"raw/{args.pdf.name}"
    doc = fitz.open(args.pdf)

    titres = detect_toc_titles(doc)
    chapitres = detect_chapters(doc)
    if not chapitres:
        raise SystemExit("aucun running head « CHAPTER N » détecté — vérifier le PDF")

    print(f"[SCAN] {len(doc)} pages — {len(chapitres)} chapitres — TOC : {len(titres)} titres")

    plan = []
    for numero in sorted(chapitres):
        pages = chapitres[numero]
        titre = titres.get(numero, f"Chapter {numero}")
        nom = f"ch-{numero:02d}-{slugify(titre)}.md"
        plan.append((numero, titre, pages, nom))

    print("\n[PLAN]")
    for numero, titre, pages, nom in plan:
        print(f"  ch {numero:>2} · p.{pages[0]:>3}–{pages[-1]:<3} · {titre!r} → {nom}")

    if not args.write:
        print("\n[DRY-RUN] rien écrit — relancer avec --write")
        return 0

    args.out.mkdir(parents=True, exist_ok=True)
    for numero, titre, pages, nom in plan:
        contenu = nettoyer(doc, pages, numero)
        chemin = args.out / nom
        chemin.write_text(
            frontmatter(titre, numero, pages, uri, args.author) + "\n\n# " + titre + "\n\n" + contenu + "\n",
            encoding="utf-8",
        )
        print(f"  [OKF] {chemin} ({len(contenu)} caractères)")

    if args.copy_raw:
        args.raw.mkdir(parents=True, exist_ok=True)
        dest = args.raw / args.pdf.name
        if not dest.exists():
            dest.write_bytes(args.pdf.read_bytes())
            print(f"  [RAW] {dest} (copié, jamais modifié)")

    if args.golden > 0:
        lignes = ["# Golden set — Essential GraphRAG (G6 : Recall@K, MRR)", "",
                  "> Compléter les questions. Une réponse attendue = page/chapitre.", ""]
        for numero, titre, pages, _ in plan:
            lignes.append(f"## Chapitre {numero} — {titre} (p.{pages[0]}-{pages[-1]})")
            for q in range(1, args.golden + 1):
                lignes.append(f"- [ ] Q{numero}.{q} : ")
            lignes.append("")
        chemin_golden = args.out / "golden_set.md"
        chemin_golden.write_text("\n".join(lignes) + "\n", encoding="utf-8")
        print(f"  [GOLDEN] {chemin_golden}")

    if args.index:
        import httpx
        erreurs = 0
        for _, _, _, nom in plan:
            chemin = args.out / nom
            with httpx.Client(timeout=120.0) as client:
                with chemin.open("rb") as f:
                    r = client.post(
                        f"{args.api}/documents/upload",
                        files={"file": (nom, f, "text/markdown")},
                        headers={"Authorization": f"Bearer {args.token}"},
                    )
            if r.status_code != 200:
                erreurs += 1
                print(f"  [INDEX KO] {nom} : {r.text[:120]}")
            else:
                print(f"  [INDEX OK] {nom} → {r.json().get('file_id')}")
        if erreurs:
            print(f"\n[ÉCHEC] {erreurs} indexation(s) en erreur")
            return 1

    print("\n[FIN] Git reste la vérité éditoriale ; PostgreSQL n'est que l'index.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
