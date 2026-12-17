'use strict';

function bindProfile() {
  $('#profile-load').addEventListener('click', () => {
    const name = $('#profile-name').value.trim();
    if (!name) { toast('Введите имя профиля', true); return; }
    openProfile(name);
  });
  $('#profile-name').addEventListener('keydown', event => {
    if (event.key === 'Enter') $('#profile-load').click();
  });
  $('#profile-train').addEventListener('click', trainProfile);
  $('#profile-recordings').addEventListener('click', event => {
    const recordBtn = event.target.closest('.rec-btn');
    if (recordBtn) {
      const id = recordBtn.dataset.cmd;
      if (S.profileRecording) {
        if (id === S.profileRecordingId && S.profileStop) S.profileStop();
      } else {
        startProfileRecording(id, recordBtn);
      }
      return;
    }
    const deleteBtn = event.target.closest('.rec-del');
    if (deleteBtn) deleteProfileRecording(deleteBtn.dataset.cmd);
  });
}

async function openProfile(name, options = {}) {
  if (!name) {
    S.profileName = '';
    S.profileInfo = null;
    renderProfile();
    return;
  }
  if (!S.commands.length) await loadCommands();
  try {
    const info = await api('/api/profile/' + encodeURIComponent(name));
    S.profileName = name;
    S.profileInfo = info;
    $('#profile-name').value = name;
    if (options.save !== false) {
      S.settings.profile = name;
      populateProfiles([...new Set([...S.profiles, name])]);
      setValue('profile', name);
      queueSettings();
    }
    renderProfile();
  } catch (error) {
    toast(error.message, true);
  }
}

function profileRecordedSet() {
  if (!S.profileInfo) return new Set();
  return new Set(S.profileInfo.recordings || []);
}

function renderProfile() {
  const info = S.profileInfo;
  const recorded = profileRecordedSet();
  const usable = S.commands.filter(c => c.ru && c.ru.length);
  const count = usable.filter(c => recorded.has(c.id)).length;
  $('#profile-count').textContent = count + ' / ' + usable.length + ' записано';
  $('#profile-progress-bar').style.width = usable.length ? Math.round(100 * count / usable.length) + '%' : '0%';
  $('#profile-base').textContent = S.settings.model || '—';
  $('#profile-alpha').textContent = info && info.alpha ? fmtNumber(info.alpha, 2) : '—';
  $('#profile-trained').textContent = info && info.trained ? (info.trained_at || 'да') : 'нет';
  $('#profile-train').disabled = count === 0;
  $('#profile-note').textContent = info && info.trained
    ? 'Модель профиля сохранена. Выберите её на вкладке «Читать» или переключитесь на DTW.'
    : 'MAP использует ту модель, которая выбрана на вкладке «Читать».';
  const list = $('#profile-recordings');
  list.innerHTML = '';
  if (!S.profileName) {
    list.append(el('p', 'empty', 'Введите имя профиля и нажмите «Открыть».'));
    return;
  }
  if (!S.commands.length) {
    list.append(el('p', 'empty', 'Команды не загружены.'));
    return;
  }
  S.commands.forEach(command => {
    const card = el('article', 'rec-card' + (recorded.has(command.id) ? ' done' : ''));
    const phrase = command.ru[0] || '— нет фразы —';
    card.append(el('div', 'rec-phrase', phrase));
    const actions = el('div', 'rec-actions');
    const button = el('button', 'ghost small rec-btn' + (recorded.has(command.id) ? ' ready' : ''),
      recorded.has(command.id) ? 'Переписать' : 'Записать');
    button.dataset.cmd = command.id;
    button.disabled = !command.ru.length;
    actions.append(button);
    if (recorded.has(command.id)) {
      const del = el('button', 'del small rec-del', 'удалить');
      del.dataset.cmd = command.id;
      actions.append(del);
    }
    card.append(actions);
    card.append(el('div', 'rec-sub', (ACTION_LABELS[command.action] || command.action) + ' · ' + command.id));
    list.append(card);
  });
}

async function trainProfile() {
  const name = S.profileName;
  if (!name) { toast('Сначала откройте профиль', true); return; }
  const button = $('#profile-train');
  button.disabled = true;
  button.textContent = 'Обучаю…';
  $('#profile-note').textContent = 'MAP-адаптация: выравнивание записей и сдвиг средних…';
  try {
    const info = await api('/api/profile/' + encodeURIComponent(name) + '/train', { method: 'POST' });
    S.profileInfo = info;
    S.settings.profile = name;
    queueSettings(true);
    renderProfile();
    toast('Профиль обучен: α ' + fmtNumber(info.alpha, 2));
    const st = await api('/api/state');
    S.models = st.models;
    S.profiles = st.profiles;
    populateModels(S.models);
    populateProfiles(S.profiles);
    setValue('profile', name);
  } catch (error) {
    $('#profile-note').textContent = error.message;
    toast(error.message, true);
  } finally {
    button.textContent = 'Обучить MAP-профиль';
    button.disabled = false;
  }
}

async function startProfileRecording(cid, button) {
  if (S.profileRecording) { toast('Сначала закончите текущую запись', true); return; }
  if (!S.profileName) { toast('Сначала откройте профиль', true); return; }
  if (S.listening) await setListening(false);
  const command = S.commands.find(c => c.id === cid);
  const recorder = new SimpleRecorder();
  try {
    await recorder.start();
  } catch (error) {
    toast('Микрофон: ' + error.message, true);
    return;
  }
  S.profileRecording = true;
  S.profileRecordingId = cid;
  updateMicStatus();
  if (command && command.ru[0]) toast('Говорите: «' + command.ru[0] + '»');
  $$('.rec-btn').forEach(btn => { if (btn !== button) btn.disabled = true; });
  button.classList.add('recording');
  let remaining = 5;
  let timer = null;
  const finish = async () => {
    if (!S.profileRecording) return;
    clearInterval(timer);
    S.profileRecording = false;
    S.profileRecordingId = '';
    S.profileStop = null;
    button.disabled = true;
    button.textContent = 'Сохраняю…';
    const result = await recorder.stop();
    updateMicStatus();
    if (!result) {
      toast('Запись слишком короткая', true);
      renderProfile();
      return;
    }
    try {
      const form = new FormData();
      form.append('file', result.blob, cid + '.wav');
      await api('/api/profile/' + encodeURIComponent(S.profileName) + '/record/' + encodeURIComponent(cid), {
        method: 'POST', form
      });
      toast('Фраза записана');
      await openProfile(S.profileName, { save: false });
    } catch (error) {
      toast(error.message, true);
      renderProfile();
    }
  };
  timer = setInterval(() => {
    remaining -= 0.1;
    button.textContent = 'Стоп ' + Math.max(0, remaining).toFixed(1).replace('.', ',');
    if (remaining <= 0) finish();
  }, 100);
  S.profileStop = finish;
}

async function deleteProfileRecording(cid) {
  if (!S.profileName) return;
  if (!confirm('Удалить запись команды «' + cid + '»?')) return;
  try {
    await api('/api/profile/' + encodeURIComponent(S.profileName) + '/record/' + encodeURIComponent(cid), {
      method: 'DELETE'
    });
    await openProfile(S.profileName, { save: false });
    toast('Запись удалена');
  } catch (error) { toast(error.message, true); }
}
