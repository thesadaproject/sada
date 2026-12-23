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
import sys
import time
from pathlib import Path

from .. import httpclient
from ..pipeline.arabic import normalize
from .doubt import doubtful

log = logging.getLogger("sada.captions")

PROMPT = (
    "Translate the following text into French. Note that you should **only output the translated result without any "
    "additional explanation**:\n\n{text}"
)
#: Given with a sentence that holds them: these words have a settled French, which the model does not always use, or
#: another meaning in ordinary Arabic (« خلق » is a virtue here, never the creation). Written as they are said, without
#: the article or a prefix: `_TERMS` allows for both.
#: NEEDS REVIEW: the French of the religious words is a proposal, to be read by a person qualified in religious sciences.
TERMS = {
    "التقوى": "la taqwa (crainte pieuse)", "اتقوا الله": "craignez Allah", "زكاة": "zakat",
    "الصلوات الخمس": "les cinq prières", "التوبة": "le repentir", "رسول الله": "le Messager d'Allah",
    "صلة الرحم": "le maintien des liens de parenté", "بر الوالدين": "la bonté envers les parents",
    "القربات": "les actes qui rapprochent d'Allah", "التوبة النصوح": "le repentir sincère",
    "هذا الخلق": "cette vertu", "خلق عظيم": "une noble vertu", "حسن الخلق": "le bon caractère",
    "مكارم الأخلاق": "les nobles vertus", "الرياء": "l'ostentation", "الغفلة": "l'insouciance",
    "النوافل": "les actes surérogatoires", "الفرائض": "les obligations religieuses", "ابتلاء": "une épreuve",
    "الفتنة": "la tentation", "المستضعفين": "les opprimés", "الخلفاء الراشدين": "les califes bien guidés",
    "الفردوس الأعلى": "le Firdaws suprême", "أحبتي في الله": "mes bien-aimés en Allah",
    "معاشر المؤمنين": "ô croyants", "يا عبد الله": "ô serviteur d'Allah", "يوم الدين": "le Jour de la rétribution",
    "الحديث الشريف": "le noble hadith", "أصدق الحديث": "la parole la plus véridique", "حديث": "hadith", "السنة النبوية": "la Sunna", "الصحاح": "les recueils authentiques",
    "بين جنبيك": "en toi", "بين جنبينا": "en nous", "سنتنا هذه": "cette année", "سنتك هذه": "cette année",
    "هذه السنة": "cette année", "الصدق": "la véracité", "أهل العلم": "les gens de science", "العلم": "la science",
    "رضوان الله": "l'agrément d'Allah", "العمل الصالح": "les bonnes œuvres", "شهر رجب": "le mois de Rajab",
    "شعبان": "Chaabane", "رمضان": "Ramadan", "قارون": "Qaroun", "تزكية": "purification",
    "الكيس": "l'homme avisé", "حبيبه": "Son bien-aimé", "خليله": "Son ami intime", "صفيه من خلقه": "l'élu de Ses créatures",
}  # fmt: skip
#: Spellings of the Maghreb the model does not know, written as it learnt them.
SPELLINGS = {"هاته": "هذه", "هاد": "هذا", "هادي": "هذه", "هدا": "هذا", "هده": "هذه", "انشاء الله": "إن شاء الله"}
CONTEXT_S = 25.0  # the sentence before helps for so long; after a silence or a recitation it is another subject
MAX_TOKENS = 200
TIMEOUT_S = 12.0
LOAD_S = 90.0
_VOWELS = re.compile("[\u064b-\u0652\u0670\u0640]")


_SPELLINGS = re.compile(rf"(?<!\S)(?:{'|'.join(SPELLINGS)})(?!\S)")
_TERMS = [
    (arabic, french, re.compile(rf"(?:^| )[وف]?[بكل]?(?:ال|ل)?{re.sub('^ال', '', normalize(arabic))}(?= |$)"))
    for arabic, french in TERMS.items()
]
#: « la injustice », « ma expérience »: the small model forgets to elide.
_ELISION = re.compile(
    r"\b(l[ae]|de|que|ne|se|me|te|je) (?=[aeiouyàâéèêîôœ])(?!(?:une?|onze|onzième|oui|yaourt)\b)", re.I
)
_MA = re.compile(r"\b([mts])a (?=[aeiouàâéèêîôœ])", re.I)


def clean(text: str) -> str:
    """The Arabic as the model gets it."""
    return _SPELLINGS.sub(lambda m: SPELLINGS[m[0]], _VOWELS.sub("", text))


def prompt(text: str) -> str:
    text = clean(text)
    plain = normalize(text)
    said = [(arabic, french) for arabic, french, found in _TERMS if found.search(plain)]
    # the longest wins: « le repentir sincère » leaves no room for « le repentir »
    said = [
        t for t in said if not any(t[0] != o[0] and normalize(t[0]).removeprefix("ال") in normalize(o[0]) for o in said)
    ]
    terms = "".join(f"{arabic} translates to {french}\n" for arabic, french in said)
    return (f"Reference the following translations:\n{terms}\n" if terms else "") + PROMPT.format(text=text)


def tidy(french: str) -> str:
    french = french.replace("عبد الله", "serviteur d'Allah")  # left as it is after « ô », one time in two
    french = _MA.sub(lambda m: m[1] + "on ", french)
    return _ELISION.sub(lambda m: m[1][:-1] + "'", french)


class LocalTranslator:
    clock = staticmethod(time.monotonic)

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
        self._before = ("", "", -1e9)  # the last sentence, its French, when: speech only, a verse never comes here
        self._start()

    def _start(self) -> None:
        self.process = subprocess.Popen(
            [sys.executable, str(Path(__file__).with_name("leash.py")), *self.command],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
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
        arabic, french, at = self._before
        now = self.clock()
        self._before = ("", "", -1e9)
        # as an earlier turn, not as « background »: given as background, it was translated again in place of the
        # sentence asked for
        before = [
            {"role": "user", "content": PROMPT.format(text=arabic)},
            {"role": "assistant", "content": french},
        ]
        body = {
            "messages": [*(before if now - at <= CONTEXT_S else []), {"role": "user", "content": prompt(text)}],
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
        if choice.get("finish_reason") == "length":
            return ""
        said = tidy(str(choice["message"]["content"]).strip())
        if said and not doubtful(text, said):  # a wrong sentence would lead the next one astray
            self._before = (clean(text), said, now)
        return said

    def close(self) -> None:
        if self.process is not None and self.process.poll() is None:
            self.process.stdin.close()  # the leash ends the server
            try:
                self.process.wait(3)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
