"""Live captions of the khutba: Arabic speech heard, short French text for the screens of the prayer hall.

`supervisor.py` runs inside the orchestrator and only starts, pauses and stops a separate process, `worker.py`,
which does everything heavy: it reads the live's sound, cuts it into utterances (`segmenter.py`), has them recognised
(on this machine, `asr.py`, or by Gladia, `gladia.py`), turns each transcript into what may be shown (`meaning.py`:
a verse is only ever shown in its published translation) and sends the text to the back office. See
docs/live-captions.md.
"""
