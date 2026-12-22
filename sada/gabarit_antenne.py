"""Le gabarit importé à l'antenne : c'est lui que la mosquée voit, pas le dessin du moteur.

Le fichier importé est une décoration, pas une figure imposée : la mosquée y met ses couleurs, sa
police, sa composition. Le moteur s'en sert donc comme fond d'écran réel, et ne garde son propre
dessin que si aucun gabarit n'a été importé (ou si le navigateur de rendu n'est pas disponible).

Deux règles tenues ici :

* les six écrans statiques sont rendus une fois par changement d'état, pas à chaque image ; seul
  l'entracte se redessine, une fois par seconde, parce que son décompte change ;
* un écran qui ne change pas n'est jamais redessiné, et une image identique n'est jamais réécrite
  sur le disque : le direct ne clignote pas et le disque ne travaille pas pour rien.
"""

from __future__ import annotations

import datetime as dt
import logging
import threading
import time

from .i18n import _
from .text import JOURS, french_date

log = logging.getLogger("sada.gabarit_antenne")

# Les six écrans que le gabarit doit fournir, dans l'ordre du fichier.
ECRANS = ("avant", "priere", "entracte", "termine", "janaza", "dars_fin")

# Le bandeau du direct (scènes khutba et dars) est optionnel : un gabarit qui ne le fournit pas
# reste valide, et le moteur dessine alors son propre bandeau.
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


class AntenneGabarit:
    """Rend les écrans du direct avec le fichier importé, quand la mosquée en a un.

    ``rendu`` est ce qui sait produire une image (une classe avec ``start``, ``close`` et
    ``image(page, variables) -> bytes``). Il est construit paresseusement : un moteur sans gabarit
    n'ouvre jamais de navigateur.
    """

    def __init__(self, cfg, rendu_factory, fetch=None, log_fn=None):
        self.cfg = cfg
        self._rendu_factory = rendu_factory
        self._rendu = None
        self._fetch = fetch
        self.log = log_fn or (lambda _m: None)
        self.page: dict[str, str] | None = None  # une page par écran, décorée par le back-office
        self._variables: dict[str, str] = {}
        self._lock = threading.Lock()
        self._dernieres: dict[str, tuple[str, bytes]] = {}
        self._disponible = True  # faux après un échec : on ne s'acharne pas
        self._echecs = 0

    # ------------------------------------------------------------------ lecture
    @property
    def actif(self) -> bool:
        """Un gabarit existe et le rendu n'a pas encore échoué définitivement."""
        return bool(self.page) and self._disponible

    def charger(self, backoffice_url: str, api_port: int, fetch=None) -> bool:
        """Lit auprès du back-office le fichier importé et les textes de la mosquée.

        Rend ``True`` quand un gabarit s'applique. Un back-office muet n'est pas une erreur : le
        moteur garde son propre dessin et le dit une fois dans le journal.
        """
        if not backoffice_url:
            return False
        from urllib.parse import urlencode

        from .backoffice.internal import token
        from .screens import _http_get

        lire = fetch or self._fetch or _http_get
        url = backoffice_url.rstrip("/") + "/api/v1/internal/gabarit?" + urlencode({"port": api_port or 0})
        try:
            data = lire(url, token()) or {}
        except Exception as e:  # noqa: BLE001 — le direct n'attend pas le réseau
            self.log(_("Template: back office unreachable ({error}) — keeping the engine drawing", error=e))
            return False
        pages = data.get("pages") or {}
        if not pages:
            self.log(_("Template: no file imported — keeping the engine drawing"))
            self.page = None
            return False
        self.page = pages
        self._variables = data.get("variables") or {}
        self.log(_("Template: {name} — this file will be shown on air", name=data.get("nom") or "imported"))
        banners = [e for e in BANDEAUX if pages.get(e)]
        if banners:
            self.log(_("Template: the file also provides the live banner ({screens})", screens=", ".join(banners)))
        return True

    # ------------------------------------------------------------------- rendu
    def valeurs(self, ecran: str, moment=None) -> dict[str, str]:
        """Les valeurs à poser dans la page : voir `valeurs_ecran`."""
        return valeurs_ecran(
            ecran,
            moment,
            titre=getattr(self.cfg, "title", "") or "",
            mosquee=self._variables.get("nom") or getattr(self.cfg, "mosque_name", "") or "",
            textes=self._variables,
        )

    def _rendre(self, ecran: str, moment=None) -> bytes:
        if self._rendu is None:
            self._rendu = self._rendu_factory(self.cfg)
            self._rendu.start()
        page = (self.page or {}).get(ecran, "")
        return self._rendu.image(page, self.valeurs(ecran, moment), omit_background=ecran in BANDEAUX)

    def image(self, ecran: str, moment=None) -> bytes | None:
        """Image 1280×720 de l'écran, ou ``None`` : l'appelant affiche alors le dessin du moteur.

        Une image déjà rendue pour cet écran est réutilisée telle quelle : le direct ne redessine
        pas ce qui n'a pas changé. Le bandeau (khutba, dars) reflète la séance en cours : un
        événement différent le redessine.
        """
        if not self.actif or (ecran not in ECRANS and ecran not in BANDEAUX):
            return None
        if not (self.page or {}).get(ecran):
            return None  # écran absent du fichier : on ne devine pas
        valeurs = self.valeurs(ecran, moment)
        with self._lock:
            # any value that changes (session, hour, date) redraws the screen
            signature = self.variable_de_l_instant(ecran) + "|" + repr(sorted(valeurs.items()))
            deja = self._dernieres.get(ecran)
            if deja and deja[0] == signature:
                return deja[1]
        debut = time.monotonic()
        try:
            png = self._rendre(ecran, moment)
        except Exception as e:  # noqa: BLE001 — un écran raté ne coupe pas le direct
            self._echecs += 1
            self.log(_("Template: cannot render screen {screen} ({error})", screen=ecran, error=e))
            if self._echecs >= 3:
                self._disponible = False
                self.log(_("Template: three failures in a row — back to the engine drawing for this live stream"))
            return None
        self._echecs = 0
        duree = (time.monotonic() - debut) * 1000
        if duree > 600:
            self.log(
                _("Template: screen {screen} rendered in {duration:.0f} ms (over budget)", screen=ecran, duration=duree)
            )
        with self._lock:
            self._dernieres[ecran] = (signature, png)
        return png

    def variable_de_l_instant(self, ecran: str, moment=None) -> str:
        """Ce qui, dans les variables, doit provoquer un nouveau rendu pour cet écran.

        L'écran « avant » suit la séance qui commence : son identité doit changer avec elle,
        comme pour les bandeaux (khutba, dars)."""
        if ecran == "entracte":
            return time.strftime("%H:%M:%S")
        if ecran == "avant":
            ev = getattr(moment, "event", None) if moment is not None else None
            return "" if ev is None else repr(sorted(ev.items()))
        return ""

    def fermer(self) -> None:
        if self._rendu is not None:
            try:
                self._rendu.close()
            except Exception:  # noqa: BLE001 — on ferme, coûte que coûte
                pass
            self._rendu = None


def countdown_target(moment) -> dt.datetime | None:
    """What the intermission counts down to, as the engine's drawing does (scenes._entracte): the next class when it
    is not a khutba, else the planned session; None when neither is known."""
    nxt = getattr(moment, "next_event", None)
    if nxt is not None and getattr(nxt, "kind", "") != "khutba":
        return nxt.starts
    return getattr(moment, "planned", None)


def depuis_backoffice(cfg, backoffice_url: str, api_port: int, log_fn=None):
    """L'antenne du gabarit quand la mosquée en a importé un, sinon ``None``.

    Import tardif pour ne pas charger le module de rendu (ni son navigateur) dans un moteur qui
    n'affiche que le dessin par défaut.
    """
    try:
        from .backoffice.template_render import TemplateRender
    except Exception as e:  # noqa: BLE001 — pas de navigateur : on dessine
        log_fn = log_fn or (lambda _m: None)
        log_fn(_("Template: browser rendering unavailable ({error}) — keeping the engine drawing", error=e))
        return None
    antenne = AntenneGabarit(cfg, lambda _cfg: TemplateRender(), log_fn=log_fn)
    if antenne.charger(backoffice_url, api_port):
        return antenne
    return None
