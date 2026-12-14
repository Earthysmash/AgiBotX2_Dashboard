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
amb = assistant.match("ไปห้อง A", {"Room A": ["ห้อง A"], "Hall A": ["ห้อง A"]})
check("the same phrase on two rooms is reported as ambiguous", amb and amb["room"] is None
      and set(amb["ambiguous"]) == {"Room A", "Hall A"}, str(amb))

# ---------------------------------------------------- store: switches, replies, phrases per map
tmp = Path(tempfile.mkdtemp())
a = assistant.Assistant(tmp / "assistant.json")
c = a.config()
check("off by default, with default replies", not any(c[k] for k in assistant.SWITCHES) and "{room}" in c["replies"]["go"])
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
r = b.answer("พาไปห้องเนปจูนหน่อย", "42", ["Neptune", "Mars"])
check("answer: guide to the room and say the 'go' line with its name", r["match"]["room"] == "Neptune"
      and r["reply"] == "Follow me to Neptune" and r["action"] == "guide to Neptune", str(r))
r = b.answer("ห้องน้ำอยู่ไหน", "42", ["Neptune", "Mars"])
check("answer: nothing heard -> the 'unknown' line", r["match"] is None and r["reply"] == c["replies"]["unknown"], str(r))

print(f"\n{sum(RESULTS)}/{len(RESULTS)} passed")
sys.exit(0 if all(RESULTS) else 1)
