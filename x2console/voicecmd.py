"""Voice commands and trip speech (the Assistant page's switches), as logic the server feeds and runs.

Two ways to call the robot (2026-12-16, the user's design): "lingxi lingxi" wakes AgiBot's own assistant (its LLM) and
the console leaves that conversation alone; reception needs no wake word - a visitor just asks for a room ("พาไปห้อง
Door", "ห้อง Door อยู่ไหน", "take me to Door") and the console hears it on the robot's own microphones (MicEar). The
robot's assistant isn't listening then (not woken), so the two never talk over each other.

Voice commands: a visitor asks the robot for a room, the robot asks back, and on "yes" it says the go line and guides
them there. The robot's own assistant does the listening: after its wake word ("lingxi lingxi") it streams what the
visitor says on /agent/process_audio_output only after its own wake word - so reception listens on the robot's
microphones itself: MicEar cuts utterances out of them, this PC turns each into text (asr.py) and Dialog decides:

  idle        one room named (assistant.match)   -> ask "confirm" ("คุณจะไปห้อง {room} ใช่ไหมครับ") and wait
              asks to be taken somewhere, but no room fits or several do -> "unknown" (which room?)
              anything else                      -> nothing: the visitor is talking to the robot's assistant
  confirming  only commands count:
              yes (ใช่ / ถูกต้อง / โอเค / yes ...) -> "go" ("เชิญตามผมมานะครับ") and the trip
              no (ไม่ / ยกเลิก / no ...)          -> "unknown" (which room then?), idle
              another room named                 -> ask to confirm that one
              anything else (noise, chat, the robot assistant's own talk) -> ignored, still waiting
              nothing said within CONFIRM_S      -> idle
An answer counts by when it was SAID: speech-to-text takes seconds and noise queues ahead of it, and on the first robot
test (2026-12-16) a yes said in time was dropped because it came out of the queue after the wait had ended.
A question back is never a yes. The robot's own lines never count: an utterance that ends while the robot is still
talking (VoiceAgent), or sounds like what it just said, is dropped. Sound that isn't speech (Silero VAD), text that
sounds like noise to the speech-to-text (low confidence) or a phrase said three times over ("I love you, I love you, I
love you" - what Whisper makes of footsteps) is ignored. Nothing is transcribed while the robot walks a trip. When the
robot can't guide now (not ready, a trip running, read-only), it says "busy".

Trip speech: "go" when a trip sets off (unless the voice command just said it), "during" once on a long leg,
"arrive" at each stop, "busy" when a trip fails.
"""
import difflib
import re
import time

import numpy as np

from .assistant import heard_wake, match, norm, sound_key

VAD_BEGIN, VAD_SPEAKING, VAD_END = 1, 2, 3
RATE = 16000                 # AgiBot's conversation sound: 16 kHz mono S16LE
MIN_SPEECH_S = 0.25          # less speech than this in an utterance (Silero VAD): not worth transcribing
CONFIRM_S = 20.0             # the answer must START within this after the robot began asking (~4 s question + 15 s)
LATE_S = 30.0                # ...and may come out of speech-to-text this much later still
OWN_VOICE = 0.6              # this alike (0..1) to a line the robot said in the last OWN_WINDOW_S: its own voice
OWN_WINDOW_S = 30.0
NOISE_LOGPROB, NOISE_NO_SPEECH = -1.0, 0.6     # Whisper's own "this was silence" thresholds
DURING_S = 20.0              # a leg longer than this gets the "during" line, once
WAKE_QUIET_S = 10.0          # after "lingxi lingxi" the console stays out of it (AgiBot's own audio extends that)

# The answers, as speech-to-text writes them. Thai is compared spelt by sound (sound_key); English answers come out of
# the Thai model as English or spelt in Thai ("Yes" -> "ยัส", "Okay" -> "โอเค", "No" -> "เน่า", tested 2026-12-16).
_NO = ("ไม่", "ยกเลิก", "ผิด", "เปล่า", "หยุด", "โน", "เน่า", "不是", "不要", "不对", "不用", "取消")
_YES = ("ใช่", "ถูกต้อง", "ถูกแล้ว", "โอเค", "ตกลง", "ได้เลย", "ไปเลย", "เอาเลย", "แน่นอน", "ยืนยัน", "แม่นแล้ว",
        "เยส", "ยัส", "เย่ส", "是的", "对", "好的", "好啊", "可以", "没错", "行")    # not "ช่าย": by sound "ชาย" (ห้องน้ำชาย)
# polite words that end most Thai sentences: yes only when the answer is nothing else ("ครับ", "ได้ค่ะ", "เอาครับ")
_POLITE = ("ครับผม", "ครับ", "คับ", "ค่ะ", "ค่า", "จ้ะ", "จ้า", "ได้", "ผม", "เอา", "ถูก", "ไป", "เลย", "นะ")
_ASK = ("ไหน", "อะไร", "ไหม", "มั้ย", "มั๊ย", "หรือ", "เหรอ", "หรอ", "ยังไง", "ทำไม", "เท่าไร", "คะ", "什么", "哪")
_GUIDE = ("พาไป", "ไปห้อง", "ขอไป", "อยากไป", "ช่วยพา")
_WHERE = ("อยู่ไหน", "อยู่ที่ไหน", "ไปทางไหน", "ไปยังไง", "ไปอย่างไร")    # reception mode: nobody else answers these
_ROOM_WORDS = ("ห้อง", "room")
NO_EN = {"no", "nope", "nah", "not", "cancel", "wrong", "dont", "don't", "never", "stop", "negative", "incorrect"}
YES_EN = {"yes", "yeah", "yep", "yup", "yea", "ok", "okay", "sure", "correct", "right", "exactly", "absolutely",
          "affirmative", "certainly", "definitely", "indeed", "alright"}
YES_EN_PHRASES = ("of course", "go ahead", "let's go", "lets go")
POLITE_EN = {"please", "go", "lets", "let's", "thanks", "thank", "you", "sir", "madam", "now"}
ASK_EN = {"what", "which", "where", "why", "how", "who"}
GUIDE_EN = ("take me", "bring me", "guide me", "lead me")
WHERE_EN = ("where is", "where's", "how do i get", "the way to", "how to get")
_NO_K, _YES_K = [sound_key(w) for w in _NO], [sound_key(w) for w in _YES]
_POLITE_N = sorted((norm(w) for w in _POLITE), key=len, reverse=True)


def _words(text):
    return re.findall(r"[a-z']+", str(text or "").lower())


def answer_of(text):
    """An answer to the robot's question: "no", "ask" (a question back), "yes", or None (not an answer). "คะ" without
    a tone mark is the question particle and "ค่ะ" is yes - so the polite words are compared with their tone marks."""
    t, k, w = norm(text), sound_key(text), set(_words(text))
    low = " ".join(_words(text))
    if any(n in k for n in _NO_K) or w & NO_EN:
        return "no"
    if "?" in str(text) or any(norm(a) in t for a in _ASK) or w & ASK_EN:
        return "ask"
    if any(y in k for y in _YES_K) or w & YES_EN or any(p in low for p in YES_EN_PHRASES):
        return "yes"
    rest = re.sub(r"[a-z0-9']+", "", t)
    for p in _POLITE_N:
        rest = rest.replace(p, "")
    if t and not rest and w <= POLITE_EN | YES_EN:
        return "yes"
    return None


def asks_to_go(text, where=False):
    """Does the sentence ask to be taken somewhere? where: "ห้อง X อยู่ไหน" / "where is X" count too."""
    t, low = norm(text), " ".join(_words(text))
    if any(norm(g) in t for g in _GUIDE) or any(g in low for g in GUIDE_EN):
        return True
    return where and (any(norm(g) in t for g in _WHERE) or any(g in low for g in WHERE_EN))


def about_a_room(text):
    t = norm(text)
    return any(norm(w) in t for w in _ROOM_WORDS)


def mostly_room(text, m):
    """The room said almost on its own ("ห้อง Door ครับ", "Door please"): what is left without the matched phrase,
    the word room and polite words is short."""
    if not m or not m.get("phrase"):
        return False
    rest = norm(text).replace(norm(m["phrase"]), "", 1)
    for w in (*_ROOM_WORDS, *_POLITE_N, "please", "thanks", "thank", "you"):
        rest = rest.replace(norm(w), "")
    return len(rest) <= 4


def repeated(text, times=3):
    """A phrase of 1-3 words said `times` times or more in a row and making up most of the text: what Whisper writes
    for noise ("I love you, I love you, I love you", "No, no, no, no")."""
    toks = re.findall(r"[a-z']+|[฀-๿]+|[^\W\d_]", str(text or "").lower())
    for size in (1, 2, 3):
        for i in range(len(toks) - size * times + 1):
            unit, n = toks[i:i + size], 1
            while toks[i + n * size:i + (n + 1) * size] == unit:
                n += 1
            if n >= times and n * size >= 0.7 * len(toks):
                return True
    return False


def speech_s(line):
    """About how long the robot takes to say a line (Thai TTS, ~10 characters a second)."""
    return 0.5 + 0.1 * len(str(line))


class Dialog:
    """The voice-command conversation (see the module doc). hear() takes one utterance as text and returns
    {"say": reply key or None, "room": what it is about, "go": True to start the trip, "action": for the log,
    "match": assistant.match's result}."""

    def __init__(self, trigger="any"):
        """trigger: "any" - any room named starts it (AgiBot's own conversation, after its wake word); "intent" - only a
        request to be guided, or the room said almost on its own (the robot's mics, where everyone nearby is heard)."""
        self.state, self.room, self.since, self.trigger = "idle", None, 0.0, trigger
        self.said = []                       # [(time, line)]: the robot's own recent lines

    def spoke(self, line, now):
        self.said = [(t, s) for t, s in self.said if now - t < OWN_WINDOW_S] + [(now, str(line))]

    def own_voice(self, text, now):
        k = sound_key(text)
        return bool(k) and any(difflib.SequenceMatcher(None, k, sound_key(s)).ratio() >= OWN_VOICE
                               for t, s in self.said if now - t < OWN_WINDOW_S)

    def answer_by(self):
        """The latest time an answer may START, while waiting for one."""
        return self.since + CONFIRM_S if self.state == "confirming" else None

    def tick(self, now):
        """Stops waiting once no answer can still come out of speech-to-text; True when it just did."""
        if self.state == "confirming" and now - self.since > CONFIRM_S + LATE_S:
            self.state, self.room = "idle", None
            return True
        return False

    def _confirm(self, room, now):
        self.state, self.room, self.since = "confirming", room, now
        return {"say": "confirm", "room": room}

    def _idle(self):
        self.state, self.room = "idle", None

    def hear(self, text, rooms, now, can_guide=True, said_at=None):
        """said_at: when the utterance began (default: now) - an answer counts if it was said in time."""
        said_at = now if said_at is None else said_at
        self.tick(now)
        if self.state == "confirming" and said_at > self.since + CONFIRM_S:
            self._idle()                                   # said after the wait was over: a new request, if anything
        if not str(text or "").strip():
            return {"action": "nothing heard"}
        if self.own_voice(text, now):
            return {"action": "the robot's own voice - not counted"}
        m = match(text, rooms) if rooms else None
        room, several = (m or {}).get("room"), (m or {}).get("ambiguous")
        out = {"match": m}
        if self.state == "confirming":
            asked = self.room
            a = answer_of(text)
            if room and room != asked:
                if not can_guide:
                    self._idle()
                    return out | {"say": "busy", "action": f"{room} heard, but the robot can't guide now"}
                return out | self._confirm(room, now) | {"action": f"asked to confirm {room} (instead of {asked})"}
            if a == "no":
                self._idle()
                return out | {"say": "unknown", "action": f"no - not {asked}; asked for the room again"}
            if a == "yes":
                self._idle()
                if not can_guide:
                    return out | {"say": "busy", "room": asked, "action": f"yes to {asked}, but the robot can't guide now"}
                return out | {"say": "go", "room": asked, "go": True, "action": f"yes - guiding to {asked}"}
            return out | {"action": f"not an answer - still waiting for yes/no about {asked}"}
        strict = self.trigger == "intent"
        asked_to = asks_to_go(text, where=strict)
        if strict and not asked_to and not (room and mostly_room(text, m)):
            return out | {"action": "not a request to be guided - ignored"}
        if room:
            if not can_guide:
                return out | {"say": "busy", "room": room, "action": f"{room} heard, but the robot can't guide now"}
            return out | self._confirm(room, now) | {"action": f"{room} heard - asked to confirm"}
        if strict and not several and not about_a_room(text):
            return out | {"action": "asked to go somewhere, not to a room - ignored"}
        if several or asked_to:
            if not can_guide:
                return out | {"say": "busy", "action": "asked to be guided, but the robot can't guide now"}
            return out | {"say": "unknown", "action": "more than one room heard - asked for the room again" if several
                          else "asked to be guided, but no room heard - asked for the room"}
        return out | {"action": "no room heard - left to the robot's assistant"}


FRAME = 480                  # 30 ms at 16 kHz: one AudioCapture piece
EAR_START, EAR_END, EAR_PRE = 3, 25, 10      # frames: 90 ms loud starts speech, 750 ms quiet ends it, 300 ms kept before
EAR_MAX_S = 10.0             # a request is short; longer is cut there
EAR_MARGIN_DB, EAR_FLOOR_DB = 9.0, -55.0     # speech: this far above the background, and never below the floor
EAR_NOISE_FRAMES = 133       # the background: the quiet 20 % of the last ~4 s
REF_DB, REF_HOLD = -60.0, 10  # the robot's speaker playing (its reference channels), + 300 ms after: not a visitor


def _db(x):
    return 20 * float(np.log10(max(float(np.sqrt(np.mean(np.square(x)))), 1e-6)))


class MicEar:
    """The robot's own microphones -> utterances [(mic channels (samples, mics) float32, start, end)], for reception
    without a wake word. AgiBot's speech detector only runs after its own wake word, so this has its own: the mics'
    mean level against the background (which it keeps learning), frames where the robot's speaker plays counting as
    silence - so neither the console's lines nor AgiBot's are taken for a visitor."""

    def __init__(self):
        import collections
        self.noise = collections.deque(maxlen=EAR_NOISE_FRAMES)
        self.pre = collections.deque(maxlen=EAR_PRE)
        self.frames, self.loud, self.quiet, self.talking, self.ref_hold, self.t0 = [], 0, 0, False, 0, 0.0

    def threshold(self):
        if len(self.noise) < 10:
            return EAR_FLOOR_DB + EAR_MARGIN_DB
        return max(EAR_FLOOR_DB, float(np.percentile(self.noise, 20)) + EAR_MARGIN_DB)

    def feed(self, now, raw, channels=6, mics=4):
        """One AudioCapture message (S16LE, interleaved) -> the utterances it finished (usually none)."""
        n = len(raw) // (2 * channels)
        if n < FRAME:
            return []
        a = np.frombuffer(raw[: n * 2 * channels], dtype="<i2").reshape(n, channels).astype(np.float32) / 32768.0
        out = []
        for i in range(0, n - FRAME + 1, FRAME):
            f = a[i:i + FRAME]
            out += self._frame(now, f[:, :mics], f[:, mics:])
        return out

    def _frame(self, now, m, refs):
        if refs.size and _db(refs) > REF_DB:
            self.ref_hold = REF_HOLD
        robot = self.ref_hold > 0
        self.ref_hold = max(0, self.ref_hold - 1)
        level = -120.0 if robot else _db(m.mean(axis=1))
        loud = level > self.threshold()
        if not self.talking:
            self.pre.append(m)
            if not robot and not loud:
                self.noise.append(level)
            self.loud = self.loud + 1 if loud else 0
            if self.loud >= EAR_START:
                self.talking, self.frames, self.quiet = True, list(self.pre), 0
                self.t0 = now - len(self.frames) * FRAME / RATE
                self.pre.clear()
            return []
        self.frames.append(m)
        self.quiet = 0 if loud else self.quiet + 1
        if self.quiet >= EAR_END or len(self.frames) * FRAME / RATE >= EAR_MAX_S:
            keep = len(self.frames) - max(0, self.quiet - 5)              # ~150 ms of the quiet tail
            chans = np.concatenate(self.frames[:keep])
            self.talking, self.frames, self.loud, self.quiet = False, [], 0, 0
            return [(chans, self.t0, now)]
        return []


class VoiceAgent:
    """Dialog wired to the world, by the server. transcribe(audio float32, expecting "room"|"answer") -> (text,
    seconds) or (text, seconds, quality {"logprob", "no_speech"}); say(line) speaks; problem() -> why the robot can't
    guide now ("" when it can); guide(room) starts the trip; rooms() -> {room: phrases}; reply(key, room) -> the line;
    log(text, took, secs, result) records it; walking() -> a trip is running (nothing is transcribed then); speech(audio)
    -> seconds of speech in it (None: unknown); agibot(start, end) -> AgiBot's own assistant heard that stretch too (its
    conversation: left alone); trigger: Dialog's ("intent" for the robot's mics)."""

    def __init__(self, transcribe, say, problem, guide, rooms, reply, log=None, walking=None, speech=None, agibot=None,
                 trigger="any"):
        self.transcribe, self.say, self.problem, self.guide = transcribe, say, problem, guide
        self.rooms, self.reply, self.log = rooms, reply, log or (lambda *a: None)
        self.walking, self.speech, self.agibot = walking or (lambda: False), speech, agibot or (lambda t0, t1: False)
        self.dialog = Dialog(trigger)
        self.speaking_until, self.agibot_until = 0.0, float("-inf")
        self.skipped = {"robot talking": 0, "walking": 0, "no speech": 0, "noise": 0, "AgiBot's conversation": 0,
                        "not for reception": 0}

    @property
    def dropped(self):
        return sum(self.skipped.values())

    def tick(self, now):
        self.dialog.tick(now)

    def spoke(self, line, now=None):
        """A line the robot is saying now (from here or the trip speech): its echo isn't a visitor."""
        now = time.time() if now is None else now
        self.dialog.spoke(line, now)
        self.speaking_until = max(self.speaking_until, now + speech_s(line))

    async def say_key(self, key, room=""):
        return await self.say_text(self.reply(key, room))

    async def say_text(self, line):
        if line:
            self.spoke(line)
            try:
                await self.say(line)
            except Exception:  # noqa: BLE001 - the trip goes ahead even when the robot can't speak
                pass
        return line

    async def handle(self, utterance):
        data, t0, t1 = utterance
        if t1 <= self.speaking_until + 0.3:       # over before the robot stopped talking: its own voice
            self.skipped["robot talking"] += 1
            return None
        if self.walking():                         # guiding: footsteps, and no new trip could start anyway
            self.skipped["walking"] += 1
            return None
        if t0 < self.agibot_until or self.agibot(t0, t1):       # someone is talking with AgiBot's assistant
            self.skipped["AgiBot's conversation"] += 1
            return None
        if isinstance(data, (bytes, bytearray)):
            audio = np.frombuffer(data[: len(data) // 2 * 2], dtype="<i2").astype(np.float32) / 32768.0
        else:
            from .voicefx import mix_mics, normalize
            audio = normalize(mix_mics(data)) if np.ndim(data) == 2 else np.asarray(data, dtype=np.float32)
        if self.speech is not None:
            s = self.speech(audio)
            if s is not None and s < MIN_SPEECH_S:
                self.skipped["no speech"] += 1
                return None
        expecting = "answer" if self.dialog.state == "confirming" else "room"
        got = await self.transcribe(audio, expecting)
        text, took = got[0], got[1]
        q = got[2] if len(got) > 2 else None
        secs = len(audio) / RATE
        if q and ((q.get("no_speech") or 0) > NOISE_NO_SPEECH or (q.get("logprob") or 0) < NOISE_LOGPROB) or repeated(text):
            self.skipped["noise"] += 1                     # counted, not kept: it may be someone else's words
            return None
        if self.dialog.trigger == "intent" and heard_wake(text):  # "lingxi lingxi": AgiBot's conversation from here
            self.agibot_until = t1 + WAKE_QUIET_S
            self.skipped["AgiBot's conversation"] += 1
            self.log(text, took, secs, {"action": "AgiBot's wake word - its conversation, left alone"})
            return None
        why = self.problem()
        r = self.dialog.hear(text, self.rooms(), time.time(), can_guide=not why, said_at=t0)
        if why and r.get("say") == "busy":
            r["action"] += f" ({why})"
        if self.dialog.trigger == "intent" and not r.get("say") and self.dialog.state == "idle":
            self.skipped["not for reception"] += 1         # people talking near the robot: counted, their words not kept
            return r
        self.log(text, took, secs, r)
        if r.get("say"):
            await self.say_key(r["say"], r.get("room") or "")
        if r.get("go"):
            try:
                await self.guide(r["room"])
            except Exception as exc:  # noqa: BLE001 - say so rather than stand there silently
                r["action"] += f" - the trip didn't start: {exc}"
                self.log(text, took, secs, {"action": r["action"], "match": r.get("match")})
                await self.say_key("busy")
        return r


class TripSpeech:
    """Which trip lines are due, from the navigator's job (navigator.py), polled about twice a second."""

    def __init__(self):
        self.key = None

    def update(self, job, now):
        """-> [(reply key, room)] to say now. A job that had already ended when first seen says nothing."""
        if not job:
            return []
        stops = job.get("stops") or []

        def name(i):
            return stops[max(0, min(i, len(stops) - 1))]["name"] if stops else str(job.get("name", ""))

        if job.get("started") != self.key:
            ended = bool(job.get("ended"))
            self.key, self.leg_at = job.get("started"), now
            self.reached = job.get("reached", -1) if ended else -1
            self.went, self.during, self.done = ended or bool(job.get("by_voice")), ended, ended
        if self.done:
            return []
        out = []
        if not self.went:
            self.went = True
            out.append(("go", name(job.get("stop_i", 0))))
        while self.reached < job.get("reached", -1):              # a stop reached (each stop of a tour)
            self.reached += 1
            out.append(("arrive", name(self.reached)))
            self.leg_at, self.during = now, False
        if job.get("ended"):
            self.done = True
            if job.get("state") == "failed":
                out.append(("busy", ""))
            return out
        if not self.during and job.get("state") == "running" and now - self.leg_at > DURING_S:
            self.during = True
            out.append(("during", name(job.get("stop_i", 0))))
        return out
