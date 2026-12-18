"""Voice commands and trip speech (the Assistant page's switches), as logic the server feeds and runs.

Two ways to call the robot (2026-12-16, the user's design): "lingxi lingxi" wakes AgiBot's own assistant (its LLM) and
the console leaves that conversation alone; reception needs no wake word - a visitor just asks for a room ("พาไปห้อง
Door", "ห้อง Door อยู่ไหน", "take me to Door") and the console hears it on the robot's own microphones (MicEar). The
robot's assistant isn't listening then (not woken), so the two never talk over each other.

Voice commands: a visitor asks the robot for a room, the robot asks back, and on "yes" it says the go line and guides
them there. MicEar cuts utterances out of the microphones, this PC turns each into text (asr.py) and Dialog decides -
everyone near the robot is heard, so only a request to be guided (or the room said almost on its own) starts it:

  idle        a request naming one room (assistant.match) -> ask "confirm" ("คุณจะไปห้อง {room} ใช่ไหมครับ") and wait
              a request, but no room fits or several do   -> "unknown" (which room?)
              anything else                               -> nothing (counted; the words are not kept)
  confirming  only commands count:
              yes (ใช่ / ถูกต้อง / โอเค / yes ...) -> "go" ("เชิญตามผมมานะครับ") and the trip
              no (ไม่ / ยกเลิก / no ...)          -> "unknown" (which room then?), idle
              another room named                 -> ask to confirm that one
              anything else (noise, chat, the robot assistant's own talk) -> ignored, still waiting
              nothing said within CONFIRM_S      -> idle
An answer counts by when it was SAID: speech-to-text takes seconds and noise queues ahead of it, and on the first robot
test (2026-12-16) a yes said in time was dropped because it came out of the queue after the wait had ended.
A question back is never a yes, and a question the robot couldn't say (its speech refused it) waits for nothing. The
robot's own lines never count: an utterance that ends while the robot is still talking (VoiceAgent), or sounds like
what it just said, is dropped. Sound that isn't speech (Silero VAD), text that sounds like noise to the speech-to-text
(low confidence) or a phrase said three times over ("I love you, I love you, I love you" - what Whisper makes of
footsteps) is ignored. Nothing is transcribed while the robot walks a trip. When the robot can't guide now (not ready,
a trip running, read-only), it says "busy". Only what the robot answered is kept with its words (the transcript and the
activity log); everything else is just counted - it may be anyone near the robot.

Trip speech: "go" when a trip sets off (unless the voice command just said it), "during" once on a long leg,
"arrive" at each stop, "busy" when a trip fails.
"""
import asyncio
import difflib
import re
import time

import numpy as np

from .assistant import heard_wake, match, norm, sound_key

RATE = 16000                 # the robot's microphones: 16 kHz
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
# "ใช่" (yes) is compared with its tone mark: by sound it is "ใช้" (use), and "ต้องใช้บัตรไหม" is no yes.
_NO = ("ไม่", "ยกเลิก", "ผิด", "เปล่า", "หยุด", "โน", "เน่า", "取消")
_YES = ("ถูกต้อง", "ถูกแล้ว", "โอเค", "ตกลง", "ได้เลย", "ไปเลย", "เอาเลย", "แน่นอน", "ยืนยัน", "แม่นแล้ว",
        "เยส", "ยัส", "เย่ส", "是的", "对", "好的", "好啊", "可以", "行")    # not "ช่าย": by sound "ชาย" (ห้องน้ำชาย)
_YES_EXACT = ("ใช่",)                          # compared as written, tone mark and all
_YES_FIRST = ("ไม่มีปัญหา", "没问题", "没错")   # yes, though they hold a "no" word (ไม่ / 没)
_CHINESE_NO = ("不", "没")                     # 不行, 不可以, 对不起, 没有: never a yes
# polite words that end most Thai sentences: yes only when the answer is nothing else ("ครับ", "ได้ค่ะ", "เอาครับ")
_POLITE = ("ครับผม", "ครับ", "คับ", "ค่ะ", "ค่า", "จ้ะ", "จ้า", "ได้", "ผม", "เอา", "ถูก", "ไป", "เลย", "นะ")
_ASK = ("ไหน", "อะไร", "ไหม", "มั้ย", "มั๊ย", "หรือ", "เหรอ", "หรอ", "ยังไง", "ทำไม", "เท่าไร", "คะ", "什么", "哪")
_GUIDE = ("พาไป", "ไปห้อง", "ขอไป", "อยากไป", "ช่วยพา", "นำทาง", "ช่วยนำ", "นำไป", "พาผมไป", "พาฉันไป", "พาเราไป",
          "พาหนูไป", "ไปส่ง")
_WHERE = ("อยู่ไหน", "อยู่ที่ไหน", "ไปทางไหน", "ไปยังไง", "ไปอย่างไร")    # reception mode: nobody else answers these
_ROOM_WORDS = ("ห้อง", "room")
NO_EN = {"no", "nope", "nah", "not", "cancel", "wrong", "dont", "don't", "never", "stop", "negative", "incorrect"}
YES_EN = {"yes", "yeah", "yep", "yup", "yea", "ok", "okay", "sure", "correct", "right", "exactly", "absolutely",
          "affirmative", "certainly", "definitely", "indeed", "alright"}
YES_EN_PHRASES = ("of course", "go ahead", "let's go", "lets go")
YES_EN_FIRST = ("no problem",)                 # yes, though it holds "no"
POLITE_EN = {"please", "go", "lets", "let's", "thanks", "thank", "you", "sir", "madam", "now"}
ASK_EN = {"what", "which", "where", "why", "how", "who"}
GUIDE_EN = ("take me", "bring me", "guide me", "lead me", "show me the way", "show me where", "walk me")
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
    asks = "?" in str(text) or any(norm(a) in t for a in _ASK) or bool(w & ASK_EN)
    if not asks and (any(norm(y) in t for y in _YES_FIRST) or any(p in low for p in YES_EN_FIRST)):
        return "yes"
    if any(n in k for n in _NO_K) or any(c in t for c in _CHINESE_NO) or w & NO_EN:
        return "no"
    if asks:
        return "ask"
    if (any(y in k for y in _YES_K) or any(norm(y) in t for y in _YES_EXACT) or w & YES_EN
            or any(p in low for p in YES_EN_PHRASES)):
        return "yes"
    rest = re.sub(r"[a-z0-9']+", "", t)
    for p in _POLITE_N:
        rest = rest.replace(p, "")
    if t and not rest and w <= POLITE_EN | YES_EN:
        return "yes"
    return None


_BARE_POLITE = {"ครับ", "คับ", "ครับผม", "ค่ะ", "ค่า", "คะ"}


def bare_polite(text):
    """Just "ครับ" / "ค่ะ", nothing else: what the end of the robot's own question ("...ใช่ไหมครับ") can sound like."""
    return norm(text) in {norm(w) for w in _BARE_POLITE}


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
    """About how long the robot takes to say a line (Thai TTS, ~12 characters a second) - until the robot reports the
    line's end (/interaction/tts_status), which cuts it short."""
    return 0.3 + 0.08 * len(str(line))


class Dialog:
    """The voice-command conversation (see the module doc). hear() takes one utterance as text and returns
    {"say": reply key or None, "room": what it is about, "go": True to start the trip, "action": for the log,
    "match": assistant.match's result}. Everyone near the robot is heard, so only a request to be guided (or the room
    said almost on its own) starts it."""

    def __init__(self):
        self.state, self.room, self.since = "idle", None, 0.0
        self.said = []                       # [(time, line)]: the robot's own recent lines

    def spoke(self, line, now):
        self.said = [(t, s) for t, s in self.said if now - t < OWN_WINDOW_S] + [(now, str(line))]

    def own_voice(self, text, now):
        k = sound_key(text)
        return bool(k) and any(difflib.SequenceMatcher(None, k, sound_key(s)).ratio() >= OWN_VOICE
                               for t, s in self.said if now - t < OWN_WINDOW_S)

    def tick(self, now):
        """Stops waiting once no answer can still come out of speech-to-text; True when it just did."""
        if self.state == "confirming" and now - self.since > CONFIRM_S + LATE_S:
            self.state, self.room = "idle", None
            return True
        return False

    def reset(self):
        """Stop waiting for an answer (the question wasn't said, or voice commands were switched off)."""
        self.state, self.room = "idle", None

    def _confirm(self, room, now):
        self.state, self.room, self.since = "confirming", room, now
        return {"say": "confirm", "room": room}

    _idle = reset

    def hear(self, text, rooms, now, can_guide=True, said_at=None, m=None):
        """said_at: when the utterance began (default: now) - an answer counts if it was said in time.
        m: assistant.match(text, rooms) when already worked out (VoiceAgent does it off the event loop)."""
        said_at = now if said_at is None else said_at
        self.tick(now)
        if self.state == "confirming" and said_at > self.since + CONFIRM_S:
            self._idle()                                   # said after the wait was over: a new request, if anything
        if not str(text or "").strip():
            return {"action": "nothing heard"}
        if self.own_voice(text, now):
            return {"action": "the robot's own voice - not counted"}
        if m is None and rooms:
            m = match(text, rooms)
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
        asked_to = asks_to_go(text, where=True)
        if not asked_to and not (room and mostly_room(text, m)):
            return out | {"action": "not a request to be guided - ignored"}
        if room:
            if not can_guide:
                return out | {"say": "busy", "room": room, "action": f"{room} heard, but the robot can't guide now"}
            return out | self._confirm(room, now) | {"action": f"{room} heard - asked to confirm"}
        if not several and not about_a_room(text):
            return out | {"action": "asked to go somewhere, not to a room - ignored"}
        if several or asked_to:
            if not can_guide:
                return out | {"say": "busy", "action": "asked to be guided, but the robot can't guide now"}
            return out | {"say": "unknown", "action": "more than one room heard - asked for the room again" if several
                          else "asked to be guided, but no room heard - asked for the room"}
        return out | {"action": "no room heard - left to the robot's assistant"}


FRAME = 480                  # 30 ms at 16 kHz: one AudioCapture piece
EAR_START, EAR_END, EAR_PRE = 3, 25, 10      # frames: 90 ms loud starts speech, 750 ms quiet ends it, 300 ms kept before
EAR_END_ANSWER = 15                          # while the robot waits for yes/no: 450 ms quiet ends an answer (they're short)
EAR_MAX_S = 8.0              # a request is short; longer is cut there (a noisy room may never pause)
EAR_MAX_ANSWER_S = 2.5       # while waiting for yes / no: an answer is short - others talking nearby can't hold it open
# While waiting for yes / no the answer is also looked at before it ends: at every pause of 120 ms (PARTIAL_PAUSE
# frames) once it is PARTIAL_MIN_S long, at most every PARTIAL_EVERY_S - a yes is acted on at once. In a noisy room
# the pause that ends an utterance never came: the "ใช่" waited 10-15 s inside one long utterance with other people's
# talk (robot test 2026-12-16 20:42-20:45).
PARTIAL_MIN_S, PARTIAL_PAUSE, PARTIAL_EVERY_S = 0.36, 4, 0.6
EAR_MARGIN_DB, EAR_FLOOR_DB = 9.0, -55.0     # speech: this far above the background, and never below the floor
EAR_NOISE_FRAMES = 133       # the background: the quiet 20 % of the last ~4 s
REF_DB, REF_HOLD = -60.0, 6   # the robot's speaker playing (its reference channels), + 180 ms after: not a visitor
# (300 ms cut the start off a quick "ใช่" said right after the robot's question - robot test 2026-12-16)
REF_RISE_DB = 15.0           # ...and this far above the reference channel's own quiet level: an external mic's reference
                             # may never be as quiet as the built-in array's (-90 dBFS), and a fixed -60 dB would then
                             # mute everything as "the robot talking"
VAD_DEFAULT, VAD_ANSWER = 0.5, 0.3   # speech detector threshold; lower while waiting for a short yes / no


def _db(x):
    return 20 * float(np.log10(max(float(np.sqrt(np.mean(np.square(x)))), 1e-6)))


def _to_rate(a, rate, to=RATE):
    """(samples, channels) at `rate` -> the same at `to` Hz (linear interpolation; the robot's mics send 16 kHz)."""
    if rate == to or len(a) < 2:
        return a
    t = np.arange(0, len(a), rate / to)
    return np.stack([np.interp(t, np.arange(len(a)), a[:, c]) for c in range(a.shape[1])], axis=1).astype(np.float32)


class MicEar:
    """The robot's microphones -> utterances [(mic channels (samples, mics) float32, start, end of speech)], for
    reception without a wake word. AgiBot's speech detector only runs after its own wake word, so this has its own: the
    mics' mean level against the background (which it keeps learning), frames where the robot's speaker plays counting
    as silence - so neither the console's lines nor AgiBot's are taken for a visitor.
    Either microphone the robot uses (AimDK, /aima/hal/audio/capture): the built-in array, 4 mics + 2 speaker reference
    channels, or an external mic, 1 mic + 1 reference; any sample rate is brought to 16 kHz. When the layout changes
    (the robot switched mics) everything learnt so far starts again."""

    def __init__(self):
        import collections
        self.noise = collections.deque(maxlen=EAR_NOISE_FRAMES)
        self.ref_noise = collections.deque(maxlen=EAR_NOISE_FRAMES)   # the reference channels' level, quiet or not
        self.pre = collections.deque(maxlen=EAR_PRE)
        self.muted = collections.deque(maxlen=166)                     # the last ~5 s: frames muted as the robot's voice
        self.frames, self.loud, self.quiet, self.talking, self.ref_hold, self.t0 = [], 0, 0, False, 0, 0.0
        self.end_frames = EAR_END    # quiet frames that end an utterance (EAR_END_ANSWER while an answer is awaited)
        self.max_s = EAR_MAX_S       # longest utterance (EAR_MAX_ANSWER_S while an answer is awaited)
        self.now = 0.0               # time of the last piece fed
        self.layout = None           # (channels, mics, sample rate) of the pieces
        self.level = self.ref_level = None

    def stats(self):
        """What the ear hears now, for the Assistant page: mic layout, levels against the speech threshold, how much is
        muted as the robot talking."""
        ch, mics, rate = self.layout or (None, None, None)
        return {"channels": ch, "mics": mics, "rate": rate,
                "level_db": None if self.level is None else round(self.level, 1),
                "threshold_db": round(self.threshold(), 1),
                "ref_db": None if self.ref_level is None else round(self.ref_level, 1),
                "muted_pct": round(100 * sum(self.muted) / len(self.muted)) if self.muted else None}

    def _reset(self, layout):
        self.__init__()
        self.layout = layout

    def partial(self):
        """The utterance still being heard, if the speaker has just paused (PARTIAL_PAUSE quiet frames) and it is long
        enough to hold a word: (mic channels, start, end of the speech so far), else None. It goes on being heard."""
        if not self.talking or self.quiet < PARTIAL_PAUSE or len(self.frames) * FRAME / RATE < PARTIAL_MIN_S:
            return None
        cut = max(0, self.quiet - 2)
        return np.concatenate(self.frames[:len(self.frames) - cut]), self.t0, self.now - cut * FRAME / RATE

    def drop(self):
        """Forget the utterance being heard (its answer was already taken from a partial look)."""
        self.talking, self.frames, self.loud, self.quiet = False, [], 0, 0

    def threshold(self):
        if len(self.noise) < 10:
            return EAR_FLOOR_DB + EAR_MARGIN_DB
        return max(EAR_FLOOR_DB, float(np.percentile(self.noise, 20)) + EAR_MARGIN_DB)

    def feed(self, now, raw, channels=6, mics=4, rate=RATE):
        """One AudioCapture message (S16LE, interleaved; mics first, then the reference channels) -> the utterances it
        finished (usually none)."""
        channels, mics = max(1, int(channels)), max(1, min(int(mics), int(channels)))
        end_frames, max_s = self.end_frames, self.max_s
        if (channels, mics, rate) != self.layout:          # the robot switched mics: start learning again
            self._reset((channels, mics, rate))
            self.end_frames, self.max_s = end_frames, max_s
        n = len(raw) // (2 * channels)
        if n < 2:
            return []
        a = np.frombuffer(raw[: n * 2 * channels], dtype="<i2").reshape(n, channels).astype(np.float32) / 32768.0
        a = _to_rate(a, rate)
        out = []
        for i in range(0, len(a) - FRAME + 1, FRAME):
            f = a[i:i + FRAME]
            out += self._frame(now, f[:, :mics], f[:, mics:])
        return out

    def _playing(self, refs):
        """Is the robot's speaker playing (its reference channels well above their own quiet level)?"""
        if not refs.size:
            return False
        d = self.ref_level = _db(refs)
        self.ref_noise.append(d)
        floor = float(np.percentile(self.ref_noise, 20)) if len(self.ref_noise) >= 10 else -120.0
        return d > max(REF_DB, floor + REF_RISE_DB)

    def _frame(self, now, m, refs):
        self.now = now
        if self._playing(refs):
            self.ref_hold = REF_HOLD
        robot = self.ref_hold > 0
        self.ref_hold = max(0, self.ref_hold - 1)
        self.muted.append(robot)
        self.level = _db(m.mean(axis=1))
        level = -120.0 if robot else self.level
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
        if self.quiet >= self.end_frames or len(self.frames) * FRAME / RATE >= self.max_s:
            cut = max(0, self.quiet - 5)                                  # keep ~150 ms of the quiet tail
            chans = np.concatenate(self.frames[:len(self.frames) - cut])
            self.talking, self.frames, self.loud, self.quiet = False, [], 0, 0
            # end = when the speech ended, not when the silence after it ran out: the "robot still talking" check
            # compares it with the robot's own speech end (measured from the silence's end, every quick answer was late)
            return [(chans, self.t0, now - cut * FRAME / RATE)]
        return []


class VoiceAgent:
    """Dialog wired to the world, by the server. transcribe(audio float32) -> (text, seconds) or (text, seconds,
    quality {"logprob", "no_speech"}); say(line) speaks (raises when the robot's speech didn't take it); problem() ->
    why the robot can't guide now ("" when it can); guide(room) starts the trip; rooms() -> {room: phrases};
    reply(key, room) -> the line; log(text, took, secs, result) records what the robot answered; walking() -> a trip is
    running (nothing is transcribed then); speech(audio, threshold) -> seconds of speech in it (None: unknown);
    agibot(start, end)
    -> AgiBot's own assistant heard that stretch too (its conversation: left alone)."""

    def __init__(self, transcribe, say, problem, guide, rooms, reply, log=None, walking=None, speech=None, agibot=None):
        self.transcribe, self.say, self.problem, self.guide = transcribe, say, problem, guide
        self.rooms, self.reply, self.log = rooms, reply, log or (lambda *a: None)
        self.walking, self.speech, self.agibot = walking or (lambda: False), speech, agibot or (lambda t0, t1: False)
        self.dialog = Dialog()
        self.speaking_until, self.agibot_until = 0.0, float("-inf")
        self.skipped = {"robot talking": 0, "walking": 0, "no speech": 0, "noise": 0, "AgiBot's conversation": 0,
                        "not for reception": 0}
        import collections
        self.recent = collections.deque(maxlen=40)   # what became of each utterance: times and outcome, no words

    def _note(self, t0, t1, outcome, **extra):
        self.recent.append({"at": round(t1, 2), "secs": round(t1 - t0, 2), "outcome": outcome,
                            "waiting": self.dialog.state == "confirming"} | extra)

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
        """Say a line -> True when the robot's speech took it (False: not said, e.g. the bridge is down)."""
        if not line:
            return False
        self.spoke(line)
        try:
            await self.say(line)
            return True
        except Exception:  # noqa: BLE001 - the caller decides what a line that wasn't said means
            return False

    def _prepare(self, data, answer=False):
        """Mic channels -> one normalized track, and its seconds of speech (None: unknown) - with a more sensitive
        speech detector while an answer is awaited (a short, soft "ใช่"). Numpy and Silero VAD: run in a thread."""
        from .voicefx import mix_mics, normalize
        audio = normalize(mix_mics(data)) if np.ndim(data) == 2 else np.asarray(data, dtype=np.float32)
        return audio, (self.speech(audio, VAD_ANSWER if answer else VAD_DEFAULT) if self.speech is not None else None)

    async def handle(self, utterance):
        data, t0, t1 = utterance
        if t1 <= self.speaking_until:              # its speech ended before the robot stopped talking: its own voice
            self.skipped["robot talking"] += 1
            self._note(t0, t1, "skipped: robot talking")
            return None
        if self.walking():                         # guiding: footsteps, and no new trip could start anyway
            self.skipped["walking"] += 1
            self._note(t0, t1, "skipped: walking")
            return None
        # someone is talking with AgiBot's assistant: its conversation - unless the robot just asked this visitor
        # something. AgiBot also listens after its own face welcome, and its listening took every "yes" for its own
        # (robot test 2026-12-16: 25 utterances skipped, answers 9-13 s late).
        if self.dialog.state != "confirming" and (t0 < self.agibot_until or self.agibot(t0, t1)):
            self.skipped["AgiBot's conversation"] += 1
            self._note(t0, t1, "skipped: AgiBot's conversation")
            return None
        heard = await self._hear(data, t0, t1)
        return await self._act(*heard, t0, t1) if heard else None

    async def check_partial(self, utterance):
        """While the robot waits for yes / no: what has been said so far, before the speaker stops - a noisy room may
        never give the pause that ends an utterance. -> the result when it settled the answer (the caller then drops
        that utterance), else None (keep listening)."""
        data, t0, t1 = utterance
        if self.dialog.state != "confirming" or t1 <= self.speaking_until or self.walking():
            return None
        heard = await self._hear(data, t0, t1, partial=True)
        if not heard or self.dialog.state != "confirming" or answer_of(heard[0]) not in ("yes", "no"):
            return None                                    # not a clear answer yet: the rest may still come
        return await self._act(*heard, t0, t1, partial=True)

    async def _hear(self, data, t0, t1, partial=False):
        """Speech -> (text, took, secs), or None for no speech, noise, AgiBot's wake word or the robot's own "ครับ".
        A partial look counts nothing: the whole utterance still comes."""
        def skip(why, outcome, **extra):
            if not partial:
                self.skipped[why] += 1
                self._note(t0, t1, outcome, **extra)
            return None

        answer = self.dialog.state == "confirming"
        audio, s = await asyncio.to_thread(self._prepare, data, answer)
        if s is not None and s < MIN_SPEECH_S:
            return skip("no speech", "skipped: no speech", speech=round(s, 2))
        got = await self.transcribe(audio)
        text, took = got[0], got[1]
        q = got[2] if len(got) > 2 else None
        if q and ((q.get("no_speech") or 0) > NOISE_NO_SPEECH or (q.get("logprob") or 0) < NOISE_LOGPROB) or repeated(text):
            return skip("noise", "skipped: noise", took=took)          # counted, not kept: maybe someone else's words
        if heard_wake(text):                               # "lingxi lingxi": AgiBot's conversation from here
            if not partial:
                self.agibot_until = t1 + WAKE_QUIET_S
            return skip("AgiBot's conversation", "skipped: AgiBot's wake word", took=took)
        if answer and bare_polite(text) and t0 < self.speaking_until + 1.0:
            return skip("robot talking", "skipped: a lone ครับ right after the robot spoke", took=took)
        return text, took, len(audio) / RATE

    async def _act(self, text, took, secs, t0, t1, partial=False):
        """What was heard -> the dialog's decision, said and done: the reply, the trip on yes."""
        why = self.problem()
        rooms = self.rooms()
        m = await asyncio.to_thread(match, text, rooms) if rooms else None     # long sentences x many phrases: ~0.1-1 s
        r = self.dialog.hear(text, rooms, time.time(), can_guide=not why, said_at=t0, m=m)
        if why and r.get("say") == "busy":
            r["action"] += f" ({why})"
        if not r.get("say") and not r.get("go"):
            self.skipped["not for reception"] += 1         # chat, or no answer while waiting: counted, the words not kept
            self._note(t0, t1, "ignored: " + ("not yes / no" if r.get("action", "").startswith("not an answer")
                                               else "not for reception"), took=took)
            return r
        if r.get("say") and not await self.say_key(r["say"], r.get("room") or "") and r["say"] == "confirm":
            self.dialog.reset()                            # the question never reached the speaker: wait for nothing
            r["action"] += " - but the robot couldn't say the question, so it isn't waiting for an answer"
        if r.get("go"):
            try:
                await self.guide(r["room"])
            except Exception as exc:  # noqa: BLE001 - say so rather than stand there silently
                r["action"] += f" - the trip didn't start: {exc}"
                await self.say_key("busy")
        self.log(text, took, secs, r)
        self._note(t0, t1, ("answered while still talking: " if partial else "answered: ") + r["action"][:60], took=took)
        return r


def preview(text, rooms, reply):
    """What live listening would do if someone near the idle robot said `text` - the same rules as VoiceAgent, for the
    Try box and the listening tests: {"heard", "match", "action", "reply"} ("" when the robot would say nothing)."""
    out = {"heard": text, "match": None, "reply": ""}
    if not str(text or "").strip():
        return out | {"action": "nothing heard"}
    if repeated(text):
        return out | {"action": "taken for noise (the same words over and over) - ignored"}
    if heard_wake(text):
        return out | {"action": "AgiBot's wake word - its own assistant answers; reception stays out of it"}
    r = Dialog().hear(text, rooms, time.time())
    say = r.get("say")
    action = r["action"] + (" (then guides there on yes)" if say == "confirm" else "")
    return out | {"match": r.get("match"), "action": action, "reply": reply(say, r.get("room") or "") if say else ""}


class TripSpeech:
    """Which trip lines are due, from the navigator's job (navigator.py), polled about twice a second."""

    def __init__(self):
        self.key = None

    def update(self, job, now):
        """-> [(reply key, room)] to say now. A job that had already ended when first seen says nothing - unless a
        voice command started it and it failed at once: the visitor was just told "follow me", so "busy"."""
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
            if ended and job.get("by_voice") and job.get("state") == "failed":
                return [("busy", "")]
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
