const SERVER = 'http://127.0.0.1:8008';

chrome.runtime.onInstalled.addListener(() => {
  chrome.contextMenus.create({ id: 'read', title: 'Прочитать вслух', contexts: ['selection'] });
  chrome.contextMenus.create({ id: 'stop', title: 'Остановить чтение', contexts: ['all'] });
});

async function read(text) {
  if (!text || !text.trim()) return;
  try {
    await fetch(SERVER + '/api/read', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ text })
    });
  } catch (e) {
    console.warn('Сервер синтеза не запущен: uv run uvicorn app:app --port 8008', e);
  }
}

async function selectionOf(tabId) {
  const [res] = await chrome.scripting.executeScript({ target: { tabId }, func: () => String(getSelection()) });
  return res?.result || '';
}

chrome.contextMenus.onClicked.addListener((info, tab) => {
  if (info.menuItemId === 'read') read(info.selectionText);
  if (info.menuItemId === 'stop') fetch(SERVER + '/api/stop', { method: 'POST' });
});
chrome.commands.onCommand.addListener(async (cmd, tab) => {
  if (cmd === 'read-selection') read(await selectionOf(tab.id));
});
chrome.action.onClicked.addListener(async tab => read(await selectionOf(tab.id)));
