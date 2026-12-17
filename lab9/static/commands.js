'use strict';

function bindCommands() {
  $('#add-command').addEventListener('click', () => {
    let n = 1;
    const ids = new Set(S.commands.map(c => c.id));
    while (ids.has('user_' + n)) n += 1;
    S.commands.push({ id: 'user_' + n, action: 'read', param: null, ru: [] });
    renderCommands();
    const cards = $$('.command-card');
    if (cards.length) cards[cards.length - 1].scrollIntoView({ block: 'center', behavior: 'smooth' });
  });
  $('#save-commands').addEventListener('click', saveCommands);
  $('#try-btn').addEventListener('click', tryPhrase);
  $('#try-text').addEventListener('keydown', event => {
    if (event.key === 'Enter') tryPhrase();
  });
}

async function loadCommands() {
  try {
    const data = await api('/api/commands');
    S.commands = data.commands;
    S.actions = data.actions;
    renderCommands();
  } catch (error) {
    toast('Команды не загрузились: ' + error.message, true);
  }
}

function actionOptions(selected) {
  const names = S.actions.length ? S.actions : Object.keys(ACTION_LABELS);
  return names.map(action => option(action, ACTION_LABELS[action] || action, action === selected));
}

function paramControl(command) {
  if (command.action === 'open_essay') {
    const select = el('select');
    S.essays.forEach(item => select.append(option(item.id, item.title, item.id === command.param)));
    if (!S.essays.some(item => item.id === command.param)) {
      select.prepend(option(command.param || '', command.param || '— выберите сочинение —', true));
    }
    select.addEventListener('change', () => { command.param = select.value; });
    return select;
  }
  return null;
}

function renderCommands() {
  const list = $('#command-list');
  if (!list) return;
  list.innerHTML = '';
  if (!S.commands.length) {
    list.append(el('p', 'empty', 'Команд пока нет. Нажмите «Добавить команду».'));
    return;
  }
  S.commands.forEach((command, index) => {
    const card = el('article', 'command-card');
    const top = el('div', 'command-top');
    const action = el('select');
    actionOptions(command.action).forEach(opt => action.append(opt));
    action.addEventListener('change', () => {
      command.action = action.value;
      if (command.action === 'open_essay') command.param = command.param || (S.essays[0] && S.essays[0].id) || null;
      else command.param = null;
      renderCommands();
    });
    top.append(action, el('code', '', command.id));
    const del = el('button', 'del small', 'удалить');
    del.addEventListener('click', () => {
      S.commands.splice(index, 1);
      renderCommands();
    });
    top.append(del);
    card.append(top);

    const param = paramControl(command);
    if (param) {
      const row = el('div', 'command-top');
      row.append(param);
      card.append(row);
    }

    const ruLabel = el('label', '', 'Русские фразы (по одной в строке)');
    const ru = el('textarea');
    ru.value = command.ru.join('\n');
    ru.placeholder = 'читай\nпрочитай вслух';
    ru.addEventListener('input', () => {
      command.ru = ru.value.split('\n').map(s => s.trim()).filter(Boolean);
    });
    ruLabel.append(ru);
    card.append(ruLabel);

    const foot = el('div', 'command-foot');
    foot.append(el('span', 'id-line', 'фраз: ' + command.ru.length));
    card.append(foot);
    list.append(card);
  });
}

async function saveCommands() {
  const status = $('#save-status');
  status.className = 'save-status';
  status.textContent = 'Сохраняю…';
  try {
    await api('/api/commands', { method: 'POST', body: { commands: S.commands } });
    await loadCommands();
    status.className = 'save-status ok';
    status.textContent = 'Сохранено. Грамматика команд пересобрана.';
    toast('Команды сохранены');
    const st = await api('/api/state');
    S.models = st.models;
    S.profiles = st.profiles;
    populateModels(S.models);
    populateProfiles(S.profiles);
    await loadEssayList();
  } catch (error) {
    status.className = 'save-status bad';
    status.textContent = error.message;
    toast(error.message, true);
  }
}

async function tryPhrase() {
  const text = $('#try-text').value.trim();
  const out = $('#try-result');
  if (!text) return;
  out.textContent = 'Сопоставляю…';
  try {
    const res = await api('/api/interpret', { method: 'POST', body: { text } });
    out.innerHTML = '';
    if (res.accepted) {
      out.append(document.createTextNode('Ближе всего: '));
      out.append(el('strong', '', '«' + res.phrase + '»'));
      out.append(document.createTextNode(' → ' + (ACTION_LABELS[res.command.action] || res.command.action)
        + ', сходство ' + fmtNumber(res.score, 3)));
    } else {
      out.append(document.createTextNode('Не принято. Лучший вариант: «' + res.phrase + '», сходство '
        + fmtNumber(res.score, 3) + ' (порог 0,55).'));
    }
  } catch (error) {
    out.textContent = error.message;
  }
}
