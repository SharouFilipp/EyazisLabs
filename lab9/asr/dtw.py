
import numpy as np


def dtw_distance(x: np.ndarray, y: np.ndarray) -> float:
    
    n, m = len(x), len(y)
    if n == 0 or m == 0:
        return float('inf')
    d = np.sqrt(np.maximum(((x[:, None, :] - y[None, :, :]) ** 2).sum(axis=2), 0))
    prev = np.full(m, np.inf, np.float64)
    prev[0] = d[0, 0]
    for j in range(1, m):
        prev[j] = d[0, j] + prev[j - 1]
    for i in range(1, n):
        cur = np.empty(m, np.float64)
        cur[0] = d[i, 0] + prev[0]
        for j in range(1, m):
            cur[j] = d[i, j] + min(prev[j - 1], prev[j], cur[j - 1])
        prev = cur
    return float(prev[m - 1] / (n + m))


class TemplateRecognizer:
    

    def __init__(self, templates: list[dict], threshold: float = 3.5, margin: float = 0.99):
        self.templates = templates
        self.threshold = threshold
        self.margin = margin

    @property
    def empty(self):
        return not self.templates

    def recognize(self, feats: np.ndarray):
        if not self.templates or len(feats) == 0:
            return {'accepted': False, 'command_id': None, 'distance': float('inf'),
                    'top': [], 'phrase': ''}
        rows = []
        for t in self.templates:
            d = dtw_distance(feats[::2], t['feats'][::2])
            rows.append({'command_id': t['command_id'], 'phrase': t['text'], 'distance': d})
        rows.sort(key=lambda r: r['distance'])
        best = rows[0]
        second = rows[1]['distance'] if len(rows) > 1 else float('inf')
        ok = best['distance'] < self.threshold and (second == float('inf') or best['distance'] / second < self.margin)
        return {'accepted': bool(ok), 'command_id': best['command_id'] if ok else None,
                'distance': best['distance'], 'phrase': best['phrase'],
                'top': rows[:8], 'threshold': self.threshold}
