import os
import sys

_EYZIS = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
LAB8 = os.path.join(_EYZIS, 'lab8')
VOICES_DIR = os.path.join(LAB8, 'voices')
if LAB8 not in sys.path:
    sys.path.insert(0, LAB8)

from tts.g2p import transcribe
from tts.phones import ALL, MANNER, PAUSE, READABLE, is_vowel, readable
from tts.textnorm import normalize
from tts.engine import engine as tts_engine, Settings as TTSSettings
from tts.voicebuild import load_recording


def phone_text(label: str) -> str:
    
    if label == '_':
        return '|'
    base = READABLE.get(label[:-1] if label.endswith("'") else label, label)
    return base + ("'" if label.endswith("'") else '')


def readable_phones(labels) -> str:
    
    return '[' + ''.join(phone_text(p) for p in labels if p != '_') + ']'


def available_voices():
    
    out = []
    if os.path.isdir(VOICES_DIR):
        for name in sorted(os.listdir(VOICES_DIR)):
            if os.path.exists(os.path.join(VOICES_DIR, name, 'voice.json')):
                out.append(name)
    return out
