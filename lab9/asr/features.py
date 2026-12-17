
import numpy as np
from scipy.fft import rfft, dct
from scipy.signal import lfilter, resample_poly

FS = 22050
WIN = 512
HOP = 220
N_MELS = 26
N_MFCC = 13
N_FEAT = 3 * N_MFCC
PAD = WIN // 2


def to_fs(x: np.ndarray, sr: int) -> np.ndarray:
    
    x = np.asarray(x, dtype=np.float32)
    if x.ndim > 1:
        x = x.mean(axis=1)
    if sr == FS:
        return x
    from math import gcd
    g = gcd(int(sr), FS)
    return resample_poly(x, FS // g, int(sr) // g).astype(np.float32)


def frames(x: np.ndarray, win: int = WIN, hop: int = HOP) -> np.ndarray:
    
    pad = np.pad(x, (win // 2, win // 2 + hop))
    n = 1 + len(x) // hop
    idx = np.arange(win)[None, :] + hop * np.arange(n)[:, None]
    return pad[idx]


_FB_CACHE: dict[tuple, np.ndarray] = {}


def _warp(f: np.ndarray, alpha: float, fs: int = FS) -> np.ndarray:
    
    if abs(alpha - 1.0) < 1e-9:
        return f
    top = fs / 2
    f0 = 0.85 * top * min(1.0, 1.0 / alpha)
    out = np.where(f <= f0, alpha * f,
                   alpha * f0 + (f - f0) * (top - alpha * f0) / max(top - f0, 1e-9))
    return out


def filterbank(alpha: float = 1.0, n_mels: int = N_MELS, n_fft: int = WIN,
               fs: int = FS, fmin: float = 80, fmax: float = 8000) -> np.ndarray:
    
    key = (round(alpha, 4), n_mels, n_fft, fs, fmin, fmax)
    if key in _FB_CACHE:
        return _FB_CACHE[key]
    mel = lambda f: 2595 * np.log10(1 + f / 700)
    imel = lambda m: 700 * (10 ** (m / 2595) - 1)
    pts = imel(np.linspace(mel(fmin), mel(fmax), n_mels + 2))
    bins = np.fft.rfftfreq(n_fft, 1 / fs)
    warped = _warp(bins, alpha, fs)
    fb = np.zeros((n_mels, len(bins)))
    for m in range(n_mels):
        l, c, r = pts[m], pts[m + 1], pts[m + 2]
        fb[m] = np.clip(np.minimum((warped - l) / (c - l), (r - warped) / (r - c)), 0, None)
    _FB_CACHE[key] = fb
    return fb


def mfcc(x: np.ndarray, alpha: float = 1.0, n: int = N_MFCC) -> np.ndarray:
    
    y = lfilter([1, -0.97], [1], x)
    fr = frames(y) * np.hamming(WIN)
    spec = np.abs(rfft(fr, axis=1)) ** 2
    mel = np.log(spec @ filterbank(alpha).T + 1e-8)
    c = dct(mel, type=2, axis=1, norm='ortho')[:, :n]
    c[:, 0] = np.log(np.sum(fr ** 2, axis=1) + 1e-8)
    return c


def deltas(c: np.ndarray, k: int = 2) -> np.ndarray:
    
    pad = np.pad(c, ((k, k), (0, 0)), mode='edge')
    num = sum(i * (pad[k + i: len(c) + k + i] - pad[k - i: len(c) + k - i])
              for i in range(1, k + 1))
    return num / (2 * sum(i * i for i in range(1, k + 1)))


def features(x: np.ndarray, alpha: float = 1.0, cmvn: bool = True) -> np.ndarray:
    
    c = mfcc(x, alpha)
    d = deltas(c)
    dd = deltas(d)
    f = np.hstack([c, d, dd])
    if cmvn:
        std = f.std(axis=0)
        f = (f - f.mean(axis=0)) / np.maximum(std, 1e-3)
    return f.astype(np.float32)


def energy_db(x: np.ndarray, win: int = WIN, hop: int = HOP, fs: int = FS) -> np.ndarray:
    
    fr = frames(x, win, hop)
    return 10 * np.log10(np.mean(fr.astype(np.float64) ** 2, axis=1) + 1e-12)


def vad(x: np.ndarray, fs: int = FS, min_speech: float = 0.06,
        bridge: float = 0.30, margin: float = 0.15):
    x = np.asarray(x, dtype=np.float32)
    if fs != FS:
        x = to_fs(x, fs)
    if len(x) < WIN:
        return 0, len(x), np.zeros(1, np.float32), np.zeros(1, bool)
    e = energy_db(x)
    noise = float(np.percentile(e, 10))
    thresh = noise + max(6.0, 0.3 * (float(e.max()) - noise))
    mask = e > thresh
    hop = HOP
    gap = int(round(bridge * FS / hop))
    idx = np.where(mask)[0]
    if len(idx):
        bridges = []
        for a, b in zip(idx[:-1], idx[1:]):
            if 1 < b - a <= gap:
                bridges.append((a, b))
        for a, b in bridges:
            mask[a:b + 1] = True
    min_len = int(round(min_speech * FS / hop))
    idx = np.where(mask)[0]
    if len(idx) == 0:
        return len(x) // 2, len(x) // 2, e, mask
    segs, start = [], idx[0]
    prev = idx[0]
    for i in idx[1:]:
        if i > prev + 1:
            segs.append((start, prev))
            start = i
        prev = i
    segs.append((start, prev))
    segs = [s for s in segs if s[1] - s[0] + 1 >= min_len] or [max(segs, key=lambda s: s[1] - s[0])]
    a, b = segs[0][0], segs[-1][1]
    m = int(round(margin * FS / hop))
    a = max(0, a - m)
    b = min(len(x), (b + 1) * hop + PAD + m * hop)
    return int(a * hop), int(b), e, mask
