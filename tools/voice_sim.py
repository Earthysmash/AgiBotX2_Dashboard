"""PC-only test of the robot-microphone clean-up (x2console/voicefx.py) - no robot is used.

A test sentence from Windows' built-in English voice is made to sound like the X2's microphones as measured on
2026-12-14: 4 mics a few samples apart, the voice's highs 10-15 dB down ("like underwater"), fan rumble, and 30 ms
pieces sent one or two at a time with the bridge keeping only the newer of two (about 15 % lost). Then Whisper - the
console's speech-to-text model, in English here - says what it heard in four versions:

  1 BEFORE       one mic, ~15 % of the pieces lost, joined as they came (how the console worked before)
  2 PC clean-up  the same lost sound, but gaps patched + 4 mics + noise cut + highs lifted (what the console does now)
  3 bridge fix   nothing lost (bridge started with min_qos_depth:=10), one mic as it is
  4 both         nothing lost + the PC clean-up

Each trial uses a different noise and loss pattern. The versions of trial 1 are saved in data/voice/sim/.
--lang th: Thai reception requests in Windows' Thai voice (Microsoft Pattara, via tools/thai_tts.ps1), said the way
visitors talk to reception now (no wake word), heard by the console's own speech-to-text with the console's hint
(assistant.stt_hint) and judged by the room the console would pick from what was heard (assistant.match).
--model DIR: another faster-whisper model folder for the Thai tests (e.g. data/asr/faster-whisper-typhoon-turbo),
run with the console's own speech-to-text settings.
Run from the project folder, with the console's Python:
  .venv\\Scripts\\python.exe -u tools\\voice_sim.py [--lang th] [--trials 8] [--model DIR]
"""
import argparse
import hashlib
import subprocess
import sys
import time
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from x2console import voicefx as fx  # noqa: E402
from x2console.assistant import match, stt_hint  # noqa: E402
from x2console.bridge import mic_audio  # noqa: E402

SR, N = 16000, 480
TEXT = "Hello robot, please take me to meeting room A."
MODEL = ROOT / "data" / "asr" / "faster-whisper-large-v3-turbo"
OUT = ROOT / "data" / "voice" / "sim"
VERSIONS = (("1 BEFORE", "before"), ("2 PC clean-up", "pc_cleanup"), ("3 bridge fix", "bridge_fix"), ("4 both", "both"))
# Thai: what a visitor says, and the room the console should pick. No wake word: reception listens without one (a
# sentence starting with "หลิงชีหลิงชี" is for AgiBot's own assistant, and the console stays out of that conversation)
TH = (("พาไปห้องวินเทอร์หน่อยครับ", "Winter"),
      ("ช่วยพาไปห้องรีเซฟชั่นหน่อยครับ", "Reception"),
      ("ขอไปห้องเรสต์หน่อยได้ไหมครับ", "Rest"),
      ("ห้องวินเทอร์ไปทางไหนครับ", "Winter"))
ROOMS_TH = {"Reception": ["รีเซฟชั่น"], "Winter": ["วินเทอร์"], "Rest": ["เรสต์"]}    # Thai phrases added on the Assistant page
ROOMS_NOW = {"Reception": ["Reception"], "Winter": ["Winter"], "Rest": ["Rest"]}   # the phrases set today (2026-12-14)
PROMPT_TH = stt_hint(["Reception", "Winter", "Rest"])                    # what the console tells Whisper
# --prompts: hints for Whisper about which words may come (the console gives one); the last sentence is extra
PROMPTS = (("P0 old (before 12-15)", "หลิงชีหลิงชี พาไปห้อง Reception, Winter, Rest"),
           ("P1 rooms reversed (now)", "หลิงชีหลิงชี พาไปห้อง Rest, Winter, Reception"),
           ("P2 a list", "หลิงชีหลิงชี ห้องที่มี: Reception, Winter, Rest"),
           ("P3 old + Thai spellings", "หลิงชีหลิงชี พาไปห้อง Reception (รีเซฟชั่น), Winter (วินเทอร์), Rest (เรสต์)"),
           ("P4 list + Thai spellings", "หลิงชีหลิงชี ห้องที่มี: Reception รีเซฟชั่น, Winter วินเทอร์, Rest เรสต์"),
           ("P5 wake word only", "หลิงชีหลิงชี"),
           ("P6 each room after พาไปห้อง", "หลิงชีหลิงชี พาไปห้อง Rest, พาไปห้อง Winter, พาไปห้อง Reception"),
           ("P7 = P6, Reception first", "หลิงชีหลิงชี พาไปห้อง Reception, พาไปห้อง Winter, พาไปห้อง Rest"),
           ("P8 Reception in the middle", "หลิงชีหลิงชี พาไปห้อง Winter, Reception, Rest"))
TH_MORE = (("พาไปห้องเรสต์หน่อยครับ", "Rest"),)
# --recipes: ways to clean the 4 mics up, compared with nothing lost on the way (the bridge fix applied)
RECIPES = (("a 1 mic as is", lambda m, k: fx.normalize(m[:, k])),
           ("b 4 mics", lambda m, k: fx.normalize(fx.mix_mics(m))),
           ("c 4 mics + highs", lambda m, k: fx.normalize(fx.enhance(fx.mix_mics(m), low_cut=60.0, over=0.0, floor=1.0))),
           ("e the console now", lambda m, k: fx.clean(m)),
           ("f 1 mic + highs", lambda m, k: fx.normalize(fx.enhance(m[:, k], low_cut=60.0, over=0.0, floor=1.0))))


def make_voice(path):
    """Windows' built-in voice (System.Speech) says TEXT into a 16 kHz mono WAV."""
    ps = ("Add-Type -AssemblyName System.Speech; $s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
          "$f = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo(16000, "
          "[System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen, [System.Speech.AudioFormat.AudioChannel]::Mono); "
          f"$s.SetOutputToWaveFile('{path}', $f); $s.Speak('{TEXT}'); $s.Dispose()")
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], check=True)


def console_asr(model_dir=None):
    """The console's speech-to-text (x2console/asr.py, same settings), optionally with another model folder."""
    from x2console.asr import Asr
    if not model_dir:
        return Asr(ROOT / "data" / "asr")

    class OtherModel(Asr):
        def model_dir(self):
            return Path(model_dir).resolve()
    return OtherModel(Path(model_dir).resolve().parent)


def make_voice_th(path, text):
    """Windows' Thai voice (OneCore, Microsoft Pattara) says text into a WAV."""
    txt = path.with_suffix(".txt")
    txt.write_text(text, encoding="utf-8")
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
                    str(ROOT / "tools" / "thai_tts.ps1"), str(txt), str(path)], check=True)
    txt.unlink()


def th_wav(text):
    """Where the Thai test voice of this sentence is kept: named by its text, so a changed sentence gets a new one."""
    return OUT / f"th_{hashlib.sha1(text.encode('utf-8')).hexdigest()[:10]}.wav"


def thai_voices(sentences):
    """The Thai test voices of these (text, room) sentences, made with Windows' Thai voice the first time."""
    OUT.mkdir(parents=True, exist_ok=True)
    voices = []
    for i, (text, _) in enumerate(sentences):
        wav = th_wav(text)
        if not wav.exists():
            print(f"making Thai test voice {i + 1}/{len(sentences)}...", flush=True)
            make_voice_th(wav, text)
        voices.append(read_wav(wav))
    return voices


def room_of(heard, rooms):
    """The room the console would pick from what was heard (assistant.match), or None."""
    return (match(heard, rooms) or {}).get("room")


def read_wav(path):
    w = wave.open(str(path))
    x = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32) / 32768
    return fx.resample(x.reshape(-1, w.getnchannels()).mean(axis=1), w.getframerate())


def write_wav(path, x):
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())


def iir1(x, fc):
    """First-order low-pass at fc Hz."""
    a = np.exp(-2 * np.pi * fc / SR)
    h = (1 - a) * a ** np.arange(int(np.log(1e-6) / np.log(a)))
    return np.convolve(x, h)[: len(x)].astype(np.float32)


def robot_mics(speech, seed, lead=1.0, total=6.0):
    """Speech -> 6 channels as the X2 captures them: 4 mics (a few samples apart, highs pushed down by a 700 Hz
    low-pass, shared fan rumble + each mic's own noise) and 2 silent speaker references."""
    rng = np.random.default_rng(seed)
    speech = speech / (np.sqrt(np.mean(speech[np.abs(speech) > 0.01] ** 2)) + 1e-9) * 10 ** (-26 / 20)
    n = int(total * SR)
    x = np.zeros(n, np.float32)
    x[int(lead * SR):int(lead * SR) + len(speech)] = speech[: n - int(lead * SR)]
    fan = iir1(rng.standard_normal(n).astype(np.float32), 250)
    fan *= 10 ** (-50 / 20) / np.sqrt(np.mean(fan ** 2))
    ch = np.zeros((n, 6), np.float32)
    for m, (d, g) in enumerate(zip((0, 3, -2, 5), (1.0, 0.9, 0.8, 1.1))):
        own = iir1(rng.standard_normal(n).astype(np.float32), 250)
        own *= 10 ** (-55 / 20) / np.sqrt(np.mean(own ** 2))
        ch[:, m] = g * iir1(np.roll(x, d), 700) + fan + own + rng.standard_normal(n).astype(np.float32) * 10 ** (-70 / 20)
    ch[:, 4:] = rng.standard_normal((n, 2)).astype(np.float32) * 10 ** (-90 / 20)
    return ch


def robot_pieces(ch, seed, lossy=True, base=1000.0):
    """30 ms pieces with the robot's stamps: one or two per stamp. lossy: the bridge keeps only the newer of two."""
    rng = np.random.default_rng(seed + 99)
    pcm = (np.clip(ch, -1, 1) * 32767).astype("<i2")
    out, k, st, total = [], 0, base, len(pcm) // N
    while k < total:
        pair = rng.random() < 0.55 and k + 1 < total
        group = [k, k + 1] if pair else [k]
        if lossy and pair and rng.random() < 0.45:
            group = group[1:]
        out += [(0.0, st, pcm[g * N:(g + 1) * N].tobytes()) for g in group]
        k += 2 if pair else 1
        st += 0.06 if pair else 0.03
    return out


def words(s):
    return "".join(c.lower() if c.isalnum() or c.isspace() else " " for c in s).split()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--trials", type=int, default=8)
    ap.add_argument("--lang", choices=("en", "th"), default="en")
    ap.add_argument("--recipes", action="store_true", help="compare clean-up recipes, nothing lost on the way")
    ap.add_argument("--prompts", help="Thai: compare speech-to-text hints, e.g. 0,1,2 (default: all)", nargs="?", const="all")
    ap.add_argument("--model", help="Thai tests: another faster-whisper model folder")
    args = ap.parse_args()
    if args.model and not (Path(args.model) / "model.bin").exists():
        sys.exit(f"no faster-whisper model in {args.model}")
    if args.prompts:
        return prompts_th(args.prompts, args.model)
    if args.recipes:
        return recipes(args.lang)
    if args.lang == "th":
        return main_th(args.trials, args.model)
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    print("PC-only test of the robot-mic clean-up - no robot is used.")
    print(f'Test voice: Windows\' built-in English voice saying "{TEXT}"')
    print("Each trial: that voice made to sound like the X2's mics (highs down, fan noise, a different noise and loss")
    print("pattern each time), then Whisper says what it heard in 4 versions:")
    print("  1 BEFORE       one mic, ~15% of the sound lost on the way, joined as it came (the console before)")
    print("  2 PC clean-up  the same lost sound, gaps patched + 4 mics + noise cut + highs lifted (the console now)")
    print("  3 bridge fix   nothing lost (bridge with min_qos_depth:=10), one mic as it is")
    print("  4 both         nothing lost + the PC clean-up\n")
    OUT.mkdir(parents=True, exist_ok=True)
    voice_wav = OUT / "voice.wav"
    if not voice_wav.exists():
        print("making the test voice with Windows' speech...", flush=True)
        make_voice(voice_wav)
    speech = read_wav(voice_wav)
    print("loading Whisper large-v3-turbo on the CPU...", flush=True)
    from faster_whisper import WhisperModel
    model = WhisperModel(str(MODEL), device="cpu", compute_type="int8", cpu_threads=12)
    want = words(TEXT)
    wrong = {label: 0 for label, _ in VERSIONS}
    for t in range(args.trials):
        seed = 5 + t
        ch = robot_mics(speech, seed)
        audio = versions(ch, seed)
        s = audio.pop("_info")
        print(f"\ntrial {t + 1}/{args.trials}: {s['lost']} of {s['lost'] + s['received']} pieces lost on the way "
              f"({100 * s['lost'] / (s['lost'] + s['received']):.0f}%)", flush=True)
        for label, name in VERSIONS:
            x = audio[label]
            if t == 0:
                write_wav(OUT / f"{name}.wav", x)
            started = time.time()
            segs, _ = model.transcribe(x, language="en", beam_size=5, vad_filter=True, condition_on_previous_text=False)
            heard = "".join(seg.text for seg in segs).strip()
            ok = words(heard) == want
            wrong[label] += not ok
            print(f"  {label:14s} {'OK   ' if ok else 'WRONG'}  highs {fx.highs(x):4.1f}%  \"{heard}\"  ({time.time() - started:.1f} s)", flush=True)
    print(f"\nsentences heard wrong, of {args.trials}:")
    for label, _ in VERSIONS:
        print(f"  {label:14s} {wrong[label]}/{args.trials}")
    print(f"\nTrial 1's four versions, to listen to: {OUT}")


def versions(ch, seed):
    """The 4 versions the console could get from the same speech (+ "_info": lost / received pieces)."""
    s = mic_audio(robot_pieces(ch, seed), {"channels": 6, "mics": 4, "rate": SR})
    k = int(np.argmax((ch[:, :4] ** 2).mean(axis=0)))
    return {"1 BEFORE": fx.normalize(s["raw"]), "2 PC clean-up": fx.clean(s["mics"]),
            "3 bridge fix": fx.normalize(ch[:, k]), "4 both": fx.clean(ch[:, :4]), "_info": s}


def main_th(trials, model_dir=None):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    print("PC-only test of the robot-mic clean-up, in Thai - no robot is used.")
    print(f"Speech-to-text model: {Path(model_dir).name if model_dir else 'faster-whisper-large-v3-turbo (the console now)'}")
    print("Test voice: Windows' Thai voice (Microsoft Pattara). What the visitor says, and the room it should go to:")
    for text, room in TH:
        print(f"  \"{text}\"  -> {room}")
    print("Each trial: one of these made to sound like the X2's mics (highs down, fan noise, a different noise and loss")
    print("pattern each time), heard by the console's own speech-to-text with the console's hint")
    print(f"\"{PROMPT_TH}\", and judged by the room the console would pick from what it heard. Versions:")
    print("  0 original     the clean voice, no robot (how good can it be)")
    print("  1 BEFORE       one mic, ~15% of the sound lost on the way, joined as it came (the console before)")
    print("  2 PC clean-up  the same lost sound, gaps patched + 4 mics + noise cut + highs lifted (the console now)")
    print("  3 bridge fix   nothing lost (bridge with min_qos_depth:=10), one mic as it is")
    print("  4 both         nothing lost + the PC clean-up")
    print("Rooms are matched with Thai phrases (วินเทอร์ / รีเซฟชั่น / เรสต์) as if added on the Assistant page;")
    print("the last line also shows the result with today's phrases (the English names only).\n")
    voices = thai_voices(TH)
    print("loading the speech-to-text model on the CPU (the console's settings)...", flush=True)
    asr = console_asr(model_dir)
    labels = ("0 original",) + tuple(label for label, _ in VERSIONS)
    right = {label: 0 for label in labels}
    right_now = {label: 0 for label in labels}
    for t in range(trials):
        seed = 5 + t
        text, room = TH[t % len(TH)]
        speech = voices[t % len(TH)]
        ch = robot_mics(speech, seed, total=max(6.0, len(speech) / SR + 2.0))
        audio = versions(ch, seed)
        s = audio.pop("_info")
        audio = {"0 original": fx.normalize(speech), **audio}
        print(f"\ntrial {t + 1}/{trials}: \"{text}\" -> {room}   ({s['lost']} of {s['lost'] + s['received']} pieces lost on the way, "
              f"{100 * s['lost'] / (s['lost'] + s['received']):.0f}%)", flush=True)
        for label in labels:
            x = audio[label]
            if t == 0:
                write_wav(OUT / f"th_{label.split(' ', 1)[1].lower().replace(' ', '_').replace('-', '')}.wav", x)
            heard, took = asr.transcribe(x, PROMPT_TH)
            got = room_of(heard, ROOMS_TH)
            ok = got == room
            right[label] += ok
            right_now[label] += room_of(heard, ROOMS_NOW) == room
            why = "" if ok else f"  (room: {got or 'none'})"
            print(f"  {label:14s} {'OK   ' if ok else 'WRONG'}  highs {fx.highs(x):4.1f}%  \"{heard}\"  ({took:.1f} s){why}", flush=True)
    print(f"\nright rooms, of {trials}:")
    for label in labels:
        print(f"  {label:14s} {right[label]}/{trials}    with today's English-only phrases: {right_now[label]}/{trials}")
    print(f"\nTrial 1's versions, to listen to: {OUT} (th_*.wav)")


def prompts_th(which, model_dir=None):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    chosen = [PROMPTS[int(i)] for i in which.split(",")] if which != "all" else list(PROMPTS)
    sentences = TH + TH_MORE
    print("PC-only: which hint helps Whisper pick the right room? No robot is used.")
    print("Each sentence twice: the clean voice, and as the console now gets it (bridge fix + PC clean-up).")
    print("Judged by the room the console would pick from what was heard. Hints:")
    for name, text in chosen:
        print(f"  {name:26s} \"{text}\"")
    print()
    voices = thai_voices(sentences)
    asr = console_asr(model_dir)
    cases = []
    for (text, room), sp in zip(sentences, voices):
        ch = robot_mics(sp, 5, total=max(6.0, len(sp) / SR + 2.0))
        cases += [(text, room, "clean voice", fx.normalize(sp)), (text, room, "via the robot", fx.clean(ch[:, :4]))]
    right = {name: [0, 0] for name, _ in chosen}
    for name, hint in chosen:
        print(f"{name}: \"{hint}\"", flush=True)
        for text, room, how, x in cases:
            heard, took = asr.transcribe(x, hint)
            ok = room_of(heard, ROOMS_TH) == room
            ok_now = room_of(heard, ROOMS_NOW) == room
            right[name][0] += ok
            right[name][1] += ok_now
            print(f"  {room:9s} {how:13s} {'OK   ' if ok else 'WRONG'}  \"{heard}\"  ({took:.1f} s)", flush=True)
    print(f"\nright decisions, of {len(cases)} (with Thai phrases added | with today's English-only phrases):")
    for name, _ in chosen:
        print(f"  {name:26s} {right[name][0]:2d} | {right[name][1]:2d}")


def recipes(lang):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    print(f"PC-only: which clean-up recipe helps most ({'Thai' if lang == 'th' else 'English'})? No robot is used.")
    print("Nothing is lost on the way here (as with the bridge fix); the X2 mics' muffling and fan noise are simulated.")
    print("Each line: what the console's speech-to-text heard, judged " + (
        "by the room the console would pick from it." if lang == "th" else "right only if every word is."))
    for name, _ in RECIPES:
        print(f"  {name}")
    print("(\"highs\" = share of the voice in 1-4 kHz. c and f: no noise cut, the voice's lowest notes kept;")
    print(" e: noise cut, below 150 Hz cut. The 4 mics are lined up on the voice band, 300-4000 Hz.)\n")
    if lang == "th":
        from x2console.asr import Asr
        voices = thai_voices(TH)
        asr = Asr(ROOT / "data" / "asr")
        runs = [(i, seed) for seed in (5, 6, 7) for i in (0, 1, 3)]      # Winter, Reception, Winter (Rest never works)

        def judge(x, i):
            heard, took = asr.transcribe(x, PROMPT_TH)
            return room_of(heard, ROOMS_TH) == TH[i][1], heard, took
    else:
        from faster_whisper import WhisperModel
        voices = [read_wav(OUT / "voice.wav")]
        model = WhisperModel(str(MODEL), device="cpu", compute_type="int8", cpu_threads=12)
        runs = [(0, seed) for seed in range(5, 13)]

        def judge(x, i):
            started = time.time()
            segs, _ = model.transcribe(x, language="en", beam_size=5, vad_filter=True, condition_on_previous_text=False)
            heard = "".join(seg.text for seg in segs).strip()
            return words(heard) == words(TEXT), heard, time.time() - started
    right = {name: 0 for name, _ in RECIPES}
    for n, (i, seed) in enumerate(runs):
        sp = voices[i]
        ch = robot_mics(sp, seed, total=max(6.0, len(sp) / SR + 2.0))
        m = ch[:, :4]
        k = int(np.argmax((m ** 2).mean(axis=0)))
        print(f"trial {n + 1}/{len(runs)}: \"{TH[i][0] if lang == 'th' else TEXT}\"" + (f" -> {TH[i][1]}" if lang == "th" else ""), flush=True)
        for name, f in RECIPES:
            x = f(m, k)
            ok, heard, took = judge(x, i)
            right[name] += ok
            print(f"  {name:20s} {'OK   ' if ok else 'WRONG'}  highs {fx.highs(x):4.1f}%  \"{heard}\"  ({took:.1f} s)", flush=True)
    print(f"\nright, of {len(runs)}:")
    for name, _ in RECIPES:
        print(f"  {name:20s} {right[name]}/{len(runs)}")


if __name__ == "__main__":
    main()
