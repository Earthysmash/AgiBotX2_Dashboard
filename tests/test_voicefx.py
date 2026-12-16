"""Offline test of the robot-microphone clean-up (x2console/voicefx.py): pieces placed by the robot's stamps and the
missing ones patched, the 4 mics lined up and averaged, rumble and steady noise cut, highs lifted. Needs numpy
(installed with faster-whisper: pip install -r requirements.txt).
Run: .venv\\Scripts\\python.exe tests\\test_voicefx.py"""
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from x2console import voicefx as fx  # noqa: E402

RESULTS = []


def check(name, cond, extra=""):
    RESULTS.append(bool(cond))
    print(("PASS " if cond else "FAIL ") + name + (f"  {extra}" if extra else ""))


SR, N = 16000, 480
rng = np.random.default_rng(7)
t = np.arange(SR * 6) / SR
f0 = 140 + 30 * np.sin(2 * np.pi * 0.7 * t)                       # a voiced, slowly gliding "voice"
voice = sum(np.sin(h * 2 * np.pi * np.cumsum(f0) / SR) / h for h in range(1, 12)) * (0.5 + 0.5 * np.sin(2 * np.pi * 3 * t) ** 2) * 0.2
chans = np.zeros((len(t), 6), np.float32)
for m, d in enumerate((0, 2, -3, 4)):
    chans[:, m] = np.roll(voice, d) + rng.standard_normal(len(t)) * 0.003
pcm = (np.clip(chans, -1, 1) * 32767).astype("<i2")
truth = pcm.astype(np.float32) / 32768

# the robot: one 30 ms piece, or two at once, stamped when sent (the end of their sound); a bridge with a queue of 1
# kept the newer of two
def robot_stream(drop):
    chunks, kept, k, stamp, total = [], [], 0, 100.0, len(t) // N
    while k < total:
        pair = k > 0 and rng.random() < 0.55 and k + 1 < total
        group = [k, k + 1] if pair else [k]
        stamp += 0.06 if pair else 0.03
        if pair and drop and rng.random() < 0.45:
            group = group[1:]
        chunks += [(stamp + rng.uniform(0, 4e-4), pcm[g * N:(g + 1) * N].tobytes()) for g in group]   # a pair's stamps differ by µs
        kept += group
        k += 2 if pair else 1
    return chunks, kept, total


whole, _, _ = robot_stream(drop=False)
full, r0, l0 = fx.join_chunks(whole, 6, mics=4)
check("nothing missing: nothing patched - every piece in place, a single then a pair 60 ms later included",
      l0 == 0 and r0 == len(t) // N and full.shape == truth.shape and float(np.abs(full - truth).max()) < 1e-6, f"lost {l0}")
chunks, kept, total = robot_stream(drop=True)
out, received, lost = fx.join_chunks(chunks, 6, mics=4)
check("pieces that never came are found from the robot's stamps", lost == total - len(kept) and received == len(kept),
      f"lost {lost} (truly {total - len(kept)}), received {received}")
check("the timeline keeps its length (no splicing: speech isn't shortened)", out.shape == truth.shape, str(out.shape))
inner = np.zeros(len(t), bool)
for g in kept:
    inner[g * N + fx.XF:(g + 1) * N - fx.XF] = True
check("every piece that came lands exactly where it belongs", float(np.abs(out[inner, :4] - truth[inner, :4]).max()) < 1e-6)
miss = np.ones(len(t), bool)
miss[inner] = False
err = lambda a: 10 * np.log10((truth[miss, :4] ** 2).sum() / ((a[miss, :4] - truth[miss, :4]) ** 2).sum())
check("the patches resemble what was lost (better than silence)", err(out) > 3.0, f"{err(out):.1f} dB vs silence 0 dB")
plain, r2, l2 = fx.join_chunks([(None, c) for _, c in chunks], 6)
check("without stamps the pieces are simply joined", len(plain) == len(kept) * N and l2 == 0 and r2 == len(kept))
gap, _, l3 = fx.join_chunks([(5.0, pcm[:N].tobytes()), (9.0, pcm[N:2 * N].tobytes())], 6)
check("a long pause in the stream is left silent and shortened to 1 s", len(gap) == 2 * N + SR and l3 == round(4.0 / 0.03) - 1
      and not gap[N:N + SR].any(), f"{len(gap)} samples, lost {l3}")

harm = sum(np.sin(2 * np.pi * 200 * h * np.arange(1200) / SR) / h for h in range(1, 6))
p = fx._period(harm)
check("pitch period of a 200 Hz voice found (80 samples or a multiple)", p is not None and p % 80 in (0, 1, 79), str(p))
check("no pitch period in noise", fx._period(rng.standard_normal(1200)) is None)

mics = np.stack([np.roll(voice, d) + rng.standard_normal(len(t)) * 0.05 for d in (0, 3, -2, 5)], axis=1).astype(np.float32)
best = int(np.argmax((mics ** 2).mean(axis=0)))
ref = np.roll(voice, (0, 3, -2, 5)[best])
snr = lambda a: 10 * np.log10((ref ** 2).mean() / ((a - ref) ** 2).mean())
mixed = fx.mix_mics(mics)
check("4 mics lined up and averaged: about +6 dB over one mic", snr(mixed) - snr(mics[:, best]) > 4.5,
      f"{snr(mics[:, best]):.1f} -> {snr(mixed):.1f} dB")

_a, _b = np.exp(-2 * np.pi * 700 / SR), np.exp(-2 * np.pi * 250 / SR)
dark = np.convolve(voice, (1 - _a) * _a ** np.arange(200))[: len(t)]            # a dark voice: little above 1.5 kHz
fan = np.convolve(rng.standard_normal(len(t)), (1 - _b) * _b ** np.arange(400))[: len(t)]
fan *= 0.1 * np.sqrt(np.mean(dark ** 2) / np.mean(fan ** 2))                     # a hum reaching every mic at once
hum = np.stack([np.roll(dark, d) + fan + rng.standard_normal(len(t)) * 0.0005 for d in (0, 3, -2, 5)], axis=1)
k = int(np.argmax((hum ** 2).mean(axis=0)))
sel = fx._loud(hum[:, k])
want = [(0, 3, -2, 5)[k] - d for d in (0, 3, -2, 5)]
found = [fx._delay(hum[sel, k], hum[sel, j], 24) for j in range(4)]
check("the mics are lined up on the voice, not on a hum that reaches every mic at once", found == want, f"found {found}, true {want}")

x = voice.astype(np.float32)
same = fx.enhance(x, over=0.0, floor=1.0, lift_db=0.0, low_cut=1.0)
check("the clean-up's STFT is transparent when it does nothing", float(np.abs(same - x).max()) < 0.01)
muffled = np.convolve(x, np.ones(12) / 12, "same").astype(np.float32)            # highs pushed down, like the robot
noisy = muffled + (rng.standard_normal(len(t)) * 0.004).astype(np.float32)
noisy[: SR // 2] = (rng.standard_normal(SR // 2) * 0.004).astype(np.float32)       # half a second of background only
cleaned = fx.enhance(noisy)
q = lambda a: 10 * np.log10((a[: int(SR * 0.4)] ** 2).mean() / (a[SR:] ** 2).mean())   # background alone vs the voice
denoised = fx.enhance(noisy, lift_db=0.0)                       # the noise reduction alone (the lift raises highs again)
check("steady background noise goes down (background vs voice)", q(denoised) < q(noisy) - 6, f"{q(noisy):.1f} -> {q(denoised):.1f} dB")
check("the highs come back up (share of 1-4 kHz)", fx.highs(cleaned) > fx.highs(noisy) * 2, f"{fx.highs(noisy)} -> {fx.highs(cleaned)} %")
c = fx.clean(mics)
check("clean(): mono, same length, level normalised", c.shape == (len(t),) and abs(float(np.abs(c).max()) - 0.7) < 1e-3)
check("lift: none below 600 Hz, +10 dB at 2-5 kHz", abs(fx.lift(300) - 1) < 1e-9 and abs(20 * np.log10(fx.lift(3000)) - 10) < 1e-6)

talk = (np.sin(2 * np.pi * 220 * np.arange(SR * 3) / SR) * 0.3).astype(np.float32)
four = np.stack([talk] * 4, axis=1)
refs = np.zeros((SR * 3, 2), np.float32) + 1e-5                       # the speaker quiet (about -100 dBFS)...
refs[SR:SR + SR // 2] = 0.2                                           # ...then the robot speaks for 0.5 s
muted, secs = fx.mute_robot_voice(four, refs)
check("the robot's own voice (its speaker reference channels) is cut from the mics, a little either side",
      0.5 <= secs <= 0.8 and float(abs(muted[SR + 2000:SR + 6000]).max()) < 1e-3 and float(abs(muted[:SR // 2]).max()) > 0.25
      and float(abs(muted[2 * SR:]).max()) > 0.25, f"{secs} s muted")
check("nothing is cut while the robot's speaker is quiet", fx.mute_robot_voice(four, np.zeros((SR * 3, 2), np.float32))[1] == 0.0)

tone48 = np.sin(2 * np.pi * 440 * np.arange(48000) / 48000).astype(np.float32)
r = fx.resample(tone48, 48000)
spec = np.abs(np.fft.rfft(r))
check("48 kHz sound resampled to 16 kHz keeps its pitch", len(r) == 16000 and abs(int(spec.argmax()) - 440) <= 1, str(int(spec.argmax())))
check("highs: white noise about 38 %, a 300 Hz hum about 0", 30 < fx.highs(rng.standard_normal(SR)) < 45
      and fx.highs(np.sin(2 * np.pi * 300 * np.arange(SR) / SR)) < 1, str(fx.highs(rng.standard_normal(SR))))
check("highs: too little sound gives None", fx.highs(np.zeros(100)) is None)

print(f"\n{sum(RESULTS)}/{len(RESULTS)} passed")
sys.exit(0 if all(RESULTS) else 1)
