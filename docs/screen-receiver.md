# Sada Screen: read-only receivers inside the mosque

A **Sada Screen** is a TV, a mini-PC or a smart-TV browser in the women's room, the overflow hall or the
entrance. It shows the live of its mosque, read through the back office from the relay (WebRTC/WHEP, about one
second of delay; HLS as a fallback), or straight from the mosque's Sada Studio when it can (see
[The direct picture](#the-direct-picture)). Outside a live it shows the mosque's public prayer-time screen. It is paired
once with a short code, like a Sada Studio, then runs unattended.

The receiver page is served by the back office at `/ecran` (the front's router, no sign-in). The Sada Studio
application has a receiver mode that opens the same page full screen. Complements
[studio-devices.md](studio-devices.md) (pairing, credentials) and [studio-whip.md](studio-whip.md).

## Decisions

* **Strictly read-only.** A screen credential (`sscr_…`) opens the routes of this page and nothing else: no
  publish, studio, control-room or back-office route accepts it, and the screen routes accept nothing but it (a
  studio credential `sdev_…` or a session is refused there). Both walls are tested
  (`tests/test_screen_receiver.py`).
* **Separate tables, shared machine.** Screens live in `screen_devices` / `screen_pairings`, not in `devices` with
  a `kind` column: every place that looks a studio device up (heartbeat, publish-auth, the control room's list,
  takeover) stays blind to screens by construction. The pairing state machine, the codes and the hashing are the
  studio's (`studio_devices`), parametrised by a `PairingKind` (`STUDIO` / `SCREEN`: tables, prefix, words of the
  refusals). A studio code typed on the Screens page, or the reverse, is simply unknown.
* **The mosque comes from the credential.** The relay path read is always `live/<slug>-prog` of the screen's own
  mosque (`live_watch.path_of`), never anything from the request; the HLS file names go through the same
  whitelist as the control room's monitors.
* **Sound off by default.** A screen in a room that already has the mosque's loudspeakers would echo. The console
  turns it on per screen.
* **What “live” means for a screen.** The programme is on the relay, the same notion as the control room's
  programme monitor (`monitors.program.available`). Two refinements: while the setup mode holds its lease the
  orchestrator feeds the same path with a **rehearsal**, which is never shown in a prayer hall (`live: false`);
  and when the relay's API does not answer, the engine's own status decides (`live.on_air`). The relay is asked
  at most every 2 s per mosque however many screens poll. `since` is when this server first saw the programme
  on (kept in memory: a restart of the back office during a live moves it forward).
* **Polling, not push.** The screen polls `/screen/state` every `poll_s` (5 s); the call is also its heartbeat.
  A change made in the console bumps the screen's `rev`, seen at the next poll.
* **Recitation text is numbers only.** When the mosque enables it, the receiver may poll
  `/screen/recitation` once per second while live. The endpoint returns only the surah, ayah and word
  position (never audio, transcript text, or a device credential in the response). The position expires
  after 15 seconds without an update and is absent while disabled, off air, expired, or rehearsing.
  Setting `recitation_screens` in `/screen/state` lets the receiver avoid polling when disabled.
  See [The recitation panel](#the-recitation-panel) for what the screen does with it.
  The process-local cache is cleared on a back-office restart; multiple replicas do not share it.

## Pairing

Same state machine as the studio, with `rejected` (refused from a studio, see below):

```
pending --approve (console, or a studio of the mosque)--> approved --first poll--> claimed
   |--reject (studio)--> rejected
   '--10 minutes--> expired
```

Only SHA-256 hashes of the device code and of the secret are stored. The short code is stored hashed and, for a
screen only, **also in clear while the pairing is pending** (cleared once approved or rejected): a studio of the
mosque must be able to show it so the operator checks it matches the TV. It is a 10-minute code that only lets
someone attach a TV to *their* mosque, which is no gain.

## Screen routes (no session)

Every refusal is `{"error": "<message, in the reader's language>", "code": "<machine code>"}`. Any `401`
(`code: "invalid"` or `"revoked"`) means the receiver forgets its credential and goes back to the pairing screen.

| Route | Auth | Answer |
|---|---|---|
| `POST /api/v1/screen/pair/start` `{name?, mosque_hint?}` | none, 10/min per address | `200 {device_code, user_code, expires_in: 600, interval: 5}`; `user_code` shown `ABCD-2345` (same alphabet as the studio). `mosque_hint`: the slug of the mosque whose Sada Studio the receiver found on its network (see below); stored with the requesting address. |
| `POST /api/v1/screen/pair/poll` `{device_code}` | none, 30/min per address | `200 {status:"pending", interval, expires_in}` · `200 {status:"approved", device_id:"sscr_12", device_secret:"sscr_12.<secret>", name, mosque:{name,slug}}` · `410 {status:"expired"|"revoked"|"claimed"}` (a pairing refused from a studio answers `revoked`) · `404 {status:"unknown"}` · `429`. Error bodies also carry `error` and `code` (= `status`). |
| `GET /api/v1/screen/state` | Bearer | `200 {name, mosque:{name,slug}, live, since, audio, idle:"prayer_times"|"black", poll_s: 5, rev, recitation_screens, captions_screens, captions_live}`. `captions_live`: a khutba is on air and its captions are being produced now with automatic translation (it does not change between two sentences); when false, a text-only screen shows the picture. `since` is ISO 8601 UTC (`…Z`) or `null`. Records `last_seen`, address and `User-Agent`. |
| `GET /api/v1/screen/recitation` | Bearer | `200 {enabled, live, position:{surah,ayah,word}|null, age_ms:int|null}`. `ayah` and `word` start at 1. No heartbeat write; polled only while `/screen/state` says live and enabled, once per second, every 5 s while this route answers otherwise. |
| `GET /api/v1/screen/captions?after=<seq>` | Bearer | The French captions of the khutba after segment `after`; polled only while `/screen/state` says live and `captions_screens`. See [live-captions.md](live-captions.md). |
| `POST /api/v1/screen/whep` (body: SDP offer) | Bearer | `201` SDP answer, `Location: /api/v1/screen/whep/<session>` · `404 offline` (no programme) · `502 relay` / `relay_unavailable` · `400 bad_offer` |
| `PATCH /api/v1/screen/whep/<session>` (`application/trickle-ice-sdpfrag`) | Bearer | `204` · `404` (not a session this screen opened) · `415` |
| `DELETE /api/v1/screen/whep/<session>` | Bearer | `204` (also for a session already gone) |
| `GET /api/v1/screen/hls/<file>` (`index.m3u8`, segments…) | Bearer (hls.js `xhrSetup` adds the header) | the relay's HLS files of the programme; `404 offline` |
| `POST /api/v1/screen/direct` `{sdp}` | Bearer, 20/min per screen | `200 {session, sdp}` · `409 unavailable` · `504 timeout` (6 s) · `400 bad_offer` |
| `DELETE /api/v1/screen/direct/<session>` | Bearer | `204` (also for a session already gone) |
| `POST /api/v1/screen/unpair` | Bearer | `200 {unpaired: true}`: same effect as a removal from the console, journaled `ecran.desappaire` |

The screen's WHEP sessions are remembered on its row (`whep_sessions`, at most 8): `PATCH` and `DELETE` only
reach a session this screen opened, and a removal closes them on the relay.

## Console routes (session + `X-CSRF`, `live` right as administrator or manager, the session's mosque only)

| Route | Answer |
|---|---|
| `GET /api/v1/screen/devices` | `200 {screens:[{id, name, online, last_seen, user_agent, audio, idle, created_at, watching}]}`. `online`: seen within 30 s. `watching`: a programme read (WHEP offer or ICE, HLS file) within 30 s, or a WHEP session still open while the programme is on and the screen keeps polling (a WebRTC session sends nothing more through the back office). Removed screens are not listed. |
| `POST /api/v1/screen/devices/pair` `{user_code, name?}` | `200 {screen}` · `404 unknown_code` · `409 already_used` · `409 name_taken` · `410 expired` · `422 name_required` · `429` (10 guesses/min per account) |
| `PATCH /api/v1/screen/devices/<id>` `{name?, audio?: bool, idle?}` | `200 {screen}`; bumps the screen's `rev` when something changed. `422 name_required` / `bad_audio` / `bad_idle`, `409 name_taken`, `404 not_found` |
| `POST /api/v1/screen/devices/<id>/revoke` | `200 {revoked: true}`: credential refused at once, open WHEP sessions closed on the relay. `404 not_found` for another mosque's screen or one already removed. |

A missing right answers `403 {code:"forbidden"}`, a missing CSRF header `403 {code:"csrf"}`. Without a session the
shared handler answers `401 {"error"}` (no `code`), as everywhere in the API.

Journal: `ecran.appaire`, `ecran.appairage.refuse`, `ecran.modifie`, `ecran.revoque`, `ecran.desappaire`.

## Pairing without typing: the studio on the same network

A receiver that found the mosque's Sada Studio on its network (mDNS `_sada._tcp`, see the studio's repository)
starts its pairing with `mosque_hint: <slug>`. The `/ecran` page cannot discover anything itself (no mDNS in a
browser): the native shells pass `?hint=<slug>` in its URL and the page forwards it.

The studio of that mosque then approves it in one click (studio bearer `sdev_…`; a screen credential is refused):

| Route | Answer |
|---|---|
| `GET /api/v1/studio/screens/pending` | `200 {pending:[{id, user_code, name, requested_at}]}` |
| `POST /api/v1/studio/screens/<id>/approve` `{name?}` | `200 {screen}`, same effect as the console's pairing; journaled `ecran.appaire` with `par: "appareil <studio name>"` and no user |
| `POST /api/v1/studio/screens/<id>/reject` | `200 {rejected: true}`; the receiver's poll answers `410 revoked` and it starts again with a new code |

A pairing is **visible** to a studio only when its `mosque_hint` is the studio's mosque **and** it was started from
the address the studio calls from (same network behind the same NAT). The address is the one the rate limits use
(`throttle.client_ip`: the socket peer, or the forwarded address only behind a trusted proxy), so a client cannot
pick it. Anything else answers `404 unknown` (another mosque's screens, another network's, a pairing without hint);
a visible pairing no longer pending answers `409 already_used`, an expired one `410 expired`. The list only shows
pending pairings that have not expired. The console keeps the code-typing path: an administrator at home is not on
the mosque's network.

## The receiver page and the idle screen

* `/ecran` (and `/ecran/*`) is an address of the front's router: the back office serves `index.html` as for any
  other front address, without sign-in. The credential is kept by the page (`localStorage`,
  `sada.screen.credential`).
* Outside a live the page frames the mosque's public prayer-time screen,
  `/api/v1/public/mosques/<slug>/prayer-times/page`. That page alone may be framed by the same origin
  (`frame-ancestors 'self'`, `X-Frame-Options: SAMEORIGIN`); every other page stays unframeable. When the mosque
  has not published its public page, it answers an error and the receiver shows a black screen with the clock and
  the mosque's name instead.

## The direct picture

The Studio composes the picture and is on the same network as the TVs, so the picture goes Studio → TV by WebRTC,
without the relay or the orchestrator. Only the SDP texts go through the back office: `/ecran` is often served over
https and may not call `http://<lan address>`. No trickle ICE: each side gathers for 1.5 s at most, then sends all.

| Studio route (device bearer) | Answer |
|---|---|
| `GET /api/v1/studio/live/events?rev=&direct=0\|1&wait=20` | Long poll, 25 s at most: `200 {rev, changed, offers:[{session, sdp}], closed:[session]}`, at once when there is something. `changed`: the live state is newer than `rev`. `direct=1`: this Studio can serve screens now. `409 not_publishing` unless this device feeds the live. A new poll replaces the one before. |
| `POST /api/v1/studio/live/direct/<session>` `{sdp}` or `{refused:"full"}` | `204` · `404 not_found` (too late, or not this device's) · `400 bad_answer` |

* **Never a loss.** The page tries direct first, then WHEP, then HLS. A failure, 4 s without a decoded frame, or the
  Studio closing: back to the relay at once. Direct is tried again after 30 s behind the relay's picture, which is
  only replaced once direct frames arrive. The same `<video>` is kept. `?debug=1` shows the transport `direct`.
* **Sound.** Direct WebRTC carries Opus, so a screen with the sound on uses it too; on the relay it needs HLS.
* **When it is offered**: the programme is live (never a rehearsal), `compositing` is `studio`, and the publishing
  Studio polled with `direct=1` within 30 s.
* **When it ends**: the screen leaves, is removed, sees the live end, or stops polling its state for 60 s; the Studio
  no longer publishes, or the live is taken over. The Studio learns it in `closed`.
* **Waiting costs nothing**: no thread and no database connection is held. A command of the control room wakes the
  poll at once; the orchestrator's own changes are read every 0.7 s, once per mosque, only while a Studio waits.
* State in memory, one process (`studio_direct.py`): a restart forgets the signalling, pictures already open go on.
  Several replicas would not share it. SDP is limited to 64 KB and never logged.

## The recitation panel

When the mosque enables the recitation on its screens and a position arrives during a live, the page splits:
the text on the right (68 % of the width), the picture on the left (32 %), nothing laid over either. It shows
the previous ayah, the current one with the recited word highlighted, and the next one. A long ayah keeps a size
readable from the back of the room and scrolls with the recitation.

| Situation | Screen |
|---|---|
| Setting off, or nothing recited yet in this live | full picture, as without the feature |
| Position received | text 68 % right, picture 32 % left |
| `position: null` (ruku, sujud, du'a, khutba) | the text fades, **the layout is held 90 s** so the picture does not change size at every pause, then it takes the full screen back |
| Live ended or setting turned off | full picture or idle screen at once, nothing is held for the next live |
| Ayah of prostration (one of the 15 marked ۩ in the Madinah mushaf) | ۩ after the ayah number; in place of the next ayah, “Prostration at the end of the verse” (سجدة تلاوة), filled in gold on the last word so the hall prostrates with the imam |

* Only the width of the video's box changes: the `<video>` element is never remounted, which would reconnect
  WebRTC. Works the same in the Android TV shell (`?host=android[&overlay=1]`); the panel takes no focus and
  calls nothing on the native bridge. `?debug=1` shows the position received (`surah:ayah:word`).
* The screen drops a position 15 s after the server received it (`age_ms` counted), also when the back office
  stops answering: a verse never stays frozen on screen.
* The picture is late by about a second over WebRTC, several seconds over HLS (screens with the sound on): there
  the text can be ahead of what is heard.

**Banner and panel are complementary.** The control room's “verse” overlay is drawn by Sada Studio into the
picture, so it reaches whoever watches the stream: use it for the social streams. The panel is drawn by the
screen itself, large, for the **prayer halls**. With both on, a hall screen shows the verse twice (in the
picture and in the panel).

### Text and font

* **Text**: Uthmani text of the [Tanzil Project](https://tanzil.net), Creative Commons Attribution 3.0, copying
  allowed but **changing it is not**. Attribution and terms travel with the files:
  [`web/public/quran/NOTICE.md`](../web/public/quran/NOTICE.md). It is derived from the reference of
  `@tilawa/core` (`ref-v3.json`), so the tracker's word index points into the same word arrays. That reference
  carries no pause (waqf), rub el hizb or sajdah signs, and so neither does the panel.
* **Files**: one JSON per surah in `web/public/quran/`, downloaded when the recitation reaches that surah and
  asked as `/quran/<n>.json?v=<content hash>`, which browsers may keep for a year. Generated, never edited by
  hand; after a change of Tilawa's reference: `npm --prefix tools/tilawa ci && node scripts/build-quran-asset.mjs`.
* **Font**: Amiri Quran (© The Amiri Project Authors, SIL Open Font License 1.1), from
  `@fontsource/amiri-quran`, bundled in `/assets`: no call to a third-party service.
* **One display-only substitution** (`displayWord` in `web/src/screen/quran.ts`, the files are untouched).
  Tanzil writes the “open” tanween (idgham, ikhfa) as the tanween followed by a small meem
  (`U+064B U+06ED`, `U+064C U+06ED`, `U+064D U+06E2`), which Amiri Quran draws literally and so reads as an
  iqlab. The panel draws `U+08F0`, `U+08F1`, `U+08F2` instead, as a mushaf does. Iqlab itself is untouched.

