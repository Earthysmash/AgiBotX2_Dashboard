"""Offline test of how speech-to-text picks the language and the model (x2console/asr.py): stand-in models, no
Whisper needed. Run: .venv\\Scripts\\python.exe tests\\test_asr.py"""
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from x2console import asr  # noqa: E402

RESULTS = []


def check(name, cond, extra=""):
    RESULTS.append(bool(cond))
    print(("PASS " if cond else "FAIL ") + name + (f"  {extra}" if extra else ""))


class Seg:
    def __init__(self, text):
        self.text, self.avg_logprob, self.no_speech_prob = text, -0.2, 0.05


class Stub:
    def __init__(self, name, probs=None):
        self.name, self.probs, self.calls = name, probs or [], []

    def detect_language(self, audio, vad_filter=False):
        if self.probs == "none":
            raise ValueError("no speech")
        return self.probs[0][0], self.probs[0][1], self.probs

    def transcribe(self, audio, **kw):
        self.calls.append(kw)
        return [Seg(f"{self.name}:{kw['language']}")], None


HINTS = {"th": "หลิงชีหลิงชี พาไปห้อง Lab", "en": "Lingxi Lingxi, take me to Lab."}
tmp = Path(tempfile.mkdtemp())
a = asr.Asr(tmp)
openai, typhoon = Stub("openai", [("zh", 0.6), ("th", 0.3), ("en", 0.1)]), Stub("typhoon")
a._load, a._load_thai = (lambda: openai), (lambda: typhoon)
check("no Thai model on this PC: OpenAI's model does Thai too", a.transcribe([0.0], hints=HINTS)[0] == "openai:th"
      and a.last_model == asr.MODEL_NAME and a.info()["thai_model"] == "")
(tmp / f"faster-whisper-{asr.THAI_MODEL}").mkdir()
(tmp / f"faster-whisper-{asr.THAI_MODEL}" / "model.bin").write_bytes(b"x")
text, _ = a.transcribe([0.0], hints=HINTS)
check("Thai goes to Typhoon's model, with the Thai hint (Chinese in the background doesn't count)",
      text == "typhoon:th" and a.last_language == "th" and a.last_model == asr.THAI_MODEL
      and typhoon.calls[-1]["initial_prompt"] == HINTS["th"] and a.info()["thai_model"] == asr.THAI_MODEL, text)
openai.probs = [("en", 0.8), ("th", 0.1)]
text, _ = a.transcribe([0.0], hints=HINTS)
check("English goes to OpenAI's model, with the English hint", text == "openai:en" and openai.calls[-1]["initial_prompt"] == HINTS["en"], text)
openai.probs = "none"
check("nothing to tell the language from: Thai", a.transcribe([0.0], hints=HINTS)[0] == "typhoon:th")
check("without hints: Thai with the given hint, as before", a.transcribe([0.0], prompt="x")[0] == "typhoon:th" and typhoon.calls[-1]["initial_prompt"] == "x")


def broken():
    raise RuntimeError("bad file")


a._load_thai = broken
openai.probs = [("th", 0.9)]
check("the Thai model failing to load: OpenAI's model takes over, the error is shown",
      a.transcribe([0.0], hints=HINTS)[0] == "openai:th" and "Thai model" in a.error, a.error)
a = asr.Asr(tmp)
openai, typhoon = Stub("openai", [("en", 0.9)]), Stub("typhoon")
a._load, a._load_thai = (lambda: openai), (lambda: typhoon)
text, took, q = a.transcribe_command([0.0])
kw = typhoon.calls[-1]
check("voice commands: one greedy pass of the Thai model, no language check, no hint - with its confidence",
      text == "typhoon:th" and not openai.calls and kw["beam_size"] == 1 and "initial_prompt" not in kw and not kw["vad_filter"]
      and q == {"logprob": -0.2, "no_speech": 0.05} and a.last_model == asr.THAI_MODEL, f"{text} {kw} {q}")
(tmp / f"faster-whisper-{asr.THAI_MODEL}" / "model.bin").unlink()
check("...OpenAI's model when the Thai one isn't on this PC", a.transcribe_command([0.0])[0] == "openai:th")

# a model that fails to load is not tried again on every utterance (no internet: the 1.6 GB download, each time)
import faster_whisper.utils as fwu  # noqa: E402
tries = []
real_download = fwu.download_model


def offline(*args, **kw):
    tries.append(1)
    raise OSError("no internet")


fwu.download_model = offline
b = asr.Asr(Path(tempfile.mkdtemp()))
for _ in range(3):
    try:
        b._load()
    except Exception:  # noqa: BLE001
        pass
fwu.download_model = real_download
check("a failed model load waits before trying again (one download try for three utterances)",
      len(tries) == 1 and b.state == "error" and "no internet" in b.error, f"{len(tries)} {b.error}")
c = asr.Asr(tmp)
(tmp / f"faster-whisper-{asr.THAI_MODEL}" / "model.bin").write_bytes(b"not a model")
try:
    c._load_thai()
except Exception:  # noqa: BLE001
    pass
check("a broken Thai model folder isn't reported as ready", c.info()["thai_model"] == "" and c.info()["thai_error"],
      str(c.info()))
print(f"\n{sum(RESULTS)}/{len(RESULTS)} passed")
sys.exit(0 if all(RESULTS) else 1)
