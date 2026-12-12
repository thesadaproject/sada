# Post-live processing: remote by default, GPU optional

This document is for the mosque administrator and for whoever runs the instance. It explains where the
heavy work after a live (transcription, notes, clips) is done, and how to point it at a graphics card
**if, and only if, you have one**.

---

## 1. The rule: everything runs remotely

After a live, the transcription of the khutba is sent to a transcription service (Groq by default, or
OpenAI, or any compatible address). The machine that runs Sadā does the cutting, the subtitles and the
publishing; it does not run the speech model. So:

- **no graphics card is needed**, on the server or in the mosque;
- nothing has to be set to get this behaviour: it is the default, on a hosted instance and on a mosque's
  own machine alike;
- the only thing to enter is the provider key, in **Platform → Transcription**.

If the key is missing, the processing stops with a message that says so. It never falls back on a heavy
local model by itself.

## 2. The GPU option (optional)

A graphics card is **never assumed**. It is an optional setting that points to a *GPU executor*: a server
that answers the OpenAI transcription API (`/audio/transcriptions`), for example a faster-whisper server.
It can be:

| Executor | Who runs it | Typical use |
| --- | --- | --- |
| A mosque's own PC | the mosque | a PC with a GPU in the mosque, reached on its local network or by a tunnel |
| A shared GPU server | a group of mosques, who share its cost | one paid server for several mosques |

The setting has three fields: the **address** (the part before `/audio/transcriptions`), the **model**
(`large-v3` if empty) and an optional **key**. An empty address means *no GPU executor*: everything is
remote again.

Where it is set:

| Scope | Where | File |
| --- | --- | --- |
| The whole instance | **Platform → Transcription → GPU executor** | `data/gpu.json` |
| One mosque | `PUT /api/v1/platform/mosques/<id>/gpu` (platform administrator) | `data/mosques/<slug>/gpu.json` |
| Both, from the environment | `SADA_GPU_URL`, `SADA_GPU_MODEL`, `SADA_GPU_KEY`, `SADA_GPU_CONFIG` | none |

A mosque's own file wins over the instance's. A mosque with none, on an instance with none, is remote.
Only a platform administrator can set it, because the server itself calls that address. The key is stored
in a file readable by the server only, and is never shown again.

**Cost.** A paid GPU server is a cost. Nothing in Sadā enables or orders one: the option stays empty until
someone enters an address.

## 3. The third way: local Whisper, on request

`SADA_TRANSCRIPTION_MODE=local` runs the speech model inside the process, on the machine's own processor or
card. It is explicit and never chosen for you. It is meant for the offline clipping application and for a
machine that really has a GPU and no network. `SADA_TRANSCRIPTION_MODE=distant` is the default.

| Order of choice | Result |
| --- | --- |
| `SADA_TRANSCRIPTION_MODE=local` | local Whisper |
| A GPU executor is configured | the GPU executor |
| Otherwise | the remote provider |

## 4. Running the processing on demand: the worker

By default the server runs the post-live processing itself, one session at a time. To take this heavy work
out of the process that serves the pages, set `SADA_PROCESSING=worker`: the server then only lists the
sessions waiting, and a command runs them when you ask:

```bash
python -m sada.backoffice worker                    # every mosque, once, then exit
python -m sada.backoffice worker --mosque my-slug   # one mosque
python -m sada.backoffice worker --recover          # first re-queue sessions a stopped worker left running
python -m sada.backoffice worker --embed            # also compute the semantic search vectors
```

Started by a cron, a Kubernetes Job, or by hand on the mosque's GPU PC (with the GPU executor set for that
mosque), it processes what waits and exits. A session is claimed in the database: the server and a worker
can never run the same session twice.

Use `--recover` only when no other worker is running: it puts back to *waiting* every session still marked
*running*.

## 5. Questions

**My mosque has no graphics card. What do I change?** Nothing. Enter the provider key and the processing runs
remotely.

**I set a GPU address and nothing seems to change.** The processing reads the setting at each run. The
Transcription screen says which executor is in force: *remote*, *GPU* or *local*.

**The GPU executor is down during a processing run.** The session fails with the error of the executor; relaunch
it from the processing list. It does not switch to the remote provider by itself, so that the cost never
changes without notice. Empty the address to go back to remote.

**Does this touch the live?** No. The live and the post-live processing are separate; the processing only starts
after the session has ended.
