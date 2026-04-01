# -*- coding: utf-8 -*-
"""
AIService - мощный локальный ИИ 
- dataset.csv: любой разделитель (; или ,), любая кодировка
- Нормализация: unicode, l33t, транслит, дубли, разделители между буквами
- Скоринг: прямое вхождение + trigrams + bigrams + SequenceMatcher
- Обучение в реальном времени + управление примерами
"""

import threading
import queue
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from difflib import SequenceMatcher
import sys

# ──────────────────────────────────────────────────────────
#  Таблицы замен
# ──────────────────────────────────────────────────────────

_TR_LOOK = str.maketrans({
    '0': 'о', '3': 'з', '4': 'ч', '6': 'б', '1': 'и',
    '@': 'а', '$': 'с', '!': 'и', '|': 'и',
})
_TR_LEET = str.maketrans({
    '0': 'o', '1': 'l', '3': 'e', '4': 'a', '5': 's',
    '6': 'g', '7': 't', '8': 'b', '@': 'a', '$': 's',
})
_TR_LAT2CYR = str.maketrans({
    'a': 'а', 'b': 'б', 'v': 'в', 'g': 'г', 'd': 'д',
    'e': 'е', 'z': 'з', 'i': 'и', 'k': 'к', 'l': 'л',
    'm': 'м', 'n': 'н', 'o': 'о', 'p': 'п', 'r': 'р',
    's': 'с', 't': 'т', 'u': 'у', 'f': 'ф', 'x': 'х',
    'c': 'с', 'y': 'у', 'w': 'в', 'h': 'х', 'j': 'й', 'q': 'к',
})

ENCODINGS = ('utf-8-sig', 'utf-8', 'cp1251', 'cp866', 'latin-1')


# ──────────────────────────────────────────────────────────
#  Нормализация
# ──────────────────────────────────────────────────────────

def _read_file(path: Path) -> str:
    for enc in ENCODINGS:
        try:
            return path.read_text(encoding=enc, errors='strict')
        except (UnicodeDecodeError, LookupError):
            continue
    return path.read_text(encoding='utf-8', errors='replace')


def _normalize(s: str) -> str:
    """Нормализует строку для нечёткого сравнения."""
    if not s:
        return ''
    s = unicodedata.normalize('NFKC', s)
    s = s.lower()
    # убрать диакритику
    s = ''.join(c for c in unicodedata.normalize('NFD', s)
                if unicodedata.category(c) != 'Mn')
    s = s.translate(_TR_LOOK)
    s = s.translate(_TR_LEET)
    # убрать разделители между буквами: п.и.з.д.а -> пизда
    s = re.sub(r'(?<=[а-яёa-z])[\s\-_.,:;!?*+|/\\@#]+(?=[а-яёa-z])', '', s)
    # схлопнуть 3+ повторов -> 2
    s = re.sub(r'(.)\1{2,}', r'\1\1', s, flags=re.UNICODE)
    # оставить только буквы
    s = re.sub(r'[^a-zа-яё]', '', s, flags=re.UNICODE)
    return s


def _variants(s: str) -> list:
    """Возвращает все варианты нормализации строки."""
    out = set()
    base = _normalize(s)
    out.add(base)
    # убрать ВСЕ повторы
    out.add(re.sub(r'(.)\1+', r'\1', base, flags=re.UNICODE))
    # транслит lat->cyr
    out.add(base.translate(_TR_LAT2CYR))
    # без пробелов
    out.add(_normalize(re.sub(r'\s+', '', s.lower())))
    return [v for v in out if v]


def _ngrams(text: str, n: int) -> set:
    if len(text) < n:
        return {text} if text else set()
    return {text[i:i + n] for i in range(len(text) - n + 1)}


# ──────────────────────────────────────────────────────────
#  Результат предсказания
# ──────────────────────────────────────────────────────────

@dataclass
class AIPrediction:
    label: str          # 'ok' | 'mat' | 'osk' | 'sus'
    confidence: float
    matched: str = ''   # что именно совпало


# ──────────────────────────────────────────────────────────
#  AIService
# ──────────────────────────────────────────────────────────

class AIService:
    LABELS = ('mat', 'osk', 'sus', 'ok')
    THRESHOLD = 0.58    # минимальный скор для срабатывания

    def __init__(self):
        self._q_in   = queue.Queue()
        self._q_out  = queue.Queue()
        self._stop   = threading.Event()
        self._lock   = threading.Lock()
        self._mem    = {lbl: [] for lbl in self.LABELS}

        self.dataset_path = self._find_dataset()
        self.dataset_path.parent.mkdir(parents=True, exist_ok=True)
        if not self.dataset_path.exists():
            self.dataset_path.write_text('label;text\n', encoding='utf-8')

        self._load_dataset()

        self._t = threading.Thread(target=self._worker, daemon=True)
        self._t.start()

    # ── путь к датасету ──────────────────────────────────────

    def _find_dataset(self) -> Path:
        base = Path(getattr(sys, 'executable', __file__)).resolve().parent
        if base.name == 'ai':
            base = base.parent
        return base / 'data' / 'dataset.csv'

    # ── загрузка / перезагрузка ──────────────────────────────

    def _load_dataset(self) -> int:
        """Загружает датасет. Возвращает количество загруженных примеров."""
        try:
            text = _read_file(self.dataset_path)
            lines = text.splitlines()

            new_mem = {lbl: [] for lbl in self.LABELS}
            loaded = 0

            for raw in lines[1:]:
                line = raw.strip()
                if not line:
                    continue
                # определяем разделитель
                sep = ';' if ';' in line else (',' if ',' in line else None)
                if sep is None:
                    continue
                parts = line.split(sep, 1)
                if len(parts) < 2:
                    continue
                lbl = parts[0].strip().lower()
                txt = parts[1].strip()
                if not lbl or not txt or lbl not in new_mem:
                    continue
                norm = _normalize(txt)
                if norm:
                    new_mem[lbl].append((txt.lower(), norm))
                    loaded += 1

            with self._lock:
                self._mem = new_mem

            print(
                f'[AIService] Загружено {loaded}: '
                f'mat={len(new_mem["mat"])} osk={len(new_mem["osk"])} '
                f'sus={len(new_mem["sus"])} ok={len(new_mem["ok"])}'
            )
            return loaded

        except Exception as e:
            print(f'[AIService] Ошибка загрузки: {e}')
            return 0

    def reload(self) -> int:
        """Перезагрузить датасет с диска."""
        return self._load_dataset()

    # ── управление примерами ─────────────────────────────────

    def add_example(self, label: str, text: str):
        label = (label or '').strip().lower()
        if label not in self._mem:
            raise ValueError(f'Неверная метка: {label}')
        text = (text or '').strip()
        if not text:
            raise ValueError('Пустой текст')
        norm = _normalize(text)
        if not norm:
            raise ValueError('Текст после нормализации пустой')
        # записать в файл
        with open(self.dataset_path, 'a', encoding='utf-8', newline='') as f:
            f.write(f'{label};{text}\n')
        # добавить в память
        with self._lock:
            self._mem[label].append((text.lower(), norm))

    def remove_example(self, label: str, original_text: str) -> bool:
        """Удалить пример из памяти и перезаписать файл."""
        label = (label or '').strip().lower()
        orig  = (original_text or '').strip().lower()
        with self._lock:
            before = len(self._mem.get(label, []))
            self._mem[label] = [(o, n) for o, n in self._mem[label] if o != orig]
            removed = len(self._mem[label]) < before
        if removed:
            self._save_dataset()
        return removed

    def get_stats(self) -> dict:
        with self._lock:
            return {lbl: len(self._mem[lbl]) for lbl in self.LABELS}

    def get_examples(self, label: str, limit: int = 300) -> list:
        label = (label or '').strip().lower()
        with self._lock:
            return list(self._mem.get(label, []))[-limit:]

    def _save_dataset(self):
        try:
            rows = ['label;text']
            with self._lock:
                for lbl in ('mat', 'osk', 'sus', 'ok'):
                    for orig, _ in self._mem[lbl]:
                        rows.append(f'{lbl};{orig}')
            self.dataset_path.write_text('\n'.join(rows) + '\n', encoding='utf-8')
        except Exception as e:
            print(f'[AIService] Ошибка сохранения: {e}')

    # ── скоринг ──────────────────────────────────────────────

    def _score(self, q: str, ex: str) -> float:
        """Нечёткое сравнение двух нормализованных строк, 0..1."""
        if not q or not ex:
            return 0.0
        if q == ex:
            return 1.0
        # прямое вхождение
        if ex in q:
            return 0.82 + 0.16 * (len(ex) / len(q))
        if q in ex:
            return 0.75 + 0.15 * (len(q) / len(ex))
        # trigrams
        tg = 0.0
        if len(q) >= 3 and len(ex) >= 3:
            qg = _ngrams(q, 3)
            eg = _ngrams(ex, 3)
            u = len(qg | eg)
            tg = len(qg & eg) / u if u else 0.0
        # bigrams
        bg = 0.0
        if len(q) >= 2 and len(ex) >= 2:
            qb = _ngrams(q, 2)
            eb = _ngrams(ex, 2)
            u2 = len(qb | eb)
            bg = len(qb & eb) / u2 if u2 else 0.0
        # SequenceMatcher
        sm = SequenceMatcher(None, q, ex, autojunk=False).ratio()
        return max(tg * 1.05, bg * 0.9, sm)

    # ── предсказание ─────────────────────────────────────────

    def predict(self, text: str) -> AIPrediction:
        if not text or not text.strip():
            return AIPrediction('ok', 1.0)

        text_low = text.lower()
        vars_    = _variants(text)

        best_label = 'ok'
        best_score = 0.0
        best_match = ''

        with self._lock:
            snap = {lbl: list(self._mem[lbl][-1000:])
                    for lbl in ('mat', 'osk', 'sus')}

        for label, examples in snap.items():
            for orig, ex_norm in examples:
                # 1. Точное вхождение оригинала в сообщение
                if orig and orig in text_low:
                    s = 0.97
                    if s > best_score:
                        best_score, best_label, best_match = s, label, orig
                    continue
                # 2. Нормализованное сравнение
                for var in vars_:
                    s = self._score(var, ex_norm)
                    if s > best_score:
                        best_score, best_label, best_match = s, label, orig

        if best_score < self.THRESHOLD:
            return AIPrediction('ok', 1.0)
        return AIPrediction(best_label, round(min(best_score, 1.0), 3), best_match)

    # ── асинхронный API ──────────────────────────────────────

    def predict_async(self, msg_id: str, text: str):
        self._q_in.put((msg_id, text))

    def poll(self):
        try:
            return self._q_out.get_nowait()
        except queue.Empty:
            return None

    def _worker(self):
        while not self._stop.is_set():
            try:
                msg_id, text = self._q_in.get(timeout=0.1)
            except queue.Empty:
                continue
            try:
                self._q_out.put((msg_id, self.predict(text)))
            except Exception as e:
                print(f'[AIService] worker error: {e}')
                self._q_out.put((msg_id, AIPrediction('ok', 1.0)))

    def stop(self):
        self._stop.set()
