'use strict';

function hydrate(st) {
  S.server = true;
  S.settings = st.settings;
  S.voices = st.voices || [];
  S.models = st.models || [];
  S.profiles = st.profiles || [];
  S.essays = st.essays || [];
  populateVoices(S.voices);
  populateModels(S.models);
  populateProfiles(S.profiles);
  setValue('method', S.settings.method);
  setValue('lang', S.settings.lang);
  setValue('profile', S.settings.profile || '');
  setValue('voice', S.settings.voice);
  setValue('tempo', S.settings.tempo);
  setValue('volume', S.settings.volume);
  setValue('strictness', S.settings.strictness);
  $('#continuous').checked = !!S.settings.continuous;
  applyModeUI();
  $('#server-dot').className = 'dot ok';
  $('#server-status').textContent = 'Сервер на связи';
  updateTrainStatus(st.train);
  if (S.essays.length) openEssay(S.essays[0].id, { read: false }).catch(() => { });
}

function serverDown(error) {
  S.server = false;
  $('#server-dot').className = 'dot bad';
  $('#server-status').textContent = 'Сервер не отвечает';
  const log = $('#train-log');
  log.hidden = false;
  log.textContent = (error && error.message ? error.message + '\n' : '')
    + 'Запустите в папке lab9:\nuv run uvicorn app:app --port 8009';
  if (S.listening) setListening(false);
  if (!serverDown.timer) {
    serverDown.timer = setTimeout(async () => {
      serverDown.timer = null;
      await connect(true);
    }, 2600);
  }
}

async function connect(silent = false) {
  try {
    const st = await api('/api/state');
    hydrate(st);
    if (!S.commands.length) await loadCommands();
    await loadEssayList();
    if (!silent) toast('Сервер на связи');
    return true;
  } catch (error) {
    serverDown(error);
    return false;
  }
}

function bindTabs() {
  $$('.tabs button').forEach(btn => {
    btn.addEventListener('click', () => {
      $$('.tabs button').forEach(b => b.setAttribute('aria-selected', String(b === btn)));
      const tab = btn.dataset.tab;
      $$('.tab').forEach(section => { section.hidden = section.id !== 'tab-' + tab; });
      if (tab === 'how') loadBenchmark();
      if (tab === 'profile') {
        const name = S.profileName || $('#profile-name').value.trim() || S.settings.profile;
        if (name) openProfile(name, { save: false });
        else renderProfile();
      }
      if (tab === 'commands' && !S.commands.length) loadCommands();
    });
  });
}

async function restartListening() {
  if (!S.listening) return;
  await setListening(false);
  await setListening(true);
}

function bindSettings() {
  ['method', 'lang', 'model', 'profile', 'voice'].forEach(id => {
    $('#' + id).addEventListener('change', async () => {
      S.settings[id] = selectedValue(id);
      if (id === 'method') {
        applyModeUI();
        if (S.listening) await restartListening();
      }
      if (id === 'model') updateModelStatus();
      if (id === 'profile' && S.settings.profile) {
        openProfile(S.settings.profile, { save: false }).catch(() => { });
      }
      if (id === 'profile' && !S.settings.profile) {
        S.profileName = '';
        S.profileInfo = null;
      }
      queueSettings();
    });
  });
  ['tempo', 'volume', 'strictness'].forEach(id => {
    $('#' + id).addEventListener('input', () => {
      S.settings[id] = Number(selectedValue(id));
      updateOutputs();
      if (id === 'volume') $('#player').volume = clamp(Number(S.settings.volume), 0, 1);
    });
    $('#' + id).addEventListener('change', () => queueSettings());
  });
  $('#continuous').addEventListener('change', event => {
    S.settings.continuous = event.target.checked;
    queueSettings();
  });
  $('#train-model').addEventListener('click', async () => {
    const model = selectedValue('model');
    if (!model) return;
    if (!confirm('Переобучить модель «' + model + '» по записям ЛР 8? Это займёт несколько секунд.')) return;
    try {
      const train = await api('/api/model/train', { method: 'POST', body: { model, force: true } });
      updateTrainStatus(train);
    } catch (error) { toast(error.message, true); }
  });
}

function bindMic() {
  $('#mic').addEventListener('click', () => setListening(!S.listening));
  $('#play-heard').addEventListener('click', () => {
    if (S.lastAudio) replayAudio(S.lastAudio);
  });
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape') {
      closeModal();
      return;
    }
    if (event.code !== 'Space') return;
    if (!$('#modal').hidden) return;
    const tag = (event.target.tagName || '').toLowerCase();
    if (['input', 'textarea', 'select', 'button'].includes(tag) || event.target.isContentEditable) return;
    event.preventDefault();
    setListening(!S.listening);
  });
  window.addEventListener('beforeunload', () => {
    if (S.capture) S.capture.stop();
    if (window.speechSynthesis) speechSynthesis.cancel();
  });
}

function bindReader() {
  $('#reader').addEventListener('click', event => {
    const p = event.target.closest('.para');
    if (p) selectPara(Number(p.dataset.index));
  });
  $('#reader').addEventListener('dblclick', event => {
    const p = event.target.closest('.para');
    if (p) {
      selectPara(Number(p.dataset.index));
      readCurrent();
    }
  });
  $('#reader').addEventListener('keydown', event => {
    const p = event.target.closest('.para');
    if (!p) return;
    if (event.key === 'Enter') {
      event.preventDefault();
      selectPara(Number(p.dataset.index));
      readCurrent();
    } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      selectPara(S.para + (event.key === 'ArrowDown' ? 1 : -1));
      const node = $$('#reader .para')[S.para];
      if (node) node.focus();
    }
  });
  $('#essays-btn').addEventListener('click', showEssayList);
  $('#summary-btn').addEventListener('click', showSummary);
  $('#journal-clear').addEventListener('click', () => {
    S.journal = [];
    renderJournal();
  });
}

function bindModal() {
  $('#modal-close').addEventListener('click', closeModal);
  $('#modal').addEventListener('click', event => {
    if (event.target === $('#modal')) closeModal();
  });
}

async function init() {
  bindTabs();
  bindSettings();
  bindMic();
  bindReader();
  bindCommands();
  bindProfile();
  bindModal();
  renderJournal();
  renderProfile();
  await connect();
}

document.addEventListener('DOMContentLoaded', init);
