import numpy as np

from .features import FS, to_fs

PAD = 0.25
MIN_PHRASE = 0.4


def read_any(data_or_path):
    import io
    import soundfile as sf
    src = io.BytesIO(data_or_path) if isinstance(data_or_path, (bytes, bytearray)) else data_or_path
    x, sr = sf.read(src, dtype='float32', always_2d=True)
    return to_fs(x.mean(axis=1), sr)


def split_phrases(x: np.ndarray, count: int | None = None, min_gap: float = 1.0):
    w = FS // 100
    n = len(x) // w
    if n < 10:
        return []
    e = 10 * np.log10(np.mean(x[: n * w].reshape(n, w) ** 2, axis=1) + 1e-12)
    floor, top = np.percentile(e, 10), np.percentile(e, 95)
    thr = floor + max(10.0, 0.3 * (top - floor))
    speech = e > thr
    gaps, k = [], 0
    while k < n:
        if not speech[k]:
            j = k
            while j < n and not speech[j]:
                j += 1
            if k > 0 and j < n:
                gaps.append((k, j))
            k = j
        else:
            k += 1
    if count:
        cut = sorted(sorted(gaps, key=lambda g: g[1] - g[0], reverse=True)[: max(count - 1, 0)])
    else:
        cut = [g for g in gaps if (g[1] - g[0]) * 0.01 >= min_gap]
    voiced = np.flatnonzero(speech)
    if not len(voiced):
        return []
    bounds = [voiced[0]] + [v for g in cut for v in g] + [voiced[-1] + 1]
    out = []
    for a, b in zip(bounds[::2], bounds[1::2]):
        seg = np.flatnonzero(speech[a:b])
        if not len(seg):
            continue
        s, t = a + seg[0], a + seg[-1] + 1
        if (t - s) * 0.01 < MIN_PHRASE:
            continue
        out.append((max(0, s * w - int(PAD * FS)), min(len(x), t * w + int(PAD * FS))))
    return out


def check_lengths(pieces, texts):
    if not pieces:
        return []
    dur = np.array([(b - a) / FS - 2 * PAD for a, b in pieces])
    chars = np.array([max(len(t), 1) for t in texts], float)
    rate = dur / chars
    med = np.median(rate)
    return [k for k, r in enumerate(rate) if r > 1.8 * med or r < med / 1.8]
