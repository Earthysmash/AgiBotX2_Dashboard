"""Offline test of voice commands and trip speech (x2console/voicecmd.py): utterances cut from AgiBot's conversation
sound, the confirm-then-guide conversation, the robot's own voice, and the trip lines. Nothing talks to a robot.
Run: .venv\\Scripts\\python.exe tests\\test_voicecmd.py"""
import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from x2console import voicecmd as vc  # noqa: E402
from x2console.assistant import DEFAULT_REPLIES  # noqa: E402

RESULTS = []


def check(name, cond, extra=""):
    RESULTS.append(bool(cond))
    print(("PASS " if cond else "FAIL ") + name + (f"  {extra}" if extra and not cond else ""))


# ---------------------------------------------------- yes / no / a question back
for text, want in (("ใช่ครับ", "yes"), ("ใช่", "yes"), ("ครับ", "yes"), ("ค่ะ", "yes"), ("ได้ครับ", "yes"), ("ครับผม", "yes"),
                   ("โอเค", "yes"), ("ถูกต้องครับ", "yes"), ("ไปเลยครับ", "yes"), ("Yes please", "yes"), ("okay", "yes"),
                   ("ไม่ใช่ครับ", "no"), ("ไม่", "no"), ("ไม่เป็นไรครับ", "no"), ("No thanks", "no"), ("ยกเลิก", "no"),
                   ("ห้องไหนนะครับ", "ask"), ("อะไรนะคะ", "ask"), ("คะ", "ask"), ("Where?", "ask"), ("ใช่ไหม", "ask"),
                   ("สวัสดีครับวันนี้อากาศดี", None), ("ห้องน้ำชาย", None),
                   # English answers as the Thai model writes them, and more ways to say it (2026-12-16)
                   ("ยัส", "yes"), ("เยส", "yes"), ("โอเค", "yes"), ("Of course", "yes"), ("Go ahead", "yes"), ("แน่นอนครับ", "yes"),
                   ("ใช่แล้ว", "yes"), ("对", "yes"), ("เน่า", "no"), ("โน", "no"), ("ไม่เอาครับ", "no"), ("หยุด", "no"), ("不是", "no"),
                   ("ขอบคุณครับ", None)):
    check(f"answer '{text}' -> {want}", vc.answer_of(text) == want, str(vc.answer_of(text)))

# ---------------------------------------------------- the conversation
ROOMS = {"Reception": ["Reception", "รีเซปชั่น", "รีเซฟชั่น"], "Winter": ["Winter", "วินเทอร์"], "Rest": ["Rest", "เรสต์"]}
d = vc.Dialog()
r = d.hear("หลิงชีหลิงชี พาไปห้องวินเธอหน่อยครับ", ROOMS, 100.0)
check("a room heard: the robot asks to confirm it", r.get("say") == "confirm" and r.get("room") == "Winter" and d.state == "confirming", str(r))
d.spoke("คุณจะไปห้อง Winter ใช่ไหมครับ", 100.5)
r = d.hear("คุณจะไปห้อง Winter ใช่ไหมครับ", ROOMS, 103.0)
check("the robot's own question coming back is not an answer", "own voice" in r["action"] and d.state == "confirming" and not r.get("go"), str(r))
r = d.hear("ใช่ครับ", ROOMS, 104.0)
check("'yes': the go line and the trip", r.get("say") == "go" and r.get("go") and r.get("room") == "Winter" and d.state == "idle", str(r))

d = vc.Dialog()
d.hear("พาไปห้อง Winter หน่อย", ROOMS, 200.0)
r = d.hear("ห้อง Winter อยู่ไหนครับ", ROOMS, 202.0)
check("a question back is never a yes, even naming the room: ignored, still waiting", not r.get("say") and not r.get("go")
      and d.state == "confirming", str(r))
for noise in ("อะไรนะ", "Thank you very much.", "ขอบคุณครับ", "Winter"):
    r = d.hear(noise, ROOMS, 204.0)
check("after asking, only commands count: chat, noise and the same room again are ignored", not r.get("say") and d.state == "confirming", str(r))
r = d.hear("ใช่ครับ", ROOMS, 206.0)
check("...and the yes after them still goes", r.get("go") and r.get("room") == "Winter", str(r))

d = vc.Dialog()
d.hear("พาไปห้อง Winter หน่อย", ROOMS, 300.0)
r = d.hear("ไม่ใช่ครับ", ROOMS, 302.0)
check("'no': asks for the room again", r.get("say") == "unknown" and d.state == "idle" and not r.get("go"), str(r))
d.hear("พาไปห้อง Winter หน่อย", ROOMS, 310.0)
r = d.hear("ไม่ใช่ ห้องรีเซปชั่นครับ", ROOMS, 312.0)
check("another room in the answer: asks to confirm that one", r.get("say") == "confirm" and r.get("room") == "Reception" and d.room == "Reception", str(r))
r = d.hear("Reception ครับ", ROOMS, 314.0)
check("the same room said again isn't a yes (only yes words are)", not r.get("go") and d.state == "confirming", str(r))
r = d.hear("ยัส", ROOMS, 315.0)
check("'Yes' as the Thai model writes it ('ยัส'): go", r.get("go") and r.get("room") == "Reception", str(r))

d = vc.Dialog()
d.hear("พาไปห้อง Rest หน่อย", ROOMS, 400.0)
r = d.hear("ใช่ครับ", ROOMS, 435.0, said_at=416.0)
check("a yes said in time counts even when speech-to-text was slow to deliver it", r.get("go") and r.get("room") == "Rest", str(r))
d.hear("พาไปห้อง Rest หน่อย", ROOMS, 500.0)
r = d.hear("ใช่ครับ", ROOMS, 523.0, said_at=521.0)
check("a yes said after the 20 s wait starts nothing", not r.get("go") and d.state == "idle", str(r))
d.hear("พาไปห้อง Rest หน่อย", ROOMS, 600.0)
d.tick(651.0)
check("...and with no answer at all it stops waiting", d.state == "idle")

d = vc.Dialog()
for noise, want in (("I love you, I love you, I love you.", True), ("No, no, no, no. No, no, no.", True),
                    ("Take me now, take me now, take me now.", True), ("Lingxi, Lingxi.", False), ("ใช่ครับ", False),
                    ("พาไปห้อง Winter หน่อยครับ", False)):
    check(f"said over and over (what Whisper makes of noise): '{noise}' -> {want}", vc.repeated(noise) == want)
r = d.hear("พาไปห้อง Winter หน่อย", ROOMS, 500.0, can_guide=False)
check("can't guide now: 'busy' instead of asking", r.get("say") == "busy" and d.state == "idle", str(r))
d.hear("พาไปห้อง Winter หน่อย", ROOMS, 510.0)
r = d.hear("ใช่ครับ", ROOMS, 512.0, can_guide=False)
check("...also when it became busy before the yes", r.get("say") == "busy" and not r.get("go"), str(r))

d = vc.Dialog()
check("asked to be taken to a room the map hasn't got: asks for the room", d.hear("อยากไปห้องน้ำครับ", ROOMS, 600.0).get("say") == "unknown")
check("several rooms in one sentence: asks again", d.hear("พาไปห้อง Rest, Winter, Reception", ROOMS, 601.0).get("say") == "unknown")
r = d.hear("Where is Bangkok?", ROOMS, 602.0)
check("small talk is left to the robot's own assistant", not r.get("say") and d.state == "idle", str(r))
r = d.hear("Lingxi Lingxi, could you bring me to Reception?", ROOMS, 610.0)
r2 = d.hear("Yes", ROOMS, 613.0)
check("English: confirm, then yes", r.get("say") == "confirm" and r.get("room") == "Reception" and r2.get("go"), f"{r} {r2}")


# ---------------------------------------------------- wired to the world (stand-ins)
class World:
    def __init__(self, texts, problem=""):
        self.texts, self.said, self.guided, self.heard, self.why, self.fail = list(texts), [], [], [], problem, False

    async def transcribe(self, audio, expecting):
        self.heard.append(expecting)
        return self.texts.pop(0), 0.1

    async def say(self, line):
        self.said.append(line)

    async def guide(self, room):
        if self.fail:
            raise RuntimeError("A trip is already running - stop it first")
        self.guided.append(room)


def agent(w):
    reply = lambda k, room="": DEFAULT_REPLIES[k].replace("{room}", room)
    return vc.VoiceAgent(w.transcribe, w.say, lambda: w.why, w.guide, lambda: ROOMS, reply)


async def conversation():
    w = World(["พาไปห้องวินเทอร์หน่อยครับ", "ใช่ครับ"])
    a = agent(w)
    await a.handle((bytes(16000), 0.0, 1.0))
    asked = list(w.said)
    early = await a.handle((bytes(16000), 1.0, a.speaking_until - 0.5))        # ended while the robot was talking
    await a.handle((bytes(16000), 9.0, a.speaking_until + 2.0))
    return w, asked, early


w, asked, early = asyncio.run(conversation())
check("the robot asks 'คุณจะไปห้อง Winter ใช่ไหมครับ'", asked == ["คุณจะไปห้อง Winter ใช่ไหมครับ"], str(asked))
check("an utterance over before the robot stopped talking isn't even transcribed", early is None and w.heard == ["room", "answer"], str(w.heard))
check("after yes: 'เชิญตามผมมานะครับ', then the trip to Winter", w.said[-1] == "เชิญตามผมมานะครับ" and w.guided == ["Winter"], f"{w.said} {w.guided}")


async def refused():
    w = World(["พาไปห้อง Rest หน่อย", "ใช่"])
    w.fail = True
    a = agent(w)
    await a.handle((bytes(16000), 0.0, 1.0))
    await a.handle((bytes(16000), 9.0, a.speaking_until + 2.0))
    return w


w = asyncio.run(refused())
check("the trip refused at the last moment: the robot says it can't go", w.said[-1] == DEFAULT_REPLIES["busy"] and not w.guided, str(w.said))


async def skipped():
    w = World(["พาไปห้อง Rest หน่อย", "ใช่ครับ", "ใช่ครับ"])
    walking, speech, logs = [False], [1.0], []
    reply = lambda k, room="": DEFAULT_REPLIES[k].replace("{room}", room)
    a = vc.VoiceAgent(w.transcribe, w.say, lambda: w.why, w.guide, lambda: ROOMS, reply, lambda *x: logs.append(x[3]["action"]),
                      walking=lambda: walking[0], speech=lambda audio: speech[0])
    speech[0] = 0.1
    await a.handle((bytes(16000), 0.0, 1.0))                     # a click: not even transcribed
    speech[0] = 1.0
    walking[0] = True
    await a.handle((bytes(16000), 2.0, 3.0))                     # the robot is walking a trip
    walking[0] = False
    heard_before = len(w.heard)

    async def noisy(audio, expecting):                          # what Whisper says for footsteps, unsure of it
        return "ใช่ครับ", 0.1, {"logprob": -1.4, "no_speech": 0.2}
    a.transcribe = noisy
    await a.handle((bytes(16000), 4.0, 5.0))
    return w, a, heard_before, logs


w, a, heard_before, logs = asyncio.run(skipped())
check("no speech in it, or the robot walking: not transcribed at all", heard_before == 0 and a.skipped["no speech"] == 1
      and a.skipped["walking"] == 1, str(a.skipped))
check("text the speech-to-text was unsure of is noise: counted, not kept, nothing said or done", a.skipped["noise"] == 1
      and not w.said and not w.guided and logs == [], f"{a.skipped} {w.said} {logs}")

# ---------------------------------------------------- reception on the robot's own mics (no wake word)
import numpy as np  # noqa: E402
rng = np.random.default_rng(3)


def capture(seconds, voice_db=None, speaker_db=None):
    """AudioCapture pieces (6 channels: 4 mics + 2 speaker references) of fan noise, maybe a voice, maybe the robot's
    own speaker playing (heard by the mics too)."""
    n = int(seconds * 16000)
    t_ = np.arange(n) / 16000
    a = np.zeros((n, 6), np.float32)
    a[:, :4] = rng.standard_normal((n, 4)) * 10 ** (-70 / 20)
    if voice_db is not None:
        v = sum(np.sin(2 * np.pi * 160 * h * t_) / h for h in range(1, 8)) * (0.6 + 0.4 * np.sin(2 * np.pi * 4 * t_))
        a[:, :4] += (v / np.sqrt(np.mean(v ** 2)) * 10 ** (voice_db / 20))[:, None]
    if speaker_db is not None:
        sp = np.sin(2 * np.pi * 220 * t_) * np.sqrt(2) * 10 ** (speaker_db / 20)
        a[:, 4:] = sp[:, None]
        a[:, :4] += sp[:, None] * 0.5
    pcm = (np.clip(a, -1, 1) * 32767).astype("<i2")
    return [pcm[i:i + 480].tobytes() for i in range(0, n - 479, 480)]


def run_ear(pieces, ear=None, t=0.0):
    ear, got = ear or vc.MicEar(), []
    for k, p in enumerate(pieces):
        got += ear.feed(t + k * 0.03, p)
    return ear, got


ear, got = run_ear(capture(2.0) + capture(1.2, voice_db=-25) + capture(1.5))
check("robot mics: a visitor's voice over the fan is cut out as one utterance, with a little before it",
      len(got) == 1 and 1.3 <= len(got[0][0]) / 16000 <= 1.9 and got[0][0].shape[1] == 4 and 1.6 <= got[0][1] <= 2.0,
      str([(len(g[0]) / 16000, round(g[1], 2), round(g[2], 2)) for g in got]))
ear, got = run_ear(capture(2.0) + capture(1.5, voice_db=-25, speaker_db=-30) + capture(1.5))
check("...but not the robot's own speaker (its reference channels say it's playing)", got == [], str(len(got)))
ear, got = run_ear(capture(1.0) + capture(12.0, voice_db=-25) + capture(1.0))
check("...and a monologue is cut at 10 s", len(got) >= 1 and abs(len(got[0][0]) / 16000 - 10.0) < 0.5, str([len(g[0]) / 16000 for g in got]))

d = vc.Dialog(trigger="intent")
ROOMS4 = {"Door": ["Door", "ประตู", "ดอร์"], "Charge2": ["Charge2", "ชาร์จ"]}
for said, want in (("พาไปห้อง Door หน่อยครับ", "confirm"), ("ห้องประตูอยู่ไหนครับ", "confirm"), ("Where is the Door room?", "confirm"),
                   ("ชาร์จครับ", "confirm"), ("วันนี้อากาศดีนะ", None), ("เดี๋ยวผมไปที่ประตูทางออกก่อนนะ เพื่อนรออยู่ข้างนอก", None),
                   ("พาไปกินข้าวหน่อย", None), ("อยากไปห้องน้ำครับ", "unknown")):
    d = vc.Dialog(trigger="intent")
    r = d.hear(said, ROOMS4, 1000.0)
    check(f"reception (anyone nearby is heard): only a request counts - '{said}' -> {want}", r.get("say") == want, str(r))


async def agibot_turn():
    w = World(["หลิงชีหลิงชี", "พาไปห้อง Door หน่อย", "พาไปห้อง Door หน่อย", "พาไปห้อง Door หน่อย"])
    reply = lambda k, room="": DEFAULT_REPLIES[k].replace("{room}", room)
    busy = [(30.0, 32.0)]                                        # AgiBot's own audio: someone talking with it
    a = vc.VoiceAgent(w.transcribe, w.say, lambda: "", w.guide, lambda: ROOMS4, reply, trigger="intent",
                      agibot=lambda t0, t1: any(s - 1 <= t1 and t0 <= e + 1 for s, e in busy))
    chans = rng.standard_normal((16000, 4)).astype(np.float32) * 0.1
    await a.handle((chans, 10.0, 11.0))                          # "lingxi lingxi"
    await a.handle((chans, 12.0, 13.0))                          # right after it: AgiBot's conversation
    heard_then = list(w.heard)
    await a.handle((chans, 30.5, 31.5))                          # AgiBot heard it too
    await a.handle((chans, 50.0, 51.0))                          # later, no AgiBot: reception
    return w, a, heard_then


w, a, heard_then = asyncio.run(agibot_turn())
check("'lingxi lingxi' hands the next seconds to AgiBot's assistant: not even transcribed", heard_then == ["room"]
      and a.skipped["AgiBot's conversation"] >= 2, f"{heard_then} {a.skipped}")
async def chatter():
    w = World(["วันนี้อากาศดีนะ เดี๋ยวไปกินข้าวกัน"])
    logs = []
    reply = lambda k, room="": DEFAULT_REPLIES[k].replace("{room}", room)
    a = vc.VoiceAgent(w.transcribe, w.say, lambda: "", w.guide, lambda: ROOMS4, reply, lambda *x: logs.append(x), trigger="intent")
    await a.handle((rng.standard_normal((16000, 4)).astype(np.float32) * 0.1, 5.0, 6.0))
    return w, a, logs


w2, a2, logs2 = asyncio.run(chatter())
check("people chatting near the robot: counted, but their words aren't kept in the transcript", logs2 == [] and not w2.said
      and a2.skipped["not for reception"] == 1, f"{logs2} {a2.skipped}")
check("...anything AgiBot heard too is left to it; later, a request without the wake word is reception's",
      w.said == ["คุณจะไปห้อง Door ใช่ไหมครับ"] and a.skipped["AgiBot's conversation"] == 3, f"{w.said} {a.skipped}")

# ---------------------------------------------------- trip speech
ts = vc.TripSpeech()
job = {"started": 1.0, "name": "Winter", "stops": [{"name": "Winter"}], "stop_i": 0, "state": "planning", "ended": None, "reached": -1}
check("a trip sets off: the go line", ts.update(job, 1.2) == [("go", "Winter")] and ts.update(job, 1.7) == [])
job["state"] = "running"
check("a long leg: 'on the way' once", ts.update(job, 22.0) == [("during", "Winter")] and ts.update(job, 40.0) == [])
job.update(reached=0, state="done", ended=45.0)
check("arrived: the arrive line, and nothing after", ts.update(job, 45.2) == [("arrive", "Winter")] and ts.update(job, 46.0) == [])
check("a trip that had ended before it was seen says nothing", vc.TripSpeech().update(dict(job, started=2.0), 50.0) == [])
check("a trip the voice command started: its go line was already said", vc.TripSpeech().update(dict(job, started=3.0, ended=None,
      state="planning", reached=-1, by_voice=True), 51.0) == [])
tour = {"started": 4.0, "name": "Tour", "stops": [{"name": "Reception"}, {"name": "Rest"}], "stop_i": 0, "state": "running",
        "ended": None, "reached": -1}
ts = vc.TripSpeech()
ts.update(tour, 60.0)
tour.update(reached=0, stop_i=1, state="dwell")
first = ts.update(tour, 70.0)
tour.update(reached=1, state="done", ended=90.0)
check("a tour: arrive at each stop", first == [("arrive", "Reception")] and ts.update(tour, 90.2) == [("arrive", "Rest")], str(first))
ts = vc.TripSpeech()
ts.update(dict(job, started=5.0, ended=None, state="running", reached=-1), 100.0)
check("a trip that fails: 'busy'", ts.update(dict(job, started=5.0, ended=101.0, state="failed", reached=-1), 101.0) == [("busy", "")])

print(f"\n{sum(RESULTS)}/{len(RESULTS)} passed")
sys.exit(0 if all(RESULTS) else 1)
