import numpy as np
from scipy.fft import rfft, irfft, dct
from scipy.signal import lfilter, resample_poly

FS = 22050
HOP = 110
WIN = 512


def to_fs(x: np.ndarray, sr: int) -> np.ndarray:
    if sr == FS:
        return x.astype(np.float32)
    from math import gcd
    g = gcd(sr, FS)
    return resample_poly(x, FS // g, sr // g).astype(np.float32)


def frames(x: np.ndarray, win=WIN, hop=HOP) -> np.ndarray:
    pad = np.pad(x, (win // 2, win // 2 + hop))
    n = 1 + (len(x)) // hop
    idx = np.arange(win)[None, :] + hop * np.arange(n)[:, None]
    return pad[idx]


_MEL_CACHE = {}


def mel_filterbank(n_mels=26, n_fft=WIN, fs=FS, fmin=80, fmax=8000):
    key = (n_mels, n_fft, fs, fmin, fmax)
    if key in _MEL_CACHE:
        return _MEL_CACHE[key]
    mel = lambda f: 2595 * np.log10(1 + f / 700)
    imel = lambda m: 700 * (10 ** (m / 2595) - 1)
    pts = imel(np.linspace(mel(fmin), mel(fmax), n_mels + 2))
    bins = np.fft.rfftfreq(n_fft, 1 / fs)
    fb = np.zeros((n_mels, len(bins)))
    for m in range(n_mels):
        l, c, r = pts[m], pts[m + 1], pts[m + 2]
        fb[m] = np.clip(np.minimum((bins - l) / (c - l), (r - bins) / (r - c)), 0, None)
    _MEL_CACHE[key] = fb
    return fb


def mfcc(x: np.ndarray, n=13, with_energy=True) -> np.ndarray:
    y = lfilter([1, -0.97], [1], x)
    fr = frames(y) * np.hamming(WIN)
    spec = np.abs(rfft(fr, axis=1)) ** 2
    mel = np.log(spec @ mel_filterbank().T + 1e-8)
    c = dct(mel, type=2, axis=1, norm='ortho')[:, :n]
    if with_energy:
        c[:, 0] = np.log(np.sum(fr ** 2, axis=1) + 1e-8)
    return c


def deltas(c: np.ndarray, k=2) -> np.ndarray:
    pad = np.pad(c, ((k, k), (0, 0)), mode='edge')
    num = sum(i * (pad[k + i: len(c) + k + i] - pad[k - i: len(c) + k - i]) for i in range(1, k + 1))
    return num / (2 * sum(i * i for i in range(1, k + 1)))


def yin_f0(x: np.ndarray, fmin=60.0, fmax=420.0, thr=0.15, win=None):
    tmax = int(FS / fmin)
    tmin = int(FS / fmax)
    w = win or 2 * tmax
    fr = frames(x, win=w + tmax)
    n = fr.shape[0]
    nfft = 1 << int(np.ceil(np.log2(2 * (w + tmax))))
    X = rfft(fr, nfft, axis=1)
    acf = irfft(X * np.conj(X), nfft, axis=1)[:, : tmax + 1]
    cs = np.cumsum(fr ** 2, axis=1)
    e0 = cs[:, w - 1]
    et = np.stack([cs[:, w - 1 + t] - (cs[:, t - 1] if t else 0) for t in range(tmax + 1)], axis=1)
    d = e0[:, None] + et - 2 * acf
    d[:, 0] = 0
    cum = np.cumsum(d[:, 1:], axis=1) / np.arange(1, tmax + 1)
    dn = np.ones_like(d)
    dn[:, 1:] = d[:, 1:] / (cum + 1e-12)
    f0 = np.zeros(n)
    conf = np.ones(n)
    for k in range(n):
        row = dn[k]
        cand = np.where(row[tmin:tmax] < thr)[0]
        if len(cand):
            t = cand[0] + tmin
            while t + 1 < tmax and row[t + 1] < row[t]:
                t += 1
        else:
            t = int(np.argmin(row[tmin:tmax])) + tmin
        if 1 <= t < tmax:
            a, b, c = row[t - 1], row[t], row[t + 1]
            den = a - 2 * b + c
            tt = t + 0.5 * (a - c) / den if abs(den) > 1e-12 else t
        else:
            tt = t
        conf[k] = row[t]
        f0[k] = FS / tt
    energy = np.sqrt(e0 / w)
    voiced = (conf < 0.3) & (energy > 0.02 * np.max(energy))
    from scipy.signal import medfilt
    f0 = np.where(voiced, f0, 0)
    f0s = medfilt(f0, 5)
    voiced = medfilt(voiced.astype(float), 5) > 0.5
    f0 = np.where(voiced, np.where(f0s > 0, f0s, f0), 0)
    return f0, voiced


def lpc(x: np.ndarray, order: int) -> np.ndarray:
    r = np.correlate(x, x, 'full')[len(x) - 1: len(x) + order]
    a = np.zeros(order + 1)
    a[0] = 1
    e = r[0] + 1e-9
    for i in range(1, order + 1):
        k = -(r[i] + np.dot(a[1:i], r[i - 1:0:-1])) / e
        a[1:i + 1] = a[1:i + 1] + k * a[i - 1::-1][:i]
        e *= 1 - k * k
    return a


def formants(seg: np.ndarray, fs=FS, n=3):
    if len(seg) < 400:
        return None
    y = resample_poly(seg, 1, 2)
    sr = fs / 2
    y = lfilter([1, -0.63], [1], y) * np.hamming(len(y))
    a = lpc(y, 12)
    roots = [r for r in np.roots(a) if np.imag(r) > 0]
    fr = np.angle(roots) * sr / (2 * np.pi)
    bw = -sr / np.pi * np.log(np.abs(roots))
    cand = sorted(f for f, b in zip(fr, bw) if 150 < f < 4500 and b < 500)
    return cand[:n] if len(cand) >= n else None
