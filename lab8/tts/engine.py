import io
import json
import os
import threading
import time
from dataclasses import dataclass, asdict

import numpy as np
import soundfile as sf

from . import klatt, roles
from .concat import Voice
from .features import FS
from .phones import readable
from .prosody import build, ProsodyParams
from .textnorm import normalize

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
VOICES_DIR = os.path.join(ROOT, 'voices')


@dataclass
class Settings:
    voice: str = 'robot_m'
    tempo: float = 1.0
    pitch: float = 0.0
    volume: float = 0.9
    expressiveness: float = 1.0
    roles: bool = True


KLATT_PRESETS = {
    'robot_m': ('Робот, мужской (формантный синтез)', klatt.KlattVoice('Робот, мужской', 110.0, 1.0, 0.6, 0.65, 0.01)),
    'robot_f': ('Робот, женский (формантный синтез)', klatt.KlattVoice('Робот, женский', 205.0, 1.17, 0.7, 0.75, 0.015)),
    'whisper': ('Шёпот (формантный синтез)', klatt.KlattVoice('Шёпот', 110.0, 1.0, 0.6, 0.65, 0.0, whisper=True)),
}
MALE_VARIANTS = [(-2, 0.96), (3, 1.04), (-5, 0.92), (5, 1.06)]
FEMALE_VARIANTS = [(9, 1.16), (12, 1.2), (7, 1.12), (14, 1.24)]
MANNER_PROSODY = {
    'normal': (1.0, 1.0, 1.0), 'loud': (1.05, 1.6, 1.25), 'soft': (0.9, 0.6, 0.75),
    'bright': (1.05, 1.3, 1.0), 'whisper': (0.95, 0.5, 0.8),
}


class Engine:
    def __init__(self):
        self._voices: dict[str, Voice] = {}
        self._espeak = None
        self._sapi = None
        self._neural = None
        self.lock = threading.Lock()

    def my_voices(self):
        out = []
        if os.path.isdir(VOICES_DIR):
            for name in sorted(os.listdir(VOICES_DIR)):
                meta = os.path.join(VOICES_DIR, name, 'voice.json')
                if os.path.exists(meta):
                    out.append((name, json.load(open(meta, encoding='utf-8'))))
        return out

    def voice_list(self):
        out = [{'id': k, 'name': v[0], 'kind': 'klatt'} for k, v in KLATT_PRESETS.items()]
        mine = self.my_voices()
        for name, meta in mine:
            if name == 'test' or self._hidden(name):
                continue
            label = 'Мой голос (из записей)' if name == 'my' else f'Голос из записей: {name}'
            out.append({'id': f'my:{name}', 'name': label, 'kind': 'concat',
                        'info': {k: meta[k] for k in ('recordings', 'diphones', 'units', 'f0_median', 'built')}})
        from . import neural_voice
        ok, why = neural_voice.available()
        names = [n for n, _ in mine]
        for name, label in (('my', 'мой голос'), ('test', 'тестовый диктор')):
            if name in names:
                out.append({'id': f'neural:{name}', 'kind': 'neural', 'disabled': not ok,
                            'name': f'Нейросеть XTTS: {label}' + ('' if ok else f' ({why})')})
        out.append({'id': 'espeak', 'name': 'eSpeak NG', 'kind': 'external'})
        for vid, name in self.sapi().russian() if self.sapi() else []:
            out.append({'id': 'sapi:' + vid, 'name': f'Windows: {name}', 'kind': 'external'})
        return out

    @staticmethod
    def _hidden(name):
        try:
            return bool(json.load(open(os.path.join(VOICES_DIR, name, 'settings.json'), encoding='utf-8')).get('hidden'))
        except (OSError, ValueError):
            return False

    def concat_voice(self, name) -> Voice:
        if name not in self._voices:
            self._voices[name] = Voice(os.path.join(VOICES_DIR, name))
        return self._voices[name]

    def reload_voice(self, name):
        self._voices.pop(name, None)

    def espeak(self):
        if self._espeak is None:
            from .system_voice import EspeakVoice
            self._espeak = EspeakVoice()
        return self._espeak

    def neural(self):
        if self._neural is None:
            from .neural_voice import NeuralVoice
            self._neural = NeuralVoice()
        return self._neural

    def sapi(self):
        if self._sapi is None:
            from .system_voice import SapiVoices
            self._sapi = SapiVoices()
        return self._sapi if self._sapi.engine else None

    def base_f0(self, voice_id):
        if voice_id in KLATT_PRESETS:
            return KLATT_PRESETS[voice_id][1].f0_base
        if voice_id.startswith('my:') or voice_id.startswith('neural:'):
            return self.concat_voice(voice_id.split(':')[1]).meta['f0_median']
        return 110.0

    def _render(self, seg_text, voice_id, st: Settings, seg: roles.Segment, timings):
        base = self.base_f0(voice_id)
        tempo_k, range_k, vol_k = MANNER_PROSODY.get(seg.manner, MANNER_PROSODY['normal'])
        pitch, alpha = 0.0, 1.0
        speaker_female = base > 160
        if seg.role == 'character':
            variants = FEMALE_VARIANTS if seg.gender == 'femn' else MALE_VARIANTS
            pitch, alpha = variants[seg.voice_variant % len(variants)]
            if speaker_female:
                pitch -= 9
                alpha = alpha / 1.16
        if seg.manner == 'loud':
            pitch += 2
        t0 = time.perf_counter()
        norm = normalize(seg_text) if not seg.poem else '\n'.join(normalize(l) for l in seg_text.split('\n'))
        timings['normalize'] += time.perf_counter() - t0
        info = {}
        if voice_id == 'espeak' or voice_id.startswith('sapi:') or voice_id.startswith('neural:'):
            t0 = time.perf_counter()
            if voice_id.startswith('neural:'):
                y = self.neural().say(norm, os.path.join(VOICES_DIR, voice_id.split(':')[1]), st.tempo * tempo_k)
            elif voice_id == 'espeak':
                y = self.espeak().say(norm, st.tempo * tempo_k, st.pitch + pitch, female=seg.gender == 'femn')
            else:
                y = self.sapi().say(norm, voice_id[5:], st.tempo * tempo_k)
            timings['signal'] += time.perf_counter() - t0
            return y * vol_k, None, norm, info
        spk_dur = None
        if voice_id.startswith('my:') and not voice_id.endswith(':robot'):
            spk_dur = self.concat_voice(voice_id.split(':')[1]).meta.get('phone_dur_ms')
        prm = ProsodyParams(tempo=st.tempo * tempo_k, f0_base=base, pitch_shift=st.pitch + pitch,
                            range_scale=st.expressiveness * range_k, poem=seg.poem, speaker_dur=spk_dur)
        t0 = time.perf_counter()
        utt = build(norm, prm)
        timings['linguistics'] += time.perf_counter() - t0
        t0 = time.perf_counter()
        if voice_id in KLATT_PRESETS or voice_id.endswith(':robot'):
            if voice_id.endswith(':robot'):
                kv = self.concat_voice(voice_id.split(':')[1]).klatt_voice
            else:
                kv = KLATT_PRESETS[voice_id][1]
            kv = klatt.KlattVoice(**{**asdict(kv)})
            kv.formant_scale *= alpha
            if seg.manner == 'whisper':
                kv.whisper = True
            y = klatt.synthesize(utt, kv)
        else:
            v = self.concat_voice(voice_id.split(':')[1])
            y, inf = v.synthesize(utt, alpha=alpha, return_info=True)
            if seg.manner == 'whisper':
                from scipy.signal import lfilter
                rng = np.random.default_rng(0)
                env = np.abs(y)
                y = lfilter([1, -0.9], [1], rng.standard_normal(len(y))) * lfilter([0.02], [1, -0.98], env) * 8
            info = inf
        timings['signal'] += time.perf_counter() - t0
        return y * vol_k, utt, norm, info

    def synthesize(self, text: str, st: Settings):
        timings = {'normalize': 0.0, 'linguistics': 0.0, 'signal': 0.0, 'roles': 0.0}
        t0 = time.perf_counter()
        segs = roles.segment(text) if st.roles else [roles.Segment(text, poem=roles.is_poem(text))]
        timings['roles'] = time.perf_counter() - t0
        chunks, out_segs, words, synt = [], [], [], []
        t_off = 0.0
        sources = {}
        for k, seg in enumerate(segs):
            with self.lock:
                y, utt, norm, info = self._render(seg.text, st.voice, st, seg, timings)
            dur = len(y) / FS * 1000
            out_segs.append({'k': k, 'text': seg.text, 'normalized': norm, 'role': seg.role, 'speaker': seg.speaker,
                             'gender': seg.gender, 'manner': seg.manner, 'poem': seg.poem,
                             'start': t_off, 'end': t_off + dur,
                             'transcription': readable([p for p in utt.phones if p.label != '_']) if utt else ''})
            if utt:
                for w in utt.words:
                    words.append({'text': w.text, 'start': t_off + w.start, 'end': t_off + w.end, 'seg': k})
                for s in utt.syntagmas:
                    curve = utt.f0_at(np.linspace(s['start'], s['end'], 24))
                    synt.append({**s, 'start': t_off + s['start'], 'end': t_off + s['end'], 'seg': k,
                                 'f0': [round(float(v), 1) for v in curve]})
            else:
                ws = norm.split()
                tot = sum(len(w) for w in ws) or 1
                acc = 0.0
                for w in ws:
                    words.append({'text': w, 'start': t_off + dur * acc / tot, 'end': t_off + dur * (acc + len(w)) / tot, 'seg': k})
                    acc += len(w)
            for u in info.get('units', []):
                key = u['source'] if u['source'] in ('склейка', 'робот') else (
                    'точный дифон' if u['source'] == u['diphone'] else 'похожий дифон')
                sources[key] = sources.get(key, 0) + 1
            chunks.append(y)
            t_off += dur
        y = np.concatenate(chunks) if chunks else np.zeros(FS // 10)
        y = y * st.volume * 1.3
        peak = float(np.max(np.abs(y))) if len(y) else 0.0
        if peak > 0.95:
            y = y * (0.95 / peak)
        buf = io.BytesIO()
        sf.write(buf, y.astype(np.float32), FS, format='WAV', subtype='PCM_16')
        details = {'duration': len(y) / FS, 'segments': out_segs, 'words': words, 'syntagmas': synt,
                   'timings_ms': {k: round(v * 1000, 1) for k, v in timings.items()},
                   'rtf': round(sum(timings.values()) / max(len(y) / FS, 1e-6), 3), 'units': sources}
        return buf.getvalue(), details


engine = Engine()
