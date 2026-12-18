"""Offline tests: reception assistant phrase list and matching (no robot). Run: .venv\\Scripts\\python.exe tests\\test_assistant.py"""
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from x2console import assistant  # noqa: E402

RESULTS = []


def check(name, cond, extra=""):
    RESULTS.append(bool(cond))
    print(("PASS " if cond else "FAIL ") + name + (f"  {extra}" if extra and not cond else ""))


# ---------------------------------------------------- normalising keeps Thai vowel and tone marks
check("Thai marks survive normalising", assistant.norm("ห้องเนปจูน") == "ห้องเนปจูน", assistant.norm("ห้องเนปจูน"))
check("spaces, case and punctuation are dropped", assistant.norm("Meeting  Room!") == "meetingroom")

# ---------------------------------------------------- matching
ROOMS = {"Neptune": ["เนปจูน", "ห้องเนปจูน"], "Mars": ["ดาวอังคาร", "ห้องมาร์ส"],
         "ห้องประชุม": ["meeting room"], "ห้องประชุมใหญ่": ["main hall"]}
cases = [
    ("พาไปห้อง Neptune หน่อย", "Neptune", "exact"),
    ("พาไปห้องเนปจูนหน่อยค่ะ", "Neptune", "exact"),
    ("ไปห้องเนปจุนได้ไหม", "Neptune", "close"),              # a speech-recognition slip (จุน for จูน)
    ("take me to the meeting room please", "ห้องประชุม", "exact"),
    ("พาไปห้องประชุมใหญ่", "ห้องประชุมใหญ่", "exact"),        # the longer exact phrase wins
    ("TAKE ME TO MARS", "Mars", "exact"),
]
for text, room, how in cases:
    m = assistant.match(text, ROOMS)
    check(f"'{text}' -> {room} ({how})", m and m["room"] == room and m["how"] == how, str(m))
SHORT = {"A": [], "B": []}
check("a one-letter room is heard as 'ห้อง A' / 'room A'", (assistant.match("พาไปห้อง A หน่อย", SHORT) or {}).get("room") == "A"
      and (assistant.match("take me to room b", SHORT) or {}).get("room") == "B", str(assistant.match("พาไปห้อง A หน่อย", SHORT)))
check("...but not from any word with that letter", assistant.match("take me away", SHORT) is None,
      str(assistant.match("take me away", SHORT)))
check("a room nobody listed is not guessed", assistant.match("อยากไปห้องน้ำ", ROOMS) is None,
      str(assistant.match("อยากไปห้องน้ำ", ROOMS)))
check("empty sentence: nothing", assistant.match("  ", ROOMS) is None)
several = assistant.match("ลิงชี ลิงชี พาไปห้อง Rest, Winter, Reception ด่อยครับ", {"Reception": [], "Winter": [], "Rest": []})
check("a sentence naming several rooms (the hint read back) asks again rather than guessing",
      several and several["room"] is None and set(several["ambiguous"]) == {"Reception", "Winter", "Rest"}, str(several))
check("...but one room named twice is still that room",
      (assistant.match("Winter ห้อง Winter", {"Winter": [], "Rest": []}) or {}).get("room") == "Winter")
check("speech-to-text hint: the wake word, then the rooms with the shortest name first (so it can't be swallowed)",
      assistant.stt_hint(["Reception", "Winter", "Rest", "", "Rest"]) == "หลิงชีหลิงชี พาไปห้อง Rest, Winter, Reception"
      and assistant.stt_hint([]) == "หลิงชีหลิงชี", assistant.stt_hint(["Reception", "Winter", "Rest"]))
ROOMS3 = {"Reception": ["รีเซฟชั่น"], "Winter": ["วินเทอร์"], "Rest": ["เรสต์"]}
for said, room, how in (("พาไปห้องวินเธอหน่อยครับ", "Winter", "exact"),       # Typhoon writes room names by ear
                        ("ช่วยพาไปห้องรีเซปชั่นหน่อยครับ", "Reception", "close"),
                        ("ขอไปห้องเรสหน่อยได้ไหม", "Rest", "exact"),
                        ("พาไปห้อง Winter หน่อย", "Winter", "exact")):
    m = assistant.match(said, ROOMS3)
    check(f"spelt by ear: '{said}' -> {room} ({how})", m and m.get("room") == room and m.get("how") == how, str(m))
CHAT = "คือมีปัญหาแต่พอมันลงอ่ะ มันจะมีแรงเคลื่อนที่อ่ะ ของบันไดเลื่อนลงไปด้วยมันทำให้แบบว่า Balance ของสปีดมันจะเสียหรือเปล่านะคะ"
for said, rooms, why in ((CHAT, {**ROOMS3, "Rest": ["เรสต์", "พัก", "ห้องทำงาน"]}, "'เรส' is not the 'เส' of 'เสีย'"),
                         ("ขอบคุณครับ", {"Kitchen": ["ครัว"]}, "'ครัว' is not the start of 'ครับ'"),
                         ("Lingxi Lingxi, I have a question", {"Rest": []}, "'rest' is not the 'est' of 'question'"),
                         ("is the internet working", {"Winter": []}, "'winter' is not the 'inter' of 'internet'")):
    check(f"no room from a near miss of a short phrase: {why}", assistant.match(said, rooms) is None, str(assistant.match(said, rooms)))
for said, want in (("Take me to the door, please.", "Door"), ("Take me now, take me now", None), ("room ME please", "ME"),
                   ("พาไปห้อง ME หน่อย", "ME")):
    m = assistant.match(said, {"ME": [], "Door": []})
    check(f"a room named like an everyday word ('ME') only as 'room ME': '{said}' -> {want}", (m or {}).get("room") == want, str(m))
m = assistant.match("พาไปห้องเนปจุนหน่อย", {"A": [], "Neptune": ["เนปจูน"]})
check("a one-letter room doesn't win on any 'ห้อง...' (only heard exactly)", m and m.get("room") == "Neptune", str(m))
check("spelling by sound: silent letters, tone marks and same-sound letters",
      assistant.sound_key("วินเทอร์") == assistant.sound_key("วินเธอ") and assistant.sound_key("เรสต์") == assistant.sound_key("เรส"))
import tempfile as _tf  # noqa: E402
_a = assistant.Assistant(Path(_tf.mkdtemp()) / "assistant.json")
_a.data["phrases"] = {"9": {"Winter": ["Winter/วินเทอร์/วินเท้อ"]}}       # saved with "/" before 12-16
check("phrases saved with '/' between them count one by one", _a.phrases_for("9", ["Winter"]) == {"Winter": ["Winter", "วินเทอร์", "วินเท้อ"]}
      and (assistant.match("พาไปห้องวินเท้อหน่อย", _a.phrases_for("9", ["Winter"])) or {}).get("room") == "Winter", str(_a.phrases_for("9", ["Winter"])))
_a.save({"phrases": {"Rest": "Rest/พัก, ห้องทำงาน\nเรสต์"}}, "9", ["Rest"])
check("...and typed with commas, new lines or '/' they are saved one by one", _a.phrases_for("9", ["Rest"]) == {"Rest": ["Rest", "พัก", "ห้องทำงาน", "เรสต์"]})
_g = assistant.Assistant(Path(_tf.mkdtemp()) / "assistant.json")
check("greeting defaults: mention the clothes' colour, no gesture", _g.config()["greet_colour"] is True and _g.config()["greet_gesture"] == "none")
_g.save({"greet_gesture": "bow", "greet_colour": False})
check("...a bow and no colour can be saved", _g.config()["greet_gesture"] == "bow" and _g.config()["greet_colour"] is False)
try:
    _g.save({"greet_gesture": "dance"})
    check("...an unknown gesture is refused", False)
except ValueError:
    check("...an unknown gesture is refused", True)
hints = assistant.stt_hints(["Reception", "Winter", "Rest"])
check("hints for Thai and English, the rooms shortest first in both",
      hints == {"th": "หลิงชีหลิงชี พาไปห้อง Rest, Winter, Reception", "en": "Lingxi Lingxi, take me to Rest, Winter, Reception."}, str(hints))
from x2console.asr import pick_language  # noqa: E402
check("the language is picked between Thai and English only (the robot's Chinese greeting in the background doesn't count)",
      pick_language([("zh", 0.69), ("en", 0.2), ("th", 0.05)]) == "en" and pick_language([("vi", 0.57), ("th", 0.3), ("en", 0.1)]) == "th"
      and pick_language([("zh", 1.0)]) == "th")
amb = assistant.match("ไปห้อง A", {"Room A": ["ห้อง A"], "Hall A": ["ห้อง A"]})
check("the same phrase on two rooms is reported as ambiguous", amb and amb["room"] is None
      and set(amb["ambiguous"]) == {"Room A", "Hall A"}, str(amb))

# ---------------------------------------------------- store: switches, replies, phrases per map
tmp = Path(tempfile.mkdtemp())
a = assistant.Assistant(tmp / "assistant.json")
c = a.config()
check("off by default, with default replies: ask back with the room's name, then 'follow me'", not any(c[k] for k in assistant.SWITCHES)
      and c["replies"]["confirm"] == "คุณจะไปห้อง {room} ใช่ไหมครับ" and c["replies"]["go"] == "เชิญตามผมมานะครับ")
a.save({"voice": True, "replies": {"go": "Follow me to {room}", "bogus": "x"},
        "phrases": {"Neptune": "เนปจูน, ห้องเนปจูน, เนปจูน", "Gone": ["x y"]}}, "42", ["Neptune", "Mars"])
b = assistant.Assistant(tmp / "assistant.json")                 # reload from disk
c = b.config()
check("switch saved", c["voice"] and not c["speak"] and not c["greet"], str({k: c[k] for k in assistant.SWITCHES}))
check("reply saved, unknown keys ignored", c["replies"]["go"] == "Follow me to {room}" and "bogus" not in c["replies"])
check("phrases saved per map, comma text split, duplicates dropped, rooms not on the map dropped",
      b.phrases_for("42", ["Neptune", "Mars"]) == {"Neptune": ["เนปจูน", "ห้องเนปจูน"], "Mars": []}, str(b.phrases_for("42", ["Neptune", "Mars"])))
check("another map has its own (empty) list", b.phrases_for("7", ["Neptune"]) == {"Neptune": []})
for bad, why in (({"replies": {"go": "x" * 400}}, "longer than"), ({"phrases": {"Neptune": ["ก"]}}, "too short")):
    try:
        b.save(bad, "42", ["Neptune"])
        check(f"refused: {why}", False)
    except ValueError as exc:
        check(f"refused: {why}", why in str(exc), str(exc))
b.save({"phrases": {"Mars": "ดาวอังคาร"}}, "42", ["Neptune", "Mars"])
check("saving one room's phrases leaves the other rooms' as they were",
      b.phrases_for("42", ["Neptune", "Mars"]) == {"Neptune": ["เนปจูน", "ห้องเนปจูน"], "Mars": ["ดาวอังคาร"]},
      str(b.phrases_for("42", ["Neptune", "Mars"])))
b.rename_room("42", "Neptune", "Pluto")
check("a renamed waypoint keeps its phrases", b.phrases_for("42", ["Pluto", "Mars"])["Pluto"] == ["เนปจูน", "ห้องเนปจูน"])
b.forget_room("42", "Mars")
check("a deleted waypoint's phrases go with it",
      assistant.Assistant(tmp / "assistant.json").phrases_for("42", ["Mars"]) == {"Mars": []})

for said, want in (("หลิงชีหลิงชี พาไปห้อง A หน่อย", True), ("หลิงซี หลิงซี", True), ("Lingxi take me to A", True),
                  ("พาไปห้อง A หน่อย", False), ("", False)):
    check(f"wake word {'heard' if want else 'not heard'}: {said!r}", assistant.heard_wake(said) == want)
print(f"\n{sum(RESULTS)}/{len(RESULTS)} passed")
sys.exit(0 if all(RESULTS) else 1)
