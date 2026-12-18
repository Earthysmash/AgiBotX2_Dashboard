"""Speech to text on this PC (Thai and English), for the voice commands and the Assistant page's tests.

Needs faster-whisper (requirements.txt). Two models, loaded on first use - on an NVIDIA GPU (float16) when CUDA's
libraries are there (requirements-gpu.txt: ~0.1 s a sentence on a laptop RTX GPU) and a test sentence runs on it, else
on the CPU (int8, ~3 s). X2_ASR_DEVICE=cpu forces the CPU. A model that failed to load (no internet for the first
download, a broken folder) is tried again only after RETRY_S, not on every utterance:
  OpenAI Whisper large-v3-turbo (about 1.6 GB, downloaded once into data/asr): says which language was spoken, and
    turns English into text;
  Typhoon Whisper Turbo (SCB 10X, MIT; data/asr/faster-whisper-typhoon-turbo, converted for faster-whisper - see the
    README): turns Thai into text. On people talking Thai to the robot it gave real sentences where OpenAI's gave
    word salad (2026-12-16). Without it, OpenAI's model does Thai as well.
Nothing here talks to the robot; the audio comes from its microphones through the bridge (bridge.py).
"""
import importlib.util
import os
import threading
import time
from pathlib import Path

MODEL_NAME = "large-v3-turbo"           # OpenAI Whisper: picks the language, and English
THAI_MODEL = "typhoon-turbo"            # SCB 10X Typhoon Whisper Turbo: Thai
RETRY_S = 120.0                         # a model that failed to load is tried again after this


LANGUAGES = ("th", "en")        # what visitors speak
_cuda, _dll_dirs = None, []


def cuda_ready():
    """Can the models run on the GPU? Finds the CUDA libraries pip put in site-packages (Windows looks for DLLs only
    where it is told) and asks CTranslate2 for a CUDA device. Checked once."""
    global _cuda
    if _cuda is None:
        _cuda = False
        if os.environ.get("X2_ASR_DEVICE", "").strip().lower() == "cpu":
            return False
        try:
            import site
            for root in site.getsitepackages():
                for sub in ("nvidia/cublas/bin", "nvidia/cudnn/bin", "nvidia/cuda_nvrtc/bin"):
                    d = os.path.join(root, sub)
                    if os.path.isdir(d):
                        if hasattr(os, "add_dll_directory"):
                            _dll_dirs.append(os.add_dll_directory(d))      # kept: closing one removes it again
                        os.environ["PATH"] = d + os.pathsep + os.environ.get("PATH", "")
            import ctranslate2
            _cuda = ctranslate2.get_cuda_device_count() > 0
        except Exception:  # noqa: BLE001 - no GPU: the CPU it is
            _cuda = False
    return _cuda


def pick_language(probs, choices=LANGUAGES):
    """Whisper's [(language, probability)] -> the likeliest of the choices; the first one when none shows at all.
    Only the choices count: with the robot's own Chinese greeting in the background Whisper guessed Chinese or
    Vietnamese for an English request."""
    p = dict(probs)
    return max(choices, key=lambda lang: p.get(lang, 0.0)) if any(p.get(lang, 0.0) > 0 for lang in choices) else choices[0]


def installed():
    return importlib.util.find_spec("faster_whisper") is not None


def decode(data):
    """An audio file's bytes (a browser recording: webm/opus, ogg, wav, ...) -> mono float32 samples at 16 kHz.
    Decoded with PyAV, which comes with faster-whisper (its own decode_audio passes an option PyAV 19 dropped)."""
    import io

    import av
    import numpy as np
    out = []
    with av.open(io.BytesIO(data), mode="r") as container:
        stream = next((s for s in container.streams if s.type == "audio"), None)
        if stream is None:
            raise ValueError("there is no sound in it")
        resampler = av.AudioResampler(format="s16", layout="mono", rate=16000)
        for frame in container.decode(stream):
            out += [f.to_ndarray().reshape(-1) for f in resampler.resample(frame)]
        out += [f.to_ndarray().reshape(-1) for f in resampler.resample(None)]      # what the resampler still holds
    return np.concatenate(out).astype(np.float32) / 32768.0 if out else np.zeros(0, np.float32)


class Asr:
    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self.model = None               # OpenAI Whisper turbo
        self.thai = None                # Typhoon Whisper Turbo
        self.lock = threading.Lock()
        self.state = "idle"             # idle | downloading | loading | ready | error
        self.error = ""
        self.last_language, self.last_model = "th", MODEL_NAME
        self.device, self.gpu_error = "CPU", ""
        self.thai_error = ""
        self._failed = {}               # model name -> (when, message) of its last failed load

    def model_dir(self):
        return self.folder / f"faster-whisper-{MODEL_NAME}"

    def thai_dir(self):
        return self.folder / f"faster-whisper-{THAI_MODEL}"

    def downloaded(self):
        return (self.model_dir() / "model.bin").exists()

    def thai_ready(self):
        return (self.thai_dir() / "model.bin").exists()

    def info(self):
        return {"installed": installed(), "model": MODEL_NAME, "downloaded": self.downloaded(),
                "loaded": self.model is not None, "state": self.state, "error": self.error, "device": self.device,
                "gpu_error": self.gpu_error, "thai_error": self.thai_error,
                "thai_model": THAI_MODEL if self.thai_ready() and not self.thai_error else "",
                "thai_loaded": self.thai is not None}

    def _recently_failed(self, name):
        """Raise without trying again while a failed load of `name` is less than RETRY_S old."""
        when, msg = self._failed.get(name, (0.0, ""))
        if time.time() - when < RETRY_S:
            raise RuntimeError(f"{msg} (tried {time.time() - when:.0f} s ago; trying again within {RETRY_S / 60:.0f} min)")

    def _load(self):
        with self.lock:
            if self.model is None:
                self._recently_failed(MODEL_NAME)
                try:
                    from faster_whisper import WhisperModel
                    from faster_whisper.utils import download_model
                    if not self.downloaded():
                        self.state = "downloading"
                        download_model(MODEL_NAME, output_dir=str(self.model_dir()))
                    self.state = "loading"
                    self.model = self._open(WhisperModel, self.model_dir())
                    self.state, self.error = "ready", ""
                    self._failed.pop(MODEL_NAME, None)
                except Exception as exc:  # noqa: BLE001 - shown on the Assistant page
                    self.state, self.error = "error", f"{exc.__class__.__name__}: {exc}"
                    self._failed[MODEL_NAME] = (time.time(), self.error)
                    raise
        return self.model

    def _load_thai(self):
        with self.lock:
            if self.thai is None:
                self._recently_failed(THAI_MODEL)
                try:
                    from faster_whisper import WhisperModel
                    self.thai = self._open(WhisperModel, self.thai_dir())
                    self.thai_error = ""
                    self._failed.pop(THAI_MODEL, None)
                except Exception as exc:  # noqa: BLE001 - OpenAI's model does Thai meanwhile
                    self.thai_error = f"{exc.__class__.__name__}: {exc}"
                    self._failed[THAI_MODEL] = (time.time(), f"Thai model: {self.thai_error}")
                    raise
        return self.thai

    def _open(self, WhisperModel, path):
        """The model on the GPU when there is one and a test sentence runs on it (a GPU without CUDA's libraries can
        load a model and still fail on the first sentence), else on the CPU."""
        gpu_error = ""
        if cuda_ready():
            try:
                import numpy as np
                m = WhisperModel(str(path), device="cuda", compute_type="float16")
                list(m.transcribe(np.zeros(16000, np.float32), language="th", beam_size=1, vad_filter=False,
                                  without_timestamps=True)[0])
                self.device, self.gpu_error = "GPU", ""
                return m
            except Exception as exc:  # noqa: BLE001 - shown on the Assistant page; the CPU still works
                gpu_error = f"{exc.__class__.__name__}: {exc}"
        m = WhisperModel(str(path), device="cpu", compute_type="int8", cpu_threads=max(4, (os.cpu_count() or 8) // 2))
        self.device, self.gpu_error = "CPU", gpu_error      # (a model the CPU can't load either is no GPU problem)
        return m

    def speech_seconds(self, audio, threshold=0.5):
        """How much of the sound is speech (faster-whisper's Silero VAD, a few ms) - None when it can't tell.
        threshold: lower finds softer, shorter speech (a quick "ใช่" while the robot waits for an answer)."""
        try:
            from faster_whisper.vad import VadOptions, get_speech_timestamps
            return sum(t["end"] - t["start"] for t in get_speech_timestamps(audio, VadOptions(threshold=threshold))) / 16000
        except Exception:  # noqa: BLE001 - unknown: transcribe anyway
            return None

    def transcribe_command(self, audio):
        """Voice commands: one greedy pass of the Thai model (Typhoon; OpenAI's without it), no hint, no language check.
        On 1-2 s answers the language check took Thai for English ("ใช่ครับ" -> "Take a look.", "ถูกต้องครับ" -> "Do,
        Don, Crap.") and doubled the time: 3 s instead of 6-7 s on this PC's CPU (2026-12-16). English comes out as
        English or spelt in Thai ("Yes" -> "ยัส"), which voicecmd's word lists know. A hint could put words in an
        answer nobody said. -> (text, seconds, {"logprob": mean, "no_speech": max} of the segments)."""
        t = time.time()
        model = None
        if self.thai_ready():
            try:
                model, name = self._load_thai(), THAI_MODEL
            except Exception as exc:  # noqa: BLE001 - OpenAI's model does Thai too
                self.error = f"Thai model: {exc.__class__.__name__}: {exc}"
        if model is None:
            model, name = self._load(), MODEL_NAME
        segments, _ = model.transcribe(audio, language="th", beam_size=1, vad_filter=False, without_timestamps=True,
                                       condition_on_previous_text=False)
        segs = list(segments)
        self.last_language, self.last_model = "th", name
        q = {"logprob": round(sum(x.avg_logprob for x in segs) / len(segs), 2) if segs else None,
             "no_speech": round(max(x.no_speech_prob for x in segs), 2) if segs else None}
        return "".join(x.text for x in segs).strip(), round(time.time() - t, 2), q

    def transcribe(self, audio, prompt="", hints=None):
        """audio: mono float32 samples at 16 kHz -> (text, seconds it took); silence gives "". hints {language: hint}
        (assistant.stt_hints): OpenAI's model picks the language among them first, then Thai goes to Typhoon's model
        (when it is there) and English to OpenAI's, with that language's hint. The pick and the model are kept in
        last_language / last_model. Without hints: Thai, with `prompt`."""
        t = time.time()
        model = self._load()
        lang = "th"
        if hints:
            try:
                _, _, probs = model.detect_language(audio, vad_filter=True)
                lang = pick_language(probs, tuple(hints))
            except Exception:  # noqa: BLE001 - no speech to tell from: Thai, the usual
                lang = "th" if "th" in hints else next(iter(hints))
            prompt = hints[lang]
        use, name = model, MODEL_NAME
        if lang == "th" and self.thai_ready():
            try:
                use, name = self._load_thai(), THAI_MODEL
            except Exception as exc:  # noqa: BLE001 - OpenAI's model does Thai too
                self.error = f"Thai model: {exc.__class__.__name__}: {exc}"
        self.last_language, self.last_model = lang, name
        segments, _ = use.transcribe(audio, language=lang, beam_size=5, vad_filter=True,
                                     condition_on_previous_text=False, initial_prompt=prompt or None)
        return "".join(s.text for s in segments).strip(), round(time.time() - t, 2)
