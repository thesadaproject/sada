"""Arabic to French on this machine: a GGUF model behind llama.cpp's own server, on the CPU.

Never given a verse (see meaning.py). The server listens on this machine only, behind a key drawn at each start, and
ends with the captions process.
"""

from __future__ import annotations

import logging
import re
import secrets
import socket
import subprocess
import time
from pathlib import Path

from .. import httpclient

log = logging.getLogger("sada.captions")

PROMPT = (
    "Translate the following text into French. Note that you should **only output the translated result without any "
    "additional explanation**:\n\n{text}"
)
#: Given with a sentence that holds them: these words have a settled French, which the model does not always use.
TERMS = {
    "التقوى": "la taqwa (crainte pieuse)", "اتقوا الله": "craignez Allah", "زكاة": "zakat",
    "الصلوات الخمس": "les cinq prières", "التوبة": "le repentir", "رسول الله": "le Messager d'Allah",
    "صلة الرحم": "le maintien des liens de parenté", "بر الوالدين": "la bonté envers les parents",
    "القربات": "les actes qui rapprochent d'Allah",
}  # fmt: skip
MAX_TOKENS = 200
TIMEOUT_S = 12.0
LOAD_S = 90.0
_VOWELS = re.compile("[\u064b-\u0652\u0670\u0640]")


def prompt(text: str) -> str:
    text = _VOWELS.sub("", text)
    terms = "".join(f"{arabic} translates to {french}\n" for arabic, french in TERMS.items() if arabic in text)
    return (f"Reference the following translations:\n{terms}" if terms else "") + PROMPT.format(text=text)


class LocalTranslator:
    def __init__(self, server: str, model: Path, threads: int):
        self.key = secrets.token_urlsafe(24)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        self.url = f"http://127.0.0.1:{port}"
        self.command = [
            server, "-m", str(model), "--device", "none", "-ngl", "0", "-t", str(threads), "-tb", str(threads),
            "-c", "2048", "-np", "1", "--host", "127.0.0.1", "--port", str(port), "--api-key", self.key,
        ]  # fmt: skip
        self.process: subprocess.Popen | None = None
        self._start()

    def _start(self) -> None:
        self.process = subprocess.Popen(
            self.command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
        limit = time.monotonic() + LOAD_S
        while time.monotonic() < limit:
            if self.process.poll() is not None:
                raise RuntimeError("llama-server ended while loading")
            try:
                httpclient.get_json(self.url + "/health", timeout=2.0)
                return
            except Exception:  # noqa: BLE001 — not listening yet, or still loading
                time.sleep(0.2)
        self.close()
        raise RuntimeError("llama-server did not answer")

    def __call__(self, text: str) -> str:
        """French of `text`; "" when the model does not answer (the caption is then skipped)."""
        body = {
            "messages": [{"role": "user", "content": prompt(text)}],
            "temperature": 0,
            "max_tokens": MAX_TOKENS,
        }
        if self.process is None or self.process.poll() is not None:
            raise RuntimeError("llama-server ended")  # the supervisor starts the whole process again
        try:
            answer = httpclient.post_json(
                self.url + "/v1/chat/completions",
                body,
                headers={"Authorization": f"Bearer {self.key}"},
                timeout=TIMEOUT_S,
            )
            choice = answer["choices"][0]
        except Exception as e:  # noqa: BLE001
            log.warning("captions: no translation (%s)", type(e).__name__)
            return ""
        # an answer cut by the limit is a model that lost the thread
        return "" if choice.get("finish_reason") == "length" else str(choice["message"]["content"]).strip()

    def close(self) -> None:
        if self.process is not None and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(3)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
