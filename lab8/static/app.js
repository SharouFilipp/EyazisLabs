'use strict';
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const fmt = (x, d = 1) => Number(x).toFixed(d).replace('.', ',');
const ROLE_COLORS = ['var(--role-1)', 'var(--role-2)', 'var(--role-3)', 'var(--role-4)'];

async function api(url, opts = {}) {
  const r = await fetch(url, opts);
  if (!r.ok) {
    let msg = r.statusText;
    try { msg = (await r.json()).detail || msg; } catch (e) {  }
    throw new Error(typeof msg === 'string' ? msg : JSON.stringify(msg));
  }
  return r.headers.get('content-type')?.includes('json') ? r.json() : r;
}
const post = (url, body) => api(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
function setStatus(el, text, err = false) { el.textContent = text; el.classList.toggle('err', err); }

$$('.tabs button').forEach(b => b.addEventListener('click', () => {
  $$('.tabs button').forEach(x => x.setAttribute('aria-selected', x === b));
  $$('.tab').forEach(t => { t.hidden = t.id !== 'tab-' + b.dataset.tab; });
  if (b.dataset.tab === 'voice') loadScript();
}));

const sliders = [['tempo', v => fmt(v) + '×'], ['pitch', v => (v > 0 ? '+' : '') + fmt(v, v % 1 ? 1 : 0) + ' пт'],
                 ['volume', v => Math.round(v * 100) + ' %'], ['expr', v => fmt(v)]];
sliders.forEach(([id, f]) => {
  const el = $('#' + id), out = $('#' + id + '-v');
  const upd = () => { out.textContent = f(+el.value); };
  el.addEventListener('input', upd); upd();
});
function settings() {
  return { voice: $('#voice').value, tempo: +$('#tempo').value, pitch: +$('#pitch').value,
           volume: +$('#volume').value, expressiveness: +$('#expr').value, roles: $('#roles').checked };
}
async function loadVoices(select) {
  const [voices, st] = await Promise.all([api('/api/voices'), api('/api/settings')]);
  const sel = $('#voice');
  sel.innerHTML = '';
  const groups = { klatt: 'Формантный синтез (робот)', concat: 'Голос из записей', neural: 'Нейросеть (для сравнения)', external: 'Сторонние синтезаторы' };
  for (const [kind, label] of Object.entries(groups)) {
    const og = document.createElement('optgroup');
    og.label = label;
    voices.filter(v => v.kind === kind).forEach(v => {
      const o = new Option(v.name, v.id);
      o.disabled = !!v.disabled;
      og.append(o);
    });
    if (og.children.length) sel.append(og);
  }
  sel.value = select || st.voice;
  if (!sel.value) sel.selectedIndex = 0;
  if (!select) {
    $('#tempo').value = st.tempo; $('#pitch').value = st.pitch; $('#volume').value = st.volume;
    $('#expr').value = st.expressiveness; $('#roles').checked = st.roles;
    $$('.panel input[type=range]').forEach(e => e.dispatchEvent(new Event('input')));
  }
}
$('#save-settings').addEventListener('click', async () => {
  await post('/api/settings', settings());
  setStatus($('#status'), 'Настройки сохранены: их используют горячая клавиша и расширение браузера.');
});

let EXAMPLES = [];
(async () => {
  EXAMPLES = await api('/api/examples');
  const sel = $('#examples');
  EXAMPLES.forEach(e => sel.append(new Option(e.title, e.id)));
  const demo = EXAMPLES.find(e => e.id === 'roles_demo.txt');
  if (demo && !$('#text').value) $('#text').value = demo.text;
})();
$('#examples').addEventListener('change', e => {
  const ex = EXAMPLES.find(x => x.id === e.target.value);
  if (ex) { $('#text').value = ex.text; showEditor(); }
});

const audio = $('#audio');
let LAST = null, raf = 0;

function showEditor() {
  $('#editor').hidden = false; $('#reader').hidden = true; $('#edit').hidden = true;
  $('#cast').hidden = true; audio.pause();
}
$('#edit').addEventListener('click', showEditor);

function curvePath(f0, w = 100, h = 18) {
  const lo = Math.min(...f0), hi = Math.max(...f0), span = Math.max(hi - lo, 12);
  return f0.map((v, i) => `${i ? 'L' : 'M'}${(i / (f0.length - 1) * w).toFixed(1)},${(h - (v - lo) / span * h).toFixed(1)}`).join(' ');
}
const IK_NAMES = { 'ИК-1': 'ИК-1', 'ИК-1м': 'ИК-1', 'ИК-2': 'ИК-2', 'ИК-3': 'ИК-3', 'ИК-3н': 'ИК-3', 'ИК-5': 'ИК-5' };
const MARKS = { ',': ',', '.': '.', '?': '?', '!': '!', ';': ';', ':': ':', '…': '…', '–': ' –', '–': ' –' };

function renderReader(d) {
  const box = $('#reader');
  box.innerHTML = '';
  const speakers = {};
  let colorIx = 0;
  d.segments.forEach(seg => {
    const div = document.createElement('div');
    div.className = 'seg' + (seg.poem ? ' poem' : '');
    div.dataset.role = seg.role;
    if (seg.role === 'character') {
      if (!(seg.speaker in speakers)) speakers[seg.speaker] = ROLE_COLORS[colorIx++ % ROLE_COLORS.length];
      div.style.setProperty('--c', speakers[seg.speaker]);
      const who = document.createElement('span');
      who.className = 'who';
      const manner = { whisper: ', шёпотом', loud: ', громко', soft: ', тихо', bright: ', с улыбкой' }[seg.manner] || '';
      who.textContent = seg.speaker.charAt(0).toUpperCase() + seg.speaker.slice(1) + manner;
      div.append(who);
    }
    const syn = d.syntagmas.filter(s => s.seg === seg.k);
    const words = d.words.filter(w => w.seg === seg.k);
    if (!syn.length) {
      words.forEach(w => { const s = document.createElement('span'); s.className = 'w'; s.textContent = w.text + ' ';
        s.dataset.start = w.start; s.dataset.end = w.end; div.append(s); });
    }
    syn.forEach(s => {
      const sp = document.createElement('span');
      sp.className = 'syn';
      sp.dataset.start = s.start; sp.dataset.end = s.end;
      const ws = words.filter(w => w.start >= s.start - 1 && w.end <= s.end + 1);
      ws.forEach((w, i) => {
        const e = document.createElement('span');
        e.className = 'w';
        e.textContent = w.text;
        e.dataset.start = w.start; e.dataset.end = w.end;
        sp.append(e);
        if (i < ws.length - 1) sp.append(' ');
      });
      if (MARKS[s.mark]) sp.append(MARKS[s.mark]);
      const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
      svg.setAttribute('viewBox', '0 0 100 18'); svg.setAttribute('preserveAspectRatio', 'none');
      const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
      path.setAttribute('d', curvePath(s.f0 || [0, 0])); path.setAttribute('vector-effect', 'non-scaling-stroke');
      svg.append(path);
      const ik = document.createElement('span');
      ik.className = 'ik'; ik.textContent = IK_NAMES[s.ik] || '';
      ik.title = 'Интонационная конструкция; центр – «' + s.center + '»';
      sp.append(svg, ik);
      div.append(sp);
      if (s.mark === 'line') div.append(document.createElement('br'));
      if (s.mark === 'stanza' || s.mark === 'para') { div.append(document.createElement('br')); div.append(document.createElement('br')); }
    });
    box.append(div);
  });
  const cast = $('#cast');
  cast.innerHTML = '';
  const names = Object.keys(speakers);
  if (names.length) {
    cast.append('Роли: ');
    names.forEach(n => { const b = document.createElement('b'); b.style.setProperty('--c', speakers[n]); b.textContent = n.charAt(0).toUpperCase() + n.slice(1); cast.append(b); });
    cast.hidden = false;
  }
}

function tick() {
  const t = audio.currentTime * 1000;
  $$('#reader .w.now').forEach(e => e.classList.remove('now'));
  $$('#reader .syn.on').forEach(e => e.classList.remove('on'));
  const w = $$('#reader .w').find(e => t >= +e.dataset.start && t < +e.dataset.end);
  if (w) {
    w.classList.add('now');
    w.closest('.syn')?.classList.add('on');
    const r = w.getBoundingClientRect(), b = $('#reader').getBoundingClientRect();
    if (r.top < b.top + 20 || r.bottom > b.bottom - 20) w.scrollIntoView({ block: 'center', behavior: 'smooth' });
  }
  if (!audio.paused) raf = requestAnimationFrame(tick);
}
audio.addEventListener('play', () => { $('#pause').disabled = false; $('#pause').textContent = 'Пауза'; tick(); });
audio.addEventListener('pause', () => { $('#pause').textContent = 'Продолжить'; cancelAnimationFrame(raf); });
audio.addEventListener('ended', () => { $('#pause').textContent = 'Сначала'; $$('#reader .w.now').forEach(e => e.classList.remove('now')); });
$('#pause').addEventListener('click', () => { audio.paused ? audio.play() : audio.pause(); });

$('#speak').addEventListener('click', async () => {
  const text = $('#editor').hidden && LAST ? LAST.text : $('#text').value.trim();
  if (!text) { setStatus($('#status'), 'Введите текст, который нужно прочитать.', true); return; }
  const btn = $('#speak');
  btn.disabled = true;
  setStatus($('#status'), 'Синтезирую…');
  try {
    const d = await post('/api/synthesize', { text, ...settings() });
    LAST = { text, ...d };
    renderReader(d);
    $('#editor').hidden = true; $('#reader').hidden = false; $('#edit').hidden = false;
    audio.src = d.url;
    $('#download').href = d.url + '?download=1'; $('#download').hidden = false;
    const t = d.timings_ms, total = t.normalize + t.linguistics + t.signal + t.roles;
    let msg = `${fmt(d.duration)} с речи за ${Math.round(total)} мс`;
    if (Object.keys(d.units).length) {
      const u = d.units, n = Object.values(u).reduce((a, b) => a + b, 0);
      msg += ` · дифонов ${n}: точных ${u['точный дифон'] || 0}, похожих ${u['похожий дифон'] || 0}` +
        (u['склейка'] ? `, склеек ${u['склейка']}` : '') + (u['робот'] ? `, из «робота» ${u['робот']}` : '');
    }
    setStatus($('#status'), msg);
    await audio.play();
  } catch (e) {
    setStatus($('#status'), e.message, true);
  } finally {
    btn.disabled = false;
  }
});

let SCRIPT = null, CUR = 0, recState = null;
const vname = () => $('#vname').value.trim() || 'my';

async function loadScript() {
  SCRIPT = await api('/api/script?voice=' + encodeURIComponent(vname()));
  const list = $('#phrase-list');
  list.innerHTML = '';
  SCRIPT.items.forEach((it, i) => {
    const li = document.createElement('li');
    li.textContent = it.text;
    li.classList.toggle('done', it.recorded);
    li.addEventListener('click', () => showPhrase(i));
    list.append(li);
  });
  const first = SCRIPT.items.findIndex(it => !it.recorded);
  showPhrase(first >= 0 ? first : 0);
  updateCoverage();
  renderVoiceMeta(SCRIPT.voice_meta);
}
$('#vname').addEventListener('change', () => { loadScript(); loadCleanSetting(); });

function updateCoverage() {
  const done = SCRIPT.items.filter(i => i.recorded);
  let k = 0;
  while (k < SCRIPT.items.length && SCRIPT.items[k].recorded) k++;
  const cov = k ? SCRIPT.items[k - 1].coverage_domain : 0;
  $('#cov-bar').style.width = (done.length / SCRIPT.items.length * 100) + '%';
  $('#cov-text').textContent = `Записано ${done.length} из ${SCRIPT.items.length} фраз` +
    (k ? ` · первые ${k} фраз покрывают ${Math.round(cov * 100)} % звуковых переходов в типичном тексте` : '') +
    ` · весь список ≈ ${fmt(SCRIPT.items.at(-1).minutes_total)} мин речи`;
}

function showPhrase(i) {
  CUR = Math.max(0, Math.min(i, SCRIPT.items.length - 1));
  const it = SCRIPT.items[CUR];
  $('#p-num').textContent = `Фраза ${CUR + 1} из ${SCRIPT.items.length}` + (it.kind === 'words' ? ' · список слов: читайте с короткой паузой после каждого' : '');
  $('#p-text').textContent = it.text;
  $('#p-trans').textContent = '[' + it.transcription + ']';
  $('#rec-play').disabled = !it.recorded;
  $$('#phrase-list li').forEach((li, k) => li.classList.toggle('cur', k === CUR));
  setStatus($('#rec-status'), it.recorded ? 'Уже записана – можно перезаписать.' : '');
}
$('#rec-prev').addEventListener('click', () => showPhrase(CUR - 1));
$('#rec-next').addEventListener('click', () => showPhrase(CUR + 1));
$('#rec-play').addEventListener('click', () => {
  new Audio(`/api/voice/${vname()}/recordings/${SCRIPT.items[CUR].id}.wav?t=${Date.now()}`).play();
});

function encodeWav(chunks, sr) {
  const n = chunks.reduce((a, c) => a + c.length, 0);
  const buf = new ArrayBuffer(44 + n * 2), v = new DataView(buf);
  const w = (o, s) => [...s].forEach((ch, i) => v.setUint8(o + i, ch.charCodeAt(0)));
  w(0, 'RIFF'); v.setUint32(4, 36 + n * 2, true); w(8, 'WAVE'); w(12, 'fmt ');
  v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true);
  v.setUint32(24, sr, true); v.setUint32(28, sr * 2, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true);
  w(36, 'data'); v.setUint32(40, n * 2, true);
  let o = 44;
  chunks.forEach(c => c.forEach(s => { v.setInt16(o, Math.max(-1, Math.min(1, s)) * 0x7fff, true); o += 2; }));
  return new Blob([buf], { type: 'audio/wav' });
}

async function startRec() {
  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: {
      echoCancellation: false, noiseSuppression: false, autoGainControl: false,
      channelCount: 1, sampleRate: { ideal: 48000 } } });
  } catch (e) {
    setStatus($('#rec-status'), 'Нет доступа к микрофону: разрешите его в браузере (значок слева от адреса).', true);
    return;
  }
  const tset = stream.getAudioTracks()[0].getSettings();
  let ctx;
  try { ctx = new AudioContext(tset.sampleRate ? { sampleRate: tset.sampleRate } : {}); }
  catch (e) { ctx = new AudioContext(); }
  $('#mic-info').textContent = `Микрофон: ${stream.getAudioTracks()[0].label || 'по умолчанию'}, ` +
    `${tset.sampleRate || '?'} Гц, запись ${ctx.sampleRate} Гц; шумоподавление ${tset.noiseSuppression ? 'ВКЛ' : 'выкл'}, ` +
    `эхоподавление ${tset.echoCancellation ? 'ВКЛ' : 'выкл'}, автоусиление ${tset.autoGainControl ? 'ВКЛ' : 'выкл'}.`;
  const src = ctx.createMediaStreamSource(stream);
  const proc = ctx.createScriptProcessor(4096, 1, 1);
  const chunks = [];
  const cv = $('#level'), g = cv.getContext('2d');
  let x = 0;
  g.clearRect(0, 0, cv.width, cv.height);
  proc.onaudioprocess = e => {
    const d = e.inputBuffer.getChannelData(0);
    chunks.push(new Float32Array(d));
    const peak = d.reduce((m, s) => Math.max(m, Math.abs(s)), 0);
    g.fillStyle = peak > 0.98 ? '#b3261e' : '#172033';
    const h = Math.max(1, peak * cv.height);
    g.fillRect(x, (cv.height - h) / 2, 3, h);
    x = (x + 4) % cv.width;
  };
  src.connect(proc); proc.connect(ctx.destination);
  recState = { stream, ctx, proc, chunks };
  $('#rec').textContent = 'Остановить'; $('#rec').classList.add('recording');
  setStatus($('#rec-status'), 'Идёт запись… читайте фразу.');
}

async function stopRec() {
  const { stream, ctx, proc, chunks } = recState;
  recState = null;
  proc.disconnect(); stream.getTracks().forEach(t => t.stop());
  const sr = ctx.sampleRate;
  await ctx.close();
  $('#rec').textContent = 'Записать'; $('#rec').classList.remove('recording');
  const fd = new FormData();
  fd.append('file', encodeWav(chunks, sr), 'rec.wav');
  const it = SCRIPT.items[CUR];
  try {
    const r = await api(`/api/voice/${vname()}/record/${it.id}`, { method: 'POST', body: fd });
    it.recorded = true;
    $$('#phrase-list li')[CUR].classList.add('done');
    updateCoverage();
    if (r.warnings.length) {
      setStatus($('#rec-status'), 'Сохранено, но ' + r.warnings.join('; ') + '. Можно перезаписать.', true);
      $('#rec-play').disabled = false;
    } else {
      setStatus($('#rec-status'), `Сохранено (${fmt(r.seconds)} с).`);
      showPhrase(CUR + 1);
    }
  } catch (e) {
    setStatus($('#rec-status'), e.message, true);
  }
}
$('#rec').addEventListener('click', () => (recState ? stopRec() : startRec()));

$('#rec-file').addEventListener('change', async e => {
  const f = e.target.files[0];
  e.target.value = '';
  if (!f) return;
  const fd = new FormData();
  fd.append('file', f, f.name);
  const it = SCRIPT.items[CUR];
  try {
    const r = await api(`/api/voice/${vname()}/record/${it.id}`, { method: 'POST', body: fd });
    it.recorded = true;
    $$('#phrase-list li')[CUR].classList.add('done');
    updateCoverage();
    $('#rec-play').disabled = false;
    setStatus($('#rec-status'), `Загружено (${fmt(r.seconds)} с)` + (r.warnings.length ? ', но ' + r.warnings.join('; ') : '') + '.', !!r.warnings.length);
  } catch (err) {
    setStatus($('#rec-status'), err.message, true);
  }
});
$('#imp-file').addEventListener('change', async e => {
  const f = e.target.files[0];
  e.target.value = '';
  if (!f) return;
  const fd = new FormData();
  fd.append('file', f, f.name);
  fd.append('start', $('#imp-start').value || '1');
  fd.append('count', $('#imp-count').value || '0');
  setStatus($('#imp-status'), 'Режу запись на фразы…');
  try {
    const r = await api(`/api/voice/${vname()}/import-long`, { method: 'POST', body: fd });
    SCRIPT.items.forEach((it, k) => {
      if (it.id >= r.first && it.id <= r.last) { it.recorded = true; $$('#phrase-list li')[k].classList.add('done'); }
    });
    updateCoverage();
    let msg = `Найдено фраз: ${r.found}` + (r.expected && r.expected !== r.found ? ` (ожидалось ${r.expected})` : '') +
      `; сохранены как фразы ${r.first}–${r.last}.`;
    if (r.suspicious.length) msg += ' Проверьте (длительность не соответствует тексту): ' + r.suspicious.map(s => s.id).join(', ') + '.';
    setStatus($('#imp-status'), msg, !!r.suspicious.length || (r.expected && r.expected !== r.found));
  } catch (err) {
    setStatus($('#imp-status'), err.message, true);
  }
});
document.addEventListener('keydown', e => {
  if ($('#tab-voice').hidden || e.code !== 'Space' || ['INPUT', 'TEXTAREA', 'SELECT'].includes(document.activeElement.tagName)) return;
  e.preventDefault();
  recState ? stopRec() : startRec();
});

async function loadCleanSetting() {
  try {
    const r = await api(`/api/voice/${vname()}/settings`);
    $('#clean').value = r.clean;
    const opt = $('#clean').querySelector('option[value="rnnoise"]');
    opt.disabled = !r.rnnoise_available;
    $('#clean-hint').textContent = r.rnnoise_available
      ? 'RNNoise – небольшая рекуррентная нейросеть (Xiph), которая по каждому кадру 10 мс решает, сколько в каждой полосе частот речи, а сколько шума, и ослабляет шум. Способ сохраняется для голоса; чтобы он подействовал, голос пересобирается.'
      : 'Нейросеть RNNoise не установлена. Чтобы включить: «uv sync» и перезапустить программу.';
  } catch (e) {  }
}
loadCleanSetting();
$('#build').addEventListener('click', async () => {
  const log = $('#build-log');
  log.hidden = false; log.textContent = 'Сборка началась…';
  $('#build').disabled = true;
  try {
    await post(`/api/voice/${vname()}/build`, { clean: $('#clean').value });
  } catch (e) {
    log.textContent = e.message; $('#build').disabled = false; return;
  }
  const poll = async () => {
    const st = await api(`/api/voice/${vname()}/build`);
    log.textContent = st.log.join('\n') || 'Подготовка записей…';
    if (st.state === 'running') { setTimeout(poll, 700); return; }
    $('#build').disabled = false;
    if (st.state === 'done') {
      await loadScript();
      await loadVoices('my:' + vname());
      log.textContent += '\nГолос появился в списке на вкладке «Читать».';
    }
  };
  poll();
});

function renderVoiceMeta(m) {
  const box = $('#voice-meta');
  box.innerHTML = '';
  $('#aligner').hidden = !m;
  if (!m) return;
  const cells = [[m.recordings, 'записей'], [fmt(m.seconds / 60), 'минут звука'], [m.diphones, 'разных дифонов'],
                 [m.units, 'экземпляров дифонов'], [Math.round(m.f0_median) + ' Гц', 'средняя высота голоса'],
                 [fmt(m.formant_scale, 2), 'форманты относительно «робота»']];
  const grid = document.createElement('div');
  grid.className = 'meta-grid';
  cells.forEach(([v, l]) => { const d = document.createElement('div'); d.innerHTML = `<b>${v}</b>${l}`; grid.append(d); });
  box.append(grid);
  const p = document.createElement('p');
  p.className = 'hint';
  p.textContent = `Собран ${m.built} за ${fmt(m.build_seconds)} с. Уточнение границ: сдвиг на итерациях ${m.align_shift_ms.map(x => fmt(x)).join(' → ')} мс.`;
  box.append(p);
  if (m.issues.length) {
    const ul = document.createElement('ul');
    m.issues.forEach(i => { const li = document.createElement('li'); li.textContent = `Фраза ${i.id}: ${i.issues.join(', ')} – «${i.text}»`; ul.append(li); });
    box.append('Стоит перезаписать:', ul);
  }
  const sel = $('#align-sel');
  sel.innerHTML = '';
  SCRIPT.items.filter(i => i.recorded).forEach(i => sel.append(new Option(`${i.id}. ${i.text.slice(0, 60)}`, i.id)));
  drawAlignment();
}
$('#align-sel').addEventListener('change', drawAlignment);

async function drawAlignment() {
  const id = $('#align-sel').value;
  if (!id) return;
  let a;
  try { a = await api(`/api/voice/${vname()}/alignment/${id}`); } catch (e) { return; }
  const cv = $('#align-canvas'), g = cv.getContext('2d');
  const W = cv.width, H = cv.height, half = H / 2;
  g.clearRect(0, 0, W, H);
  const nf = a.spec.length, nb = a.spec[0].length;
  const img = g.createImageData(nf, nb);
  for (let t = 0; t < nf; t++) for (let b = 0; b < nb; b++) {
    const v = 255 - a.spec[t][b], o = ((nb - 1 - b) * nf + t) * 4;
    img.data[o] = img.data[o + 1] = img.data[o + 2] = v; img.data[o + 3] = 255;
  }
  const tmp = document.createElement('canvas');
  tmp.width = nf; tmp.height = nb; tmp.getContext('2d').putImageData(img, 0, 0);
  g.imageSmoothingEnabled = true;
  g.drawImage(tmp, 0, 0, W, half - 4);
  g.drawImage(tmp, 0, half + 4, W, half - 4);
  const X = t => t / a.duration * W;
  const lines = (rows, y0, color) => {
    g.strokeStyle = color; g.fillStyle = color; g.font = '15px "PT Sans", sans-serif'; g.lineWidth = 1.5;
    rows.forEach((r, i) => {
      const x = X(r[1]);
      g.beginPath(); g.moveTo(x, y0); g.lineTo(x, y0 + half - 4); g.stroke();
      const next = rows[i + 1] ? X(rows[i + 1][1]) : W;
      if (r[0] !== '_') g.fillText(r[0], x + Math.max(2, (next - x) / 2 - 5), y0 + 16);
    });
  };
  lines(a.phones_dtw, 0, '#a23b5c');
  lines(a.phones, half + 4, '#2e5aac');
}

$('#how-go').addEventListener('click', async () => {
  const steps = $('#steps');
  steps.innerHTML = '<li>Разбираю…</li>';
  let d;
  try { d = await post('/api/analyze', { text: $('#how-text').value, voice: $('#voice').value }); }
  catch (e) { steps.innerHTML = `<li>${e.message}</li>`; return; }
  const step = (title, what, html) => {
    const li = document.createElement('li');
    li.innerHTML = `<h3>${title}</h3><p class="what">${what}</p><div class="box">${html}</div>`;
    steps.append(li);
    return li;
  };
  steps.innerHTML = '';
  const esc = s => s.replace(/[&<>]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;' }[c]));
  step('Нормализация', 'Числа, даты и сокращения превращаются в слова; падеж числительного – по предлогу и существительному.', esc(d.normalized));
  step('Ударения', 'Явная пометка «+», буква ё, омографы по контексту (все / всё, сло́ва / слова́), словарь; служебные слова безударны.',
    d.stress.map(s => s.clitic ? `<span style="color:var(--muted)">${esc(s.stressed)}</span>` : esc(s.stressed)).join(' '));
  step('Транскрипция', 'Правила чтения: редукция безударных гласных, оглушение и озвончение, мягкость, непроизносимые согласные. Служебные слова сливаются с соседним.',
    d.syntagmas.map(s => `[${esc(s.transcription)}]`).join(' &nbsp;|&nbsp; '));
  step('Синтагмы и интонация', 'Знаки препинания делят текст на синтагмы; для каждой выбирается интонационная конструкция и её центр.',
    '<table><tr><th>синтагма</th><th>ИК</th><th>центр</th></tr>' +
    d.ik.map(s => `<tr><td>${esc(s.text)}</td><td>${s.ik}</td><td>${esc(s.center)}</td></tr>`).join('') + '</table>');
  const li = step('Длительности и мелодика', 'Длительность каждого звука (ударные длиннее, перед паузой – удлинение) и кривая основного тона F0.', '<canvas width="1100" height="260"></canvas>');
  drawProsody(li.querySelector('canvas'), d);
  if (d.units) {
    const cls = u => u.source === 'робот' ? 'robot' : u.source === 'склейка' ? 'glue' : u.source === u.diphone ? 'exact' : 'near';
    step('Выбор дифонов из записей', 'Для каждого перехода между звуками алгоритм Витерби выбрал экземпляр из базы диктора. Зелёная рамка – точный дифон, жёлтая – похожий, фиолетовая – склейка из половинок, красная – формантный синтез.',
      d.units.map(u => `<span class="chip ${cls(u)}" title="запись ${u.utt ?? '–'}">${esc(u.diphone)}</span>`).join(''));
  }
});

function drawProsody(cv, d) {
  const g = cv.getContext('2d'), W = cv.width, H = cv.height, top = 30, bot = H - 40;
  const X = t => t / d.duration * W;
  const lo = Math.min(...d.f0.hz) * 0.9, hi = Math.max(...d.f0.hz) * 1.05;
  const Y = f => bot - (f - lo) / (hi - lo) * (bot - top);
  let t = 0;
  g.font = '14px "PT Sans", sans-serif';
  d.phones.forEach(p => {
    const x0 = X(t), x1 = X(t + p.dur);
    if (p.label !== '_') {
      g.fillStyle = p.stressed ? '#ffe38a' : (/^[aoueiy@]$/.test(p.label) ? '#e8ecf3' : '#f6f7f9');
      g.fillRect(x0, bot + 6, x1 - x0 - 1, 26);
      g.fillStyle = '#172033';
      if (x1 - x0 > 12) g.fillText(p.label, x0 + 2, bot + 24);
    }
    t += p.dur;
  });
  g.strokeStyle = '#2e5aac'; g.lineWidth = 2; g.beginPath();
  d.f0.t.forEach((tt, i) => { const x = X(tt), y = Y(d.f0.hz[i]); i ? g.lineTo(x, y) : g.moveTo(x, y); });
  g.stroke();
  g.fillStyle = '#5e677a';
  g.fillText(`${Math.round(hi)} Гц`, 4, top - 8);
  g.fillText(`${Math.round(lo)} Гц`, 4, bot - 4);
  d.ik.forEach(s => { g.fillStyle = '#2e5aac'; g.fillText(s.ik, X(s.start) + 4, top + 6); });
}

loadVoices();
