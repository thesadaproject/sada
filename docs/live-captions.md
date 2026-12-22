# Live French captions of the khutba

While a khutba is on air, the mosque's paired screens show French a few seconds behind the speech. Off by default:
Settings → Screens, per mosque. A mosque that turns it on chooses what is shown:

- **sure texts only** (the default): verses in the published translation, known formulas and hadiths, French speech;
- **with automatic translation**: everything else too, marked “Traduction automatique”. On 28 minutes of three real
  khutbas, about a third of those sentences were wrong, some with the opposite meaning; that is why it is not the default.
  The translation model is only downloaded and loaded with this choice.

The hand-written French (`formulas.py`, `sayings.py`, the glossary) has not yet been read by a qualified person.

## What runs

`sada/captions/` runs in one process per mosque, beside the orchestrator, at low priority and on the CPU
(`supervisor.py` starts it, stops it and starts it again after a crash, less and less often). It never holds up the
live: speech that waited more than 12 s is dropped. It runs only while the state is KHUTBA; a muted microphone pauses it.

1. `segmenter.py` cuts the sound into utterances on the pauses, 11 s at most.
2. `asr.py`: a small model tells the language first. Arabic goes to the Arabic model, French to a French one, and a
   sentence that is neither for certain shows nothing.
3. `meaning.py` decides what may be shown. The Quran is searched first and never machine-translated: a verse recognised
   for certain is shown in the published translation with its reference (the clauses recited, when it is long), one that
   only resembles the Quran shows nothing. Known formulas and hadiths have a fixed French (`formulas.py`, `sayings.py`),
   shown only when every word of them was heard and nothing denies them. The rest is translated only if the mosque chose
   it, with the sentence before as context and a glossary (`translate.py`). `doubt.py` then hides an answer that lost or
   added a negation, names somebody the Arabic does not, or has an abnormal length, and any sentence in Maghrebi dialect,
   which the models do not know. It cannot see a wrong word: what is shown is still an automatic translation.
4. The back office keeps the last captions in memory for 60 s and serves them on `GET /api/v1/screen/captions`.

## On the Sada Studio computer

With the local engine, a Sada Studio that publishes the live and is able to runs the models itself (speech and
translation); what may be shown is still decided on the server, so the rules above exist once. The process beside the
orchestrator then does not run. It takes over when the source is not a Studio, or when the Studio is too old, too slow or
silent. The contract is in [studio-devices.md](studio-devices.md). The sentences go through the back office's memory; the
orchestrator fetches them for the draft of the transcript.

## Models

Fetched once, when the setting is turned on, and never while anything is on air: a download that a live interrupts goes
on afterwards, one that fails is tried again after 1 min, 5 min, 30 min, then every 2 h. Or ahead:
`python -m sada.captions.models`. A khutba that begins without the recognition model is not captioned, and the console
says so.

| Use | Model | Licence | Size |
|---|---|---|---|
| Arabic speech | NVIDIA `stt_ar_fastconformer_hybrid_large_pc_v1.0`, ONNX export by OpenVoiceOS | CC BY 4.0 | 0.25 GB on disk |
| Which language | `Systran/faster-whisper-tiny` | MIT | 0.08 GB |
| French speech | `Systran/faster-whisper-small` | MIT | 0.5 GB |
| Translation | `tencent/Hy-MT2-1.8B-GGUF`, Q4_K_M | Apache 2.0 | 1.1 GB |

The translation also needs `llama-server` from [llama.cpp](https://github.com/ggml-org/llama.cpp/releases) (MIT), which
is not downloaded: put its release folder under `<models>/llama/`, or have it on the `PATH`. Without it, only verses and
known formulas are shown: the console says “No translation”, and text-only screens keep the picture.

| Variable | Default |
|---|---|
| `SADA_CAPTIONS_MODELS` | `data/models/captions` |
| `SADA_CAPTIONS_THREADS` | 4 |
| `SADA_CAPTIONS_LLAMA` | path of `llama-server` |
| `SADA_CAPTIONS_MAX_LAG_S` | 12 |

`data/captions.json` takes the same settings; see `sada/captions/settings.py` for the others.

## Gladia instead of the local recognition

A mosque may choose it in the same place, after a notice that the khutba's sound then leaves the building. The key is
the platform's and stays in the back office; a key alone never sends anything. A session is open only while the khutba is
on air, 75 min at most, and the local model takes over if it fails.

Gladia keeps the sound of a session until it is deleted. The number of each session stays in the table
`captions_sessions` until the provider has deleted it: tried at the end of the khutba, then every 10 min and at every
start of the back office.

## What is kept

No sound. The words are kept: one line per utterance (times in the recording, text, French shown, model) in
`captions.jsonl`, in the run's folder beside `sessions.json`, for as long as that folder. Nothing of what was said goes to a log
or to the telemetry.

After the live, `sada/pipeline/live_draft.py` uses that file as a first draft: only speech the live missed, doubtful
sentences and French are transcribed again, by the backend chosen in the settings. Each sentence is
placed by comparing its loudness with the recording; one without loudness is not used. With no such file, or one that covers
too little, everything is transcribed as before. `draft` in `transcript.json` says what came from the live; the
transcript is still to be validated by a human. `--model force` ignores the draft.
