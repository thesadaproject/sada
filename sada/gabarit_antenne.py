"""The mosque's imported screen template: its screens, its variables and the values that go in them.

Sada Studio renders the template and puts it on air; the back office uses the same values for its previews.
"""

from __future__ import annotations

import datetime as dt

from .text import JOURS, french_date

# Les six écrans que le gabarit doit fournir, dans l'ordre du fichier.
ECRANS = ("avant", "priere", "entracte", "termine", "janaza", "dars_fin")

# Le bandeau du direct (scènes khutba et dars) est optionnel : un gabarit qui ne le fournit pas
# reste valide, et le bandeau par défaut est alors dessiné.
BANDEAUX = ("khutba", "dars")

# Variables a template may use. Sada Studio keeps the same list (`src/core/program/screen-fill.ts`).
VARIABLES = (
    "heure",
    "date",
    "jour",
    "cours",
    "titre",
    "mosquee",
    "ligne2",
    "arabe",
    "orateur",
    "serie",
    "seance",
    "logo",
    # intermission countdown, in the engine's format (scenes._countdown); empty on the other screens
    "decompte",
)

# The Arabic line typed by the mosque that each screen shows.
ARABE = {
    "avant": "arabe_khutba",
    "priere": "arabe_priere",
    "janaza": "arabe_janaza",
    "dars_fin": "arabe_dars",
    "khutba": "arabe_khutba",
    "dars": "arabe_dars",
}


def valeurs_ecran(ecran: str, moment, *, titre: str, mosquee: str, textes: dict[str, str]) -> dict[str, str]:
    """Every variable of a template screen, empty when unknown: the only place they are computed.

    The engine on air, the preview of the settings and the document sent to Sada Studio all use it, so the
    three cannot show different texts. `textes`: the mosque's logo and Arabic lines (`variables_ecran`); no
    Arabic line is ever made up.
    The banners (khutba, dars) carry the session on air: title, second line, speaker, series and number. The
    "avant" screen announces the session about to start when it is not a khutba.
    """
    valeurs = dict.fromkeys(VARIABLES, "")
    now = getattr(moment, "now", None)
    planned = getattr(moment, "planned", None)
    ev = getattr(moment, "event", None)
    valeurs.update(
        titre=titre,
        mosquee=mosquee,
        logo=textes.get("logo") or "",
        cours=getattr(getattr(moment, "next_event", None), "title", "") or "",
        date=french_date(now) if now else "",
    )
    if planned:
        valeurs.update(heure=f"{planned:%H} h {planned:%M}", jour=JOURS[planned.weekday()])
    if ecran == "entracte" and moment is not None:
        cible = countdown_target(moment)
        if cible is not None:
            from .scenes import _countdown

            valeurs["decompte"] = _countdown(int((cible - moment.now).total_seconds()))
    slot = ARABE.get(ecran, "")
    if ecran == "avant" and ev is not None:
        valeurs["titre"] = ev.get("title") or "Dars"
        valeurs["cours"] = ev.get("title") or ""
        slot = "arabe_dars"
    valeurs["arabe"] = textes.get(slot) or ""
    if ecran in BANDEAUX:
        valeurs["ligne2"] = mosquee
    if ecran == "dars":
        valeurs["titre"] = "Dars"
        if ev is not None:
            valeurs.update(_seance(ev, mosquee))
    return valeurs


def _seance(ev: dict, mosquee: str) -> dict[str, str]:
    """The class on air, for its banner."""
    orateur, serie, no = ev.get("speaker") or "", ev.get("series") or "", ev.get("session_no")
    bits = [mosquee, orateur, serie + (f" · séance {no}" if no else "") if serie else ""]
    return {
        "titre": ev.get("title") or "Dars",
        "orateur": orateur,
        "serie": serie,
        "seance": str(no) if serie and no else "",
        "ligne2": "  ·  ".join(b for b in bits if b),
    }


def countdown_target(moment) -> dt.datetime | None:
    """What the intermission counts down to, as the engine's drawing does (scenes._entracte): the next class when it
    is not a khutba, else the planned session; None when neither is known."""
    nxt = getattr(moment, "next_event", None)
    if nxt is not None and getattr(nxt, "kind", "") != "khutba":
        return nxt.starts
    return getattr(moment, "planned", None)
