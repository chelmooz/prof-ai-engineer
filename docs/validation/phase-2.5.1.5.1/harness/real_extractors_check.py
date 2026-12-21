"""Extracteurs du projet avec les VRAIES bibliothèques pypdf/docx/pptx/openpyxl.

Versions de cet environnement, différentes des versions épinglées : elles sont affichées.
Usage : PYTHONPATH=<substituts>:<backend> python3 real_extractors_check.py
"""
import io
import random
import tempfile
from importlib.metadata import version
from pathlib import Path

import docx
import openpyxl
import pptx
import pypdf

from api.document_components import DocxExtractor, PDFExtractor, PptxExtractor, XlsxExtractor
from api.protocols import ExtractionError

SEED = 25151
print({p: version(p) for p in ("pypdf", "python-docx", "python-pptx", "openpyxl")})


def octets(save):
    b = io.BytesIO()
    save(b)
    return b.getvalue()


def docx_(texte):
    d = docx.Document()
    if texte:
        d.add_paragraph(texte)
    return octets(d.save)


def pptx_(texte):
    p = pptx.Presentation()
    s = p.slides.add_slide(p.slide_layouts[6])
    if texte:
        s.shapes.add_textbox(0, 0, 100, 100).text_frame.text = texte
    return octets(p.save)


def xlsx_(texte):
    w = openpyxl.Workbook()
    if texte:
        w.active["A1"] = texte
    return octets(w.save)


def pdf_vide():
    w = pypdf.PdfWriter()
    w.add_blank_page(100, 100)
    return octets(w.write)


cas = [(".docx", DocxExtractor(), docx_), (".pptx", PptxExtractor(), pptx_),
       (".xlsx", XlsxExtractor(), xlsx_), (".pdf", PDFExtractor(), None)]
alea = random.Random(SEED)
echecs = 0
with tempfile.TemporaryDirectory() as d:
    def lire(ext, ex, data):
        f = Path(d) / f"f{ext}"
        f.write_bytes(data)
        try:
            return ("texte", ex.extract(str(f)))
        except ExtractionError:
            return ("ExtractionError", None)

    for ext, ex, fabrique in cas:
        vide = fabrique("") if fabrique else pdf_vide()
        r_vide = lire(ext, ex, vide)
        ok = r_vide[0] == "texte" and not r_vide[1].strip()
        echecs += not ok
        print(f"{ext} valide sans texte -> {r_vide[0]} {'PASS' if ok else 'FAIL'}")
        if fabrique:
            r = lire(ext, ex, fabrique("routage OSPF"))
            ok = r[0] == "texte" and "routage OSPF" in r[1]
            echecs += not ok
            print(f"{ext} valide avec texte -> {'PASS' if ok else 'FAIL'}")
        bilan = {}
        corrompus = [b"", b"pas un document", vide[: len(vide) // 2]]
        corrompus += [bytes(alea.getrandbits(8) for _ in range(alea.randint(1, 4000)))
                      for _ in range(50)]
        for data in corrompus:
            genre, texte = lire(ext, ex, data)  # toute autre exception ferait échouer le script
            cle = genre if genre != "texte" else ("texte vide" if not texte.strip() else "TEXTE")
            bilan[cle] = bilan.get(cle, 0) + 1
        echecs += bilan.get("TEXTE", 0)
        print(f"{ext} {len(corrompus)} fichiers corrompus -> {bilan}")
print("FAIL" if echecs else "PASS", "bilan")
