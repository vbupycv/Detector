# -*- coding: utf-8 -*-
"""
AIService — улучшенный локальный ИИ-слой для ChatModerator.
Многоуровневая фильтрация: морфология, транслит, l33t, ngrams, контекст.
"""

import threading
import queue
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from difflib import SequenceMatcher
import sys

@dataclass
class AIPrediction:
    label: str          # "ok" | "mat" | "osk" | "sus"
    confidence: float


# ===== Таблицы замен для обхода фильтров =====

# Транслит латиница → кириллица
TRANSLIT_TABLE = str.maketrans({
    'a': 'а', 'b': 'б', 'v': 'в', 'g': 'г', 'd': 'д',
    'e': 'е', 'z': 'з', 'i': 'и', 'k': 'к', 'l': 'л',
    'm': 'м', 'n': 'н', 'o': 'о', 'p': 'п', 'r': 'р',
    's': 'с', 't': 'т', 'u': 'у', 'f': 'ф', 'x': 'х',
    'c': 'с', 'y': 'у', 'w': 'в', 'h': 'х', 'j': 'й',
    'q': 'к',
})

# Визуально похожие символы → латиница/кириллица
LOOKALIKE_TABLE = str.maketrans({
    '0': 'о', '3': 'з', '4': 'а', '6': 'б', '1': 'и',
    '@': 'а', '$': 'с', '!': 'и', '|': 'и',
    # кириллица → латиница для нормализации
    'а': 'a', 'е': 'e', 'о': 'o', 'р': 'p', 'с': 'c',
    'х': 'x', 'у': 'y', 'к': 'k', 'н': 'h', 'в': 'b',
    'и': 'i', 'т': 't', 'м': 'm', 'л': 'l', 'ч': '4',
})

# l33tspeak
LEET_TABLE = str.maketrans({
    '0': 'o', '1': 'i', '3': 'e', '4': 'a', '5': 's',
    '6': 'g', '7': 't', '8': 'b', '9': 'q', '@': 'a',
    '$': 's', '!': 'i', '+': 't', '(': 'c',
})

# Похожие буквы кириллица ↔ латиница
MIXED_SCRIPT = {
    'а': 'a', 'е': 'e', 'о': 'o', 'р': 'p', 'с': 'c',
    'х': 'x', 'у': 'y', 'в': 'b', 'н': 'h', 'и': 'i',
    'т': 't', 'м': 'm', 'а': 'a', 'к': 'k',
    'a': 'а', 'e': 'е', 'o': 'о', 'p': 'р', 'c': 'с',
    'x': 'х', 'y': 'у', 'b': 'в', 'h': 'н',
}


def _make_ngrams(text: str, n: int) -> set:
    """Создать n-граммы из строки"""
    if len(text) < n:
        return {text}
    return {text[i:i+n] for i in range(len(text) - n + 1)}


class AIService:
    """
    Многоуровневый локальный ИИ-фильтр с поддержкой:
    - нормализации (транслит, l33t, дубли букв, unicode)
    - n-граммного сравнения
    - подстрочного поиска с морфологией
    - накопленного обучения
    - потокобезопасной обработки очереди
    """

    def __init__(self):
        self._q_in  = queue.Queue()
        self._q_out = queue.Queue()
        self._stop  = threading.Event()
        self._mem   = {"mat": [], "osk": [], "sus": []}  # [(original, normalized)]
        self._lock  = threading.Lock()

        self.dataset_path = self._dataset_path()
        self.dataset_path.parent.mkdir(parents=True, exist_ok=True)
        if not self.dataset_path.exists():
            self.dataset_path.write_text("label;text\n", encoding="utf-8")

        self._load_mem()

        self._t = threading.Thread(target=self._worker, daemon=True)
        self._t.start()

    def stop(self):
        self._stop.set()

    # ──────────────────────────────────────────────
    # Пути
    # ──────────────────────────────────────────────
    def _dataset_path(self) -> Path:
        base = Path(getattr(sys, "executable", __file__)).resolve().parent
        if base.name == "ai":
            base = base.parent
        return base / "data" / "dataset.csv"

    # ──────────────────────────────────────────────
    # Нормализация — сердце системы
    # ──────────────────────────────────────────────
    def normalize(self, s: str) -> str:
        """
        Полная нормализация строки для максимального обнаружения обходов:
        1. unicode нормализация
        2. нижний регистр
        3. удаление диакритики
        4. замена визуально похожих символов
        5. l33tspeak → буквы
        6. транслит латиница → кириллица (опционально)
        7. удаление дублей (аааа → а)
        8. удаление небуквенных символов
        """
        if not s:
            return ""

        # 1. Unicode NFKC (заменяет ＦＵＬＬwidth и т.д.)
        s = unicodedata.normalize("NFKC", s)

        # 2. Нижний регистр
        s = s.lower()

        # 3. Убираем диакритику (é → e)
        s = "".join(
            c for c in unicodedata.normalize("NFD", s)
            if unicodedata.category(c) != "Mn"
        )

        # 4. Lookalike-символы
        s = s.translate(LOOKALIKE_TABLE)

        # 5. l33tspeak
        s = s.translate(LEET_TABLE)

        # 6. Убираем пробелы и разделители (п и з д а → пизда)
        s = re.sub(r"[\s\-_.,!?*+=/\\|<>{}()\[\]\"'`~^]+", "", s)

        # 7. Убираем повторы букв (пиииздааа → пизда, fuuuck → fuk)
        s = re.sub(r"(.)\1{2,}", r"\1\1", s, flags=re.UNICODE)

        # 8. Оставляем только буквы и цифры
        s = re.sub(r"[^a-zа-яё0-9]", "", s, flags=re.UNICODE)

        return s

    def normalize_deep(self, s: str) -> list[str]:
        """
        Возвращает несколько вариантов нормализации для максимального покрытия.
        Например: "f_u_c_k" → ["fuck", "фук", ...]
        """
        variants = set()

        base = self.normalize(s)
        variants.add(base)

        # Вариант с транслитом (латиница → кириллица)
        translit = base.translate(TRANSLIT_TABLE)
        variants.add(translit)

        # Убрать все пробелы из оригинала и нормализовать
        s2 = re.sub(r"\s+", "", s.lower())
        variants.add(self.normalize(s2))

        # Максимальное удаление повторов (пиизда → пизда)
        single = re.sub(r"(.)\1+", r"\1", base, flags=re.UNICODE)
        variants.add(single)

        return [v for v in variants if v]

    # ──────────────────────────────────────────────
    # Загрузка датасета
    # ──────────────────────────────────────────────
    def _load_mem(self):
        try:
            # Пробуем все кодировки
            text = None
            for enc in ("utf-8-sig", "utf-8", "cp1251", "cp866", "latin-1"):
                try:
                    text = self.dataset_path.read_text(encoding=enc, errors="strict")
                    break
                except (UnicodeDecodeError, LookupError):
                    continue
            if text is None:
                text = self.dataset_path.read_text(encoding="utf-8", errors="ignore")

            lines = text.splitlines()
            loaded = 0
            for line in lines[1:]:
                line = line.strip()
                if not line:
                    continue
                # Автоопределение разделителя: ; или ,
                if ";" in line:
                    sep = ";"
                elif "," in line:
                    sep = ","
                else:
                    continue
                parts = line.split(sep, 1)
                if len(parts) < 2:
                    continue
                label, raw_text = parts[0].strip(), parts[1].strip()
                if not label or not raw_text or label not in self._mem:
                    continue
                norm = self.normalize(raw_text)
                if norm:
                    with self._lock:
                        self._mem[label].append((raw_text.lower(), norm))
                    loaded += 1
            print(f"[AIService] Загружено {loaded} примеров из dataset")
        except Exception as e:
            print(f"[AIService] Ошибка загрузки dataset: {e}")

    def add_example(self, label: str, text: str):
        label = (label or "").strip()
        if label not in ("ok", "mat", "osk", "sus"):
            raise ValueError("Неверная метка")
        text = (text or "").strip()
        if not text:
            raise ValueError("Пустой текст")

        with open(self.dataset_path, "a", encoding="utf-8", errors="ignore") as f:
            f.write(f"{label};{text}\n")

        norm = self.normalize(text)
        if norm and label in self._mem:
            with self._lock:
                self._mem[label].append((text.lower(), norm))

    # ──────────────────────────────────────────────
    # Сравнение
    # ──────────────────────────────────────────────
    def _score(self, query_norm: str, example_norm: str) -> float:
        """Многоуровневое сравнение двух нормализованных строк"""
        if not query_norm or not example_norm:
            return 0.0

        # Прямое совпадение
        if query_norm == example_norm:
            return 1.0

        # Вхождение (одно в другое)
        if example_norm in query_norm or query_norm in example_norm:
            # Вес зависит от соотношения длин
            ratio = min(len(example_norm), len(query_norm)) / max(len(example_norm), len(query_norm))
            return 0.85 + 0.15 * ratio

        # N-граммное сходство (trigrams)
        if len(example_norm) >= 3 and len(query_norm) >= 3:
            eg = _make_ngrams(example_norm, 3)
            qg = _make_ngrams(query_norm, 3)
            if eg and qg:
                intersection = len(eg & qg)
                union = len(eg | qg)
                ng_score = intersection / union if union else 0.0
            else:
                ng_score = 0.0
        else:
            ng_score = 0.0

        # SequenceMatcher
        sm_score = SequenceMatcher(None, query_norm, example_norm).ratio()

        return max(ng_score * 1.1, sm_score)

    def _predict_one(self, text: str) -> AIPrediction:
        """Предсказание для одного сообщения"""
        if not text or not text.strip():
            return AIPrediction("ok", 1.0)

        # Получаем все варианты нормализации
        variants = self.normalize_deep(text)

        best_label = "ok"
        best_score = 0.0

        with self._lock:
            mem_snapshot = {
                lbl: list(self._mem[lbl][-600:])
                for lbl in ("mat", "osk", "sus")
            }

        for label, examples in mem_snapshot.items():
            for (orig, ex_norm) in examples:
                if not ex_norm:
                    continue

                # Проверяем все варианты нормализации запроса
                for var in variants:
                    score = self._score(var, ex_norm)
                    if score > best_score:
                        best_score = score
                        best_label = label

                # Также проверяем оригинальный текст (без нормализации)
                if orig and orig in text.lower():
                    if 0.95 > best_score:
                        best_score = 0.95
                        best_label = label

        # Порог отсечения
        if best_label == "ok" or best_score < 0.55:
            return AIPrediction("ok", 1.0)

        return AIPrediction(best_label, float(min(best_score, 1.0)))

    # ──────────────────────────────────────────────
    # Публичный API
    # ──────────────────────────────────────────────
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
                pred = self._predict_one(text)
                self._q_out.put((msg_id, pred))
            except Exception as e:
                print(f"[AIService] Ошибка в worker: {e}")
                self._q_out.put((msg_id, AIPrediction("ok", 1.0)))
