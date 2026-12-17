'use strict';

async function loadEssayList() {
  try { S.essays = await api('/api/essays'); }
  catch (error) { toast(error.message, true); }
}

async function fetchEssay(id) {
  if (S.essayCache.has(id)) return S.essayCache.get(id);
  const essay = await api('/api/essays/' + encodeURIComponent(id));
  S.essayCache.set(id, essay);
  return essay;
}

async function openEssay(id, options = {}) {
  const essay = await fetchEssay(id);
  S.essay = essay;
  S.para = 0;
  $('#summary-box').hidden = true;
  renderEssay();
  if (options.read) {
    const prefix = options.prefix || (isRu() ? 'Открываю «' + essay.title + '».' : 'Opening ' + essay.title + '.');
    await readCurrent(prefix);
  }
  return essay;
}

function renderEssay() {
  const essay = S.essay;
  if (!essay) return;
  $('#essay-title').textContent = essay.title;
  $('#essay-meta').textContent = essay.author + ' · ' + essay.words + ' слов · '
    + essay.paragraphs.length + ' абзаца';
  const reader = $('#reader');
  reader.innerHTML = '';
  essay.paragraphs.forEach((text, index) => {
    const p = el('p', 'para', text);
    p.dataset.index = String(index);
    p.tabIndex = 0;
    p.title = 'Нажмите, чтобы выбрать абзац. Enter — прочитать.';
    p.append(el('span', 'para-num', 'абзац ' + (index + 1)));
    reader.append(p);
  });
  selectPara(0, false);
  const list = $('#summary-list');
  list.innerHTML = '';
  essay.summary.forEach(sentence => list.append(el('li', '', sentence)));
}

function selectPara(index, scroll = true) {
  if (!S.essay) return;
  S.para = clamp(index, 0, S.essay.paragraphs.length - 1);
  $$('#reader .para').forEach((p, i) => p.classList.toggle('now', i === S.para));
  $('#chip-para').textContent = 'Абзац ' + (S.para + 1) + ' / ' + S.essay.paragraphs.length;
  const words = S.essay.paragraphs[S.para].trim().split(/\s+/).filter(Boolean).length;
  $('#chip-words').textContent = S.essay.words + ' слов · в абзаце ' + words;
  if (scroll) {
    const node = $$('#reader .para')[S.para];
    if (node) node.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  }
}

function showEssayList() {
  const box = el('div', 'essay-pick');
  S.essays.forEach(item => {
    const button = el('button', 'ghost');
    button.append(el('span', '', item.title));
    button.append(el('small', '', item.author + ' · ' + item.paragraphs + ' абзаца'));
    button.addEventListener('click', async () => {
      closeModal();
      try {
        await stopAll();
        await openEssay(item.id, { read: false });
      } catch (error) { toast(error.message, true); }
    });
    box.append(button);
  });
  openModal('Все сочинения', box);
}

function showSummary() {
  if (!S.essay) {
    toast('Сначала откройте сочинение', true);
    return;
  }
  $('#summary-box').hidden = false;
  $('#summary-box').scrollIntoView({ block: 'nearest', behavior: 'smooth' });
}

function openModal(title, body) {
  $('#modal-title').textContent = title;
  const container = $('#modal-body');
  container.innerHTML = '';
  container.append(body);
  $('#modal').hidden = false;
  document.body.style.overflow = 'hidden';
}

function closeModal() {
  $('#modal').hidden = true;
  document.body.style.overflow = '';
}

function showHelp() {
  const box = el('div');
  const intro = el('p', '', 'Система понимает команды из списка ниже. Синонимы можно менять на вкладке «Команды»: новая русская фраза сразу попадает в грамматику HMM.');
  box.append(intro);
  const modes = [
    ['Своя HMM', 'русские команды, VTLN и отказ по LLR. Модель обучается на записях ЛР 8.'],
    ['Эталоны DTW', 'сравнение с записями профиля: по одной записи на команду.']
  ];
  modes.forEach(([name, text]) => {
    const p = el('p');
    p.append(el('b', '', name + '. '));
    p.append(document.createTextNode(text));
    box.append(p);
  });
  box.append(el('h3', '', 'Команды'));
  const list = el('ul', 'help-list');
  S.commands.forEach(command => {
    const item = el('li');
    const phrases = command.ru;
    item.append(el('b', '', (ACTION_LABELS[command.action] || command.action) + ': '));
    item.append(document.createTextNode('«' + phrases.slice(0, 3).join('», «') + '»'));
    list.append(item);
  });
  box.append(list);
  box.append(el('p', 'hint', 'Пробел включает и выключает микрофон. Двойной щелчок по абзацу читает его.'));
  openModal('Что умеет система', box);
}

async function loadBenchmark() {
  if (S.benchLoaded) return;
  const note = $('#bench-note');
  try {
    const data = await api('/api/benchmark');
    S.benchLoaded = true;
    if (!data.available) {
      note.textContent = 'Бенчмарк ещё не запускался. Он проверяет голоса eSpeak, два темпа, MAP-адаптацию, DTW и ложные срабатывания на предложениях из сочинений.';
      return;
    }
    renderBenchmark(data, note);
  } catch (error) {
    note.textContent = 'Не удалось загрузить результаты: ' + error.message;
  }
}

function cellClass(value) {
  if (value === null || value === undefined) return '';
  const v = Number(value) <= 1 ? Number(value) * 100 : Number(value);
  if (!Number.isFinite(v)) return '';
  if (v >= 90) return 'good';
  if (v >= 75) return 'mid';
  return 'bad';
}

function renderBenchmark(data, note) {
  const rows = data.rows || [];
  note.textContent = 'Обучение на голосе «' + (data.train_voice || 'test') + '» · фраз: '
    + (data.phrases || '—') + ' · записей: ' + (data.recordings || '—')
    + (data.generated ? ' · ' + data.generated : '');
  if (!rows.length) return;
  const table = $('#bench-table');
  table.innerHTML = '';
  const head = el('thead');
  const headRow = el('tr');
  ['Голос', 'Темп', 'HMM', 'HMM + VTLN', 'MAP + VTLN', 'DTW', 'Ложные'].forEach(text => headRow.append(el('th', '', text)));
  head.append(headRow);
  const body = el('tbody');
  rows.forEach(row => {
    const tr = el('tr');
    tr.append(el('td', '', row.voice || '—'));
    tr.append(el('td', '', row.rate ? fmtNumber(row.rate, 0) + ' сл/мин' : '—'));
    [row.hmm, row.hmm_vtln, row.map_vtln, row.dtw].forEach(value => {
      tr.append(el('td', cellClass(value), fmtPercent(value)));
    });
    tr.append(el('td', cellClass(100 - Number(row.false_accept || 0) * 100), fmtPercent(row.false_accept)));
    body.append(tr);
  });
  table.append(head, body);
  table.hidden = false;
  if (data.rejection) {
    const rejection = el('p', 'hint', 'Отказ: проверено ' + data.rejection.sentences + ' посторонних фраз, '
      + 'ложных срабатываний ' + fmtPercent(data.rejection.false_accept) + ' (порог LLR '
      + fmtNumber(data.rejection.threshold, 1) + ').');
    note.after(rejection);
  }
}
