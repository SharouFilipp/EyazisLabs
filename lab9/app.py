import hashlib
import io
import json
import os
import re
import tempfile
import threading
import time
import uuid
from collections import OrderedDict

import numpy as np
import soundfile as sf
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from asr.acoustic import AcousticModel
from asr.adapt import adapt
from asr.commands import (COMMANDS_FILE, Command, load_commands, match_text,
                          phrase_phones, save_commands, similarity, to_phrases)
from asr.decoder import PhoneLoop, Recognizer, best_alpha
from asr.dtw import TemplateRecognizer
from asr.essays import get as get_essay
from asr.essays import load_all as load_essays
from asr.features import FS, features, to_fs, vad
from asr.lab8_bridge import (TTSSettings, VOICES_DIR, available_voices, load_recording,
                             tts_engine)

ROOT = os.path.dirname(os.path.abspath(__file__))
LAB8 = os.path.join(os.path.dirname(ROOT), 'lab8')
MODELS_DIR = os.path.join(ROOT, 'models')
PROFILES_DIR = os.path.join(ROOT, 'profiles')
SETTINGS_FILE = os.path.join(ROOT, 'data', 'settings.json')
BENCH_FILE = os.path.join(ROOT, 'results', 'benchmark.json')
STATIC_VERSION = str(int(time.time()))
ACTIONS = {'open_essay', 'read', 'continue', 'stop', 'next', 'prev', 'louder', 'quieter',
           'faster', 'slower', 'author', 'words', 'summary', 'list', 'help'}

app = FastAPI(title='ЛР 9. Распознавание речи')
app.add_middleware(CORSMiddleware, allow_origins=['*'], allow_methods=['*'], allow_headers=['*'])
app.mount('/static', StaticFiles(directory=os.path.join(ROOT, 'static')), name='static')

AUDIO: OrderedDict[str, bytes] = OrderedDict()
TTS_CACHE: OrderedDict[str, str] = OrderedDict()
TRAIN = {'state': 'idle', 'log': [], 'model': None}
_TRAIN_LOCK = threading.Lock()
_REC_CACHE: dict[tuple, object] = {}
_DTW_CACHE: dict[tuple, object] = {}
_CMD_CACHE = {'mtime': 0.0, 'commands': None}


def default_model() -> str:
    voices = available_voices()
    return 'my' if 'my' in voices else (voices[0] if voices else 'test')


def default_settings() -> dict:
    voices = available_voices()
    return {'lang': 'ru', 'method': 'hmm', 'voice': 'my:my' if 'my' in voices else 'robot_m',
            'tempo': 1.0, 'volume': 0.9, 'strictness': 0.0, 'profile': '',
            'model': default_model(), 'alpha': 'auto', 'continuous': True}


def load_settings() -> dict:
    out = default_settings()
    try:
        out.update(json.load(open(SETTINGS_FILE, encoding='utf-8')))
    except (OSError, ValueError):
        pass
    return out


def save_settings(st: dict):
    json.dump(st, open(SETTINGS_FILE, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)


def commands() -> list[Command]:
    try:
        mtime = os.path.getmtime(COMMANDS_FILE)
    except OSError:
        mtime = 0.0
    if _CMD_CACHE['commands'] is None or mtime != _CMD_CACHE['mtime']:
        _CMD_CACHE['commands'] = load_commands()
        _CMD_CACHE['mtime'] = mtime
    return _CMD_CACHE['commands']


def _store_audio(data: bytes, prefix: str = 'a') -> str:
    aid = prefix + uuid.uuid4().hex[:12]
    AUDIO[aid] = data
    while len(AUDIO) > 60:
        AUDIO.popitem(last=False)
    return aid


def _wav_bytes(x: np.ndarray) -> bytes:
    buf = io.BytesIO()
    sf.write(buf, np.clip(x, -1, 1).astype(np.float32), FS, format='WAV', subtype='PCM_16')
    return buf.getvalue()


def _clean_uploaded(data: bytes) -> np.ndarray:
    
    path = None
    try:
        with tempfile.NamedTemporaryFile(suffix='.wav', delete=False) as f:
            f.write(data)
            path = f.name
        return load_recording(path)
    finally:
        if path and os.path.exists(path):
            os.remove(path)


def _models_info():
    out = []
    for name in available_voices():
        p = os.path.join(MODELS_DIR, name + '.npz')
        meta = {}
        if os.path.exists(p + '.json'):
            try:
                meta = json.load(open(p + '.json', encoding='utf-8'))
            except ValueError:
                pass
        out.append({'id': name, 'trained': os.path.exists(p), 'meta': meta})
    return out


def _train_model_job(name: str, force: bool = False):
    global TRAIN
    with _TRAIN_LOCK:
        path = os.path.join(MODELS_DIR, name + '.npz')
        if os.path.exists(path) and not force:
            TRAIN = {'state': 'done', 'log': TRAIN.get('log', []), 'model': name}
            return
        TRAIN = {'state': 'running', 'log': [f'обучение модели «{name}» по записям ЛР 8…'], 'model': name}
        try:
            if force:
                for p in (path, path + '.json'):
                    if os.path.exists(p):
                        os.remove(p)
            log = lambda s: TRAIN['log'].append(s)
            m = AcousticModel().train(os.path.join(VOICES_DIR, name), log=log)
            m.save(path)
            TRAIN['log'].append('готово: models/' + name + '.npz')
            TRAIN['state'] = 'done'
            _REC_CACHE.clear()
        except Exception as e:
            TRAIN['log'].append('ошибка: ' + str(e))
            TRAIN['state'] = 'error'


def start_train(name: str, force: bool = False):
    if TRAIN.get('state') == 'running' and TRAIN.get('model') == name:
        return
    threading.Thread(target=_train_model_job, args=(name, force), daemon=True).start()


def ensure_model(name: str) -> AcousticModel:
    path = os.path.join(MODELS_DIR, name + '.npz')
    if not os.path.exists(path):
        if TRAIN.get('state') == 'running' and TRAIN.get('model') == name:
            pass
        else:
            start_train(name)
        while not os.path.exists(path):
            if TRAIN.get('state') == 'error' and TRAIN.get('model') == name:
                raise HTTPException(500, 'Не удалось обучить модель: ' + '; '.join(TRAIN['log'][-3:]))
            time.sleep(0.15)
    return AcousticModel.load(path)


def _cmd_mtime():
    try:
        return os.path.getmtime(COMMANDS_FILE)
    except OSError:
        return 0.0


def get_recognizer(model_name: str, profile: str = '') -> Recognizer:
    key = (model_name, profile, _cmd_mtime())
    if key in _REC_CACHE:
        return _REC_CACHE[key]
    model = ensure_model(model_name)
    if profile:
        p = os.path.join(PROFILES_DIR, profile, 'model.npz')
        if not os.path.exists(p):
            raise HTTPException(400, f'Профиль «{profile}» ещё не обучен')
        model = AcousticModel.load(p)
    phrases = to_phrases(commands(), 'ru')
    if not phrases:
        raise HTTPException(400, 'В списке команд нет ни одной русской фразы')
    r = Recognizer(model, phrases)
    _REC_CACHE[key] = r
    return r


def _profile_dir(name: str) -> str:
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,32}', name or ''):
        raise HTTPException(400, 'Имя профиля: латиница, цифры, - и _')
    return os.path.join(PROFILES_DIR, name)


def profile_info(name: str) -> dict:
    d = _profile_dir(name)
    info = {'name': name, 'recordings': [], 'trained': os.path.exists(os.path.join(d, 'model.npz'))}
    p = os.path.join(d, 'info.json')
    if os.path.exists(p):
        try:
            info.update(json.load(open(p, encoding='utf-8')))
        except ValueError:
            pass
    return info


def _all_profiles():
    if not os.path.isdir(PROFILES_DIR):
        return []
    return sorted(n for n in os.listdir(PROFILES_DIR)
                  if os.path.isdir(os.path.join(PROFILES_DIR, n)))


def get_dtw(profile: str) -> TemplateRecognizer:
    key = (profile, _cmd_mtime())
    if key in _DTW_CACHE:
        return _DTW_CACHE[key]
    d = _profile_dir(profile)
    rec = os.path.join(d, 'recordings')
    info = profile_info(profile)
    alpha = float(info.get('alpha', 1.0))
    by_id = {c.id: c for c in commands()}
    templates = []
    if os.path.isdir(rec):
        for f in sorted(os.listdir(rec)):
            if not f.endswith('.wav'):
                continue
            cid = f[:-4]
            c = by_id.get(cid)
            if not c or not c.ru:
                continue
            x = load_recording(os.path.join(rec, f))
            templates.append({'command_id': cid, 'text': c.ru[0],
                              'feats': features(x, alpha)})
    if not templates:
        raise HTTPException(400, 'В профиле нет записей: запишите команды на вкладке «Профиль»')
    r = TemplateRecognizer(templates)
    _DTW_CACHE[key] = r
    return r


def answer_voices():
    out = [{'id': 'robot_m', 'name': 'Робот, мужской (ЛР 8)'},
           {'id': 'robot_f', 'name': 'Робот, женский (ЛР 8)'}]
    for name in available_voices():
        label = 'Мой голос' if name == 'my' else f'Голос из записей: {name}'
        out.append({'id': f'my:{name}', 'name': label + ' (ЛР 8)'})
    out.append({'id': 'espeak', 'name': 'eSpeak NG (ЛР 8)'})
    return out


def say(text: str, voice: str, tempo: float, volume: float) -> dict:
    text = text.strip()
    if not text:
        raise HTTPException(400, 'Пустой текст')
    key = hashlib.sha1(f'{voice}|{tempo:.2f}|{volume:.2f}|{text}'.encode('utf-8')).hexdigest()
    if key in TTS_CACHE:
        aid = TTS_CACHE[key]
        return {'id': aid, 'url': f'/api/audio/{aid}.wav', 'cached': True}
    try:
        wav, details = tts_engine.synthesize(
            text, TTSSettings(voice=voice, tempo=tempo, pitch=0.0, volume=volume,
                              expressiveness=1.0, roles=False))
    except Exception as e:
        if voice != 'robot_m':
            wav, details = tts_engine.synthesize(
                text, TTSSettings(voice='robot_m', tempo=tempo, volume=volume, roles=False))
        else:
            raise HTTPException(500, f'Синтез не удался: {e}')
    aid = _store_audio(wav, 't')
    TTS_CACHE[key] = aid
    while len(TTS_CACHE) > 120:
        TTS_CACHE.popitem(last=False)
    return {'id': aid, 'url': f'/api/audio/{aid}.wav', 'duration': details.get('duration'),
            'voice': voice}


class SettingsReq(BaseModel):
    lang: str | None = None
    method: str | None = None
    voice: str | None = None
    tempo: float | None = Field(None, ge=0.4, le=2.5)
    volume: float | None = Field(None, ge=0, le=1.5)
    strictness: float | None = Field(None, ge=-3, le=3)
    profile: str | None = None
    model: str | None = None
    alpha: str | None = None
    continuous: bool | None = None


class SayReq(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    voice: str | None = None
    tempo: float | None = Field(None, ge=0.4, le=2.5)
    volume: float | None = Field(None, ge=0, le=1.5)


class InterpretReq(BaseModel):
    text: str = Field(min_length=1, max_length=500)
    lang: str = 'ru'


class TrainReq(BaseModel):
    model: str
    force: bool = False


class CommandsReq(BaseModel):
    commands: list[dict]


@app.get('/', response_class=HTMLResponse)
def index():
    html = open(os.path.join(ROOT, 'templates', 'index.html'), encoding='utf-8').read()
    return html.replace('{{v}}', STATIC_VERSION)


@app.get('/api/state')
def state():
    st = load_settings()
    essays = [{'id': e['id'], 'title': e['title'], 'author': e['author'], 'words': e['words'],
               'paragraphs': len(e['paragraphs'])} for e in load_essays()]
    return {'settings': st, 'voices': answer_voices(), 'models': _models_info(),
            'profiles': _all_profiles(), 'essays': essays, 'commands': len(commands()),
            'train': TRAIN, 'lab8': LAB8}


@app.get('/api/settings')
def get_settings():
    return load_settings()


@app.get('/api/benchmark')
def benchmark():
    try:
        data = json.load(open(BENCH_FILE, encoding='utf-8'))
        data['available'] = True
        return data
    except (OSError, ValueError):
        return {'available': False}


@app.post('/api/settings')
def set_settings(req: SettingsReq):
    st = load_settings()
    for k, v in req.model_dump(exclude_none=True).items():
        st[k] = v
    st['lang'] = 'ru'
    if st['method'] not in ('hmm', 'dtw'):
        st['method'] = 'hmm'
    save_settings(st)
    return st


@app.get('/api/commands')
def get_commands():
    return {'commands': [{'id': c.id, 'action': c.action, 'param': c.param,
                          'ru': c.ru} for c in commands()],
            'actions': sorted(ACTIONS)}


@app.post('/api/commands')
def set_commands(req: CommandsReq):
    out = []
    seen = set()
    for row in req.commands:
        cid = str(row.get('id', '')).strip()
        action = str(row.get('action', '')).strip()
        if not re.fullmatch(r'[a-z0-9_]{1,40}', cid):
            raise HTTPException(400, f'Недопустимый id команды: {cid!r}')
        if cid in seen:
            raise HTTPException(400, f'Повторяющийся id: {cid}')
        if action not in ACTIONS:
            raise HTTPException(400, f'Неизвестное действие: {action}')
        ru = [s.strip() for s in row.get('ru', []) if s.strip()]
        for phrase in ru:
            try:
                phones = phrase_phones(phrase)
            except Exception as e:
                raise HTTPException(400, f'Не удалось перевести в звуки фразу «{phrase}»: {e}')
            if not phones:
                raise HTTPException(400, f'Не удалось перевести в звуки фразу: «{phrase}»')
        out.append(Command(cid, action, row.get('param') or None, ru))
        seen.add(cid)
    if not out:
        raise HTTPException(400, 'Список команд пуст')
    save_commands(out)
    _CMD_CACHE['commands'] = None
    _REC_CACHE.clear()
    _DTW_CACHE.clear()
    return {'ok': True, 'commands': len(out)}


@app.get('/api/essays')
def essays():
    return [{'id': e['id'], 'title': e['title'], 'author': e['author'], 'words': e['words'],
             'paragraphs': len(e['paragraphs'])} for e in load_essays()]


@app.get('/api/essays/{essay_id}')
def essay(essay_id: str):
    e = get_essay(essay_id)
    if not e:
        raise HTTPException(404, 'Сочинение не найдено')
    return e


@app.get('/api/voices')
def voices():
    return answer_voices()


@app.post('/api/say')
def say_endpoint(req: SayReq):
    st = load_settings()
    voice = req.voice or st['voice']
    if voice not in {v['id'] for v in answer_voices()}:
        voice = 'robot_m'
    return say(req.text, voice, req.tempo or st['tempo'], req.volume or st['volume'])


@app.get('/api/audio/{aid}.wav')
def audio(aid: str):
    if aid not in AUDIO:
        raise HTTPException(404, 'Звук устарел')
    return Response(AUDIO[aid], media_type='audio/wav')


@app.post('/api/model/train')
def model_train(req: TrainReq):
    if req.model not in available_voices():
        raise HTTPException(400, 'Нет записей такого голоса в ЛР 8')
    path = os.path.join(MODELS_DIR, req.model + '.npz')
    if os.path.exists(path) and not req.force:
        return {'state': 'done', 'log': ['модель уже обучена']}
    start_train(req.model, req.force)
    return TRAIN


@app.get('/api/model/train/status')
def model_train_status():
    return TRAIN


@app.get('/api/profiles')
def profiles():
    return [profile_info(n) for n in _all_profiles()]


@app.get('/api/profile/{name}')
def profile(name: str):
    return profile_info(name)


@app.post('/api/profile/{name}/record/{command_id}')
async def profile_record(name: str, command_id: str, file: UploadFile = File(...)):
    d = _profile_dir(name)
    by_id = {c.id: c for c in commands()}
    if command_id not in by_id:
        raise HTTPException(404, 'Нет такой команды')
    data = await file.read()
    try:
        x, sr = sf.read(io.BytesIO(data), dtype='float32', always_2d=True)
    except Exception:
        raise HTTPException(400, 'Это не WAV-файл')
    x = to_fs(x.mean(axis=1), sr)
    if len(x) < 0.25 * FS:
        raise HTTPException(400, 'Слишком короткая запись')
    rec = os.path.join(d, 'recordings')
    os.makedirs(rec, exist_ok=True)
    path = os.path.join(rec, command_id + '.wav')
    sf.write(path, np.clip(x, -1, 1), FS, subtype='PCM_16')
    info = profile_info(name)
    info['recordings'] = sorted({f[:-4] for f in os.listdir(rec) if f.endswith('.wav')})
    info['trained'] = False
    os.makedirs(d, exist_ok=True)
    json.dump(info, open(os.path.join(d, 'info.json'), 'w', encoding='utf-8'),
              ensure_ascii=False, indent=1)
    _DTW_CACHE.clear()
    return {'ok': True, 'command_id': command_id, 'recorded': len(info['recordings']),
            'total': len(by_id)}


@app.delete('/api/profile/{name}/record/{command_id}')
def profile_record_delete(name: str, command_id: str):
    d = _profile_dir(name)
    p = os.path.join(d, 'recordings', command_id + '.wav')
    if os.path.exists(p):
        os.remove(p)
    info = profile_info(name)
    rec = os.path.join(d, 'recordings')
    info['recordings'] = sorted(f[:-4] for f in os.listdir(rec) if f.endswith('.wav')) \
        if os.path.isdir(rec) else []
    info['trained'] = False
    json.dump(info, open(os.path.join(d, 'info.json'), 'w', encoding='utf-8'),
              ensure_ascii=False, indent=1)
    _DTW_CACHE.clear()
    return {'ok': True}


@app.post('/api/profile/{name}/train')
def profile_train(name: str):
    d = _profile_dir(name)
    rec_dir = os.path.join(d, 'recordings')
    if not os.path.isdir(rec_dir):
        raise HTTPException(400, 'В профиле нет записей')
    base_name = load_settings().get('model') or default_model()
    base = ensure_model(base_name)
    by_id = {c.id: c for c in commands()}
    loop = PhoneLoop(base)
    recs, alphas, used = [], [], []
    for f in sorted(os.listdir(rec_dir)):
        if not f.endswith('.wav'):
            continue
        cid = f[:-4]
        c = by_id.get(cid)
        if not c or not c.ru:
            continue
        try:
            x = load_recording(os.path.join(rec_dir, f))
        except Exception:
            continue
        if len(x) < 0.15 * FS:
            continue
        a, _ = best_alpha(x, loop)
        phones = phrase_phones(c.ru[0])
        recs.append({'feats': features(x, a), 'phones': phones})
        alphas.append(a)
        used.append(cid)
    if not recs:
        raise HTTPException(400, 'Не удалось прочитать записи профиля')
    alpha = float(np.median(alphas))
    model = adapt(base, recs, tau=8)
    model.meta.update({'profile': name, 'alpha': alpha, 'base_model': base_name})
    model.save(os.path.join(d, 'model.npz'))
    info = profile_info(name)
    info.update({'trained': True, 'alpha': alpha, 'base_model': base_name,
                 'trained_at': time.strftime('%Y-%m-%d %H:%M'), 'used': used,
                 'recordings': sorted(set(info.get('recordings', [])) | set(used))})
    json.dump(info, open(os.path.join(d, 'info.json'), 'w', encoding='utf-8'),
              ensure_ascii=False, indent=1)
    _REC_CACHE.clear()
    _DTW_CACHE.clear()
    return {'ok': True, **info, 'meta': model.meta}


@app.post('/api/recognize')
async def recognize(file: UploadFile = File(...), mode: str = Form('hmm'), lang: str = Form('ru'),
                    model: str = Form(''), profile: str = Form(''), alpha: str = Form('auto'),
                    strictness: float = Form(0.0)):
    t_all = time.perf_counter()
    data = await file.read()
    try:
        x, sr = sf.read(io.BytesIO(data), dtype='float32', always_2d=True)
    except Exception:
        raise HTTPException(400, 'Не удалось прочитать WAV')
    x = to_fs(x.mean(axis=1), sr)
    if len(x) < 0.2 * FS:
        raise HTTPException(400, 'Слишком короткая запись')
    try:
        speech = _clean_uploaded(data)
    except Exception:
        speech = x
    if len(speech) < 0.2 * FS:
        raise HTTPException(400, 'Речь не найдена: попробуйте ещё раз ближе к микрофону')
    a, b, energy, mask = vad(speech)
    if b - a < 0.15 * FS:
        a, b = 0, len(speech)
    aid = _store_audio(_wav_bytes(speech), 'r')
    energy_out = [round(float(v), 1) for v in energy[::max(1, len(energy) // 400)]]
    mask_out = [int(m) for m in mask[::max(1, len(mask) // 400)]]

    t0 = time.perf_counter()
    if mode == 'dtw':
        if not profile:
            raise HTTPException(400, 'Для эталонов DTW выберите профиль с записями')
        tr = get_dtw(profile)
        info = profile_info(profile)
        alpha_val = float(info.get('alpha', 1.0))
        feats = features(speech, alpha_val)
        res = tr.recognize(feats)
        elapsed = time.perf_counter() - t0
        cid = res.get('command_id')
        out = {'mode': 'dtw', 'accepted': res['accepted'], 'command_id': cid,
               'best_command_id': res['top'][0]['command_id'] if res.get('top') else None,
               'phrase': res.get('phrase', ''), 'confidence': max(0.0, 1 - res['distance'] / tr.threshold)
               if res.get('distance', 99) < tr.threshold else 0.0,
               'llr': None, 'distance': round(res['distance'], 4), 'threshold': tr.threshold,
               'alpha': alpha_val, 'alpha_curve': [], 'alignment': [], 'heard': [],
               'heard_text': '', 'top': [{'command_id': r['command_id'], 'phrase': r['phrase'],
                                          'score': -r['distance'], 'llr': None,
                                          'confidence': max(0.0, 1 - r['distance'] / tr.threshold)}
                                         for r in res.get('top', [])],
               'frames': len(feats), 'duration': len(speech) / FS}
    else:
        if not model or model not in available_voices():
            model = load_settings().get('model') or default_model()
        rec = get_recognizer(model, profile)
        res = rec.recognize_audio(speech, alpha=alpha if alpha != 'auto' else 'auto',
                                  strictness=strictness)
        elapsed = time.perf_counter() - t0
        cid = res.get('command_id')
        out = {'mode': 'hmm', **res}

    cmds = {c.id: c for c in commands()}
    cmd = cmds.get(cid) if cid else None
    out['command'] = ({'id': cmd.id, 'action': cmd.action, 'param': cmd.param,
                       'phrase': out.get('phrase') or (cmd.ru[0] if cmd.ru else '')} if cmd else None)
    out['reply'] = reply_for(cmd) if cmd else 'Не поняла, повторите'
    out['top'] = [{**row, 'action': cmds[row['command_id']].action if row['command_id'] in cmds else '',
                   'phrase': row.get('phrase') or (cmds[row['command_id']].ru[0]
                                                   if row['command_id'] in cmds and cmds[row['command_id']].ru else '')}
                  for row in out.get('top', [])[:8]]
    out['audio_url'] = f'/api/audio/{aid}.wav'
    out['vad'] = {'start': round(a / FS, 2), 'end': round(b / FS, 2),
                  'duration': round(len(x) / FS, 2), 'energy': energy_out, 'mask': mask_out}
    out['timings'] = {'total_ms': round((time.perf_counter() - t_all) * 1000, 1),
                      'decode_ms': round(elapsed * 1000, 1)}
    out['lang'] = 'ru'
    return out


def reply_for(cmd: Command) -> str:
    names = {'read': 'Читаю.', 'continue': 'Продолжаю.', 'stop': 'Остановила.',
             'next': 'Следующий абзац.', 'prev': 'Предыдущий абзац.',
             'louder': 'Сделала громче.', 'quieter': 'Сделала тише.',
             'faster': 'Читаю быстрее.', 'slower': 'Читаю медленнее.',
             'author': 'Автор сочинения.', 'words': 'Считаю слова.',
             'summary': 'Краткое содержание.', 'list': 'Вот список сочинений.',
             'help': 'Вот что я умею.'}
    if cmd.action == 'open_essay' and cmd.param:
        e = get_essay(cmd.param)
        return f'Открываю «{e["title"]}».' if e else 'Открываю сочинение.'
    return names.get(cmd.action, 'Готово.')


@app.post('/api/interpret')
def interpret(req: InterpretReq):
    
    cmd, score, phrase = match_text(req.text, commands())
    scored = []
    for c in commands():
        s, best_phrase = _best_phrase(req.text, c)
        scored.append({'command_id': c.id, 'phrase': best_phrase,
                       'action': c.action, 'score': round(s, 3),
                       'confidence': round(min(s, 0.99), 3)})
    scored.sort(key=lambda r: r['score'], reverse=True)
    out = {'text': req.text, 'accepted': cmd is not None, 'score': round(score, 3),
           'phrase': phrase, 'command_id': cmd.id if cmd else None,
           'best_command_id': scored[0]['command_id'] if scored else None,
           'confidence': round(min(score, 0.99), 3),
           'command': ({'id': cmd.id, 'action': cmd.action, 'param': cmd.param, 'phrase': phrase}
                       if cmd else None),
           'top': scored[:5]}
    out['reply'] = reply_for(cmd) if cmd else 'Не поняла, повторите'
    return out


def _best_phrase(text: str, cmd: Command) -> tuple[float, str]:
    vals = [(similarity(text, p), p) for p in cmd.ru]
    return max(vals) if vals else (0.0, '')


@app.on_event('startup')
def startup():
    os.makedirs(MODELS_DIR, exist_ok=True)
    os.makedirs(PROFILES_DIR, exist_ok=True)
    name = load_settings().get('model') or default_model()
    if name in available_voices() and not os.path.exists(os.path.join(MODELS_DIR, name + '.npz')):
        start_train(name)
