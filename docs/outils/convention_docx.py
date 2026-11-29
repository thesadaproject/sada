"""Version Word de la convention, à la charte Sadā (mêmes couleurs que les pages HTML/PDF)."""

import re
import sys
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT, WD_TAB_LEADER
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

# Usage : convention_docx.py [source.md] [nom-de-sortie-sans-extension]
SRC = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/home/nabil/dev/sada/docs/fr/convention-mise-a-disposition.md")
NOM = sys.argv[2] if len(sys.argv) > 2 else "sada-convention-mise-a-disposition"
OUT = Path(f"/mnt/c/Users/Nabii/Documents/{NOM}.docx")

VERT = RGBColor(0x12, 0x26, 0x1E)
VERT_PROFOND = RGBColor(0x1C, 0x3A, 0x2E)
GRIS = RGBColor(0x5E, 0x6B, 0x63)
SERIF, SANS = "Garamond", "Segoe UI"

doc = Document()
normal = doc.styles["Normal"]
normal.font.name = SANS
normal.font.size = Pt(10.5)
normal.font.color.rgb = VERT
normal.paragraph_format.space_after = Pt(7)
normal.paragraph_format.line_spacing = 1.15
for s in doc.sections:
    s.top_margin = s.bottom_margin = Cm(2.1)
    s.left_margin = s.right_margin = Cm(2.2)


def bordure(paragraphe, cote="bottom", couleur="DED5C1", taille=6):
    pPr = paragraphe._p.get_or_add_pPr()
    bdr = OxmlElement("w:pBdr")
    el = OxmlElement(f"w:{cote}")
    el.set(qn("w:val"), "single")
    el.set(qn("w:sz"), str(taille))
    el.set(qn("w:space"), "4")
    el.set(qn("w:color"), couleur)
    bdr.append(el)
    pPr.append(bdr)


def ombrage(cellule, couleur="F7F3EA"):
    sh = OxmlElement("w:shd")
    sh.set(qn("w:val"), "clear")
    sh.set(qn("w:fill"), couleur)
    cellule._tc.get_or_add_tcPr().append(sh)


def runs(paragraphe, texte: str):
    for morceau in re.split(r"(\*\*[^*]+\*\*)", texte):
        if not morceau:
            continue
        if morceau.startswith("**") and morceau.endswith("**"):
            paragraphe.add_run(morceau[2:-2]).bold = True
        else:
            paragraphe.add_run(morceau)


lignes = SRC.read_text(encoding="utf-8").splitlines()
i, table_faite, paragraphes = 0, False, 0
tampon: list[str] = []


def vider():
    global tampon, paragraphes
    if not tampon:
        return
    paragraphes += 1
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
    runs(p, re.sub(r"\s+", " ", " ".join(tampon)))
    if paragraphes <= 3:
        for r in p.runs:
            r.font.color.rgb = GRIS
    tampon = []


while i < len(lignes):
    ligne = lignes[i].rstrip()
    if not ligne or ligne.startswith("---"):
        vider()
        i += 1
        continue
    if ligne.startswith("# "):
        vider()
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.LEFT
        r = p.add_run(ligne[2:])
        r.font.name = SERIF
        r.font.size = Pt(24)
        r.font.color.rgb = VERT
        p.paragraph_format.space_after = Pt(14)
        bordure(p, taille=18, couleur="E2C27A")
    elif ligne.startswith("## "):
        vider()
        p = doc.add_paragraph()
        r = p.add_run(ligne[3:])
        r.font.name = SERIF
        r.bold = True
        r.font.size = Pt(13)
        r.font.color.rgb = VERT_PROFOND
        p.paragraph_format.space_before = Pt(13)
        p.paragraph_format.space_after = Pt(4)
        bordure(p)
    elif ligne.startswith("| "):
        vider()
        lignes_tableau = []
        while i < len(lignes) and lignes[i].startswith("|"):
            lignes_tableau.append(lignes[i])
            i += 1
        cellules = [[c.strip() for c in ligne_tab.split("|")[1:-1]] for ligne_tab in lignes_tableau]
        cellules = [c for c in cellules if not all(re.fullmatch(r"-{3,}", x) for x in c)]
        if cellules and not table_faite:
            t = doc.add_table(rows=len(cellules), cols=len(cellules[0]))
            t.style = "Table Grid"
            for ri, row in enumerate(cellules):
                for ci, val in enumerate(row):
                    cel = t.cell(ri, ci)
                    cel.text = ""
                    para = cel.paragraphs[0]
                    runs(para, val)
                    if ri == 0:
                        for run in para.runs:
                            run.bold = True
                            run.font.name = SERIF
                            run.font.color.rgb = VERT_PROFOND
                        ombrage(cel)
                    else:
                        para.paragraph_format.space_before = Pt(10)
            table_faite = True
        continue
    elif re.match(r"^[^:]{3,60} : …+$", ligne):
        # Ligne de formulaire : libellé, puis points de conduite jusqu'à la marge.
        vider()
        trouve = re.match(r"^([^:]{3,60}) : …+$", ligne)
        libelle = trouve.group(1) if trouve else ligne
        p = doc.add_paragraph()
        p.paragraph_format.tab_stops.add_tab_stop(Cm(16.4), WD_TAB_ALIGNMENT.RIGHT, WD_TAB_LEADER.DOTS)
        p.paragraph_format.space_after = Pt(4)
        runs(p, libelle + " :\t")
    elif ligne.startswith("- "):
        vider()
        while i < len(lignes) and lignes[i].startswith("- "):
            p = doc.add_paragraph(style="List Bullet")
            runs(p, re.sub(r"\s+", " ", lignes[i][2:]))
            i += 1
        continue
    else:
        tampon.append(ligne)
    i += 1
vider()

pied = doc.sections[0].footer.paragraphs[0]
pied.text = ""
r = pied.add_run("Sadā  ·  صدى  ·  thesadaproject.org")
r.font.size = Pt(8)
r.font.color.rgb = GRIS
r.font.name = SANS
pied.alignment = WD_ALIGN_PARAGRAPH.LEFT
bordure(pied, cote="top")

OUT.parent.mkdir(parents=True, exist_ok=True)
doc.save(OUT)
print(OUT, OUT.stat().st_size, "octets")
