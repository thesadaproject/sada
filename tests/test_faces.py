"""Face at the minbar: pure decision (no camera) and effect on the state machine."""

import datetime as dt

import numpy as np

from sada.faces import FaceGate, FaceMonitor, SettledFaces
from sada.state import Machine, MachineParams, Signals, State

W, H = 40, 20


def image() -> np.ndarray:
    return np.zeros((H, W, 3), dtype=np.uint8)


def detector(scores):
    """Fake detector: returns the next score from the list on each call."""
    it = iter(scores)

    def detect(zone, _roi=None):
        s = next(it, 0.0)
        return [(0, 0, 5, 5, s)] if s else []

    return detect


def test_premiere_image_sans_visage_ne_dit_rien():
    g = FaceGate(detect=detector([0.0]))
    assert g.update(image(), now=0.0) is False
    assert g.absence_run(0.0) is None  # never seen: no absence duration


def test_visage_detecte_puis_perdu():
    g = FaceGate(detect=detector([0.9, 0.0]), threshold=0.6, hold_s=4.0)
    assert g.update(image(), now=0.0) is True
    assert g.update(image(), now=1.0) is True  # no longer seen, but within the hold
    assert g.present(3.9) is True
    assert g.present(4.1) is False
    assert g.absence_run(4.1) == 4.1  # since the last image with a face


def test_score_sous_le_seuil_ignore():
    g = FaceGate(detect=detector([0.4]), threshold=0.6)
    assert g.update(image(), now=0.0) is False
    assert g.last_score == 0.4


def test_zone_du_sada_restreinte():
    seen = {}

    def detect(zone, _roi=None):
        seen["shape"] = zone.shape
        return []

    g = FaceGate(detect=detect, roi=(0.0, 0.0, 0.5, 0.5))
    g.update(image(), now=0.0)
    assert seen["shape"][:2] == (H // 2, W // 2)


def test_zone_invalide_refusee():
    g = FaceGate(detect=detector([]), roi=(0.0, 0.0, 1.0))
    try:
        g.update(image(), now=0.0)
    except ValueError:
        return
    raise AssertionError("une zone à 3 fractions doit être refusée")


# ---------------------------------------------------------------- state machine
D = dt.date(2026, 11, 6)


def at(h, m):
    return dt.datetime.combine(D, dt.time(h, m))


class Pilot:
    """Advances the mosque clock and real time together (as the orchestrator does)."""

    def __init__(self, m, now):
        self.m, self.now, self.t = m, now, 0.0

    def step(self, dsec=1.0, voice=0.0, clock=None):
        self.t += dsec
        self.now += dt.timedelta(seconds=dsec if clock is None else clock)
        self.m.tick(Signals(self.now, self.t, voice_run=voice, silence_run=0.0))
        return self.m.state


def khutba(**params):
    m = Machine([at(12, 30)], MachineParams(**params))
    p = Pilot(m, at(12, 15))
    for i in range(1000):  # 12:15 -> 12:30, continuous voice
        if p.step(1.0, voice=float(i + 1)) is State.KHUTBA:
            return m, p
    raise AssertionError("la khutba n'a pas démarré")


def test_fin_de_khutba_par_visage_perdu():
    m, p = khutba()
    # noisy room: silence stays below the threshold, but no face looking forward anymore
    for i in range(200):
        p.t += 1.0
        p.m.tick(Signals(p.now, p.t, voice_run=0.0, silence_run=40.0, face_run=60.0 + i))
    assert m.state is State.PRAYER


def test_visage_de_retour_annule_la_grace():
    m, p = khutba()
    for i in range(5):
        p.t += 1.0
        p.m.tick(Signals(p.now, p.t, voice_run=0.0, silence_run=40.0, face_run=60.0 + i))
    assert m.state is State.KHUTBA  # grace period in progress
    p.m.tick(Signals(p.now, p.t + 1, voice_run=0.0, silence_run=41.0, face_run=1.0))
    for _ in range(40):
        p.t += 1.0
        p.m.tick(Signals(p.now, p.t, voice_run=5.0, silence_run=0.0, face_run=1.0))
    assert m.state is State.KHUTBA  # the imam is back: we do not cut


def test_sans_visage_ni_silence_on_ne_coupe_pas():
    m, p = khutba()
    for _ in range(120):
        p.t += 1.0
        p.m.tick(Signals(p.now, p.t, voice_run=0.0, silence_run=10.0, face_run=None))
    assert m.state is State.KHUTBA  # detection unavailable: nothing changes


# ---------------------------------------------------------------- arrival: the same face stays at one place
def face(x, y=100.0, w=40.0, score=0.9):
    return (x, y, w, w, score)


def settle(seq, step=1 / 3):
    s, run = SettledFaces(), 0.0
    for i, faces in enumerate(seq):
        run = s.update(faces, i * step)
    return run


def test_un_visage_immobile_est_installe():
    assert settle([[face(300 + (i % 3) * 8)] for i in range(16)]) >= 4.0  # he sways a little


def test_quelqu_un_qui_passe_ne_compte_pas():
    assert settle([[face(20 + i * 30)] for i in range(18)]) < 4.0


def test_un_visage_qui_se_detourne_un_instant_reste_installe():
    assert settle([[] if i in (6, 7, 8) else [face(300)] for i in range(18)]) >= 4.0


def test_un_visage_parti_ne_compte_plus():
    assert settle([[face(300)]] * 15 + [[]] * 9) == 0.0


def test_detections_eparses_ne_font_pas_une_presence():
    assert settle([[face(300)] if i % 5 == 0 else [] for i in range(40)]) == 0.0


def test_un_passant_devant_l_imam_ne_l_efface_pas():
    assert settle([[face(300), face(20 + i * 30)] for i in range(18)]) >= 4.0


def test_la_zone_est_decoupee_par_ffmpeg_sans_deformer():
    m = FaceMonitor("rtsp://x", FaceGate(detect=detector([]), roi=(0.25, 0.0, 0.75, 0.5)))
    vf = m.filters()
    assert "crop=iw*0.5000:ih*0.5000:iw*0.2500:ih*0.0000," in vf and "force_original_aspect_ratio=decrease" in vf
    assert m.gate.roi == (0.0, 0.0, 1.0, 1.0)  # not cut a second time
    assert "crop" not in FaceMonitor("rtsp://x", FaceGate(detect=detector([]))).filters()


class Watch:
    """The machine from 12:20, for a khutba at 12:30, one second at a time."""

    def __init__(self, extras=None, times=((12, 30),), start=(12, 20), **params):
        self.m = Machine([at(*x) for x in times], MachineParams(**params), extras=extras)
        self.now, self.t = at(*start), 0.0

    def until(self, h, mn, **sig):
        while self.now < at(h, mn):
            self.step(**sig)
        return self.m.state

    def step(self, n=1, **sig):
        for _ in range(n):
            self.now += dt.timedelta(seconds=1)
            self.t += 1.0
            self.m.tick(Signals(self.now, self.t, **sig))
        return self.m.state


SEEN = {"face_run": 0.0, "face_settled": 10.0}  # in front of the camera, silent
HERE = {**SEEN, "voice_run": 4.0}  # ... and he has begun to speak


def test_l_imam_au_minbar_qui_commence_a_parler_lance_la_khutba():
    w = Watch()
    assert w.until(12, 29) is State.BEFORE
    assert w.step(voice_run=4.0, face_run=0.0, face_settled=3.0) is State.BEFORE  # not settled yet
    assert w.step(60, **SEEN) is State.BEFORE  # there, but silent
    assert w.step(voice_run=2.0, **SEEN) is State.BEFORE
    assert w.step(**HERE) is State.KHUTBA
    assert w.m.live.status == "live" and "imam au minbar" in w.m.last_reason


def test_un_visage_trop_tot_ne_lance_rien():
    w = Watch()
    assert w.until(12, 27, **HERE) is State.ARMED  # the microphone being set up, ten minutes before


def test_le_depart_par_le_visage_se_desactive():
    w = Watch(face_start_s=0.0)
    assert w.until(12, 32, **HERE) is State.BEFORE


def test_faux_depart_annule_puis_la_vraie_khutba():
    w = Watch()
    w.until(12, 29)
    w.step(**HERE)
    for i in range(44):
        assert w.step(face_run=float(i), silence_run=float(i)) is State.KHUTBA
    assert w.step(2, face_run=50.0, silence_run=50.0) is State.BEFORE  # never the prayer screen
    assert w.m.live is None and w.m.rec.status == "pending" and w.m.start_undone
    assert w.step(**HERE) is State.KHUTBA
    assert w.m.live is w.m.records[0] and len(w.m.records) == 1 and not w.m.start_undone


def test_camera_perdue_apres_un_depart_au_visage():
    w = Watch()
    w.until(12, 29)
    w.step(**HERE)
    assert w.step(170, silence_run=500.0) is State.KHUTBA
    assert w.step(15, silence_run=500.0) is State.BEFORE


def test_imam_assis_en_silence_puis_voix_la_fin_reste_normale():
    w = Watch()
    w.until(12, 29)
    w.step(**HERE)
    assert w.step(400, face_run=0.0, face_settled=60.0, silence_run=200.0) is State.KHUTBA  # seated, waiting
    w.step(30, voice_run=25.0, face_run=0.0)
    assert w.step(120, face_run=100.0, silence_run=60.0) is State.PRAYER  # confirmed by the voice: ends as before


def test_deuxieme_khutba_par_le_visage():
    w = Watch(times=((12, 30), (13, 30)))
    w.until(12, 29)
    w.step(**HERE)
    w.step(200, voice_run=25.0, face_run=0.0)
    w.step(120, face_run=100.0, silence_run=60.0)
    assert w.until(13, 27, **HERE) is State.INTERMISSION  # people facing the camera between the two
    assert w.until(13, 29, **HERE) is State.KHUTBA


def test_le_visage_ne_lance_pas_les_tarawih():
    w = Watch(extras=[{"kind": "tarawih"}], times=((22, 0),), start=(21, 50))
    assert w.until(22, 5, **HERE) is not State.TARAWIH


def test_un_choix_a_la_main_n_est_pas_defait():
    w = Watch()
    w.until(12, 29)
    w.step(**HERE)
    w.m.command("scene", Signals(w.now, w.t), "khutba")
    assert w.step(300, face_run=300.0, silence_run=300.0) is State.KHUTBA


def test_la_camera_n_est_lue_que_quand_il_le_faut():
    w = Watch()
    assert not w.m.face_needed()  # idle for days
    w.until(12, 29)
    assert w.m.face_needed()


def test_ni_le_visage_seul_ni_quelques_mots_seuls():
    w = Watch()
    assert w.until(12, 35, **SEEN) is State.BEFORE  # five minutes past the time, he still has not spoken
    assert w.step(60, voice_run=15.0) is State.BEFORE  # somebody speaks, nobody at the minbar
    assert w.step(voice_run=20.0) is State.KHUTBA  # no camera to ask: a sustained voice, as before


def test_l_adhan_ne_lance_pas_la_khutba_quand_la_camera_voit_le_minbar_vide():
    w = Watch()
    w.until(12, 31)
    for i in range(130):  # an adhan, back to the camera
        assert w.step(voice_run=float(i), face_run=float(i), face_settled=0.0) is State.BEFORE
    assert w.step(voice_run=180.0, face_run=130.0, face_settled=0.0) is State.KHUTBA  # an imam it cannot see


def test_les_petits_visages_de_la_salle_ne_comptent_pas():
    def run(width):
        g = FaceGate(detect=lambda *_: [(300.0, 100.0, width, width, 0.9)])
        for i in range(18):
            g.update(np.zeros((360, 640, 3), np.uint8), i / 3)
        return g.settled_run

    assert run(24.0) == 0.0 and run(65.0) >= 4.0  # measured on real khutbas: the room 9 to 30 px, the imam 65 to 85


EMPTY = {"face_run": 100.0, "face_settled": 0.0}


def test_une_camera_qui_cligne_pendant_l_adhan_ne_lance_rien():
    w = Watch()
    w.until(12, 31)
    w.step(60, voice_run=60.0, **EMPTY)
    assert w.step(50, voice_run=100.0) is State.BEFORE  # reconnection, or a missed answer of the back office
    assert w.step(voice_run=101.0, **EMPTY) is State.BEFORE
    assert w.step(61, voice_run=120.0) is State.KHUTBA  # really gone: as without a camera


def test_l_attente_apres_la_priere_ne_commence_pas_aveugle():
    w = Watch(times=((12, 30), (12, 50)))
    w.until(12, 31)
    w.m.command("scene", Signals(w.now, w.t), "priere")
    w.m.command("auto", Signals(w.now, w.t))
    assert w.m.state is State.PRAYER and w.m.face_needed()


def test_la_voix_d_avant_l_imam_n_est_pas_la_sienne():
    w = Watch()
    w.until(12, 29)
    for i in range(19):  # he takes place while the adhan ends
        assert w.step(voice_run=60.0 + i, face_run=0.0, face_settled=float(i)) is State.BEFORE
    assert w.step(voice_run=80.0, face_run=0.0, face_settled=20.0) is State.KHUTBA  # it goes on: it is him


def test_l_adhan_ne_confirme_pas_un_faux_depart():
    w = Watch()
    w.until(12, 29)
    w.step(**HERE)
    for i in range(50):
        w.step(voice_run=float(i), face_run=float(i), face_settled=0.0)
    assert w.m.state is State.BEFORE and w.m.start_undone


def test_un_faux_depart_dans_le_silence_est_toujours_defait():
    w = Watch()
    w.until(12, 29)
    w.step(**HERE)
    for i in range(301):
        w.step(face_run=0.0, silence_run=float(i))
    assert w.m.state is State.BEFORE and w.m.start_undone


def test_auto_ne_defait_pas_un_choix_a_la_main():
    w = Watch()
    w.until(12, 29)
    w.step(**HERE)
    w.m.command("scene", Signals(w.now, w.t), "khutba")
    w.m.command("auto", Signals(w.now, w.t))
    assert w.step(60, face_run=60.0, silence_run=60.0) is not State.BEFORE


def test_la_salle_ne_remplace_pas_l_imam_parti():
    imam, room = (300.0, 100.0, 70.0, 70.0, 0.9), (500.0, 200.0, 24.0, 24.0, 0.9)
    seen = [[room], [imam, room], [room]]
    g = FaceGate(detect=lambda *_: seen.pop(0))
    img = np.zeros((360, 640, 3), np.uint8)
    g.update(img, 0.0)
    assert g.absence_run(0.0) == 0.0  # a very wide shot: the only faces there are
    g.update(img, 1.0)
    g.update(img, 31.0)
    assert g.absence_run(31.0) == 30.0
