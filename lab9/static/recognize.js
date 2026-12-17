'use strict';

async function handleUtterance(payload) {
  if (S.busy || S.suppress) return;
  S.busy = true;
  setSuppress(true);
  updateMicStatus();
  $('#heard').textContent = 'Распознаю…';
  $('#metrics').textContent = 'своя модель · ' + fmtNumber(payload.duration, 2) + ' с записи';
  try {
    const form = new FormData();
    form.append('file', payload.blob, 'utterance.wav');
    form.append('mode', S.settings.method);
    form.append('lang', 'ru');
    form.append('model', S.settings.model);
    form.append('profile', S.settings.profile || '');
    form.append('alpha', S.settings.alpha || 'auto');
    form.append('strictness', String(S.settings.strictness));
    const res = await api('/api/recognize', { method: 'POST', form });
    S.lastAudio = res.audio_url;
    $('#play-heard').disabled = !S.lastAudio;
    renderRecognition(res);
    addJournalFromResult(res);
    if (!res.accepted) {
      await speakText('Не поняла, повторите.');
      return;
    }
    await executeCommand(res.command, res);
  } catch (error) {
    $('#heard').textContent = 'Ошибка распознавания';
    $('#metrics').textContent = error.message;
    toast(error.message, true);
  } finally {
    S.busy = false;
    setSuppress(false);
    updateMicStatus();
    if (!S.settings.continuous) setListening(false);
  }
}

function renderRecognition(res) {
  const heard = res.phrase || (res.top && res.top[0] ? res.top[0].phrase : '') || '—';
  $('#heard').textContent = res.accepted
    ? '«' + heard + '»'
    : 'Не поняла · ближе всего «' + heard + '»';
  const bits = [res.mode === 'dtw' ? 'DTW' : 'HMM'];
  bits.push(res.accepted ? '<span class="ok">принято</span>' : '<span class="bad">отказ</span>');
  if (res.llr !== null && res.llr !== undefined) bits.push('LLR ' + fmtNumber(res.llr, 2));
  if (res.distance !== undefined) bits.push('D ' + fmtNumber(res.distance, 3));
  if (res.alpha !== undefined) bits.push('α ' + fmtNumber(res.alpha, 2));
  if (res.confidence !== undefined) bits.push('P ' + fmtNumber(res.confidence, 2));
  if (res.timings) bits.push(res.timings.decode_ms + ' мс');
  $('#metrics').innerHTML = bits.join(' · ');
}

function addJournalFromResult(res) {
  const phrase = res.phrase || (res.top && res.top[0] ? res.top[0].phrase : '') || '—';
  let detail = res.mode === 'dtw'
    ? 'DTW · расстояние ' + fmtNumber(res.distance, 3) + ' · порог ' + fmtNumber(res.threshold, 2)
    : 'LLR ' + fmtNumber(res.llr, 2) + ' · порог ' + fmtNumber(res.threshold, 2) + ' · α ' + fmtNumber(res.alpha, 2);
  if (res.timings) detail += ' · ' + res.timings.decode_ms + ' мс';
  if (!res.accepted && res.top && res.top[0]) detail += ' · лучшая: ' + res.top[0].phrase;
  addJournal({
    phrase, accepted: res.accepted,
    action: res.command ? res.command.action : '',
    detail, audio: res.audio_url, mode: res.mode
  });
}

function addJournal(entry) {
  S.journal.unshift({ time: nowTime(), ...entry });
  S.journal = S.journal.slice(0, 30);
  renderJournal();
}

function renderJournal() {
  const list = $('#journal');
  list.innerHTML = '';
  $('#journal-empty').hidden = S.journal.length > 0;
  S.journal.forEach(entry => {
    const item = el('li');
    item.append(el('time', '', entry.time));
    const body = el('div');
    body.append(el('div', 'j-phrase', '«' + entry.phrase + '»'));
    const action = entry.action ? (ACTION_LABELS[entry.action] || entry.action) : 'не распознано';
    body.append(el('div', 'j-detail', action + ' · ' + entry.detail));
    item.append(body);
    const side = el('div');
    side.append(el('span', 'j-badge ' + (entry.accepted ? 'ok' : 'reject'),
      entry.accepted ? 'принято' : 'отказ'));
    if (entry.audio) {
      const replay = el('button', 'j-replay', 'прослушать');
      replay.addEventListener('click', () => replayAudio(entry.audio));
      side.append(replay);
    }
    item.append(side);
    list.append(item);
  });
}

function markSpeakingPara(on) {
  $$('#reader .para').forEach(p => p.classList.remove('speaking'));
  if (on && S.essay) {
    const node = $$('#reader .para')[S.para];
    if (node) node.classList.add('speaking');
  }
}

async function readCurrent(prefix = '') {
  if (!S.essay) {
    await speakText('Сначала откройте сочинение.');
    return;
  }
  selectPara(S.para);
  markSpeakingPara(true);
  S.reading = true;
  try {
    const text = S.essay.paragraphs[S.para];
    await speakText(prefix ? prefix + ' ' + text : text);
  } finally {
    S.reading = false;
    markSpeakingPara(false);
  }
}

async function executeCommand(command) {
  if (!command) return;
  const action = command.action;
  if (action === 'open_essay') {
    try {
      await stopAll();
      await openEssay(command.param, { read: true });
    } catch (error) {
      await speakText('Не удалось открыть сочинение.');
    }
    return;
  }
  if (action === 'read') {
    await stopAll();
    await readCurrent();
    return;
  }
  if (action === 'continue' || action === 'next' || action === 'prev') {
    if (!S.essay) {
      await speakText('Сначала откройте сочинение.');
      return;
    }
    await stopAll();
    const target = S.para + (action === 'prev' ? -1 : 1);
    if (target < 0 || target >= S.essay.paragraphs.length) {
      await speakText(target < 0 ? 'Это начало сочинения.' : 'Это конец сочинения.');
      return;
    }
    selectPara(target);
    await readCurrent();
    return;
  }
  if (action === 'stop') {
    await stopAll();
    await speakText('Остановила.');
    return;
  }
  if (action === 'louder' || action === 'quieter') {
    S.settings.volume = clamp(Number(S.settings.volume) + (action === 'louder' ? 0.15 : -0.15), 0, 1.5);
    setValue('volume', S.settings.volume);
    updateOutputs();
    $('#player').volume = clamp(Number(S.settings.volume), 0, 1);
    queueSettings(true);
    await speakText(action === 'louder' ? 'Громче.' : 'Тише.');
    return;
  }
  if (action === 'faster' || action === 'slower') {
    S.settings.tempo = clamp(Number(S.settings.tempo) + (action === 'faster' ? 0.1 : -0.1), 0.6, 1.5);
    setValue('tempo', S.settings.tempo);
    updateOutputs();
    queueSettings(true);
    await speakText(action === 'faster' ? 'Быстрее.' : 'Медленнее.');
    return;
  }
  if (action === 'author') {
    if (!S.essay) {
      await speakText('Сначала откройте сочинение.');
      return;
    }
    await speakText('Автор сочинения — ' + S.essay.author + '.');
    return;
  }
  if (action === 'words') {
    if (!S.essay) {
      await speakText('Сначала откройте сочинение.');
      return;
    }
    const paraWords = S.essay.paragraphs[S.para].trim().split(/\s+/).filter(Boolean).length;
    await speakText('В сочинении ' + S.essay.words + ' слов, в этом абзаце ' + paraWords + '.');
    return;
  }
  if (action === 'summary') {
    if (!S.essay) {
      await speakText('Сначала откройте сочинение.');
      return;
    }
    showSummary();
    await speakText('Краткое содержание. ' + S.essay.summary.join(' '));
    return;
  }
  if (action === 'list') {
    showEssayList();
    await speakText('В библиотеке ' + S.essays.length + ' сочинений.');
    return;
  }
  if (action === 'help') {
    showHelp();
    await speakText('Открыла подсказку по командам.');
    return;
  }
  await speakText('Готово.');
}

async function stopAll() {
  cancelPlayback();
  S.reading = false;
  markSpeakingPara(false);
  if (window.speechSynthesis) speechSynthesis.cancel();
}
