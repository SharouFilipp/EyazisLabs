import json
import sys
import time
import urllib.request

import keyboard
import pyperclip

SERVER = 'http://127.0.0.1:8008'


def post(path, body=None):
    req = urllib.request.Request(SERVER + path, data=json.dumps(body or {}).encode('utf-8'),
                                 headers={'Content-Type': 'application/json'}, method='POST')
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read().decode('utf-8'))


def read_selection():
    old = pyperclip.paste()
    pyperclip.copy('')
    keyboard.release('alt')
    keyboard.send('ctrl+c')
    time.sleep(0.15)
    text = pyperclip.paste().strip()
    pyperclip.copy(old)
    if not text:
        print('Ничего не выделено.')
        return
    print('Читаю:', text[:70].replace('\n', ' '), '…' if len(text) > 70 else '')
    try:
        r = post('/api/read', {'text': text})
        print(f"  {r['duration']:.1f} с, голос {r['voice']}")
    except Exception as e:
        print('  сервер синтеза недоступен:', e)


def main():
    try:
        urllib.request.urlopen(SERVER + '/api/settings', timeout=3)
    except Exception:
        print('Сначала запустите сервер: uv run uvicorn app:app --port 8008')
        sys.exit(1)
    keyboard.add_hotkey('ctrl+alt+r', read_selection)
    keyboard.add_hotkey('ctrl+alt+s', lambda: post('/api/stop'))
    print('Выделите текст в любой программе и нажмите Ctrl+Alt+R. Остановить — Ctrl+Alt+S, выход — Ctrl+Alt+Q.')
    keyboard.wait('ctrl+alt+q')


if __name__ == '__main__':
    main()
