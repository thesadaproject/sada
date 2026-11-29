"""Construit la convention en HTML (charte Sadā) puis la rend en PDF et en aperçu PNG via Chrome."""

import html
import re
import shutil
import subprocess
import sys
from pathlib import Path

# Usage : convention_pdf.py [source.md] [nom-de-sortie-sans-extension]
SRC = Path(sys.argv[1]) if len(sys.argv) > 1 else Path("/home/nabil/dev/sada/docs/fr/convention-mise-a-disposition.md")
NOM = sys.argv[2] if len(sys.argv) > 2 else "sada-convention-mise-a-disposition"
LANDING = Path("/home/nabil/dev/sada-landing-wd")
WIN_DOCS = Path("/mnt/c/Users/Nabii/Documents")
TRAVAIL = WIN_DOCS / "sada-convention"
CHROME = "/mnt/c/Program Files/Google/Chrome/Application/chrome.exe"

TRAVAIL.mkdir(parents=True, exist_ok=True)
(TRAVAIL / "fonts").mkdir(exist_ok=True)
for f in (LANDING / "public/fonts").glob("*.woff2"):
    shutil.copy2(f, TRAVAIL / "fonts" / f.name)
shutil.copy2(LANDING / "src/assets/sada-mark.svg", TRAVAIL / "mark.svg")


def enrichir(texte: str) -> str:
    """Échappe le HTML puis applique les marques du markdown (**gras**, placeholders)."""
    texte = html.escape(texte)
    texte = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", texte)
    texte = texte.replace("〔", '<span class="manque">〔').replace("〕", "〕</span>")
    return texte


lignes = SRC.read_text(encoding="utf-8").splitlines()
corps: list[str] = []
tampon: list[str] = []
num_paragraphe = 0


def vider(classe: str = "corps"):
    """Assemble les lignes en attente en un seul paragraphe : le markdown est replié à 100 colonnes."""
    global tampon, num_paragraphe
    if not tampon:
        return
    texte = re.sub(r"\s+", " ", " ".join(tampon)).strip()
    tampon = []
    num_paragraphe += 1
    c = "chapeau" if num_paragraphe <= 3 else classe
    # Ligne de formulaire : libellé à gauche, points de conduite jusqu'à la marge.
    m = re.match(r"^([^:]{3,60}) : …+$", texte)
    if m:
        corps.append(f'<p class="champ"><span>{enrichir(m.group(1))} :</span><span class="pas"></span></p>')
        return
    corps.append(f'<p class="{c}">{enrichir(texte)}</p>')


i = 0
while i < len(lignes):
    ligne = lignes[i].rstrip()
    if not ligne or ligne.startswith("---"):
        vider()
        i += 1
        continue
    if ligne.startswith("# "):
        vider()
        corps.append(f"<h1>{enrichir(ligne[2:])}</h1>")
    elif ligne.startswith("## "):
        vider()
        titre = enrichir(ligne[3:])
        m = re.match(r"(\d+)\.\s*(.*)", titre)
        if m:
            corps.append(f'<h2><span class="num">{m.group(1)}.</span>{m.group(2)}</h2>')
        else:
            corps.append(f'<h2 class="section">{titre}</h2>')
    elif ligne.startswith("| "):
        vider()
        rows = []
        while i < len(lignes) and lignes[i].startswith("|"):
            cells = [c.strip() for c in lignes[i].split("|")[1:-1]]
            if not all(re.fullmatch(r"-{3,}", c) for c in cells):
                rows.append(cells)
            i += 1
        entete, reste = rows[0], rows[1:]
        table = ['<table class="signatures"><tr>' + "".join(f"<th>{enrichir(c)}</th>" for c in entete) + "</tr>"]
        for r in reste:
            table.append("<tr>" + "".join(f"<td>{enrichir(c)}</td>" for c in r) + "</tr>")
        table.append("</table>")
        corps.append("".join(table))
        continue
    elif ligne.startswith("- "):
        vider()
        items = []
        while i < len(lignes) and lignes[i].startswith("- "):
            items.append(f"<li>{enrichir(lignes[i][2:])}</li>")
            i += 1
        corps.append("<ul>" + "".join(items) + "</ul>")
        continue
    else:
        tampon.append(ligne)
    i += 1
vider()

CSS = """
@font-face{font-family:'EB Garamond';font-weight:400;src:url(fonts/EBGaramond-normal-400.woff2) format('woff2')}
@font-face{font-family:'EB Garamond';font-weight:600;src:url(fonts/EBGaramond-normal-600.woff2) format('woff2')}
@font-face{font-family:'EB Garamond';font-style:italic;font-weight:400;src:url(fonts/EBGaramond-italic-400.woff2) format('woff2')}
@font-face{font-family:'Source Sans 3';font-weight:400;src:url(fonts/SourceSans3-normal-400-700-latin.woff2) format('woff2')}
@font-face{font-family:'Source Sans 3';font-weight:700;src:url(fonts/SourceSans3-normal-400-700-latin-ext.woff2) format('woff2')}
@font-face{font-family:'Amiri';font-weight:400;src:url(fonts/Amiri-normal-400-arabic.woff2) format('woff2')}
:root{
  --paper:#FFFFFF; --ink:#12261E; --muted:#5E6B63; --line:#DED5C1;
  --deep:#1C3A2E; --deeper:#12261E; --gold:#E2C27A; --gold-ink:#8A6420;
  --serif:'EB Garamond',Georgia,serif; --sans:'Source Sans 3','Segoe UI',Arial,sans-serif;
}
@page{size:A4;margin:20mm 19mm 22mm}
@media screen{
  html{background:#EFE8D8;padding:28px 0}
  body{max-width:794px;margin:0 auto;background:#fff;padding:56px 72px 64px;box-shadow:0 2px 18px rgba(18,38,30,.14)}
  .pied{display:none}
}
html{-webkit-print-color-adjust:exact;print-color-adjust:exact}
body{margin:0;background:var(--paper);color:var(--ink);font:400 10.6pt/1.55 var(--sans)}
.chapeau{color:var(--muted);margin:0 0 9px;text-align:left}
.entete{border-bottom:2px solid var(--gold);padding-bottom:12px;margin-bottom:18px}
.entete svg{width:132px;height:auto;display:block;margin-bottom:12px;color:var(--deeper)}
.surtitre{font-size:8.2pt;letter-spacing:.22em;text-transform:uppercase;color:var(--gold-ink);margin:0 0 5px}
h1{font-family:var(--serif);font-weight:400;font-size:25pt;line-height:1.12;color:var(--deeper);margin:0}
h2{font-family:var(--serif);font-weight:600;font-size:13.2pt;color:var(--deep);margin:19px 0 5px;
   border-bottom:1px solid var(--line);padding-bottom:3px;break-after:avoid}
h2 .num{color:var(--gold-ink);margin-right:6px}
h2.section{margin-top:22px}
p.corps{margin:0 0 8px;text-align:justify;hyphens:auto}
p.champ{display:flex;align-items:baseline;margin:0 0 5px;text-align:left}
p.champ .pas{flex:1;border-bottom:1px dotted #12261E;margin-left:9px;position:relative;top:-2px}
ul{margin:3px 0 9px;padding-left:16px}
li{margin:0 0 4px}
li::marker{color:var(--gold-ink)}
strong{font-weight:700;color:var(--deeper)}
.manque{color:var(--gold-ink)}
table.signatures{width:100%;border-collapse:collapse;margin-top:10px;font-size:10pt}
table.signatures th{font-family:var(--serif);font-weight:600;font-size:11.2pt;text-align:left;
  color:var(--deep);border:1px solid var(--line);background:#F7F3EA;padding:6px 9px}
table.signatures td{border:1px solid var(--line);padding:9px;height:1.7cm;vertical-align:top}
.pied{position:fixed;bottom:0;left:0;right:0;display:flex;justify-content:space-between;
  font-size:7.6pt;color:var(--muted);border-top:1px solid var(--line);padding-top:3px;background:var(--paper)}
.pied b{font-weight:600;color:var(--deep)}
@media screen{.pied{display:none!important}}
"""

# Version serrée : une seule page (argument --serre).
if "--serre" in sys.argv:
    CSS += """
@page{margin:12mm 16mm 10mm}
body{font-size:9.05pt;line-height:1.36}
.entete{padding-bottom:7px;margin-bottom:9px}
.entete svg{width:88px;margin-bottom:5px}
h1{font-size:19pt}
h2{margin:8px 0 2px;font-size:11.2pt}
h2.section{margin-top:9px}
p.corps{margin:0 0 3px}
p.champ{margin:0 0 2px}
ul{margin:2px 0 4px}
table.signatures{margin-top:4px;font-size:9pt}
table.signatures th{padding:3px 8px}
table.signatures td{height:0.9cm;padding:3px 8px}
.pied{font-size:7pt}
"""

marque = (TRAVAIL / "mark.svg").read_text(encoding="utf-8")
titre = next((c for c in corps if c.startswith("<h1")), "")
reste = [c for c in corps if not c.startswith("<h1")]
page = f"""<!doctype html><html lang="fr"><head><meta charset="utf-8"><title>Convention de mise à disposition</title>
<style>{CSS}</style></head><body>
<div class="entete">{marque}<p class="surtitre">Convention</p>{titre}</div>
{"".join(reste)}
<div class="pied"><span><b>Sadā</b> · صدى · thesadaproject.org</span><span>Convention de mise à disposition</span></div>
</body></html>"""
(TRAVAIL / "convention.html").write_text(page, encoding="utf-8")

base = ["--headless=old", "--disable-gpu", "--no-first-run", "--disable-extensions"]
url = "file:///C:/Users/Nabii/Documents/sada-convention/convention.html"
# Chrome tourne sous Windows : les chemins de sortie doivent être des chemins Windows.
pdf_win = rf"C:\Users\Nabii\Documents\{NOM}.pdf"
png_win = rf"C:\Users\Nabii\Documents\{NOM}-apercu.png"
pdf = WIN_DOCS / f"{NOM}.pdf"
png = WIN_DOCS / f"{NOM}-apercu.png"
subprocess.run(
    [CHROME, *base, "--no-pdf-header-footer", f"--print-to-pdf={pdf_win}", url],
    check=True,
    capture_output=True,
    timeout=180,
)
subprocess.run(
    [
        CHROME,
        *base,
        "--hide-scrollbars",
        "--force-device-scale-factor=2",
        "--window-size=794,1400",
        f"--screenshot={png_win}",
        url,
    ],
    check=True,
    capture_output=True,
    timeout=180,
)
print(pdf, pdf.stat().st_size, "octets")
print(png, png.stat().st_size, "octets")
