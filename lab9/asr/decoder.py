
from dataclasses import dataclass, field

import numpy as np

from .features import FS, HOP, features
from .lab8_bridge import ALL, phone_text, readable_phones

LOG2 = float(np.log(0.5))


@dataclass
class Phrase:
    
    command_id: str
    text: str
    phones: list[str]


@dataclass
class DecodeResult:
    score: float
    end_scores: np.ndarray
    phrase_index: int
    path: np.ndarray
    chain: list[str]
    offset: int

    @property
    def labels(self):
        return [p for p in self.chain if p != '_']


def _viterbi_chain(emit: np.ndarray, start_positions: np.ndarray, end_positions: list[tuple[int, ...]]):
    
    T, N = emit.shape
    delta = np.full(N, -np.inf, np.float32)
    if T == 0:
        return np.full(len(end_positions), -np.inf, np.float32), 0, np.zeros(0, np.int32), None
    delta[start_positions] = emit[0, start_positions]
    back = np.zeros((T, N), np.int8)
    blocked = np.zeros(N, bool)
    blocked[start_positions] = True
    for t in range(1, T):
        prev = np.full(N, -np.inf, np.float32)
        prev[1:] = delta[:-1]
        prev[blocked] = -np.inf
        take = prev > delta
        delta = emit[t] + LOG2 + np.where(take, prev, delta)
        back[t] = take
    ends = np.array([max(delta[list(e)]) for e in end_positions], np.float32)
    best = int(np.argmax(ends))
    best_pos = int(max(end_positions[best], key=lambda p: delta[p]))
    path = np.zeros(T, np.int32)
    s = best_pos
    for t in range(T - 1, -1, -1):
        path[t] = s
        if t and back[t, s]:
            s -= 1
    return ends, best, path, back


class Grammar:
    

    def __init__(self, phrases: list[Phrase], model):
        self.model = model
        self.phrases: list[Phrase] = []
        self.offsets: list[int] = []
        self.chains: list[list[str]] = []
        self.starts: list[np.ndarray] = []
        self.ends: list[tuple[int, ...]] = []
        state_ids, pos = [], 0
        for ph in phrases:
            labels = [p for p in ph.phones if p in model.label_idx]
            if not labels:
                continue
            chain = ['_'] + labels + ['_']
            ids = model.state_ids(chain)
            off = pos
            self.phrases.append(ph)
            self.offsets.append(off)
            self.chains.append(chain)
            self.starts.append(np.array([off, off + 3], np.int32))
            self.ends.append((off + len(ids) - 1, off + len(ids) - 4))
            state_ids.append(ids)
            pos += len(ids)
        self.state_ids = np.concatenate(state_ids) if state_ids else np.zeros(0, np.int32)
        self.start_all = np.unique(np.concatenate(self.starts)) if self.starts else np.zeros(0, np.int32)
        self.n = len(self.state_ids)

    def decode(self, feats: np.ndarray) -> DecodeResult:
        emit = self.model.loglik_matrix(feats, self.state_ids)
        ends, best, path, _ = _viterbi_chain(emit, self.start_all, self.ends)
        if len(self.phrases) == 0:
            return DecodeResult(-np.inf, ends, -1, path, [], 0)
        return DecodeResult(float(ends[best]), ends, best, path, self.chains[best], self.offsets[best])

    def scores_by_command(self, result: DecodeResult) -> dict[str, float]:
        out = {}
        for ph, s in zip(self.phrases, result.end_scores):
            out[ph.command_id] = max(out.get(ph.command_id, -np.inf), float(s))
        return out

    def alignment(self, result: DecodeResult) -> list[dict]:
        
        if result.phrase_index < 0 or len(result.path) == 0:
            return []
        ph = self.phrases[result.phrase_index]
        chain = self.chains[result.phrase_index]
        off = self.offsets[result.phrase_index]
        out = []
        prev_end = 0
        for k, label in enumerate(chain):
            a = np.where(result.path == off + 3 * k)[0]
            b = np.where(result.path == off + 3 * k + 1)[0]
            c = np.where(result.path == off + 3 * k + 2)[0]
            frames = np.concatenate([a, b, c])
            if len(frames):
                t0, t1 = int(frames.min()), int(frames.max()) + 1
            else:
                t0 = t1 = prev_end
            prev_end = t1
            out.append({'label': label, 'phone': phone_text(label),
                        'start': round(t0 * HOP / FS, 3), 'end': round(t1 * HOP / FS, 3)})
        return out


class PhoneLoop:
    

    def __init__(self, model, penalty: float = 6.0):
        self.model = model
        self.labels = np.array(model.labels)
        self.n_phone = len(self.labels)
        self.S = self.n_phone * 3
        self.penalty = penalty
        self.first = np.arange(self.n_phone) * 3
        self.last = self.first + 2

    def decode(self, feats: np.ndarray, backtrace: bool = True):
        emit = self.model.loglik(feats)
        T, S = emit.shape
        if T == 0:
            return {'score': -np.inf, 'path': np.zeros(0, np.int32), 'code': np.zeros(0, np.int8),
                    'jump_src': np.zeros(0, np.int32), 'labels': []}
        first_mask = np.zeros(S, bool)
        first_mask[self.first] = True
        delta = np.full(S, -np.inf, np.float32)
        delta[self.first] = emit[0, self.first]
        back = np.zeros((T, S), np.int8) if backtrace else None
        jump_src = np.zeros(T, np.int32) if backtrace else None
        for t in range(1, T):
            stay = delta
            prev = np.full(S, -np.inf, np.float32)
            prev[1:] = delta[:-1]
            prev[first_mask] = -np.inf
            best = stay.copy()
            code = np.zeros(S, np.int8)
            take = prev > best
            best[take] = prev[take]
            code[take] = 1
            js = int(np.argmax(delta[self.last]))
            jump = float(delta[self.last[js]]) - self.penalty
            tj = first_mask & (jump > best)
            best[tj] = jump
            code[tj] = 2
            if backtrace:
                back[t] = code
                jump_src[t] = js
            delta = emit[t] + LOG2 + best
        s = int(np.argmax(delta))
        score = float(delta[s])
        path = np.zeros(T, np.int32)
        if backtrace:
            for t in range(T - 1, -1, -1):
                path[t] = s
                if t:
                    c = back[t, s]
                    if c == 1:
                        s -= 1
                    elif c == 2:
                        s = int(self.last[jump_src[t]])
        labels = self.labels[path // 3] if backtrace else []
        return {'score': score, 'path': path, 'labels': labels}


def best_alpha(x: np.ndarray, loop: PhoneLoop, alphas=None):
    
    alphas = alphas if alphas is not None else np.round(np.arange(0.80, 1.2001, 0.04), 2)
    curve = []
    best = (1.0, -np.inf)
    for a in alphas:
        f = features(x, float(a))
        r = loop.decode(f, backtrace=False)
        per = r['score'] / max(len(f), 1)
        curve.append({'alpha': float(a), 'score': float(per)})
        if per > best[1]:
            best = (float(a), float(per))
    return best[0], curve


class Recognizer:
    

    def __init__(self, model, phrases: list[Phrase]):
        self.model = model
        self.grammar = Grammar(phrases, model)
        self.loop = PhoneLoop(model)

    def recognize_audio(self, x: np.ndarray, alpha='auto', strictness: float = 0.0,
                        alpha_curve=None):
        
        if len(x) == 0:
            return {'accepted': False, 'llr': -99.0, 'confidence': 0.0, 'alpha': 1.0,
                    'alpha_curve': [], 'alignment': [], 'heard': [], 'top': []}
        curve = alpha_curve or []
        if alpha == 'auto':
            alpha, curve = best_alpha(x, self.loop)
        alpha = float(alpha)
        feats = features(x, alpha)
        T = len(feats)
        g = self.grammar.decode(feats)
        l = self.loop.decode(feats)
        loop_score = l['score']
        llr = float((g.score - loop_score) / max(T, 1))
        threshold = -4.0 + float(strictness)
        accepted = bool(llr > threshold and g.phrase_index >= 0)
        confidence = float(1 / (1 + np.exp(-(llr - threshold)))) if g.phrase_index >= 0 else 0.0
        by_cmd = self.grammar.scores_by_command(g) if g.phrase_index >= 0 else {}
        top = sorted(({'command_id': k, 'score': v,
                       'llr': float((v - loop_score) / max(T, 1))} for k, v in by_cmd.items()),
                     key=lambda d: d['score'], reverse=True)
        for row in top:
            row['confidence'] = float(1 / (1 + np.exp(-(row['llr'] - threshold))))
        heard = []
        if len(l['labels']):
            run = []
            for lab in l['labels']:
                if not run or run[-1] != lab:
                    run.append(lab)
            heard = run
        return {
            'accepted': accepted,
            'llr': llr,
            'threshold': threshold,
            'confidence': confidence,
            'alpha': alpha,
            'alpha_curve': curve,
            'phrase_index': int(g.phrase_index),
            'phrase': self.grammar.phrases[g.phrase_index].text if g.phrase_index >= 0 else '',
            'command_id': (self.grammar.phrases[g.phrase_index].command_id
                           if accepted and g.phrase_index >= 0 else None),
            'best_command_id': (self.grammar.phrases[g.phrase_index].command_id
                                if g.phrase_index >= 0 else None),
            'alignment': self.grammar.alignment(g),
            'heard': heard,
            'heard_text': readable_phones(heard),
            'top': top[:8],
            'frames': T,
            'duration': len(x) / FS,
            'loop_score': float(loop_score / max(T, 1)),
            'grammar_score': float(g.score / max(T, 1)),
        }
