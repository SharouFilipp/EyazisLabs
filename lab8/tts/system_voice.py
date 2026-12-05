import ctypes
import os
import sys
import tempfile

import numpy as np
import soundfile as sf

from .features import to_fs

from .stress import _lock
SYNTH_CB = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.POINTER(ctypes.c_short), ctypes.c_int, ctypes.c_void_p)


class EspeakVoice:

    def __init__(self):
        import espeakng_loader
        self.lib = ctypes.CDLL(espeakng_loader.get_library_path())
        self.sr = self.lib.espeak_Initialize(2, 500, espeakng_loader.get_data_path().encode(), 0)
        self.buf = []

        @SYNTH_CB
        def cb(wav, n, events):
            if n > 0:
                self.buf.append(np.ctypeslib.as_array(wav, shape=(n,)).copy())
            return 0
        self._cb = cb
        self.lib.espeak_SetSynthCallback(self._cb)
        self.lib.espeak_Synth.argtypes = [ctypes.c_char_p, ctypes.c_size_t, ctypes.c_uint, ctypes.c_int,
                                          ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p]

    def say(self, text: str, tempo=1.0, pitch=0.0, female=False) -> np.ndarray:
        with _lock:
            self.lib.espeak_SetVoiceByName(b'ru+f3' if female else b'ru')
            self.lib.espeak_SetParameter(1, int(160 * tempo), 0)
            self.lib.espeak_SetParameter(3, int(np.clip(50 + pitch * 4, 0, 100)), 0)
            self.buf = []
            b = text.encode('utf-8')
            self.lib.espeak_Synth(b, len(b) + 1, 0, 0, 0, 1, None, None)
            self.lib.espeak_Synchronize()
            x = np.concatenate(self.buf) if self.buf else np.zeros(1, np.int16)
        return to_fs(x.astype(np.float32) / 32768, self.sr)


class SapiVoices:

    def __init__(self):
        self.engine = None
        self.voices = []
        if sys.platform != 'win32':
            return
        try:
            import pyttsx3
            self.engine = pyttsx3.init('sapi5')
            self.voices = [(v.id, v.name) for v in self.engine.getProperty('voices')]
        except Exception:
            self.engine = None

    def russian(self):
        return [(vid, name) for vid, name in self.voices
                if any(k in (name + vid).lower() for k in ('russian', 'irina', 'pavel', 'ru-ru', 'svetlana', 'dmitry'))]

    def say(self, text: str, voice_id: str, tempo=1.0) -> np.ndarray:
        with _lock:
            fd, path = tempfile.mkstemp(suffix='.wav')
            os.close(fd)
            self.engine.setProperty('voice', voice_id)
            self.engine.setProperty('rate', int(180 * tempo))
            self.engine.save_to_file(text, path)
            self.engine.runAndWait()
            x, sr = sf.read(path, dtype='float32', always_2d=True)
            os.remove(path)
        return to_fs(x.mean(axis=1), sr)
