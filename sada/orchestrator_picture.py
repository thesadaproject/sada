"""What is shown: each stage's encoder follows its machine (scenes, template, custom images, overlays, mic)."""

from __future__ import annotations

import io
import json
import logging
import time

from PIL import Image

from . import events as events_mod
from . import setup_mode
from .i18n import _
from .scenes import SCENES, Moment, render_custom_scene

#: Scene key the encoder shows while a Sada Studio composes the picture itself: nothing over its stream.
PASSTHROUGH_SCENE = "studio:passthrough"
MAX_CUSTOM_IMAGES = 24  # custom scene images kept in memory (a mosque holds at most 12, see custom_scenes.MAX_SCENES)

log = logging.getLogger("sada")


class Picture:
    """The drawing half of `Orchestrator` (which holds the attributes used here)."""

    def _set_compositing(self, stage: setup_mode.Stage | None, mode) -> None:
        """Who composes this stage's picture (see Stage.compositing). A change redraws the stage at the next pass
        and is a mutation of the state (new `rev`): the studio reads it to start or stop composing."""
        mode = setup_mode.compositing_of(mode)
        if stage is None or stage.compositing == mode:
            return
        stage.compositing = mode
        stage.machine.set_studio_composes(mode == "studio")
        stage.shown_key = stage.overlay_key = None
        stage.machine.touch()
        log.info(
            _(
                "Compositing ({stage}): {mode}",
                stage="setup" if stage.rehearsal else "live",
                mode=_("by the Sada Studio, the stream is relayed as is") if mode == "studio" else _("by the server"),
            )
        )

    #: the Studio's stream may drop for a few seconds (WHIP reconnection, relay not ready yet): the server only takes
    #: the picture back after this long without any publisher, never on a blip that would flash its slate on air.
    STUDIO_GONE_S = 20.0
    _studio_gone_since: float | None = None
    #: the verse being recited, as the publishing Studio reported it (`studio_link.Announcement.recitation`).
    #: Leftover: the Studio draws the verse, as the rest of the picture. Do not extend (docs/decisions/0001-the-studio-composes.md).
    _recitation: dict | None = None
    _signal_lost = False  # the encoder is on the reconnection screen (see _follow_signal)

    def _follow_editor(self, ann, now: float | None = None) -> None:
        """The back office says who feeds the relay: a Sada Studio device composes its own picture.

        Another editor that is clearly there (OBS, the control room) takes over at once. Nobody, or a publisher the
        back office cannot name, takes over from the Studio only once it lasted `STUDIO_GONE_S`."""
        self._recitation = getattr(ann, "recitation", None) if ann is not None else None
        mode = getattr(ann, "compositing", None) if ann is not None else None
        if mode is None:
            return
        now = time.monotonic() if now is None else now
        stage = self.live_stage
        named = getattr(ann, "publisher", None) in ("obs", "regie")
        if stage is not None and stage.compositing == "studio" and mode == "server" and not named:
            if self._signal_lost:
                return  # the reconnection screen is on air: the server composing instead would only hide the return
            if self._studio_gone_since is None:
                self._studio_gone_since = now
            if now - self._studio_gone_since < self.STUDIO_GONE_S:
                return
        self._studio_gone_since = None
        self._set_compositing(stage, mode)

    def _blank(self) -> Image.Image:
        return Image.new("RGBA", (int(self.cfg.width), int(self.cfg.height)), (0, 0, 0, 0))

    def _show_passthrough(self, stage: setup_mode.Stage) -> None:
        """The Sada Studio composes the scenes, the overlays and the mute itself: the encoder lays nothing over its
        stream (no slate, no banner, no overlay) and never cuts its sound. The machine keeps running as usual."""
        m, enc = stage.machine, stage.encoder
        if m.scene is not None and stage.shown_key != PASSTHROUGH_SCENE:
            stage.shown_key = PASSTHROUGH_SCENE
            enc.show(PASSTHROUGH_SCENE, False, self._blank(), transition=m.transition)
        if m.scene is not None and not enc.mic_on:
            enc.mic(True)
        if stage.overlay_key != PASSTHROUGH_SCENE:
            stage.overlay_key = PASSTHROUGH_SCENE
            enc.set_overlay(self._blank())

    def _show(self, stage: setup_mode.Stage):
        """Aligns one stage's encoder on its machine: displayed scene, overlays, mic (not the stream start/stop)."""
        if stage.compositing == "studio":
            self._show_passthrough(stage)
            return
        m, enc = stage.machine, stage.encoder
        if m.scene is not None:
            now = self.clock.now()
            if m.scene.startswith("custom:"):
                custom_img = self._custom_image(m.scene)
                key = (m.scene, id(custom_img))
                if key != stage.shown_key and custom_img is not None:
                    stage.shown_key = key
                    enc.show(
                        m.scene,
                        True,
                        render_custom_scene(custom_img, self.cfg),
                        transition=m.transition,
                    )
                if enc.mic_on:
                    enc.mic(False)
            else:
                spec = SCENES[m.scene]
                ev = (
                    m.playing.event()
                    if m.scene in ("avant", "dars", "tarawih", "tarawih_video") and m.playing is not None
                    else None
                )
                nxt = self._next_event(now) if m.scene in ("dars_fin", "entracte") else None
                if m.scene == "entracte" and (wait := m.tarawih_countdown()) is not None:
                    # the pause before a tarawih is on air: the countdown runs to the tarawih proper
                    nxt = events_mod.EventInstance(
                        starts=wait[0], kind="tarawih", title=wait[1].title or events_mod.KIND_LABELS["tarawih"]
                    )
                key = (
                    m.scene,
                    m.session,
                    m.janaza_name,
                    m.janaza_info,
                    (ev or {}).get("title"),
                    (ev or {}).get("reciter"),
                    getattr(nxt, "starts", None),
                    now.strftime("%H:%M:%S") if spec.ticking else None,
                )
                if key != stage.shown_key:
                    stage.shown_key = key
                    moment = Moment(now, m.session, m.janaza_name, m.janaza_info, event=ev, next_event=nxt)
                    if not self._afficher_gabarit(m.scene, spec.full, moment, enc):
                        enc.show(m.scene, spec.full, self.renderer.content(m.scene, moment), transition=m.transition)
                want_mic = spec.mic and not m.mic_muted
                if want_mic != enc.mic_on:
                    enc.mic(want_mic)
        ov_key = json.dumps([m.overlays, self._recitation], sort_keys=True)
        if ov_key != stage.overlay_key:
            stage.overlay_key = ov_key
            enc.set_overlay(self.renderer.render_overlays(m.overlays, self._recitation))

    def _template_active(self) -> bool:
        """The mosque imported a template: its screens replace the background during a run (see Encoder)."""
        return bool(getattr(self.gabarit, "actif", False))

    def _afficher_gabarit(self, scene: str, full: bool, moment, encoder=None) -> bool:
        """Le fichier de la mosquée pour cet écran ; ``False`` s'il n'en fournit pas.

        Une image déjà rendue pour cet état n'est pas réécrite : le direct n'a rien à changer.
        Les écrans pleins passent en fond opaque ; le bandeau (khutba, dars) reste transparent hors
        de son panneau et passe en calque de contenu, la caméra restant visible autour.
        """
        if self.gabarit is None or not self.gabarit.actif:
            return False
        from .gabarit_antenne import BANDEAUX, ECRANS

        if scene not in ECRANS and scene not in BANDEAUX:
            return False
        png = self.gabarit.image(scene, moment)
        if png is None:
            return False
        cle = f"{scene}|{self.gabarit.variable_de_l_instant(scene, moment)}"
        try:
            image = Image.open(io.BytesIO(png)).convert("RGBA")
        except Exception as e:  # noqa: BLE001 — image illisible : on dessine
            log.warning(
                _("Template: image of screen {screen} unreadable ({error}) — engine drawing", screen=scene, error=e)
            )
            return False
        enc = encoder or self.encoder
        if scene in BANDEAUX:
            enc.show(scene, full, image)
        else:
            enc.show_image(scene, full, image, cle)
        return True

    def _custom_image(self, scene_id: str) -> Image.Image | None:
        img = self._custom_scenes.get(scene_id)
        if img is not None:
            self._custom_scenes.move_to_end(scene_id)
        return img

    def _remember_custom(self, scene_id: str, img: Image.Image) -> None:
        """Keeps the image of a custom scene; the least recently used go when the cap is reached, except the
        ones a stage is showing (an evicted scene would just have to be uploaded again)."""
        self._custom_scenes[scene_id] = img
        self._custom_scenes.move_to_end(scene_id)
        shown = {self.machine.scene} | ({self.rehearsal.machine.scene} if self.rehearsal else set())
        for key in list(self._custom_scenes):
            if len(self._custom_scenes) <= MAX_CUSTOM_IMAGES:
                break
            if key not in shown and key != scene_id:
                del self._custom_scenes[key]
