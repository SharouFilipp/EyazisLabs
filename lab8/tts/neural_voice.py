import importlib.util
import os
import threading

import numpy as np
import soundfile as sf

from .features import FS, to_fs

MODEL_NAME = 'tts_models/multilingual/multi-dataset/xtts_v2'
REF_SECONDS = 25.0


def available() -> tuple[bool, str]:
    if importlib.util.find_spec('TTS') is None or importlib.util.find_spec('torch') is None:
        return False, 'не установлена: выполните «uv sync»'
    return True, ''


def _load_audio_sf(path, sampling_rate):
    import torch
    x, sr = sf.read(str(path), dtype='float32', always_2d=True)
    x = x.mean(axis=1)
    if sr != sampling_rate:
        from scipy.signal import resample_poly
        from math import gcd
        g = gcd(int(sr), int(sampling_rate))
        x = resample_poly(x, sampling_rate // g, sr // g).astype(np.float32)
    return torch.from_numpy(np.clip(x, -1, 1)).unsqueeze(0)


def make_reference(voice_dir: str) -> str:
    from .voicebuild import load_recording
    out = os.path.join(voice_dir, 'neural_ref.wav')
    rec = os.path.join(voice_dir, 'recordings')
    files = sorted(f for f in os.listdir(rec) if f.endswith('.wav'))
    if not files:
        raise RuntimeError('нет записей диктора')
    if os.path.exists(out) and os.path.getmtime(out) >= max(os.path.getmtime(os.path.join(rec, f)) for f in files):
        return out
    scored = []
    for f in files:
        x = load_recording(os.path.join(rec, f))
        w = FS // 100
        n = len(x) // w
        if n < 20:
            continue
        e = 20 * np.log10(np.sqrt(np.mean(x[: n * w].reshape(n, w) ** 2, axis=1)) + 1e-9)
        scored.append((np.percentile(e, 95) - np.percentile(e, 10), f, x))
    scored.sort(key=lambda t: -t[0])
    parts, total = [], 0.0
    gap = np.zeros(int(0.25 * FS), np.float32)
    for _, f, x in scored:
        parts += [x, gap]
        total += len(x) / FS
        if total >= REF_SECONDS:
            break
    sf.write(out, np.concatenate(parts), FS, subtype='PCM_16')
    return out


class NeuralVoice:

    def __init__(self):
        self._tts = None
        self._latents = {}
        self._lock = threading.Lock()
        self.device = 'cpu'

    def _model(self):
        if self._tts is None:
            ok, why = available()
            if not ok:
                raise RuntimeError('нейросеть ' + why)
            os.environ.setdefault('COQUI_TOS_AGREED', '1')
            os.environ.setdefault('HF_HUB_DISABLE_SYMLINKS_WARNING', '1')
            print('[нейросеть] загрузка модели XTTS v2: в первый раз скачивается ≈ 2 ГБ, это несколько минут…', flush=True)
            import torch
            from TTS.api import TTS
            import TTS.tts.models.xtts as xtts_mod
            xtts_mod.load_audio = _load_audio_sf
            self.device = 'cuda' if torch.cuda.is_available() else 'cpu'
            self._tts = TTS(MODEL_NAME, progress_bar=True).to(self.device)
            print(f'[нейросеть] модель готова ({self.device})', flush=True)
        return self._tts.synthesizer.tts_model

    def _voice(self, voice_dir):
        if voice_dir not in self._latents:
            import torch
            model = self._model()
            cache = os.path.join(voice_dir, 'neural_latents.pt')
            ref = make_reference(voice_dir)
            if os.path.exists(cache) and os.path.getmtime(cache) >= os.path.getmtime(ref):
                d = torch.load(cache, map_location=self.device)
                lat = (d['gpt'].to(self.device), d['spk'].to(self.device))
            else:
                print('[нейросеть] считаю «отпечаток голоса» по записям диктора…', flush=True)
                g, s = model.get_conditioning_latents(audio_path=[ref], max_ref_length=30)
                torch.save({'gpt': g.cpu(), 'spk': s.cpu()}, cache)
                lat = (g, s)
            self._latents[voice_dir] = lat
        return self._latents[voice_dir]

    def say(self, text: str, voice_dir: str, tempo: float = 1.0) -> np.ndarray:
        text = text.replace('+', '').replace('\n', ' ').strip()
        if not text:
            return np.zeros(FS // 10, np.float32)
        with self._lock:
            model = self._model()
            g, s = self._voice(voice_dir)
            out = model.inference(text, 'ru', g, s, temperature=0.65, speed=float(np.clip(tempo, 0.5, 2.0)),
                                  enable_text_splitting=True)
        y = np.asarray(out['wav'], dtype=np.float32)
        y = to_fs(y, 24000)
        peak = float(np.max(np.abs(y))) if len(y) else 0.0
        return y / peak * 0.8 if peak > 0 else y
