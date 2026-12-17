'use strict';

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));

const ACTION_LABELS = {
  open_essay: 'открыть сочинение', read: 'читать', continue: 'продолжать',
  stop: 'остановить', next: 'следующий абзац', prev: 'предыдущий абзац',
  louder: 'громче', quieter: 'тише', faster: 'быстрее', slower: 'медленнее',
  author: 'кто автор', words: 'сколько слов', summary: 'краткое содержание',
  list: 'список сочинений', help: 'помощь'
};

const S = {
  server: false, settings: {}, voices: [], models: [], profiles: [], essays: [],
  commands: [], actions: [], essay: null, essayCache: new Map(), para: 0,
  lastAudio: null, journal: [], listening: false, capture: null,
  suppress: false, busy: false, speaking: false, reading: false,
  audioToken: 0, playResolve: null, browserResolve: null,
  trainTimer: null, benchLoaded: false, profileName: '', profileInfo: null,
  profileRecording: false, profileRecordingId: '', profileStop: null
};

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = text;
  return node;
}

function errText(detail) {
  if (!detail) return 'Неизвестная ошибка';
  if (typeof detail === 'string') return detail;
  if (Array.isArray(detail)) return detail.map(d => d.msg || JSON.stringify(d)).join('; ');
  return JSON.stringify(detail);
}

async function api(url, options = {}) {
  const init = { method: options.method || 'GET', headers: {} };
  if (options.form) {
    init.body = options.form;
  } else if (options.body !== undefined) {
    init.headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(options.body);
  }
  const response = await fetch(url, init);
  if (!response.ok) {
    let detail = null;
    try { detail = (await response.json()).detail; } catch (_) { }
    throw new Error(errText(detail) || ('HTTP ' + response.status));
  }
  return response.json();
}

function toast(message, bad = false) {
  const box = $('#toast');
  box.textContent = message;
  box.classList.toggle('bad', bad);
  box.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { box.hidden = true; }, bad ? 5200 : 3000);
}

function fmtPercent(value) {
  if (value === null || value === undefined) return '—';
  const v = Number(value);
  if (!Number.isFinite(v)) return '—';
  return (v <= 1 ? v * 100 : v).toFixed(1) + '%';
}

function fmtNumber(value, digits = 2) {
  if (value === null || value === undefined) return '—';
  const v = Number(value);
  return Number.isFinite(v) ? v.toFixed(digits).replace('.', ',') : '—';
}

function nowTime() {
  return new Date().toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
}

function queueSettings(immediate = false) {
  clearTimeout(queueSettings.timer);
  const run = async () => {
    try { await api('/api/settings', { method: 'POST', body: S.settings }); }
    catch (error) { toast('Настройки не сохранились: ' + error.message, true); }
  };
  if (immediate) run();
  else queueSettings.timer = setTimeout(run, 350);
}

function option(value, label, selected = false) {
  const node = el('option', '', label);
  node.value = value;
  node.selected = selected;
  return node;
}

function selectedValue(id) {
  const node = $('#' + id);
  return node ? node.value : '';
}

function setValue(id, value) {
  const node = $('#' + id);
  if (node) node.value = value;
}

function updateOutputs() {
  $('#tempo-out').textContent = fmtNumber(S.settings.tempo, 2) + '×';
  $('#volume-out').textContent = Math.round(Number(S.settings.volume) * 100) + '%';
  $('#strict-out').textContent = fmtNumber(S.settings.strictness, 1);
}

function populateVoices(voices) {
  const sel = $('#voice');
  sel.innerHTML = '';
  voices.forEach(v => sel.append(option(v.id, v.name, v.id === S.settings.voice)));
  if (!voices.some(v => v.id === S.settings.voice) && voices.length) {
    S.settings.voice = voices[0].id;
    sel.value = S.settings.voice;
  }
}

function populateModels(models) {
  const sel = $('#model');
  sel.innerHTML = '';
  models.forEach(m => {
    sel.append(option(m.id, m.id + (m.trained ? '' : ' — не обучена'), m.id === S.settings.model));
  });
  if (!models.some(m => m.id === S.settings.model) && models.length) {
    S.settings.model = models[0].id;
    sel.value = S.settings.model;
  }
  updateModelStatus();
}

function populateProfiles(profiles) {
  const sel = $('#profile');
  sel.innerHTML = '';
  sel.append(option('', 'Без профиля', !S.settings.profile));
  profiles.forEach(name => sel.append(option(name, name, name === S.settings.profile)));
  if (S.settings.profile && !profiles.includes(S.settings.profile)) {
    sel.append(option(S.settings.profile, S.settings.profile + ' (нет записей)', true));
  }
  const list = $('#profile-names');
  list.innerHTML = '';
  profiles.forEach(name => {
    const item = el('option');
    item.value = name;
    list.append(item);
  });
}

function updateModelStatus() {
  const model = S.models.find(m => m.id === S.settings.model);
  const dot = $('#model-dot');
  const text = $('#model-status');
  const meta = $('#model-meta');
  if (!model) {
    dot.className = 'dot quiet';
    text.textContent = 'Модель не найдена';
    meta.textContent = '';
    return;
  }
  if (model.trained) {
    dot.className = 'dot ok';
    const md = model.meta || {};
    text.textContent = 'Модель «' + model.id + '» готова';
    meta.textContent = md.recordings
      ? md.recordings + ' записей · ' + fmtNumber(md.seconds, 0) + ' с'
      : 'models/' + model.id + '.npz';
  } else if (S.train && S.train.state === 'running' && S.train.model === model.id) {
    dot.className = 'dot';
    text.textContent = 'Модель «' + model.id + '» обучается…';
    meta.textContent = '';
  } else {
    dot.className = 'dot bad';
    text.textContent = 'Модель «' + model.id + '» не обучена';
    meta.textContent = 'обучится при первом запуске';
  }
}

function applyModeUI() {
  const mode = S.settings.method;
  const hints = {
    hmm: 'Своя модель: 39 признаков, грамматика команд, VTLN и отказ по LLR.',
    dtw: 'DTW сравнивает запись с эталонами выбранного профиля. Нужны записи команд.'
  };
  $('#method-hint').textContent = hints[mode] || hints.hmm;
  $('#profile-field').hidden = mode !== 'dtw';
  $('#model-field').hidden = mode !== 'hmm';
  $('.model-actions').hidden = mode !== 'hmm';
  if (mode === 'dtw' && !S.settings.profile && S.profiles.length) {
    S.settings.profile = S.profiles[0];
    setValue('profile', S.settings.profile);
  }
  $('#chip-lang').textContent = 'RU';
  updateOutputs();
}

function updateTrainStatus(train) {
  if (!train) return;
  S.train = train;
  const log = $('#train-log');
  if (train.state === 'running') {
    log.hidden = false;
    log.textContent = (train.log || []).slice(-6).join('\n');
    $('#model-dot').className = 'dot';
    $('#model-status').textContent = 'Обучение модели «' + train.model + '»…';
    clearTimeout(S.trainTimer);
    S.trainTimer = setTimeout(pollTrain, 1200);
  } else {
    log.hidden = true;
    if (train.state === 'done') refreshModels().catch(() => { });
    else if (train.state === 'error') toast('Модель не обучилась: ' + (train.log || []).slice(-1)[0], true);
  }
}

async function pollTrain() {
  try {
    const train = await api('/api/model/train/status');
    updateTrainStatus(train);
  } catch (error) {
    S.trainTimer = setTimeout(pollTrain, 2500);
  }
}

async function refreshModels() {
  const st = await api('/api/state');
  S.models = st.models;
  S.profiles = st.profiles;
  populateModels(S.models);
  populateProfiles(S.profiles);
}

function updateMicButton() {
  const button = $('#mic');
  button.setAttribute('aria-pressed', String(S.listening));
  $('#mic-label').textContent = S.listening ? 'Остановить' : 'Слушать';
}

function updateMicStatus() {
  let status = 'Микрофон выключен';
  if (S.profileRecording) status = 'Запись образца для профиля…';
  else if (!S.listening) status = 'Микрофон выключен';
  else if (S.busy) status = 'Распознаю…';
  else if (S.speaking || S.suppress) status = 'Говорю — микрофон на паузе';
  else status = 'Слушаю…';
  $('#mic-status').textContent = status;
}

async function setListening(on) {
  if (on && !S.server) {
    toast('Сервер не отвечает. Запустите uv run uvicorn app:app --port 8009.', true);
    return;
  }
  if (on) {
    {
      if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
        toast('Браузер не даёт доступ к микрофону. Нужен localhost или HTTPS.', true);
        return;
      }
      try {
        if (!S.capture) {
          S.capture = new VoiceCapture({
            onCommand: handleUtterance,
            onLevel: drawWave,
            onStatus: message => { $('#mic-status').textContent = message; }
          });
        }
        await S.capture.start();
      } catch (error) {
        toast('Микрофон: ' + error.message, true);
        S.capture = null;
        return;
      }
      S.capture.setSuppressed(S.suppress || S.speaking);
    }
    S.listening = true;
  } else {
    if (S.capture) {
      S.capture.stop();
      S.capture = null;
    }
    S.listening = false;
    drawWave(null);
  }
  updateMicButton();
  updateMicStatus();
}

function setSuppress(on) {
  S.suppress = !!on;
  if (S.capture) S.capture.setSuppressed(on);
  updateMicStatus();
}

function cancelPlayback() {
  S.audioToken += 1;
  const player = $('#player');
  if (player) {
    player.onended = null;
    player.onerror = null;
    try { player.pause(); } catch (_) { }
    player.removeAttribute('src');
    try { player.load(); } catch (_) { }
  }
  if (window.speechSynthesis) speechSynthesis.cancel();
  if (S.playResolve) {
    const resolve = S.playResolve;
    S.playResolve = null;
    resolve();
  }
  if (S.browserResolve) {
    const resolve = S.browserResolve;
    S.browserResolve = null;
    resolve();
  }
  S.speaking = false;
}

function playAudioUrl(url) {
  return new Promise(resolve => {
    const player = $('#player');
    const finish = () => {
      if (S.playResolve === finish) S.playResolve = null;
      resolve();
    };
    S.playResolve = finish;
    player.onended = finish;
    player.onerror = finish;
    player.volume = clamp(Number(S.settings.volume), 0, 1);
    player.src = url;
    const started = player.play();
    if (started && started.catch) started.catch(() => finish());
  });
}

function browserSpeak(text, lang, rate, volume) {
  return new Promise(resolve => {
    if (!('speechSynthesis' in window)) {
      toast('Браузер не умеет синтезировать речь', true);
      resolve();
      return;
    }
    let done = false;
    const finish = () => {
      if (done) return;
      done = true;
      if (S.browserResolve === finish) S.browserResolve = null;
      resolve();
    };
    S.browserResolve = finish;
    const utterance = new SpeechSynthesisUtterance(text);
    utterance.lang = 'ru-RU';
    utterance.rate = clamp(Number(rate), 0.5, 2);
    utterance.volume = clamp(Number(volume), 0, 1);
    const voices = window.speechSynthesis.getVoices();
    const voice = voices.find(v => v.lang && v.lang.toLowerCase().startsWith('ru'));
    if (voice) utterance.voice = voice;
    utterance.onend = finish;
    utterance.onerror = finish;
    speechSynthesis.cancel();
    speechSynthesis.speak(utterance);
  });
}

async function speakText(text, options = {}) {
  text = (text || '').trim();
  if (!text) return;
  cancelPlayback();
  const token = ++S.audioToken;
  S.speaking = true;
  setSuppress(true);
  updateMicStatus();
  const rate = options.rate === undefined ? Number(S.settings.tempo) : options.rate;
  const volume = options.volume === undefined ? Number(S.settings.volume) : options.volume;
  try {
    try {
      const data = await api('/api/say', {
        method: 'POST',
        body: { text, voice: S.settings.voice, tempo: rate, volume: volume }
      });
      if (token !== S.audioToken) return;
      await playAudioUrl(data.url);
    } catch (error) {
      if (token !== S.audioToken) return;
      await browserSpeak(text, 'ru', rate, volume);
    }
  } finally {
    if (token === S.audioToken) {
      S.speaking = false;
      setSuppress(false);
      updateMicStatus();
    }
  }
}

async function replayAudio(url) {
  if (!url) return;
  cancelPlayback();
  const token = ++S.audioToken;
  S.speaking = true;
  setSuppress(true);
  updateMicStatus();
  try {
    await playAudioUrl(url);
  } finally {
    if (token === S.audioToken) {
      S.speaking = false;
      setSuppress(false);
      updateMicStatus();
    }
  }
}

function drawWave(db) {
  const canvas = $('#wave');
  if (!canvas) return;
  const ratio = window.devicePixelRatio || 1;
  const width = Math.max(240, canvas.clientWidth || 720);
  if (canvas.width !== Math.round(width * ratio)) {
    canvas.width = Math.round(width * ratio);
    canvas.height = Math.round(64 * ratio);
  }
  const ctx = canvas.getContext('2d');
  ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
  const w = width, h = 64;
  ctx.clearRect(0, 0, w, h);
  if (!drawWave.history) drawWave.history = [];
  if (db !== null && db !== undefined) {
    drawWave.history.push(db);
    if (drawWave.history.length > 90) drawWave.history.shift();
  } else {
    drawWave.history = [];
  }
  if (!drawWave.history.length) {
    ctx.strokeStyle = '#c9ced7';
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(0, h / 2);
    ctx.lineTo(w, h / 2);
    ctx.stroke();
    return;
  }
  const bar = w / drawWave.history.length;
  drawWave.history.forEach((value, i) => {
    const level = clamp((value + 72) / 60, 0.04, 1);
    const height = level * (h - 12);
    const active = S.capture && S.capture.capturing;
    ctx.fillStyle = active ? '#b3261e' : (S.suppress ? '#b8bec9' : '#315b9e');
    ctx.fillRect(i * bar + 1, (h - height) / 2, Math.max(1, bar - 2), height);
  });
}

class SimpleRecorder {
  constructor() {
    this.active = false;
    this.chunks = [];
    this.levels = [];
  }

  async start() {
    this.stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true }
    });
    const AC = window.AudioContext || window.webkitAudioContext;
    this.context = new AC();
    if (this.context.state === 'suspended') await this.context.resume();
    this.source = this.context.createMediaStreamSource(this.stream);
    this.processor = this.context.createScriptProcessor(1024, 1, 1);
    this.silent = this.context.createGain();
    this.silent.gain.value = 0;
    this.source.connect(this.processor);
    this.processor.connect(this.silent);
    this.silent.connect(this.context.destination);
    this.sampleRate = this.context.sampleRate;
    this.active = true;
    this.processor.onaudioprocess = event => {
      if (!this.active) return;
      const block = new Float32Array(event.inputBuffer.getChannelData(0));
      this.chunks.push(block);
      this.levels.push(rmsDb(block));
    };
  }

  async stop() {
    if (!this.active) return null;
    this.active = false;
    const sampleRate = this.sampleRate;
    try { this.processor.disconnect(); } catch (_) { }
    try { this.source.disconnect(); } catch (_) { }
    try { this.silent.disconnect(); } catch (_) { }
    this.stream.getTracks().forEach(track => track.stop());
    try { await this.context.close(); } catch (_) { }
    const samples = concatBlocks(this.chunks);
    this.chunks = [];
    if (samples.length < sampleRate * 0.15) return null;
    const resampled = resampleLinear(samples, sampleRate, 22050);
    return { blob: encodeWav(resampled), duration: resampled.length / 22050, levels: this.levels };
  }
}

class VoiceCapture {
  constructor(options) {
    this.options = options;
    this.active = false;
    this.suppressed = false;
    this.capturing = false;
    this.pre = [];
    this.chunks = [];
    this.noise = [];
    this.threshold = -50;
    this.voiced = 0;
    this.silence = 0;
    this.captureStart = 0;
    this.armAt = 0;
  }

  async start() {
    if (this.active) return;
    this.stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true }
    });
    const AC = window.AudioContext || window.webkitAudioContext;
    this.context = new AC();
    if (this.context.state === 'suspended') await this.context.resume();
    this.sampleRate = this.context.sampleRate;
    this.blockSec = 1024 / this.sampleRate;
    this.source = this.context.createMediaStreamSource(this.stream);
    this.processor = this.context.createScriptProcessor(1024, 1, 1);
    this.silent = this.context.createGain();
    this.silent.gain.value = 0;
    this.source.connect(this.processor);
    this.processor.connect(this.silent);
    this.silent.connect(this.context.destination);
    this.active = true;
    this.armAt = performance.now() / 1000 + 0.28;
    this.processor.onaudioprocess = event => this.process(event);
    if (this.options.onStatus) this.options.onStatus('Слушаю…');
  }

  stop() {
    this.active = false;
    try { this.processor.disconnect(); } catch (_) { }
    try { this.source.disconnect(); } catch (_) { }
    try { this.silent.disconnect(); } catch (_) { }
    if (this.stream) this.stream.getTracks().forEach(track => track.stop());
    if (this.context) this.context.close().catch(() => { });
    this.context = null;
    this.stream = null;
    if (this.options.onStatus) this.options.onStatus('Микрофон выключен');
  }

  setSuppressed(on) {
    this.suppressed = !!on;
    if (on) this.resetCapture();
    this.armAt = performance.now() / 1000 + 0.25;
    this.pre = [];
  }

  resetCapture() {
    this.capturing = false;
    this.chunks = [];
    this.voiced = 0;
    this.silence = 0;
  }

  process(event) {
    if (!this.active) return;
    const block = new Float32Array(event.inputBuffer.getChannelData(0));
    const db = rmsDb(block);
    const now = performance.now() / 1000;
    if (this.options.onLevel) this.options.onLevel(db);
    if (this.suppressed) {
      this.resetCapture();
      this.armAt = now + 0.25;
      return;
    }
    if (!this.capturing) {
      this.noise.push(db);
      if (this.noise.length > 100) this.noise.shift();
      const sorted = this.noise.slice().sort((a, b) => a - b);
      const floor = sorted.length ? sorted[Math.floor(sorted.length * 0.2)] : -58;
      const target = Math.max(floor + 9, -52);
      this.threshold = this.threshold * 0.75 + target * 0.25;
      this.pre.push(block);
      const maxPre = Math.ceil(0.35 / this.blockSec);
      if (this.pre.length > maxPre) this.pre.shift();
      if (now >= this.armAt && db > this.threshold) {
        this.voiced += 1;
        if (this.voiced >= 2) {
          this.capturing = true;
          this.chunks = this.pre.slice();
          this.pre = [];
          this.captureStart = now;
          this.silence = 0;
        }
      } else {
        this.voiced = 0;
      }
      return;
    }
    this.chunks.push(block);
    if (db > this.threshold - 3) this.silence = 0;
    else this.silence += this.blockSec;
    const duration = now - this.captureStart;
    if ((this.silence > 0.65 && duration > 0.4) || duration > 9) this.finish();
  }

  finish() {
    if (!this.capturing) return;
    this.capturing = false;
    this.voiced = 0;
    const chunks = this.chunks;
    this.chunks = [];
    let samples = concatBlocks(chunks);
    if (!samples.length) return;
    const trim = Math.floor(this.sampleRate * 0.25);
    if (samples.length > trim + this.sampleRate * 0.2) samples = samples.slice(0, samples.length - trim);
    if (samples.length < this.sampleRate * 0.2) return;
    const resampled = resampleLinear(samples, this.sampleRate, 22050);
    const blob = encodeWav(resampled);
    this.pre = [];
    this.armAt = performance.now() / 1000 + 0.2;
    if (!this.suppressed && this.options.onCommand) {
      this.options.onCommand({ blob, duration: resampled.length / 22050 });
    }
  }
}

function rmsDb(block) {
  let sum = 0;
  for (let i = 0; i < block.length; i += 1) sum += block[i] * block[i];
  return 10 * Math.log10(sum / Math.max(block.length, 1) + 1e-12);
}

function concatBlocks(blocks) {
  const total = blocks.reduce((sum, block) => sum + block.length, 0);
  const out = new Float32Array(total);
  let offset = 0;
  blocks.forEach(block => {
    out.set(block, offset);
    offset += block.length;
  });
  return out;
}

function resampleLinear(samples, sourceRate, targetRate) {
  if (sourceRate === targetRate) return samples;
  const ratio = targetRate / sourceRate;
  const length = Math.max(1, Math.round(samples.length * ratio));
  const out = new Float32Array(length);
  for (let i = 0; i < length; i += 1) {
    const pos = i / ratio;
    const left = Math.floor(pos);
    const right = Math.min(left + 1, samples.length - 1);
    const frac = pos - left;
    out[i] = samples[left] * (1 - frac) + samples[right] * frac;
  }
  return out;
}

function encodeWav(samples) {
  const buffer = new ArrayBuffer(44 + samples.length * 2);
  const view = new DataView(buffer);
  const write = (offset, text) => {
    for (let i = 0; i < text.length; i += 1) view.setUint8(offset + i, text.charCodeAt(i));
  };
  write(0, 'RIFF');
  view.setUint32(4, 36 + samples.length * 2, true);
  write(8, 'WAVE');
  write(12, 'fmt ');
  view.setUint32(16, 16, true);
  view.setUint16(20, 1, true);
  view.setUint16(22, 1, true);
  view.setUint32(24, 22050, true);
  view.setUint32(28, 22050 * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  write(36, 'data');
  view.setUint32(40, samples.length * 2, true);
  let offset = 44;
  for (let i = 0; i < samples.length; i += 1) {
    const value = clamp(samples[i], -1, 1);
    view.setInt16(offset, value < 0 ? value * 0x8000 : value * 0x7FFF, true);
    offset += 2;
  }
  return new Blob([view], { type: 'audio/wav' });
}
