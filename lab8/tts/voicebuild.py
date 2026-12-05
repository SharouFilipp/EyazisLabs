import json
import os
import sys
import time

import numpy as np
import soundfile as sf
from scipy.signal import butter, sosfiltfilt

from . import align, klatt
from .features import FS, HOP, to_fs, mfcc, formants
from .phones import is_vowel, VOWELS, SONORANTS
from .prosody import build, ProsodyParams
from .psola import pitch_marks, TAPS
from .textnorm import normalize

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, 'data', 'recording_script.json')
PAUSE_EDGE = int(0.06 * FS)


def load_recording(path: str, return_offset: bool = False):
    x, sr = sf.read(path, dtype='float32', always_2d=True)
    x = x.mean(axis=1)
    method = clean_method(path)
    if method == 'rnnoise':
        x = rnnoise_clean(x, sr)
    x = to_fs(x, sr)
    x = sosfiltfilt(butter(2, 60, 'high', fs=FS, output='sos'), x)
    if method != 'none':
        x = denoise(x)
    fr = len(x) // HOP
    e = np.array([np.sqrt(np.mean(x[i * HOP:(i + 1) * HOP] ** 2) + 1e-12) for i in range(fr)])
    db = 20 * np.log10(e + 1e-9)
    thr = db.max() - 38
    voiced = np.where(db > thr)[0]
    a = 0
    if len(voiced):
        a = max(0, (voiced[0] - 24) * HOP)
        b = min(len(x), (voiced[-1] + 25) * HOP)
        x = x[a:b]
    fr = len(x) // HOP
    if fr > 4:
        e = np.sqrt(np.mean(x[: fr * HOP].reshape(fr, HOP) ** 2, axis=1) + 1e-12)
        speech = np.percentile(e, 90)
    else:
        speech = np.sqrt(np.mean(x ** 2) + 1e-12)
    k = SPEECH_LEVEL / (speech + 1e-9)
    k = min(k, 0.95 / (np.max(np.abs(x)) + 1e-9))
    y = (x * k).astype(np.float32)
    return (y, a) if return_offset else y


SPEECH_LEVEL = 0.2
CLEAN_METHODS = ('spectral', 'rnnoise', 'none')


def voice_settings(voice_dir: str) -> dict:
    p = os.path.join(voice_dir, 'settings.json')
    try:
        return json.load(open(p, encoding='utf-8'))
    except (OSError, ValueError):
        return {}


def save_voice_settings(voice_dir: str, **kw):
    d = voice_settings(voice_dir)
    d.update(kw)
    os.makedirs(voice_dir, exist_ok=True)
    json.dump(d, open(os.path.join(voice_dir, 'settings.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)


def clean_method(path: str) -> str:
    m = voice_settings(os.path.dirname(os.path.dirname(os.path.abspath(path)))).get('clean', 'spectral')
    if m == 'rnnoise' and not rnnoise_available():
        return 'spectral'
    return m if m in CLEAN_METHODS else 'spectral'


def rnnoise_available() -> bool:
    import importlib.util
    return importlib.util.find_spec('pyrnnoise') is not None


RNNOISE_DELAY = 960


def rnnoise_clean(x: np.ndarray, sr: int) -> np.ndarray:
    from math import gcd
    from scipy.signal import resample_poly
    from pyrnnoise import RNNoise
    g = gcd(int(sr), 48000)
    y = resample_poly(x, 48000 // g, sr // g) if sr != 48000 else x
    n = len(y)
    pcm = np.clip(np.r_[y, np.zeros(RNNOISE_DELAY + 480)] * 32767, -32768, 32767).astype(np.int16)
    frames = [f for _, f in RNNoise(sample_rate=48000).denoise_chunk(pcm[None, :], partial=True)]
    out = np.concatenate(frames, axis=1)[0].astype(np.float32) / 32767
    out = out[RNNOISE_DELAY: RNNOISE_DELAY + n]
    if len(out) < n:
        out = np.r_[out, np.zeros(n - len(out), np.float32)]
    if sr == 48000:
        return out
    z = resample_poly(out, sr // g, 48000 // g).astype(np.float32)
    return np.r_[z, np.zeros(max(0, len(x) - len(z)), np.float32)][: len(x)]


def denoise(x: np.ndarray, over: float = 1.5, floor: float = 0.18) -> np.ndarray:
    from scipy.signal import stft, istft
    if len(x) < FS // 4:
        return x
    nper = 512
    _, _, X = stft(x, FS, nperseg=nper, noverlap=nper * 3 // 4)
    mag = np.abs(X)
    en = mag.sum(axis=0)
    quiet = en <= np.percentile(en, 10)
    if quiet.sum() < 3:
        return x
    N = np.mean(mag[:, quiet], axis=1, keepdims=True)
    G = np.clip(1 - over * N / (mag + 1e-12), floor, 1.0)
    for t in range(1, G.shape[1]):
        G[:, t] = np.maximum(G[:, t], 0.6 * G[:, t - 1])
    _, y = istft(X * G, FS, nperseg=nper, noverlap=nper * 3 // 4)
    return y[: len(x)].astype(np.float32)


def voicing_hint(phones, starts, n_frames, edge=2):
    h = np.zeros(n_frames, bool)
    bnd = list(starts) + [n_frames]
    for k, p in enumerate(phones):
        if is_vowel(p.label) or p.label in SONORANTS:
            e = 0 if p.label in TAPS else edge
            a, b = bnd[k] + e, bnd[k + 1] - e
            if b > a:
                h[a:b] = True
    return h


def check_recording(x: np.ndarray, sr_ok=True) -> list[str]:
    issues = []
    if len(x) < FS * 0.6:
        issues.append('слишком короткая')
    noise = np.percentile(np.abs(x[: int(0.1 * FS)]), 95) if len(x) > FS * 0.1 else 0
    if noise > 0.08:
        issues.append('шумно: в начале записи громкий фон')
    return issues


def reference(text: str):
    utt = build(normalize(text), ProsodyParams())
    y = klatt.synthesize(utt)
    return utt, y


def build_voice(voice_dir: str, iters: int = 4, log=print, limit: int | None = None) -> dict:
    t_start = time.time()
    script = {it['id']: it for it in json.load(open(SCRIPT, encoding='utf-8'))['items']}
    rec_dir = os.path.join(voice_dir, 'recordings')
    files = sorted(f for f in os.listdir(rec_dir) if f.endswith('.wav'))
    utts = []
    for f in files:
        try:
            sid = int(os.path.splitext(f)[0])
        except ValueError:
            continue
        if sid not in script or (limit and sid > limit):
            continue
        x = load_recording(os.path.join(rec_dir, f))
        u, ref = reference(script[sid]['text'])
        labels = [p.label for p in u.phones]
        optional = [p.label == '_' and 0 < k < len(labels) - 1 for k, p in enumerate(u.phones)]
        utts.append({'id': sid, 'file': f, 'text': script[sid]['text'], 'x': x, 'utt': u, 'labels': labels,
                     'optional': optional, 'issues': check_recording(x), 'ref': ref})
    if not utts:
        raise RuntimeError('нет записей: положите WAV-файлы в ' + rec_dir)
    log(f'записей: {len(utts)}')

    for u in utts:
        X = align.feats(u['x'])
        R = align.feats(u['ref'])
        path, cost = align.dtw_path(R, X)
        ref_starts = (u['utt'].boundaries()[:-1] / 1000 * FS / HOP).astype(int)
        u['X'] = X
        u['starts'] = list(align.map_boundaries(path, ref_starts, len(X)))
        u['dtw_cost'] = float(cost)
        u['starts_dtw'] = list(u['starts'])
    log('шаг 0 (DTW по «роботу») — готово')

    models = align.PhoneModels(utts[0]['X'].shape[1])
    seg = {}
    for u in utts:
        for k, v in align.split_states(u['X'], u['labels'], u['starts']).items():
            seg.setdefault(k, []).extend(v)
    history = []
    for it in range(iters):
        models.fit(seg, var_floor=0.05)
        seg = {}
        shift = []
        for u in utts:
            if len(u['X']) < len(u['labels']) * align.N_STATES:
                continue
            starts, states = align.viterbi_align(u['X'], u['labels'], u['optional'], models)
            shift.append(np.mean(np.abs(np.array(starts) - np.array(u['starts']))) * HOP / FS * 1000)
            u['starts'] = starts
            u['states'] = states
            for k, v in align.state_segments(u['X'], u['labels'], starts, states).items():
                seg.setdefault(k, []).extend(v)
        history.append(round(float(np.mean(shift)), 2) if shift else 0.0)
        log(f'шаг {it + 1} (Витерби): границы сдвинулись в среднем на {history[-1]} мс')
    models.fit(seg, var_floor=0.05)
    for u in utts:
        ll = []
        for t, s in enumerate(u.get('states', [])):
            k, st = divmod(int(s), align.N_STATES)
            ll.append(models.loglik(u['X'][t:t + 1], (u['labels'][k], st))[0])
        u['avg_ll'] = float(np.mean(ll)) if ll else -1e9
    lls = np.array([u['avg_ll'] for u in utts])
    med, mad = np.median(lls), np.median(np.abs(lls - np.median(lls))) + 1e-6
    for u in utts:
        if u['avg_ll'] < med - 4 * mad:
            u['issues'].append('разметка неуверенная: возможно, фраза прочитана не так, как написано')

    audio_parts, offset = [], 0
    marks_all, mv_all, mp_all = [], [], []
    units = []
    unit_mfcc0, unit_mfcc1 = [], []
    phone_rms, phone_dur = {}, {}
    vowel_formants = {}
    f0_all = []
    align_out = []
    gap = np.zeros(int(0.05 * FS), np.float32)
    for u in utts:
        x = u['x']
        marks, mv, mp, f0, voiced = pitch_marks(x, voicing_hint(u['utt'].phones, u['starts'], len(x) // HOP + 1))
        f0_all += list(f0[voiced])
        M = mfcc(x)
        bounds = [s * HOP for s in u['starts']] + [len(x)]
        phs = u['utt'].phones
        seq = [(k, bounds[k], bounds[k + 1]) for k in range(len(phs)) if bounds[k + 1] > bounds[k]]
        align_out.append({'id': u['id'], 'file': u['file'], 'text': u['text'], 'issues': u['issues'],
                          'phones': [[phs[k].label, round(a / FS, 3), round(b / FS, 3)] for k, a, b in seq],
                          'phones_dtw': [[phs[k].label, round(u['starts_dtw'][k] * HOP / FS, 3)]
                                         for k in range(len(phs))]})
        for k, a, b in seq:
            lab = phs[k].label
            if lab != '_':
                phone_rms.setdefault(lab, []).append(float(np.sqrt(np.mean(x[a:b] ** 2) + 1e-12)))
                phone_dur.setdefault(lab, []).append((b - a) / FS * 1000)
            if is_vowel(lab) and phs[k].stressed and b - a > 0.06 * FS:
                mid = x[a + (b - a) // 4: b - (b - a) // 4]
                fm = formants(mid)
                if fm:
                    vowel_formants.setdefault(lab, []).append(fm)
        for q in range(len(seq) - 1):
            (ka, a0, a1), (kb, b0, b1) = seq[q], seq[q + 1]
            la, lb = phs[ka].label, phs[kb].label
            if la == '_' and lb == '_':
                continue
            s0 = max(a1 - PAUSE_EDGE, a0) if la == '_' else (a0 + a1) // 2
            s1 = min(b0 + PAUSE_EDGE, b1) if lb == '_' else (b0 + b1) // 2
            sb = a1
            prev_l = phs[seq[q - 1][0]].label if q > 0 else '_'
            next_l = phs[seq[q + 2][0]].label if q + 2 < len(seq) else '_'
            fr0, fr1 = min(s0 // HOP, len(M) - 1), min(s1 // HOP, len(M) - 1)
            f0a = float(f0[min(s0 // HOP, len(f0) - 1)])
            f0b = float(f0[min(s1 // HOP, len(f0) - 1)])
            units.append([la, lb, offset + s0, offset + sb, offset + s1, int(phs[ka].stressed), int(phs[kb].stressed),
                          prev_l, next_l, u['id'], f0a, f0b,
                          float(np.sqrt(np.mean(x[s0:sb] ** 2) + 1e-12)), float(np.sqrt(np.mean(x[sb:s1] ** 2) + 1e-12))])
            unit_mfcc0.append(M[fr0, 1:13])
            unit_mfcc1.append(M[fr1, 1:13])
        audio_parts += [x, gap]
        marks_all.append(marks + offset)
        mv_all.append(mv)
        mp_all.append(mp)
        offset += len(x) + len(gap)

    audio = np.concatenate(audio_parts).astype(np.float32)
    f0_med = float(np.median(f0_all)) if f0_all else 110.0
    vf = {v: [float(np.median([f[i] for f in lst])) for i in range(3)] for v, lst in vowel_formants.items()}
    ratios = [vf[v][i] / klatt.VOWEL_F[v][i] for v in vf for i in (0, 1) if v in klatt.VOWEL_F]
    fscale = float(np.clip(np.median(ratios), 0.85, 1.3)) if ratios else 1.0
    diph = sorted({(u_[0], u_[1]) for u_ in units})
    meta = {
        'name': os.path.basename(os.path.normpath(voice_dir)),
        'built': time.strftime('%Y-%m-%d %H:%M'),
        'recordings': len(utts),
        'seconds': round(len(audio) / FS, 1),
        'units': len(units),
        'diphones': len(diph),
        'diphone_list': ['-'.join(d) for d in diph],
        'f0_median': round(f0_med, 1),
        'formant_scale': round(fscale, 3),
        'vowel_formants': {k: [round(x_) for x_ in v] for k, v in vf.items()},
        'phone_rms': {k: float(np.median(v)) for k, v in phone_rms.items()},
        'phone_dur_ms': {k: round(float(np.median(v)), 1) for k, v in phone_dur.items()},
        'align_shift_ms': history,
        'alignment': align_out,
        'build_seconds': round(time.time() - t_start, 1),
        'fields': ['a', 'b', 's0', 'sb', 's1', 'stress_a', 'stress_b', 'prev', 'next', 'utt', 'f0_0', 'f0_1',
                   'rms_a', 'rms_b'],
    }
    np.savez_compressed(os.path.join(voice_dir, 'voice.npz'),
                        audio=np.round(np.clip(audio, -1, 1) * 32767).astype(np.int16),
                        marks=np.concatenate(marks_all), mvoiced=np.concatenate(mv_all),
                        mperiod=np.concatenate(mp_all), mfcc0=np.array(unit_mfcc0, np.float32),
                        mfcc1=np.array(unit_mfcc1, np.float32))
    with open(os.path.join(voice_dir, 'units.json'), 'w', encoding='utf-8') as fh:
        json.dump(units, fh, ensure_ascii=False)
    with open(os.path.join(voice_dir, 'voice.json'), 'w', encoding='utf-8') as fh:
        json.dump(meta, fh, ensure_ascii=False, indent=1)
    log(f'готово: {len(units)} дифонов-единиц, {len(diph)} разных дифонов, F0 ≈ {f0_med:.0f} Гц, '
        f'{meta["build_seconds"]} с')
    return meta


if __name__ == '__main__':
    build_voice(sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, 'voices', 'test'))
