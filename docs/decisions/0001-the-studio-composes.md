# 0001. Sada Studio composes the picture. The orchestrator never does.

- **Status**: accepted, final. Only the maintainer can reopen it, by asking for it in so many words.
- **Date**: 2026-12-23

## Decision

The programme is composed **once, in Sada Studio**, on the mosque's computer: scenes, the mosque's template, transitions,
logo, QR code, banner, recited verse, microphone mute.

| Who | Does | Never does |
|---|---|---|
| **Sada Studio** | captures, composes, publishes; sends the picture straight to the mosque's screens over the local network | decide the schedule |
| **Back office** | keeps the state (scene, overlays, mute, transition, `rev`) and answers commands | draw a live picture |
| **Orchestrator** | runs the schedule, relays the Studio's stream to the destinations, records it | draw anything over the stream or cut its sound |

Two things are not composition and stay on the server: the reconnection screen sent to the destinations when **no stream
arrives any more**, and the processing after the live (clips, burned-in subtitles of a clip).

Live subtitles on the mosque's screens are drawn by the screen page, over the picture, not by the orchestrator.

## Why

- **Delay.** The Studio is on the mosque's network, and so are the TVs. A picture composed on the server has to leave the
  mosque and come back.
- **One picture.** Two composers draw the same scene in two ways, and switching between them shows on air.
- **Cost.** The work is done once, on a computer that is already there, not once per mosque on the server.

## Why this page exists

The choice was made, then undone, several times:

1. The orchestrator composed everything.
2. The Studio took composition over (sada #101, sada-studio #34).
3. The recited verse went back to the orchestrator (sada #204), with comments saying that the Studio "no longer composes".
4. This decision: the Studio composes, everything, for good.

Each time a change looked reasonable on its own ("a mosque without a Studio could not show this"). It is not a reason:
**a source that is not a Sada Studio never justifies composing on the server.** An IP camera is read by the Studio.

A source that is not a Sada Studio (OBS, a camera read by the server, the web control room) is **relayed as it arrives**:
no screen, no banner, no mute, **the prayer included**. The mosque manages its own scenes in OBS. This was chosen
knowingly by the maintainer.

## Before you change anything here

- A new visual element goes in `sada-studio` (`src/core/program/`, `src/core/sources/compositor.ts`). The server only
  carries its state.
- Do not add a layer, an overlay, a filter or a mute to `sada/encoder.py`, and do not give
  `compositing` another value than `"studio"` (the Studio application reads it).
- `tests/test_relay_only.py` fails when composition comes back. Do not change that test to make a change pass.
- If a task seems to need composition on the server, stop and ask the maintainer.
