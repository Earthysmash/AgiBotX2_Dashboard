"""Clean up the robot's raw microphone sound on this PC before speech-to-text (numpy only).

What was wrong with the raw sound (measured 2026-12-14, voice right in front of the robot):
  * choppy: the robot sends its 30 ms mic chunks one at a time or two at once with one stamp, and the bridge keeps
    only the newest message per topic (foxglove_bridge min_qos_depth 1), so about 15 % never arrive; joined as they
    came, the speech got shorter and clicked at every missing piece;
  * muffled ("like talking underwater"): the voice reaches the mics with its 1-4 kHz part 10-20 dB weaker than
    normal speech, plus fan rumble at 80-300 Hz while charging.
Steps: put every chunk at its robot stamp and patch the missing ones (join_chunks); line the 4 mics up and average
them (mix_mics); one STFT pass that cuts the rumble, lowers steady background noise and lifts 1-5 kHz (enhance);
normalise. It can't bring back sound the mics never picked up.
"""
import numpy as np

SR = 16000
N_FFT, HOP = 512, 128
PATCH_MAX = 3          # missing chunks in a row that get patched; a longer gap is left silent
GAP_MAX_S = 1.0        # a longer pause in the stream is shortened to this
XF = 64                # samples cross-faded at each side of a patch (4 ms)
LIFT_DB = 10.0         # 1-5 kHz lift: the robot's mics hear the voice's highs 10-20 dB weaker than normal
ALIGN_BAND = (300.0, 4000.0)   # Hz the mics are lined up on: the voice's band, above most of the fan's hum. The hum
                               # reaches all 4 mics at the same moment; lining up on it put a dark (low) voice out of
                               # step between the mics, and averaged, its highs cancelled (simulation 2026-12-14)


def join_chunks(chunks, channels, rate=SR, mics=None):
    """[(robot stamp in s or None, S16LE interleaved bytes)] -> (float32 (samples, channels), received, lost).

    The robot stamps a burst (one piece, or two sent at once) when it sends it: the stamp is the END of its sound,
    which covers the time since the previous stamp - all 171 steps of a real recording fit that, and none lost
    (2026-12-16; reading it as the start had a "lost" piece and a made-up patch in ~10 % of the sound). Pieces short
    of that time never came; a bridge with a queue of 1 kept the newest of a burst, so they are the start of it: that
    is where the patch goes - the last pitch period repeated and faded, cross-faded at both ends - instead of
    splicing the pieces together. A longer gap is a pause in the stream before the burst: silence. Without stamps the
    chunks are simply joined."""
    arrs = []
    for stamp, raw in chunks:
        n = len(raw) // (2 * channels)
        if n:
            a = np.frombuffer(raw[: n * 2 * channels], dtype="<i2").reshape(n, channels).astype(np.float32) / 32768.0
            arrs.append((stamp, a))
    if not arrs:
        return np.zeros((0, channels), np.float32), 0, 0
    size = len(arrs[0][1])
    dur = size / rate
    groups = []
    for stamp, a in arrs:
        if stamp is not None and groups and groups[-1][0] is not None and abs(stamp - groups[-1][0]) < dur / 4:
            groups[-1][1].append(a)
        else:
            groups.append((stamp, [a]))
    plan, lost = [], 0
    for i, (stamp, parts) in enumerate(groups):
        prev = groups[i - 1][0] if i else None
        if stamp is not None and prev is not None and stamp > prev:
            missing = int(round((stamp - prev) / dur)) - len(parts)
            if 0 < missing <= PATCH_MAX:
                lost += missing
                plan += [("patch", missing * size, missing)] + parts
                continue
            if missing > PATCH_MAX:
                lost += missing
                plan += [("gap", min(missing * size, int(GAP_MAX_S * rate)), missing)] + parts
                continue
        plan.extend(parts)
    total = sum(len(p) if isinstance(p, np.ndarray) else p[1] for p in plan)
    out = np.zeros((total, channels), np.float32)
    m = max(1, min(mics or channels, channels))
    pos, tail = 0, None
    for p in plan:
        if isinstance(p, np.ndarray):
            a = p
            if tail is not None:                       # the patch fades into the chunk that follows it
                x = min(len(tail), len(a))
                w = np.linspace(0.0, 1.0, x, dtype=np.float32)[:, None]
                a[:x] = a[:x] * w + tail[:x] * (1 - w)
                tail = None
            out[pos:pos + len(a)] = a
            pos += len(a)
        else:
            kind, n, slots = p
            if kind == "patch" and pos >= XF + 2 * (rate // 50):
                tail = _patch(out, pos, n, slots, m, rate)
            pos += n                                   # a "gap" stays silent
    return out, len(arrs), lost


def _period(x, rate=SR):
    """Pitch period in samples (50-400 Hz) at the end of x, or None when that stretch isn't voiced."""
    lo, hi = rate // 400, rate // 50
    x = np.asarray(x[-2 * hi:], dtype=np.float64)
    x = x - x.mean()
    if len(x) < hi + lo or not np.any(x):
        return None
    best, lag = 0.0, None
    for L in range(lo, min(hi, len(x) - lo)):
        a, b = x[L:], x[:-L]
        c = float(a @ b) / (np.sqrt(float(a @ a) * float(b @ b)) + 1e-12)
        if c > best:
            best, lag = c, L
    return lag if best > 0.5 else None


def _patch(out, pos, n, slots, mics, rate):
    """Fill out[pos:pos+n] from what came before: the last pitch period repeated (or, when unvoiced, the last
    stretch as it was), fading out; cross-fade out[pos-XF:pos] into it. Returns what it would continue with, for
    the next chunk to fade in over."""
    hist = out[max(0, pos - 2 * (rate // 50) - XF):pos]
    p = _period(hist[:, :mics].mean(axis=1), rate) or min(n, len(hist) - XF)
    j = np.arange(-XF, n + XF)
    src = pos - p + np.where(j < 0, j, j % p)
    seg = out[src].copy()
    env = np.linspace(1.0, max(0.3, 1.0 - 0.3 * slots), n + XF, dtype=np.float32)[:, None]
    seg[XF:] *= env
    w = np.linspace(0.0, 1.0, XF, dtype=np.float32)[:, None]
    out[pos - XF:pos] = out[pos - XF:pos] * (1 - w) + seg[:XF] * w
    out[pos:pos + n] = seg[XF:XF + n]
    return seg[XF + n:]


def mute_robot_voice(mics, refs, rate=SR, threshold_db=-60.0, frame=480, pad=3):
    """Silence the stretches where the robot's own speaker plays. Its 2 reference channels carry what it plays (about
    -90 dBFS when quiet); the raw mics pick that voice up loud - after "Lingxi Lingxi" the robot's "我来了" was in
    the recording and Whisper took the English request for Chinese. Frames whose references are louder than
    threshold_db, plus `pad` frames each side, are muted with short fades. -> (mics, seconds muted)."""
    if refs is None or len(refs) < frame or refs.ndim != 2 or refs.shape[1] == 0:
        return mics, 0.0
    k = len(refs) // frame
    e = 20 * np.log10(np.sqrt((refs[: k * frame].reshape(k, frame, -1) ** 2).mean(axis=(1, 2))) + 1e-9)
    active = e > threshold_db
    if not active.any():
        return mics, 0.0
    wide = active.copy()
    for s in range(1, pad + 1):
        wide[s:] |= active[:-s]
        wide[:-s] |= active[s:]
    gain = np.repeat(np.where(wide, 0.0, 1.0), frame)
    gain = np.concatenate([gain, np.full(len(mics) - len(gain), gain[-1] if len(gain) else 1.0)])[: len(mics)]
    ramp = np.ones(int(rate * 0.01)) / int(rate * 0.01)
    gain = np.convolve(gain, ramp, "same").astype(np.float32)
    return (mics * gain[:, None]).astype(np.float32), round(float(wide.sum()) * frame / rate, 2)


def _loud(x, frac=0.3, n=480):
    """Mask of the samples in the loudest `frac` of n-sample frames (speech rather than background)."""
    k = len(x) // n
    mask = np.zeros(len(x), bool)
    if k < 4:
        mask[:] = True
        return mask
    e = (x[: k * n].reshape(k, n) ** 2).mean(axis=1)
    mask[: k * n] = np.repeat(e >= np.percentile(e, 100 * (1 - frac)), n)
    return mask


def _delay(ref, sig, max_lag, rate=SR, band=ALIGN_BAND):
    """Samples sig lags ref, within +-max_lag: cross-correlation over the voice band, each frequency counting by how
    loud it is. (Whitened GCC-PHAT gave the hum's quiet frequencies as much say as the voice's and locked onto the
    hum: 0 of 9 right on a dark voice with a hum, 6 of 9 this way; both 40 of 40 on the robot simulation.)"""
    n = 1 << int(np.ceil(np.log2(len(ref) + len(sig))))
    r = np.fft.rfft(ref, n) * np.conj(np.fft.rfft(sig, n))
    f = np.fft.rfftfreq(n, 1 / rate)
    cc = np.fft.irfft(np.where((f >= band[0]) & (f <= band[1]), r, 0), n)
    cc = np.concatenate((cc[-max_lag:], cc[:max_lag + 1]))
    return int(np.argmax(np.abs(cc))) - max_lag


def mix_mics(chans, max_lag=24):
    """chans: (samples, mics) -> mono: each mic lined up to the loudest one (delay found on the loud, speech part,
    in the voice band) and averaged - the voice adds up, the mics' own hiss doesn't."""
    chans = np.asarray(chans, dtype=np.float32)
    if chans.ndim == 1 or chans.shape[1] == 1:
        return chans.reshape(-1).copy()
    k = int(np.argmax((chans * chans).mean(axis=0)))
    ref = chans[:, k]
    sel = _loud(ref)
    out = ref.astype(np.float64).copy()
    for j in range(chans.shape[1]):
        if j != k:
            out += np.roll(chans[:, j], _delay(ref[sel], chans[sel, j], max_lag))   # > 0: mic j is late
    return (out / chans.shape[1]).astype(np.float32)


def _stft(x):
    w = np.hanning(N_FFT + 1)[:-1].astype(np.float32)
    pad = np.pad(x, (N_FFT, N_FFT + HOP))
    frames = np.lib.stride_tricks.sliding_window_view(pad, N_FFT)[::HOP] * w
    return np.fft.rfft(frames, axis=1), w


def _istft(spec, w, length):
    frames = np.fft.irfft(spec, n=N_FFT, axis=1) * w
    out = np.zeros(HOP * (len(frames) - 1) + N_FFT, dtype=np.float64)
    norm = np.zeros_like(out)
    for i, f in enumerate(frames):
        out[i * HOP:i * HOP + N_FFT] += f
        norm[i * HOP:i * HOP + N_FFT] += w * w
    out /= np.maximum(norm, 1e-6)
    return out[N_FFT:N_FFT + length].astype(np.float32)


def lift(f, db=LIFT_DB):
    """Gain per frequency: none below 600 Hz, rising to +db at 2 kHz, flat to 5 kHz, half of it above 7 kHz."""
    rise = np.clip((np.asarray(f) - 600.0) / 1400.0, 0.0, 1.0)
    fall = 1.0 - 0.5 * np.clip((np.asarray(f) - 5000.0) / 2000.0, 0.0, 1.0)
    return 10 ** (db * rise * fall / 20)


def enhance(x, sr=SR, low_cut=150.0, over=2.0, floor=0.18, lift_db=LIFT_DB):
    """One STFT pass: rumble cut, noise reduction, the 1-5 kHz lift. The noise level of each frequency is its own
    quiet level (20th percentile over time), so it holds whether the voice pauses or not; the gain is power
    spectral subtraction (over-subtracted by `over`, never below `floor`), gentle enough to keep weak consonants."""
    x = np.asarray(x, dtype=np.float32)
    if len(x) < N_FFT:
        return x.copy()
    spec, w = _stft(x)
    pw = np.abs(spec) ** 2
    f = np.fft.rfftfreq(N_FFT, 1 / sr)
    noise = np.percentile(pw, 20, axis=0) / 0.2231            # 20th percentile of noise power = 0.223 x its mean
    noise = np.convolve(noise, np.ones(3) / 3, "same")
    g = np.sqrt(np.clip(1.0 - over * noise / np.maximum(pw, 1e-12), floor ** 2, 1.0))
    g = (g + np.roll(g, 1, axis=0) + np.roll(g, -1, axis=0)) / 3.0          # smooth over time: less "musical noise"
    hp = np.clip((f - low_cut * 0.6) / (low_cut * 0.4), 0.0, 1.0)          # 0 below 90 Hz, 1 above 150 Hz
    return _istft(spec * g * hp * lift(f, lift_db), w, len(x))


def normalize(x, peak=0.7):
    x = np.asarray(x, dtype=np.float32)
    m = float(np.max(np.abs(x))) if len(x) else 0.0
    return (x * (peak / m)).astype(np.float32) if m > 1e-6 else x


def clean(chans, sr=SR):
    """Mic channels (samples, mics), already joined and at 16 kHz -> cleaned mono for speech-to-text and listening."""
    return normalize(enhance(mix_mics(chans), sr))


def resample(x, rate, to=SR):
    """Linear resampling of mono (n,) or multi-channel (n, ch) sound; unchanged when the rate already matches."""
    x = np.asarray(x, dtype=np.float32)
    if rate == to or len(x) == 0:
        return x
    t = np.arange(0, len(x), rate / to)
    if x.ndim == 1:
        return np.interp(t, np.arange(len(x)), x).astype(np.float32)
    return np.stack([np.interp(t, np.arange(len(x)), x[:, c]) for c in range(x.shape[1])], axis=1).astype(np.float32)


def highs(x, sr=SR):
    """How much of the voice is in 1-4 kHz (%), over the loudest 30 % of 30 ms frames: normal speech has roughly
    15-30 %, the robot's raw mics a few %. None for too little sound."""
    x = np.asarray(x, dtype=np.float32)
    n = int(0.03 * sr)
    if len(x) < 4 * n:
        return None
    fr = x[: len(x) // n * n].reshape(-1, n)
    e = (fr * fr).mean(axis=1)
    p = (np.abs(np.fft.rfft(fr[e >= np.percentile(e, 70)] * np.hanning(n), axis=1)) ** 2).sum(axis=0)
    f = np.fft.rfftfreq(n, 1 / sr)
    tot = float(p[f >= 80].sum())
    return round(100 * float(p[(f >= 1000) & (f < 4000)].sum()) / tot, 1) if tot > 0 else None


def band_share(x, sr=SR):
    """How the energy splits by band (diagnostics)."""
    x = np.asarray(x, dtype=np.float32)
    if len(x) < 64:
        return {}
    f = np.fft.rfftfreq(len(x), 1 / sr)
    p = np.abs(np.fft.rfft(x * np.hanning(len(x)))) ** 2
    tot = p[f >= 80].sum() + 1e-12
    return {name: round(float(p[(f >= lo) & (f < hi)].sum() / tot), 3) for name, (lo, hi) in
            (("80-300", (80, 300)), ("300-1k", (300, 1000)), ("1-2k", (1000, 2000)), ("2-4k", (2000, 4000)), ("4-8k", (4000, 8000)))}
