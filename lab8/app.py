import io
import json
import os
import threading
import time
import uuid
from collections import OrderedDict
from dataclasses import asdict

import numpy as np
import soundfile as sf
from fastapi import FastAPI, HTTPException, UploadFile, File, Form
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from tts import voicebuild, importer
from tts.engine import engine, Settings, VOICES_DIR
from tts.features import FS, to_fs
from tts.phones import readable
from tts.prosody import build, ProsodyParams, split_syntagmas
from tts.stress import word_stress
from tts.textnorm import normalize
from tts.g2p import transcribe

ROOT = os.path.dirname(os.path.abspath(__file__))
SETTINGS_FILE = os.path.join(ROOT, 'data', 'settings.json')
STATIC_VERSION = str(int(time.time()))

app = FastAPI(title='ЛР 8. Синтез речи')
app.add_middleware(CORSMiddleware, allow_origins=['*'], allow_methods=['*'], allow_headers=['*'])
app.mount('/static', StaticFiles(directory=os.path.join(ROOT, 'static')), name='static')

AUDIO = OrderedDict()
BUILD = {}


def load_settings() -> Settings:
    try:
        return Settings(**json.load(open(SETTINGS_FILE, encoding='utf-8')))
    except Exception:
        return Settings()


def save_settings(st: Settings):
    json.dump(asdict(st), open(SETTINGS_FILE, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)


class SynthReq(BaseModel):
    text: str = Field(min_length=1, max_length=20000)
    voice: str | None = None
    tempo: float | None = Field(None, ge=0.4, le=2.5)
    pitch: float | None = Field(None, ge=-12, le=12)
    volume: float | None = Field(None, ge=0, le=1.5)
    expressiveness: float | None = Field(None, ge=0, le=2.5)
    roles: bool | None = None


def _settings_from(req: SynthReq) -> Settings:
    st = load_settings()
    for k in ('voice', 'tempo', 'pitch', 'volume', 'expressiveness', 'roles'):
        v = getattr(req, k)
        if v is not None:
            setattr(st, k, v)
    if st.voice not in {v['id'] for v in engine.voice_list()}:
        st.voice = 'robot_m'
    return st


@app.get('/', response_class=HTMLResponse)
def index():
    html = open(os.path.join(ROOT, 'templates', 'index.html'), encoding='utf-8').read()
    return html.replace('{{v}}', STATIC_VERSION)


@app.get('/api/voices')
def voices():
    return engine.voice_list()


@app.get('/api/settings')
def get_settings():
    return asdict(load_settings())


@app.post('/api/settings')
def set_settings(req: SynthReq | None = None):
    st = _settings_from(req) if req else load_settings()
    save_settings(st)
    return asdict(st)


@app.get('/api/examples')
def examples():
    out = []
    base = os.path.join(ROOT, 'data', 'texts')
    for dirpath, _, files in os.walk(base):
        for f in sorted(files):
            if f.endswith('.txt'):
                text = open(os.path.join(dirpath, f), encoding='utf-8').read().strip()
                title = text.split('\n')[0][:70] if 'essays' in dirpath else {
                    'roles_demo.txt': 'Сцена с диалогом (чтение по ролям)',
                    'poem_parus.txt': 'М. Ю. Лермонтов. «Парус»',
                    'poem_zimnee_utro.txt': 'А. С. Пушкин. «Зимнее утро»'}.get(f, f)
                out.append({'id': f, 'title': title, 'text': text, 'kind': 'essay' if 'essays' in dirpath else 'other'})
    out.sort(key=lambda e: (e['kind'] == 'essay', e['id']))
    return out


@app.post('/api/synthesize')
def synthesize(req: SynthReq):
    st = _settings_from(req)
    try:
        wav, details = engine.synthesize(req.text, st)
    except Exception as e:
        raise HTTPException(500, f'Синтез не удался: {e}')
    aid = uuid.uuid4().hex[:12]
    AUDIO[aid] = wav
    while len(AUDIO) > 30:
        AUDIO.popitem(last=False)
    return {'id': aid, 'url': f'/api/audio/{aid}.wav', 'settings': asdict(st), **details}


@app.get('/api/audio/{aid}.wav')
def audio(aid: str, download: int = 0):
    if aid not in AUDIO:
        raise HTTPException(404, 'Звук устарел — синтезируйте фразу заново')
    headers = {'Content-Disposition': f'attachment; filename="speech_{aid}.wav"'} if download else {}
    return Response(AUDIO[aid], media_type='audio/wav', headers=headers)


_player = {'busy': False}


@app.post('/api/read')
def read_aloud(req: SynthReq):
    try:
        import sounddevice as sd
    except Exception:
        raise HTTPException(503, 'Нет звукового устройства: установите sounddevice (uv sync)')
    st = _settings_from(req)
    wav, details = engine.synthesize(req.text, st)
    y, sr = sf.read(io.BytesIO(wav), dtype='float32')
    sd.stop()
    sd.play(y, sr)
    return {'duration': details['duration'], 'voice': st.voice}


@app.post('/api/stop')
def stop():
    try:
        import sounddevice as sd
        sd.stop()
    except Exception:
        pass
    return {'ok': True}


class AnalyzeReq(BaseModel):
    text: str = Field(min_length=1, max_length=2000)
    voice: str | None = None


@app.post('/api/analyze')
def analyze(req: AnalyzeReq):
    norm = normalize(req.text)
    sents = split_syntagmas(norm)
    stress_rows = []
    synt_rows = []
    for sent in sents:
        for words, mark in sent:
            lw = [w.lower() for w in words]
            for i, w in enumerate(lw):
                word, idx = word_stress(w, lw[i - 1] if i else None, lw[i + 1] if i + 1 < len(lw) else None)
                if idx is None:
                    marked = word
                else:
                    vp = [k for k, ch in enumerate(word) if ch in 'аеёиоуыэюя']
                    marked = word[:vp[idx] + 1] + '́' + word[vp[idx] + 1:]
                stress_rows.append({'word': words[i], 'stressed': marked, 'clitic': idx is None})
            synt_rows.append({'words': ' '.join(words), 'mark': mark,
                              'transcription': readable(transcribe(words))})
    st = load_settings()
    vid = req.voice or st.voice
    utt = build(norm, ProsodyParams(f0_base=engine.base_f0(vid) if not vid.startswith(('espeak', 'sapi')) else 110))
    phones = [{'label': p.label, 'stressed': p.stressed, 'dur': round(p.dur, 1)} for p in utt.phones]
    t = np.linspace(0, utt.duration, 300)
    out = {'normalized': norm, 'stress': stress_rows, 'syntagmas': synt_rows, 'ik': utt.syntagmas,
           'phones': phones, 'f0': {'t': t.round(1).tolist(), 'hz': utt.f0_at(t).round(1).tolist()},
           'duration': utt.duration}
    if vid.startswith('my:') and not vid.endswith(':robot'):
        v = engine.concat_voice(vid.split(':')[1])
        _, info = v.synthesize(utt, return_info=True)
        out['units'] = info['units']
    return out


def _voice_dir(name: str) -> str:
    if not name.replace('_', '').replace('-', '').isalnum():
        raise HTTPException(400, 'Имя голоса: латиница, цифры, - и _')
    return os.path.join(VOICES_DIR, name)


@app.get('/api/script')
def script(voice: str = 'my'):
    d = json.load(open(voicebuild.SCRIPT, encoding='utf-8'))
    rec = os.path.join(_voice_dir(voice), 'recordings')
    done = set()
    if os.path.isdir(rec):
        done = {int(f[:-4]) for f in os.listdir(rec) if f.endswith('.wav') and f[:-4].isdigit()}
    for it in d['items']:
        it['recorded'] = it['id'] in done
    meta_path = os.path.join(_voice_dir(voice), 'voice.json')
    d['voice_meta'] = None
    if os.path.exists(meta_path):
        m = json.load(open(meta_path, encoding='utf-8'))
        d['voice_meta'] = {k: m[k] for k in ('built', 'recordings', 'seconds', 'units', 'diphones', 'f0_median',
                                              'formant_scale', 'align_shift_ms', 'vowel_formants', 'build_seconds')}
        d['voice_meta']['issues'] = [{'id': a['id'], 'text': a['text'], 'issues': a['issues']}
                                     for a in m['alignment'] if a['issues']]
    return d


@app.get('/api/voice/{name}/recordings/{sid}.wav')
def get_recording(name: str, sid: int):
    p = os.path.join(_voice_dir(name), 'recordings', f'{sid:04d}.wav')
    if not os.path.exists(p):
        raise HTTPException(404, 'Фраза ещё не записана')
    return FileResponse(p, media_type='audio/wav')


@app.post('/api/voice/{name}/record/{sid}')
async def put_recording(name: str, sid: int, file: UploadFile = File(...)):
    data = await file.read()
    try:
        x, sr = sf.read(io.BytesIO(data), dtype='float32', always_2d=True)
    except Exception:
        raise HTTPException(400, 'Это не WAV-файл')
    x = x.mean(axis=1)
    peak = float(np.max(np.abs(x))) if len(x) else 0
    warn = []
    if peak > 0.99:
        warn.append('перегрузка: говорите тише или отодвиньте микрофон')
    if peak < 0.05:
        warn.append('очень тихо: говорите громче или ближе к микрофону')
    if len(x) / sr < 0.8:
        warn.append('запись слишком короткая')
    d = os.path.join(_voice_dir(name), 'recordings')
    os.makedirs(d, exist_ok=True)
    sf.write(os.path.join(d, f'{sid:04d}.wav'), to_fs(x, sr), FS, subtype='PCM_16')
    return {'ok': True, 'seconds': round(len(x) / sr, 2), 'peak': round(peak, 3), 'warnings': warn}


@app.post('/api/voice/{name}/import-long')
async def import_long(name: str, file: UploadFile = File(...), start: int = Form(1), count: int = Form(0)):
    try:
        x = importer.read_any(await file.read())
    except Exception:
        raise HTTPException(400, 'Не удалось прочитать файл: нужен WAV (или FLAC/OGG)')
    items = json.load(open(voicebuild.SCRIPT, encoding='utf-8'))['items']
    ids = [it['id'] for it in items]
    if start not in ids:
        raise HTTPException(400, f'Нет фразы с номером {start}')
    k0 = ids.index(start)
    pieces = importer.split_phrases(x, count or None)
    if not pieces:
        raise HTTPException(400, 'В записи не найдено речи')
    pieces = pieces[: len(items) - k0]
    targets = items[k0: k0 + len(pieces)]
    d = os.path.join(_voice_dir(name), 'recordings')
    os.makedirs(d, exist_ok=True)
    for (a, b), it in zip(pieces, targets):
        sf.write(os.path.join(d, f"{it['id']:04d}.wav"), x[a:b], FS, subtype='PCM_16')
    odd = importer.check_lengths(pieces, [it['text'] for it in targets])
    return {'ok': True, 'found': len(pieces), 'expected': count or None,
            'first': targets[0]['id'], 'last': targets[-1]['id'],
            'suspicious': [{'id': targets[k]['id'], 'text': targets[k]['text'],
                            'seconds': round((pieces[k][1] - pieces[k][0]) / FS, 2)} for k in odd]}


@app.delete('/api/voice/{name}/record/{sid}')
def del_recording(name: str, sid: int):
    p = os.path.join(_voice_dir(name), 'recordings', f'{sid:04d}.wav')
    if os.path.exists(p):
        os.remove(p)
    return {'ok': True}


class BuildReq(BaseModel):
    clean: str | None = None


@app.get('/api/voice/{name}/settings')
def voice_settings(name: str):
    d = voicebuild.voice_settings(_voice_dir(name))
    return {'clean': d.get('clean', 'spectral'), 'rnnoise_available': voicebuild.rnnoise_available()}


@app.post('/api/voice/{name}/build')
def build_voice(name: str, req: BuildReq | None = None):
    d = _voice_dir(name)
    if BUILD.get(name, {}).get('state') == 'running':
        return BUILD[name]
    if req and req.clean:
        if req.clean not in voicebuild.CLEAN_METHODS:
            raise HTTPException(400, 'Неизвестный способ очистки')
        if req.clean == 'rnnoise' and not voicebuild.rnnoise_available():
            raise HTTPException(400, 'RNNoise не установлен: выполните «uv sync»')
        voicebuild.save_voice_settings(d, clean=req.clean)
    BUILD[name] = {'state': 'running', 'log': []}

    def run():
        try:
            voicebuild.build_voice(d, log=lambda s: BUILD[name]['log'].append(s))
            engine.reload_voice(name)
            BUILD[name]['state'] = 'done'
        except Exception as e:
            BUILD[name]['log'].append(f'ошибка: {e}')
            BUILD[name]['state'] = 'error'
    threading.Thread(target=run, daemon=True).start()
    return BUILD[name]


@app.get('/api/voice/{name}/build')
def build_status(name: str):
    return BUILD.get(name, {'state': 'idle', 'log': []})


@app.get('/api/voice/{name}/alignment/{sid}')
def alignment(name: str, sid: int):
    meta_path = os.path.join(_voice_dir(name), 'voice.json')
    if not os.path.exists(meta_path):
        raise HTTPException(404, 'Голос ещё не собран')
    meta = json.load(open(meta_path, encoding='utf-8'))
    a = next((r for r in meta['alignment'] if r['id'] == sid), None)
    if not a:
        raise HTTPException(404, 'Этой фразы нет в собранном голосе')
    x = voicebuild.load_recording(os.path.join(_voice_dir(name), 'recordings', a['file']))
    hop = FS // 100
    n = len(x) // hop
    frames = np.lib.stride_tricks.sliding_window_view(np.pad(x, (0, 512)), 512)[::hop][:n] * np.hanning(512)
    spec = 20 * np.log10(np.abs(np.fft.rfft(frames, axis=1))[:, :186] + 1e-6)
    spec = np.clip((spec - (spec.max() - 70)) / 70 * 255, 0, 255).astype(np.uint8)
    return {'text': a['text'], 'issues': a['issues'], 'duration': len(x) / FS, 'phones': a['phones'],
            'phones_dtw': a['phones_dtw'], 'spec': spec[:, ::2].tolist(), 'fmax': 186 * FS / 512}
