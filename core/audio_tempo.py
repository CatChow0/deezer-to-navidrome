"""The tempo of a track, measured from its audio, since almost no file carries it
in its tags. Read only: a file is never changed.

Beats show up as sudden rises in the spectrum (spectral flux), and the delay at
which that signal best repeats gives the tempo. The result may land on half or
double the real tempo, as with any such method: tempo_distance treats those as
the same tempo."""
import io
import logging
import math

logger = logging.getLogger(__name__)

SAMPLE_RATE = 22050
FRAME = 1024
HOP = 256
MIN_BPM, MAX_BPM = 50, 220
PREFERRED_BPM = 120
EXCERPT_SECONDS = 60
MIN_SECONDS = 8


def _libraries():
    """Imported on demand: only analysis needs them, not the rest of the app."""
    import numpy
    import soundfile

    return numpy, soundfile


def _resampled(np, samples, rate):
    samples = np.asarray(samples, dtype="float32")
    if rate != SAMPLE_RATE:
        positions = np.arange(0, len(samples), rate / SAMPLE_RATE)
        samples = np.interp(positions, np.arange(len(samples)), samples).astype("float32")
    return samples


def _magnitudes(np, samples):
    """|FFT| of overlapping windows of a signal at SAMPLE_RATE: one row per frame."""
    # float32 all along: half the memory per thread, and the same tempo on 90 real files out of 90.
    frames = np.lib.stride_tricks.sliding_window_view(samples, FRAME)[::HOP] * np.hanning(FRAME).astype("float32")
    return np.abs(np.fft.rfft(frames, axis=1))


def estimate(samples, rate):
    """Beats per minute of a mono signal, or None when it has no usable pulse."""
    np, _ = _libraries()
    samples = np.asarray(samples, dtype="float32")
    if len(samples) < MIN_SECONDS * rate or not np.any(np.abs(samples) > 1e-4):
        return None
    samples = _resampled(np, samples, rate)
    spectrum = np.log1p(10 * _magnitudes(np, samples))
    flux = np.maximum(0, np.diff(spectrum, axis=0)).sum(axis=1)
    flux = np.maximum(flux - np.convolve(flux, np.ones(32) / 32, mode="same"), 0)
    repeats = np.fft.irfft(np.abs(np.fft.rfft(flux, 2 * len(flux))) ** 2)[: len(flux)]
    if repeats[0] <= 0:
        return None
    frames_per_second = SAMPLE_RATE / HOP
    lags = np.arange(int(frames_per_second * 60 / MAX_BPM), int(frames_per_second * 60 / MIN_BPM))
    bpm = 60 * frames_per_second / lags
    preference = np.exp(-0.5 * (np.log2(bpm / PREFERRED_BPM) / 0.9) ** 2)
    return round(float(bpm[np.argmax(repeats[lags] / repeats[0] * preference)]), 1)


def _read(source):
    np, soundfile = _libraries()
    with soundfile.SoundFile(source) as audio:
        wanted = EXCERPT_SECONDS * audio.samplerate
        # The middle of a song, not its intro.
        if audio.seekable() and len(audio) > wanted:
            audio.seek((len(audio) - wanted) // 2)
        samples = audio.read(wanted, dtype="float32", always_2d=True)
        return samples.mean(axis=1), audio.samplerate


def file_tempo(path):
    """Tempo of an audio file; None when it cannot be read or has no pulse."""
    try:
        return estimate(*_read(str(path)))
    except Exception as e:
        logger.info("No tempo for %s: %s", path, e)
        return None


def data_tempo(data):
    """Tempo of audio held in memory, such as a Deezer preview."""
    # The audio library refuses the empty tag Deezer previews start with.
    if data[:3] == b"ID3":
        start = data.find(b"\xff\xfb")
        data = data[start:] if start > 0 else data
    try:
        return estimate(*_read(io.BytesIO(data)))
    except Exception as e:
        logger.info("No tempo for a preview: %s", e)
        return None


# --- How a track sounds where it starts and where it ends (for Reorder) --------
# A transition is the end of one track against the start of the next, so each file
# gets three looks: its intro, its outro (both past any silence) and its middle.

WINDOW_SECONDS = 20
SEEK_SECONDS = 40           # how much of each end is read to find where the sound starts or stops
SILENCE_DB = -50
BANDS = 8
BAND_LOW, BAND_HIGH = 40, 11025
# shortcut: normalisation bounds set by ear on a few files; recalibrate on a real library if labels feel off.
LOUD_DB = (-30.0, -6.0)
ATTACK = (0.02, 0.25)       # mean rise of the log spectrum per bin and frame
BRIGHT_HZ = (300.0, 4000.0)


def _clip01(value) -> float:
    return float(min(1.0, max(0.0, value)))


def _frame_db(np, samples):
    """Loudness of each FRAME-long frame, in dBFS."""
    if len(samples) < FRAME:
        return np.array([-120.0])
    frames = np.lib.stride_tricks.sliding_window_view(samples, FRAME)[::FRAME]
    return 20 * np.log10(np.sqrt((frames ** 2).mean(axis=1)) + 1e-9)


def describe(samples, rate):
    """{"energy": 0..1, "bands": 8 shares summing to 1} of a mono excerpt, or None
    when it is silent or too short. Energy blends loudness, how often sound attacks,
    and brightness; the bands are the shape of its spectrum, on a log scale."""
    np, _ = _libraries()
    samples = _resampled(np, samples, rate)
    if len(samples) < 2 * FRAME or not np.any(np.abs(samples) > 1e-4):
        return None
    magnitudes = _magnitudes(np, samples)
    power = (magnitudes ** 2).mean(axis=0)
    freqs = np.fft.rfftfreq(FRAME, 1 / SAMPLE_RATE)
    loud = 20 * math.log10(float(np.sqrt((samples ** 2).mean())) + 1e-9)
    log_spectrum = np.log1p(10 * magnitudes)
    attack = float(np.maximum(0, np.diff(log_spectrum, axis=0)).mean()) if len(log_spectrum) > 1 else 0.0
    centroid = float((freqs * power).sum() / max(power.sum(), 1e-12))
    energy = (
        _clip01((loud - LOUD_DB[0]) / (LOUD_DB[1] - LOUD_DB[0]))
        + _clip01((attack - ATTACK[0]) / (ATTACK[1] - ATTACK[0]))
        + _clip01(math.log2(max(centroid, 1) / BRIGHT_HZ[0]) / math.log2(BRIGHT_HZ[1] / BRIGHT_HZ[0]))
    ) / 3
    edges = np.geomspace(BAND_LOW, BAND_HIGH, BANDS + 1)
    shares = np.array([power[(freqs >= lo) & (freqs < hi)].sum() for lo, hi in zip(edges, edges[1:])])
    total = shares.sum()
    if total <= 0:
        return None
    return {"energy": round(energy, 3), "bands": [round(float(s), 4) for s in shares / total]}


def _sounding(np, samples, rate, from_end=False):
    """`samples` cut to WINDOW_SECONDS where sound starts (or, from_end, where it stops)."""
    db = _frame_db(np, samples)
    loud = np.nonzero(db > SILENCE_DB)[0]
    if not len(loud):
        return samples[:0]
    wanted = WINDOW_SECONDS * rate
    if from_end:
        stop = (loud[-1] + 1) * FRAME
        return samples[max(0, stop - wanted):stop]
    start = loud[0] * FRAME
    return samples[start:start + wanted]


def sound_profile(path):
    """{"intro", "outro", "body"}, each describe()d, of an audio file; None when it
    cannot be read. A part that is silent is None."""
    try:
        np, soundfile = _libraries()
        with soundfile.SoundFile(str(path)) as audio:
            rate, length = audio.samplerate, len(audio)
            reach = SEEK_SECONDS * rate

            def window(start, count):
                if audio.seekable():
                    audio.seek(max(0, start))
                elif start > 0:
                    return None
                return audio.read(count, dtype="float32", always_2d=True).mean(axis=1)

            if not audio.seekable():
                # A stream that cannot seek is read whole, once (shortcut: a very long one costs memory).
                whole = window(0, length if length > 0 else -1)
                head, tail, middle = whole[:reach], whole[-reach:], whole[max(0, len(whole) // 2 - WINDOW_SECONDS * rate // 2):][:WINDOW_SECONDS * rate]
            else:
                head = window(0, reach)
                tail = window(length - reach, reach)
                middle = window((length - WINDOW_SECONDS * rate) // 2, WINDOW_SECONDS * rate)
        return {
            "intro": describe(_sounding(np, head, rate), rate),
            "outro": describe(_sounding(np, tail, rate, from_end=True), rate),
            "body": describe(middle, rate),
        }
    except Exception as e:
        logger.info("No sound profile for %s: %s", path, e)
        return None


def tempo_distance(a, b) -> float:
    """How far apart two tempos are, in octaves; half and double count as equal."""
    gap = abs(math.log2(a / b)) % 1
    return min(gap, 1 - gap)


def tempo_fit(bpm, seeds, width=0.07):
    """From 0 to 1, how well a tempo sits among weighted (bpm, weight) seeds, or
    None when either is unknown. Each seed counts by its weight instead of being
    averaged, so a few rarely played tracks that stand out barely matter, and two
    distinct tempos stay two."""
    known = [(tempo, weight) for tempo, weight in seeds if tempo and weight > 0]
    if not bpm or not known:
        return None
    total = sum(weight for _, weight in known)
    return sum(
        weight * math.exp(-0.5 * (tempo_distance(bpm, tempo) / width) ** 2) for tempo, weight in known
    ) / total


# --- Loudness, for ReplayGain -------------------------------------------------

REFERENCE_LUFS = -18.0   # ReplayGain 2
SEGMENT_S = 0.1          # gating blocks are 4 segments (400 ms) long, one segment apart


IMPULSE = 8192          # samples of the K-weighting's impulse response kept: it has died out long before


def _biquad(np, freqs, rate, b, a):
    z = np.exp(-2j * np.pi * freqs / rate)
    return (b[0] + b[1] * z + b[2] * z * z) / (a[0] + a[1] * z + a[2] * z * z)


def _k_impulse(np, rate):
    """BS.1770's K-weighting (high shelf then high-pass) at this rate as an impulse
    response, with the coefficients libebur128 derives: the standard's at 48 kHz."""
    freqs = np.fft.rfftfreq(16 * IMPULSE, 1 / rate)
    k = np.tan(np.pi * 1681.974450955533 / rate)
    q, vh = 0.7071752369554196, 10 ** (3.999843853973347 / 20)
    vb = vh ** 0.4996667741545416
    a0 = 1 + k / q + k * k
    shelf = _biquad(np, freqs, rate, ((vh + vb * k / q + k * k) / a0, 2 * (k * k - vh) / a0, (vh - vb * k / q + k * k) / a0),
                    (1, 2 * (k * k - 1) / a0, (1 - k / q + k * k) / a0))
    k, q = np.tan(np.pi * 38.13547087602444 / rate), 0.5003270373238773
    a0 = 1 + k / q + k * k
    high_pass = _biquad(np, freqs, rate, (1, -2, 1), (1, 2 * (k * k - 1) / a0, (1 - k / q + k * k) / a0))
    return np.fft.irfft(shelf * high_pass)[:IMPULSE]


def loudness(path):
    """(gain in dB to reach -18 LUFS, sample peak) of a whole file, by EBU R128 /
    ITU-R BS.1770 gating; None when unreadable, silent or shorter than 400 ms.
    Read in blocks, never whole in memory; the file is not changed. The filter runs
    as an FFT convolution (overlap-add): numpy has no IIR filter, scipy is not needed."""
    np, soundfile = _libraries()
    try:
        with soundfile.SoundFile(str(path)) as audio:
            if audio.channels > 2:
                return None   # BS.1770 weighs surround channels and leaves out the LFE: not done here
            rate = audio.samplerate
            size = int(rate * SEGMENT_S)
            chunk = size * 100
            impulse = _k_impulse(np, rate)
            nfft = 1 << (chunk + IMPULSE - 1).bit_length()
            response = np.fft.rfft(impulse, nfft)[:, None]
            carry = pending = None
            energies, peak = [], 0.0
            for block in audio.blocks(blocksize=chunk, dtype="float64", always_2d=True):
                peak = max(peak, float(np.abs(block).max(initial=0.0)))
                out = np.fft.irfft(np.fft.rfft(block, nfft, axis=0) * response, nfft, axis=0)[:len(block) + IMPULSE - 1]
                if carry is not None:
                    out[:len(carry)] += carry
                carry, out = out[len(block):], out[:len(block)]
                if pending is not None:
                    out = np.concatenate([pending, out])
                count = len(out) // size
                pending = out[count * size:]
                if count:
                    energies.append((out[:count * size] ** 2).reshape(count, size, -1).mean(axis=1).sum(axis=1))
    except Exception as e:
        logger.debug("No loudness for %s: %s", path, e)
        return None
    if not energies:
        return None
    segments = np.concatenate(energies)
    if len(segments) < 4:
        return None
    blocks = np.convolve(segments, np.ones(4) / 4, mode="valid")
    with np.errstate(divide="ignore"):
        loud = -0.691 + 10 * np.log10(blocks)
    kept = blocks[loud > -70]
    if not len(kept):
        return None
    kept = kept[-0.691 + 10 * np.log10(kept) > -0.691 + 10 * np.log10(kept.mean()) - 10]
    integrated = -0.691 + 10 * np.log10(kept.mean())
    return round(float(REFERENCE_LUFS - integrated), 2), round(peak, 6)
