#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ChatModerator — модератор чата Minecraft / VimeWorld
Улучшенная версия: дизайн, детект нарушений, кодировки, парсинг ников
"""

import os
import re
import sys
import time
import json
import threading
import queue
import unicodedata
from pathlib import Path
from collections import defaultdict, deque
from difflib import SequenceMatcher
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

# Поддержка вызова из EXE (PyInstaller)
_HERE = Path(getattr(sys, "executable", __file__)).resolve().parent

try:
    from ai.ai_service import AIService
except ImportError:
    sys.path.insert(0, str(_HERE / "ai"))
    from ai_service import AIService


# ═══════════════════════════════════════════════════════════
#  КОНФИГУРАЦИЯ
# ═══════════════════════════════════════════════════════════
DEFAULT_CONFIG = {
    "theme": "dark",
    "sound_alerts": True,
    "window_seconds": 300,
    "flood_threshold": 3,
    "similarity_threshold": 0.60,
    "caps_threshold": 4,
    "symbol_threshold": 14,
    "ai_enabled": True,
    "ai_mat_threshold": 0.65,
    "ai_osk_threshold": 0.65,
    "ai_sus_threshold": 0.65,
}
CONFIG_FILE = "moderator_config.json"

DATA_DIR_NAME = "data"
MAT_RU_FILE   = "mat_ru.txt"
MAT_EN_FILE   = "mat_en.txt"
INSULTS_FILE  = "oskorbleniya.txt"
SUSPICIOUS_FILE = "suspicious.txt"
DEBUG_LOG     = "debug_log.txt"

# ═══════════════════════════════════════════════════════════
#  ТЕМЫ
# ═══════════════════════════════════════════════════════════
THEMES = {
    "dark": {
        "bg":           "#0d1117",
        "panel":        "#161b22",
        "panel2":       "#1c2128",
        "panel_light":  "#21262d",
        "panel_hover":  "#262c36",
        "text":         "#e6edf3",
        "text_secondary": "#8b949e",
        "text_dim":     "#484f58",
        "accent":       "#58a6ff",
        "accent2":      "#1f6feb",
        "success":      "#3fb950",
        "warning":      "#d29922",
        "error":        "#f85149",
        "purple":       "#bc8cff",
        "orange":       "#ffa657",
        "border":       "#30363d",
        "row_even":     "#161b22",
        "row_odd":      "#13191f",
        "select":       "#1f4068",
    },
    "light": {
        "bg":           "#f0f2f5",
        "panel":        "#ffffff",
        "panel2":       "#f6f8fa",
        "panel_light":  "#eaeef2",
        "panel_hover":  "#e1e4e8",
        "text":         "#1c2128",
        "text_secondary": "#57606a",
        "text_dim":     "#8c959f",
        "accent":       "#0969da",
        "accent2":      "#0550ae",
        "success":      "#1a7f37",
        "warning":      "#9a6700",
        "error":        "#cf222e",
        "purple":       "#8250df",
        "orange":       "#953800",
        "border":       "#d0d7de",
        "row_even":     "#ffffff",
        "row_odd":      "#f6f8fa",
        "select":       "#dbeafe",
    },
}

# Цвета типов нарушений
VIOLATION_COLORS = {
    "Мат":                  "error",
    "Оскорбления":          "warning",
    "Подозрительное":       "purple",
    "Капс":                 "accent",
    "Флуд символами":       "orange",
    "Флуд":                 "orange",
    "Мат (ИИ)":             "error",
    "Оскорбления (ИИ)":     "warning",
    "Подозрительное (ИИ)":  "purple",
}

VIOLATION_ICONS = {
    "Мат":                  "🔴",
    "Оскорбления":          "⚠️",
    "Подозрительное":       "🟣",
    "Капс":                 "🔵",
    "Флуд символами":       "🟠",
    "Флуд":                 "🟡",
    "Мат (ИИ)":             "🔴",
    "Оскорбления (ИИ)":     "⚠️",
    "Подозрительное (ИИ)":  "🟣",
}

# ═══════════════════════════════════════════════════════════
#  ОТЛАДКА
# ═══════════════════════════════════════════════════════════
def debug_log(msg: str):
    try:
        with open(DEBUG_LOG, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%H:%M:%S')} | {msg}\n")
    except Exception:
        pass


# ═══════════════════════════════════════════════════════════
#  ПАРСИНГ ЛОГОВ MINECRAFT / VIMEWORLD
# ═══════════════════════════════════════════════════════════
#
# Реальные форматы VimeWorld (лог):
#
# [16:57:50] [Client thread/INFO]: [CHAT] (Всем) player44873: ку
# [10:16:47] [Client thread/INFO]: [CHAT] <yuw1> DevilHood ⭐: тут я отдыхаю
# [10:23:04] [Client thread/INFO]: [CHAT] <Yosen> [Celestial] dabmod ☂ [#53]: мне 2
# [12:34:56] [Client thread/INFO]: [CHAT] [VIP] Nick: message
# [12:34:56] [Client thread/INFO]: [CHAT] Nick: message
#
# Алгоритм двухэтапный:
#  1. Извлечь время и всё после [CHAT]
#  2. Из остатка распознать ник по строгому шаблону

# Все кодировки для попытки декода
ENCODINGS = ["utf-8", "utf-8-sig", "cp1251", "cp866", "latin-1", "ascii"]


def decode_line(raw: bytes) -> str:
    """Пробуем все кодировки по очереди, последний резерв — utf-8 replace"""
    for enc in ENCODINGS:
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", errors="replace")


# Шаг 1: выделить время и часть строки после [CHAT]
_RE_TIME_AND_CHAT = re.compile(
    r'^\[(?P<time>\d{2}:\d{2}:\d{2})\].*?\[CHAT\](?P<rest>.+)$',
    re.UNICODE
)

# Шаг 2: разобрать часть после [CHAT]:
#   (канал)?   <гильдия>?   [Теги]*   НИК   [необязательный мусор до :]   :   сообщение
#
# Ник VimeWorld: [A-Za-z0-9_]
# После ника могут идти: пробел, эмодзи ⭐ ☂, [#53], пробелы — и потом ':'
_RE_AFTER_CHAT = re.compile(
    r'^\s*'
    r'(?:\([^)]{1,30}\)\s*)?'           # (Всем) (Группа) (Локально) — канал чата
    r'(?:<[^>]{1,30}>\s*)?'             # <guild> — гильдия
    r'(?:\[[^\]]{1,40}\]\s*)*'          # [VIP] [Celestial] [MOD] — теги/ранги
    r'(?P<nick>[A-Za-z0-9_]{2,32})'     # НИК — только латиница/цифры/подчёркивание
    r'[^:]{0,80}'                        # суффиксы: ⭐ ☂ [#53] пробелы и т.д.
    r':\s*'
    r'(?P<msg>\S.*?)$',                  # сообщение (не пустое, без ведущих пробелов)
    re.UNICODE
)

# Системные строки — игнорируем (быстрая проверка ДО парсинга)
_SYSTEM_MARKERS = (
    "joined the game", "left the game", "lost connection",
    "logged in with entity", "UUID of player", "Can't keep up",
    "moved too quickly", "moved wrongly", "Advancement made",
    "has made the advancement", "присоединился", "покинул игру",
    "потерял соединение", "Server stopped", "Server started",
    "Starting Minecraft", "Stopping server", "Done (",
    "[Server]", "CONSOLE:", "Rcon connection",
    "[WARN]", "[ERROR]", "overloaded",
)

# Системные «ники» — если regex случайно их поймал
_SYSTEM_NICKS = frozenset((
    "server", "console", "system", "info", "warn", "error",
    "rcon", "minecraft", "thread", "client", "async",
))


def parse_chat_line(line: str):
    """
    Двухэтапный парсер строки лога VimeWorld/Minecraft.
    Возвращает (time_str, nick, msg) или None.
    """
    if not line or len(line) < 12:
        return None

    # Быстрый пропуск системных строк
    for marker in _SYSTEM_MARKERS:
        if marker in line:
            return None

    # Шаг 1: время + часть после [CHAT]
    m1 = _RE_TIME_AND_CHAT.match(line.strip())
    if not m1:
        return None

    time_str = m1.group("time")
    rest     = m1.group("rest")

    # Шаг 2: ник + сообщение
    m2 = _RE_AFTER_CHAT.match(rest)
    if not m2:
        return None

    nick = m2.group("nick").strip()
    msg  = m2.group("msg").strip()

    if not nick or not msg:
        return None
    if nick.lower() in _SYSTEM_NICKS:
        return None

    return time_str, nick, msg


# ═══════════════════════════════════════════════════════════
#  УТИЛИТЫ
# ═══════════════════════════════════════════════════════════
def app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def data_dir() -> Path:
    d = app_dir() / DATA_DIR_NAME
    d.mkdir(parents=True, exist_ok=True)
    return d


def load_word_list(path: Path) -> list[str]:
    """Загружает список слов с поддержкой всех кодировок"""
    if not path.exists():
        debug_log(f"Файл не найден: {path}")
        return []
    for enc in ENCODINGS:
        try:
            content = path.read_text(encoding=enc, errors="strict")
            words = []
            for line in content.splitlines():
                w = line.strip().lower()
                if w and not w.startswith("#"):
                    words.append(w)
            debug_log(f"Загружено {len(words)} слов из {path.name} [{enc}]")
            return words
        except (UnicodeDecodeError, LookupError):
            continue
    debug_log(f"Не удалось декодировать {path.name}")
    return []


def similarity(a: str, b: str) -> float:
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


# ═══════════════════════════════════════════════════════════
#  НОРМАЛИЗАЦИЯ ДЛЯ ДЕТЕКТА
# ═══════════════════════════════════════════════════════════
# Таблица замен спецсимволов → буквы
_NORMALIZE_TABLE = str.maketrans({
    '0': 'о', '3': 'з', '@': 'а', '$': 'с', '1': 'и',
    '!': 'и', '4': 'а', '5': 'с', '6': 'б', '7': 'т',
    '8': 'б', '9': 'г',
})

def normalize_for_check(s: str) -> str:
    """
    Нормализует строку для поиска слов через обходы:
    - нижний регистр
    - unicode нормализация
    - замена цифро-буквенных похожестей
    - удаление разделителей между буквами (п-и-з-д-а → пизда)
    - сжатие повторов (ааааа → а)
    """
    s = unicodedata.normalize("NFKC", s)
    s = s.lower()
    s = s.translate(_NORMALIZE_TABLE)
    # убираем разделители между символами (п.и.з.д.а → пизда)
    s = re.sub(r'(?<=[а-яёa-z])[\s\-_.,!?*+|/\\]+(?=[а-яёa-z])', '', s)
    # убираем повторы (ааааа → аа, чтобы не потерять геминаты)
    s = re.sub(r'(.)\1{2,}', r'\1\1', s, flags=re.UNICODE)
    return s


def contains_word(word: str, text_norm: str) -> bool:
    """
    Проверяет, содержит ли нормализованный текст данное слово.
    Учитывает вхождение как подстроки (для матов — слово может быть частью другого).
    """
    return word in text_norm


# ═══════════════════════════════════════════════════════════
#  UI КОМПОНЕНТЫ
# ═══════════════════════════════════════════════════════════
class TileButton(tk.Frame):
    def __init__(self, parent, text, subtext, command, colors, icon="", accent_color=None):
        super().__init__(
            parent,
            bg=colors["panel2"],
            highlightthickness=1,
            highlightbackground=colors["border"],
            cursor="hand2",
        )
        self.colors = colors
        self.command = command
        self._normal_bg = colors["panel2"]
        self._hover_bg  = colors["panel_hover"]
        self._accent    = accent_color

        self.bind("<Button-1>", self._click)
        self.bind("<Enter>",    self._enter)
        self.bind("<Leave>",    self._leave)

        inner = tk.Frame(self, bg=self._normal_bg)
        inner.pack(fill="both", expand=True, padx=12, pady=8)
        inner.bind("<Button-1>", self._click)
        inner.bind("<Enter>",    self._enter)
        inner.bind("<Leave>",    self._leave)

        # Левая полоска-акцент
        if self._accent:
            bar = tk.Frame(self, bg=self._accent, width=3)
            bar.place(relx=0, rely=0, relheight=1)

        top_row = tk.Frame(inner, bg=self._normal_bg)
        top_row.pack(fill="x")
        top_row.bind("<Button-1>", self._click)
        top_row.bind("<Enter>",    self._enter)
        top_row.bind("<Leave>",    self._leave)

        self.lbl1 = tk.Label(
            top_row,
            text=f"{icon}  {text}" if icon else text,
            font=("Segoe UI", 10, "bold"),
            bg=self._normal_bg,
            fg=colors["text"],
            anchor="w",
        )
        self.lbl1.pack(side="left", fill="x")
        self.lbl1.bind("<Button-1>", self._click)
        self.lbl1.bind("<Enter>",    self._enter)
        self.lbl1.bind("<Leave>",    self._leave)

        if subtext:
            self.lbl2 = tk.Label(
                inner,
                text=subtext,
                font=("Segoe UI", 8),
                bg=self._normal_bg,
                fg=colors["text_secondary"],
                anchor="w",
            )
            self.lbl2.pack(fill="x")
            self.lbl2.bind("<Button-1>", self._click)
            self.lbl2.bind("<Enter>",    self._enter)
            self.lbl2.bind("<Leave>",    self._leave)

    def _all_widgets(self):
        yield self
        for child in self.winfo_children():
            yield child
            for sub in child.winfo_children():
                yield sub

    def _set_bg(self, color):
        for w in self._all_widgets():
            try:
                w.configure(bg=color)
            except tk.TclError:
                pass

    def _enter(self, _=None): self._set_bg(self._hover_bg)
    def _leave(self, _=None): self._set_bg(self._normal_bg)
    def _click(self, _=None):
        try:
            self.command()
        except Exception as e:
            debug_log(f"Ошибка кнопки: {e}")


class StatusDot(tk.Frame):
    """Анимированный индикатор статуса"""
    def __init__(self, parent, colors):
        super().__init__(parent, bg=colors["panel"])
        self.C = colors
        self._dot = tk.Label(self, text="●", font=("Segoe UI", 14), bg=colors["panel"])
        self._dot.pack(side="left")
        self._lbl = tk.Label(self, text="Готов", font=("Segoe UI", 10), bg=colors["panel"], fg=colors["text_secondary"])
        self._lbl.pack(side="left", padx=(4, 0))
        self._anim = False
        self._anim_step = 0

    def set(self, text, color_key):
        self._dot.config(fg=self.C.get(color_key, self.C["text"]))
        self._lbl.config(text=text, fg=self.C.get(color_key, self.C["text"]))

    def update_colors(self, colors):
        self.C = colors
        self.configure(bg=colors["panel"])
        self._dot.configure(bg=colors["panel"])
        self._lbl.configure(bg=colors["panel"])


# ═══════════════════════════════════════════════════════════
#  ГЛАВНОЕ ПРИЛОЖЕНИЕ
# ═══════════════════════════════════════════════════════════
class ModernChatModerator(tk.Tk):
    def __init__(self):
        super().__init__()

        # Инициализация debug лога
        try:
            with open(DEBUG_LOG, "w", encoding="utf-8") as f:
                f.write(f"=== ЗАПУСК {time.strftime('%Y-%m-%d %H:%M:%S')} ===\n")
        except Exception:
            pass

        debug_log("Инициализация приложения")

        self.base = app_dir()
        self.ddir = data_dir()
        self.cfg  = self._load_config()

        self.theme_name = self.cfg.get("theme", "dark")
        if self.theme_name not in THEMES:
            self.theme_name = "dark"
        self.C = THEMES[self.theme_name]

        self.title("🎮 VimeWorld Chat Moderator")
        self.geometry("1520x900")
        self.minsize(1200, 700)
        self.configure(bg=self.C["bg"])
        self._center_window(1520, 900)

        # Состояние
        self.log_path: Path | None = None
        self.worker_thread: threading.Thread | None = None
        self.stop_event  = threading.Event()
        self.ui_queue    = queue.Queue()
        self.processed_lines = 0

        # Словари (теперь list, не set — для порядка)
        self.mat_ru:    list[str] = []
        self.mat_en:    list[str] = []
        self.insults:   list[str] = []
        self.suspicious: list[str] = []
        self.refresh_word_lists()

        # Хранилища для временных окон (по нику)
        self.flood_storage:  dict[str, deque] = defaultdict(lambda: deque(maxlen=100))
        self.caps_storage:   dict[str, deque] = defaultdict(lambda: deque(maxlen=100))
        self.symbol_storage: dict[str, deque] = defaultdict(lambda: deque(maxlen=100))

        # История нарушений
        self.violations_history: list[tuple] = []

        # ИИ
        self.ai = AIService()
        self.ai_pending: dict[str, tuple] = {}
        self.ai_enabled_var = tk.BooleanVar(value=bool(self.cfg.get("ai_enabled", True)))

        # UI
        self._setup_styles()
        self._build_ui()

        self.after(80, self._process_ui_queue)
        debug_log("Инициализация завершена")

    # ────────────────────────────────────────────
    # Конфиг
    # ────────────────────────────────────────────
    def _load_config(self) -> dict:
        cfg = dict(DEFAULT_CONFIG)
        p = app_dir() / CONFIG_FILE
        try:
            if p.exists():
                loaded = json.loads(p.read_text(encoding="utf-8", errors="ignore"))
                cfg.update(loaded)
        except Exception as e:
            debug_log(f"Ошибка конфига: {e}")
        return cfg

    def _save_config(self):
        try:
            p = app_dir() / CONFIG_FILE
            p.write_text(json.dumps(self.cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception as e:
            debug_log(f"Ошибка сохранения конфига: {e}")

    # ────────────────────────────────────────────
    # Словари
    # ────────────────────────────────────────────
    def refresh_word_lists(self):
        dd = self.ddir
        self.mat_ru    = load_word_list(dd / MAT_RU_FILE)
        self.mat_en    = load_word_list(dd / MAT_EN_FILE)
        self.insults   = load_word_list(dd / INSULTS_FILE)
        self.suspicious = load_word_list(dd / SUSPICIOUS_FILE)
        debug_log(f"Словари: mat_ru={len(self.mat_ru)}, mat_en={len(self.mat_en)}, "
                  f"insults={len(self.insults)}, sus={len(self.suspicious)}")

    def reload_dictionaries(self):
        self.refresh_word_lists()
        # Перезагружаем и датасет ИИ
        try:
            n = self.ai.reload()
            self._update_status(f"Словари обновлены, ИИ: {n} примеров", "success")
        except Exception as e:
            debug_log(f"Ошибка перезагрузки ИИ: {e}")
            self._update_status("Словари обновлены", "success")
        self._update_dict_stats()

    # ────────────────────────────────────────────
    # Тема
    # ────────────────────────────────────────────
    def _center_window(self, w, h):
        self.update_idletasks()
        x = (self.winfo_screenwidth()  // 2) - (w // 2)
        y = (self.winfo_screenheight() // 2) - (h // 2)
        self.geometry(f"{w}x{h}+{x}+{y}")

    def toggle_theme(self):
        self.theme_name = "light" if self.theme_name == "dark" else "dark"
        self.cfg["theme"] = self.theme_name
        self._save_config()
        self.C = THEMES[self.theme_name]
        self._setup_styles()
        self._build_ui()
        if self.log_path:
            self.log_path_label.config(text=f"📄 {self.log_path.name}")

    def _setup_styles(self):
        s = ttk.Style()
        s.theme_use("clam")
        s.configure("Treeview",
            background=self.C["panel"],
            foreground=self.C["text"],
            fieldbackground=self.C["panel"],
            rowheight=32,
            font=("Consolas", 9),
        )
        s.configure("Treeview.Heading",
            background=self.C["panel_light"],
            foreground=self.C["text_secondary"],
            font=("Segoe UI", 9, "bold"),
            relief="flat",
        )
        s.map("Treeview",
            background=[("selected", self.C["select"])],
            foreground=[("selected", self.C["text"])],
        )
        s.configure("Vertical.TScrollbar",
            background=self.C["panel_light"],
            troughcolor=self.C["panel"],
            arrowcolor=self.C["text_secondary"],
        )

    # ────────────────────────────────────────────
    # UI
    # ────────────────────────────────────────────
    def _build_ui(self):
        for w in self.winfo_children():
            w.destroy()
        self.configure(bg=self.C["bg"])

        # ── ШАПКА ──
        header = tk.Frame(self, bg=self.C["panel"],
                          highlightthickness=1, highlightbackground=self.C["border"])
        header.pack(fill="x", padx=10, pady=(10, 6))

        title_frame = tk.Frame(header, bg=self.C["panel"])
        title_frame.pack(side="left", padx=16, pady=10)

        tk.Label(title_frame,
                 text="🎮 VimeWorld",
                 font=("Segoe UI", 9, "bold"),
                 bg=self.C["panel"],
                 fg=self.C["text_secondary"],
        ).pack(anchor="w")
        tk.Label(title_frame,
                 text="Chat Moderator",
                 font=("Segoe UI", 16, "bold"),
                 bg=self.C["panel"],
                 fg=self.C["text"],
        ).pack(anchor="w")

        right_header = tk.Frame(header, bg=self.C["panel"])
        right_header.pack(side="right", padx=16)

        self.log_path_label = tk.Label(
            right_header,
            text="Файл не выбран",
            font=("Segoe UI", 9),
            bg=self.C["panel"],
            fg=self.C["text_dim"],
        )
        self.log_path_label.pack(anchor="e")

        self._status_dot = StatusDot(right_header, self.C)
        self._status_dot.pack(anchor="e", pady=(4, 0))

        # ── ОСНОВНАЯ ОБЛАСТЬ ──
        main = tk.Frame(self, bg=self.C["bg"])
        main.pack(fill="both", expand=True, padx=10, pady=(0, 10))

        # Сайдбар
        sidebar = tk.Frame(main, bg=self.C["bg"], width=270)
        sidebar.pack(side="left", fill="y", padx=(0, 10))
        sidebar.pack_propagate(False)
        self._build_sidebar(sidebar)

        # Правая часть
        right = tk.Frame(main, bg=self.C["bg"])
        right.pack(side="left", fill="both", expand=True)
        self._build_content(right)

        # ── СТАТУС-БАР ──
        self._build_statusbar()

    def _build_sidebar(self, parent):
        def section(text):
            tk.Label(
                parent, text=text.upper(),
                font=("Segoe UI", 7, "bold"),
                bg=self.C["bg"],
                fg=self.C["text_dim"],
            ).pack(anchor="w", pady=(14, 4))

        section("Управление")

        TileButton(parent, "Выбрать лог", "latest.log сервера",
                   self._choose_log, self.C, "📂", self.C["accent"]).pack(fill="x", pady=3)

        btn_row = tk.Frame(parent, bg=self.C["bg"])
        btn_row.pack(fill="x", pady=3)

        def icon_btn(fr, text, cmd, bg, fg="white"):
            b = tk.Button(fr, text=text, command=cmd,
                          bg=bg, fg=fg, bd=0, padx=0, pady=8,
                          font=("Segoe UI", 10, "bold"),
                          cursor="hand2",
                          activebackground=bg, activeforeground=fg,
                          relief="flat")
            b.pack(side="left", fill="x", expand=True, padx=2)
            return b

        icon_btn(btn_row, "▶ СТАРТ",  self._start_monitoring, self.C["success"])
        icon_btn(btn_row, "⏹ СТОП",  self._stop_monitoring,  self.C["error"])

        TileButton(parent, "Очистить таблицу", "Удалить все нарушения",
                   self._clear_table, self.C, "🗑️").pack(fill="x", pady=3)

        section("Словари")
        TileButton(parent, "Перезагрузить", "mat_ru / mat_en / оскорб / подозр",
                   self.reload_dictionaries, self.C, "🔄").pack(fill="x", pady=3)

        section("Вид")
        TileButton(parent, "Сменить тему", "Тёмная / Светлая",
                   self.toggle_theme, self.C, "🌓").pack(fill="x", pady=3)

        # ИИ переключатель — надёжная кнопка вместо Checkbutton
        ai_frame = tk.Frame(parent, bg=self.C["panel2"],
                            highlightthickness=1, highlightbackground=self.C["border"])
        ai_frame.pack(fill="x", pady=(10, 3))
        inner_ai = tk.Frame(ai_frame, bg=self.C["panel2"])
        inner_ai.pack(fill="x", padx=12, pady=8)

        tk.Label(inner_ai, text="🧠 ИИ-фильтр",
                 font=("Segoe UI", 10, "bold"),
                 bg=self.C["panel2"], fg=self.C["text"]).pack(side="left")

        # Храним ссылку на кнопку чтобы обновлять текст
        self._ai_toggle_btn = tk.Button(
            inner_ai,
            text="ВКЛ ✓" if self.ai_enabled_var.get() else "ВЫКЛ",
            command=self._on_toggle_ai,
            bg=self.C["success"] if self.ai_enabled_var.get() else self.C["border"],
            fg="white",
            bd=0, padx=8, pady=3,
            font=("Segoe UI", 8, "bold"),
            cursor="hand2",
            relief="flat",
        )
        self._ai_toggle_btn.pack(side="right")

        TileButton(parent, "Обучить ИИ", "Управление датасетом",
                   self.open_ai_trainer, self.C, "🧠", self.C["purple"]).pack(fill="x", pady=3)

        # Статистика словарей
        section("Статистика")
        self._dict_stats_frame = tk.Frame(parent, bg=self.C["panel2"],
                                          highlightthickness=1, highlightbackground=self.C["border"])
        self._dict_stats_frame.pack(fill="x", pady=3)
        self._update_dict_stats()

    def _update_dict_stats(self):
        for w in self._dict_stats_frame.winfo_children():
            w.destroy()
        stats = [
            ("🔴 Мат RU",   len(self.mat_ru)),
            ("🔴 Мат EN",   len(self.mat_en)),
            ("⚠️ Оскорб",   len(self.insults)),
            ("🟣 Подозр",   len(self.suspicious)),
        ]
        for label, count in stats:
            row = tk.Frame(self._dict_stats_frame, bg=self.C["panel2"])
            row.pack(fill="x", padx=10, pady=2)
            tk.Label(row, text=label, font=("Segoe UI", 8),
                     bg=self.C["panel2"], fg=self.C["text_secondary"]).pack(side="left")
            color = self.C["success"] if count > 0 else self.C["error"]
            tk.Label(row, text=str(count), font=("Segoe UI", 8, "bold"),
                     bg=self.C["panel2"], fg=color).pack(side="right")

    def _build_content(self, parent):
        # ── ФИЛЬТРЫ ──
        filt = tk.Frame(parent, bg=self.C["panel"],
                        highlightthickness=1, highlightbackground=self.C["border"])
        filt.pack(fill="x", pady=(0, 8))

        filt_inner = tk.Frame(filt, bg=self.C["panel"])
        filt_inner.pack(fill="x", padx=12, pady=8)

        # Поиск
        tk.Label(filt_inner, text="🔍",
                 font=("Segoe UI", 12),
                 bg=self.C["panel"], fg=self.C["text_secondary"]).pack(side="left")

        self.search_var = tk.StringVar()
        self.search_var.trace("w", lambda *_: self._apply_filters())
        search_entry = tk.Entry(
            filt_inner,
            textvariable=self.search_var,
            bg=self.C["panel_light"],
            fg=self.C["text"],
            insertbackground=self.C["text"],
            font=("Segoe UI", 10),
            bd=0, width=18,
            relief="flat",
        )
        search_entry.pack(side="left", padx=(6, 16), ipady=4)

        # Разделитель
        tk.Frame(filt_inner, bg=self.C["border"], width=1).pack(side="left", fill="y", pady=2, padx=4)

        # Фильтры типов
        self.type_filters: dict[str, tk.BooleanVar] = {}
        all_types = list(VIOLATION_ICONS.keys())

        for vtype in all_types:
            var = tk.BooleanVar(value=True)
            self.type_filters[vtype] = var
            icon = VIOLATION_ICONS.get(vtype, "")
            color_key = VIOLATION_COLORS.get(vtype, "text")
            color = self.C.get(color_key, self.C["text"])

            frame = tk.Frame(filt_inner, bg=self.C["panel"])
            frame.pack(side="left", padx=4)

            cb = tk.Checkbutton(
                frame, text=f"{icon} {vtype.replace(' (ИИ)', '')}",
                variable=var,
                command=self._apply_filters,
                bg=self.C["panel"],
                fg=color,
                selectcolor=self.C["panel"],
                activebackground=self.C["panel"],
                activeforeground=color,
                font=("Segoe UI", 8),
                cursor="hand2",
            )
            cb.pack()

        # Счётчик
        self.stats_label = tk.Label(
            filt_inner,
            text="0 нарушений",
            font=("Segoe UI", 10, "bold"),
            bg=self.C["panel"],
            fg=self.C["text_secondary"],
        )
        self.stats_label.pack(side="right", padx=8)

        # ── ТАБЛИЦА ──
        tbl_frame = tk.Frame(parent, bg=self.C["bg"])
        tbl_frame.pack(fill="both", expand=True)

        cols = ("time", "nick", "type", "message", "details")
        self.tree = ttk.Treeview(tbl_frame, columns=cols, show="headings",
                                 height=22, selectmode="browse")

        col_cfg = [
            ("time",    "Время",        80,  "center"),
            ("nick",    "Игрок",       160,  "w"),
            ("type",    "Тип",         175,  "center"),
            ("message", "Сообщение",   700,  "w"),
            ("details", "Детали",      240,  "w"),
        ]
        for col, title, width, anchor in col_cfg:
            self.tree.heading(col, text=title,
                              command=lambda c=col: self._sort_by(c))
            self.tree.column(col, width=width, anchor=anchor, minwidth=60)

        vsb = ttk.Scrollbar(tbl_frame, orient="vertical",   command=self.tree.yview)
        hsb = ttk.Scrollbar(tbl_frame, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)

        self.tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")
        tbl_frame.grid_rowconfigure(0, weight=1)
        tbl_frame.grid_columnconfigure(0, weight=1)

        # Теги строк для цветов
        for vtype, color_key in VIOLATION_COLORS.items():
            tag = vtype.replace(" ", "_").replace("(", "").replace(")", "").replace("ИИ", "AI")
            fg  = self.C.get(color_key, self.C["text"])
            self.tree.tag_configure(tag, foreground=fg)

        self.tree.tag_configure("even", background=self.C["row_even"])
        self.tree.tag_configure("odd",  background=self.C["row_odd"])

        self._apply_filters()

    def _build_statusbar(self):
        bar = tk.Frame(self, bg=self.C["panel"],
                       highlightthickness=1, highlightbackground=self.C["border"],
                       height=42)
        bar.pack(fill="x", padx=10, pady=(0, 10))
        bar.pack_propagate(False)

        self.info_label = tk.Label(
            bar,
            text="📊 Выберите файл лога и нажмите Старт",
            font=("Segoe UI", 9),
            bg=self.C["panel"],
            fg=self.C["text_secondary"],
        )
        self.info_label.pack(side="left", padx=14)

        # Быстрое обучение ИИ по выбранной строке таблицы
        train_frame = tk.Frame(bar, bg=self.C["panel"])
        train_frame.pack(side="right", padx=10)

        tk.Label(train_frame, text="Быстро обучить:",
                 font=("Segoe UI", 8),
                 bg=self.C["panel"], fg=self.C["text_dim"]).pack(side="left", padx=4)

        for label, text, color_key in [
            ("ok",  "Норма",  "success"),
            ("mat", "Мат",    "error"),
            ("osk", "Оскорб", "warning"),
            ("sus", "Подозр", "purple"),
        ]:
            color = self.C[color_key]
            tk.Button(
                train_frame, text=text,
                command=lambda l=label: self._train_selected(l),
                bg=color, fg="white", bd=0,
                padx=8, pady=4,
                font=("Segoe UI", 8, "bold"),
                cursor="hand2",
                activebackground=color, activeforeground="white",
                relief="flat",
            ).pack(side="left", padx=2)

    # ────────────────────────────────────────────
    # Сортировка таблицы
    # ────────────────────────────────────────────
    def _sort_by(self, col):
        pass  # Можно добавить сортировку при необходимости

    # ────────────────────────────────────────────
    # Управление статусом
    # ────────────────────────────────────────────
    def _update_status(self, text: str, color_key: str = "text"):
        try:
            self._status_dot.set(text, color_key)
        except Exception:
            pass

    # ────────────────────────────────────────────
    # UI очередь
    # ────────────────────────────────────────────
    def _enqueue_violation(self, time_str, nick, vtype, msg, details=""):
        debug_log(f"НАРУШЕНИЕ: [{time_str}] {nick} | {vtype} | {details}")
        self.ui_queue.put(("violation", (time_str, nick, vtype, msg, details)))

    def _enqueue_status(self, text, color_key):
        self.ui_queue.put(("status", (text, color_key)))

    def _process_ui_queue(self):
        try:
            count = 0
            while count < 50:
                cmd, data = self.ui_queue.get_nowait()
                count += 1
                if cmd == "status":
                    self._update_status(*data)
                elif cmd == "violation":
                    self.violations_history.append(data)
                    self._apply_filters()
                    total = len(self.violations_history)
                    self.stats_label.config(text=f"{total} нарушений")
                    if self.cfg.get("sound_alerts"):
                        try: self.bell()
                        except Exception: pass
                    t, nick, vtype, _, _ = data
                    self.info_label.config(
                        text=f"📊 Последнее: {nick} — {vtype} в {t}",
                        fg=self.C["text"]
                    )
        except queue.Empty:
            pass

        # ИИ результаты
        if self.ai_enabled_var.get():
            try:
                while True:
                    item = self.ai.poll()
                    if not item:
                        break
                    msg_id, pred = item
                    base = self.ai_pending.pop(msg_id, None)
                    if not base:
                        continue
                    t, nick, msg = base
                    label, conf = pred.label, float(pred.confidence)
                    thresholds = {
                        "mat": float(self.cfg.get("ai_mat_threshold", 0.65)),
                        "osk": float(self.cfg.get("ai_osk_threshold", 0.65)),
                        "sus": float(self.cfg.get("ai_sus_threshold", 0.65)),
                    }
                    vtype_map = {"mat": "Мат (ИИ)", "osk": "Оскорбления (ИИ)", "sus": "Подозрительное (ИИ)"}
                    if label in vtype_map and conf >= thresholds.get(label, 0.65):
                        self._enqueue_violation(t, nick, vtype_map[label], msg,
                                                f"уверенность {conf:.0%}")
            except Exception as e:
                debug_log(f"AI poll error: {e}")

        self.after(80, self._process_ui_queue)

    def _apply_filters(self):
        for item in self.tree.get_children():
            self.tree.delete(item)

        search = self.search_var.get().lower().strip()
        active = {t for t, v in self.type_filters.items() if v.get()}

        for idx, row in enumerate(self.violations_history):
            t, nick, vtype, msg, details = row
            if vtype not in active:
                continue
            if search and search not in nick.lower():
                continue

            # Тег для цвета типа
            color_key = VIOLATION_COLORS.get(vtype, "text")
            type_tag  = vtype.replace(" ", "_").replace("(", "").replace(")", "").replace("ИИ", "AI")
            parity    = "even" if idx % 2 == 0 else "odd"

            self.tree.insert("", "end", values=row, tags=(type_tag, parity))

        kids = self.tree.get_children()
        if kids:
            self.tree.see(kids[-1])

    # ────────────────────────────────────────────
    # Действия
    # ────────────────────────────────────────────
    def _choose_log(self):
        path = filedialog.askopenfilename(
            title="Выберите файл лога",
            filetypes=[("Log files", "*.log *.txt"), ("All files", "*.*")],
        )
        if path:
            self.log_path = Path(path)
            self.log_path_label.config(text=f"📄 {self.log_path.name}")
            self._update_status("Файл выбран", "success")
            self.info_label.config(text=f"📊 {self.log_path}", fg=self.C["text"])
            debug_log(f"Выбран файл: {path}")

    def _start_monitoring(self):
        if not self.log_path or not self.log_path.exists():
            messagebox.showerror("Ошибка", "Сначала выберите файл лога!")
            return
        if self.worker_thread and self.worker_thread.is_alive():
            return

        # Сброс состояния
        self.flood_storage.clear()
        self.caps_storage.clear()
        self.symbol_storage.clear()
        self.ai_pending.clear()
        self.processed_lines = 0

        self.stop_event.clear()
        self.worker_thread = threading.Thread(target=self._monitor_loop, daemon=True)
        self.worker_thread.start()

        self._update_status("Мониторинг активен", "success")
        self.info_label.config(text="📊 Мониторинг запущен...", fg=self.C["text"])
        debug_log("Мониторинг запущен")

    def _stop_monitoring(self):
        if self.worker_thread and self.worker_thread.is_alive():
            self.stop_event.set()
            self.worker_thread.join(timeout=2)
        self._update_status("Остановлен", "warning")
        self.info_label.config(text="📊 Мониторинг остановлен", fg=self.C["text"])
        debug_log("Мониторинг остановлен")

    def _clear_table(self):
        self.violations_history.clear()
        self._apply_filters()
        self.stats_label.config(text="0 нарушений")
        self._update_status("Таблица очищена", "success")

    def _on_toggle_ai(self):
        # Переключаем состояние
        new_val = not self.ai_enabled_var.get()
        self.ai_enabled_var.set(new_val)
        self.cfg["ai_enabled"] = new_val
        self._save_config()
        # Обновляем внешний вид кнопки
        try:
            if new_val:
                self._ai_toggle_btn.config(
                    text="ВКЛ ✓",
                    bg=self.C["success"],
                )
            else:
                self._ai_toggle_btn.config(
                    text="ВЫКЛ",
                    bg=self.C["border"],
                )
        except Exception:
            pass
        debug_log(f"ИИ {'включён' if new_val else 'выключен'}")

    def _train_selected(self, label: str):
        """Быстрое обучение по выбранной строке таблицы."""
        sel = self.tree.selection()
        if not sel:
            messagebox.showinfo("Обучение ИИ", "Выделите строку в таблице.")
            return
        row = self.tree.item(sel[0], "values")
        if len(row) < 4:
            return
        msg = row[3]
        try:
            self.ai.add_example(label, msg)
            names = {"ok": "Норма", "mat": "Мат", "osk": "Оскорбление", "sus": "Подозрительное"}
            self._update_status(f"ИИ: добавлено [{names.get(label, label)}]", "purple")
            self.info_label.config(
                text=f"ИИ обучен [{label}]: {msg[:60]}",
                fg=self.C["text"]
            )
            debug_log(f"ИИ обучение: [{label}] {msg[:80]}")
        except Exception as e:
            messagebox.showerror("Ошибка", str(e))

    def open_ai_trainer(self):
        """Полноценное окно управления обучением ИИ."""
        win = tk.Toplevel(self)
        win.title("Обучение ИИ-фильтра")
        win.geometry("860x640")
        win.configure(bg=self.C["bg"])
        win.grab_set()
        win.resizable(True, True)

        C = self.C

        # ── Заголовок ──
        hdr = tk.Frame(win, bg=C["panel"],
                       highlightthickness=1, highlightbackground=C["border"])
        hdr.pack(fill="x", padx=10, pady=(10, 0))

        tk.Label(hdr, text="Обучение ИИ-фильтра",
                 font=("Segoe UI", 13, "bold"),
                 bg=C["panel"], fg=C["text"]).pack(side="left", padx=14, pady=10)

        self._ai_stats_lbl = tk.Label(hdr, text="",
                                      font=("Segoe UI", 9),
                                      bg=C["panel"], fg=C["text_secondary"])
        self._ai_stats_lbl.pack(side="right", padx=14)

        def refresh_stats():
            stats = self.ai.get_stats()
            self._ai_stats_lbl.config(
                text="  |  ".join(f"{l}: {n}" for l, n in stats.items())
            )

        refresh_stats()

        # ── Тело ──
        body = tk.Frame(win, bg=C["bg"])
        body.pack(fill="both", expand=True, padx=10, pady=8)

        # ─ Левая панель: ввод ─
        left = tk.Frame(body, bg=C["panel"],
                        highlightthickness=1, highlightbackground=C["border"],
                        width=330)
        left.pack(side="left", fill="y", padx=(0, 8))
        left.pack_propagate(False)

        tk.Label(left, text="ДОБАВИТЬ ПРИМЕР",
                 font=("Segoe UI", 8, "bold"),
                 bg=C["panel"], fg=C["text_dim"]).pack(anchor="w", padx=14, pady=(12, 2))

        tk.Label(left, text="Текст сообщения:",
                 font=("Segoe UI", 9), bg=C["panel"],
                 fg=C["text_secondary"]).pack(anchor="w", padx=14)

        text_box = tk.Text(
            left, height=5,
            bg=C["panel_light"], fg=C["text"],
            insertbackground=C["text"],
            font=("Consolas", 10), bd=0, relief="flat", wrap="word"
        )
        text_box.pack(fill="x", padx=14, pady=(2, 8))

        # Подставить из выбранной строки
        sel = self.tree.selection()
        if sel:
            row = self.tree.item(sel[0], "values")
            if len(row) >= 4:
                text_box.insert("1.0", row[3])

        tk.Label(left, text="Категория:",
                 font=("Segoe UI", 9), bg=C["panel"],
                 fg=C["text_secondary"]).pack(anchor="w", padx=14)

        label_var = tk.StringVar(value="mat")
        cats = [
            ("mat", "Мат",              C["error"]),
            ("osk", "Оскорбление",      C["warning"]),
            ("sus", "Подозрительное",   C["purple"]),
            ("ok",  "Норма (не нарушение)", C["success"]),
        ]
        for val, name, color in cats:
            tk.Radiobutton(
                left, text=name, variable=label_var, value=val,
                bg=C["panel"], fg=color, selectcolor=C["panel"],
                activebackground=C["panel"], activeforeground=color,
                font=("Segoe UI", 10), cursor="hand2",
            ).pack(anchor="w", padx=22, pady=3)

        result_lbl = tk.Label(left, text="",
                              font=("Segoe UI", 9, "italic"),
                              bg=C["panel"], fg=C["success"],
                              wraplength=280, justify="left")
        result_lbl.pack(anchor="w", padx=14, pady=(4, 0))

        def do_add():
            txt = text_box.get("1.0", "end").strip()
            lbl = label_var.get()
            if not txt:
                result_lbl.config(text="Введите текст!", fg=C["error"])
                return
            try:
                self.ai.add_example(lbl, txt)
                text_box.delete("1.0", "end")
                result_lbl.config(text=f"Добавлено в [{lbl}]: {txt[:40]}", fg=C["success"])
                refresh_stats()
                refresh_list()
                debug_log(f"ИИ обучение (окно): [{lbl}] {txt[:80]}")
            except Exception as e:
                result_lbl.config(text=str(e), fg=C["error"])

        tk.Button(
            left, text="Добавить пример",
            command=do_add,
            bg=C["accent"], fg="white", bd=0,
            padx=14, pady=8,
            font=("Segoe UI", 10, "bold"),
            cursor="hand2", relief="flat",
            activebackground=C["accent2"], activeforeground="white",
        ).pack(fill="x", padx=14, pady=(10, 4))

        tk.Label(
            left,
            text="Советы:\n  Добавляй конкретные слова и фразы\n  Вариации: пиздец, пиздэц, пздц\n  Больше примеров = точнее ИИ\n  Норма = исправить ложное срабатывание",
            font=("Segoe UI", 8),
            bg=C["panel"], fg=C["text_dim"],
            justify="left", anchor="w"
        ).pack(anchor="w", padx=14, pady=(8, 0))

        # ─ Правая панель: список ─
        right_panel = tk.Frame(body, bg=C["panel"],
                               highlightthickness=1, highlightbackground=C["border"])
        right_panel.pack(side="left", fill="both", expand=True)

        tk.Label(right_panel, text="ПРИМЕРЫ В ДАТАСЕТЕ",
                 font=("Segoe UI", 8, "bold"),
                 bg=C["panel"], fg=C["text_dim"]).pack(anchor="w", padx=14, pady=(12, 2))

        filter_var = tk.StringVar(value="mat")
        filter_row = tk.Frame(right_panel, bg=C["panel"])
        filter_row.pack(fill="x", padx=14, pady=(0, 6))

        def refresh_list(*_):
            lbl = filter_var.get()
            listbox.delete(0, "end")
            examples = self.ai.get_examples(lbl, limit=300)
            for orig, _ in reversed(examples):
                listbox.insert("end", orig)
            count_lbl.config(text=f"{len(examples)} примеров")

        for val, name, color in cats:
            tk.Radiobutton(
                filter_row, text=name, variable=filter_var, value=val,
                command=refresh_list,
                bg=C["panel"], fg=color, selectcolor=C["panel"],
                activebackground=C["panel"],
                font=("Segoe UI", 8), cursor="hand2",
            ).pack(side="left", padx=3)

        count_lbl = tk.Label(right_panel, text="",
                             font=("Segoe UI", 8),
                             bg=C["panel"], fg=C["text_secondary"])
        count_lbl.pack(anchor="e", padx=14)

        lb_frame = tk.Frame(right_panel, bg=C["bg"])
        lb_frame.pack(fill="both", expand=True, padx=14, pady=(0, 6))

        sb = tk.Scrollbar(lb_frame, bg=C["panel_light"])
        sb.pack(side="right", fill="y")

        listbox = tk.Listbox(
            lb_frame,
            bg=C["panel_light"], fg=C["text"],
            selectbackground=C["select"],
            font=("Consolas", 10), bd=0, relief="flat",
            yscrollcommand=sb.set,
        )
        listbox.pack(fill="both", expand=True)
        sb.config(command=listbox.yview)

        def do_delete():
            sel_idx = listbox.curselection()
            if not sel_idx:
                messagebox.showinfo("Удаление", "Выделите строку для удаления.", parent=win)
                return
            lbl = filter_var.get()
            orig = listbox.get(sel_idx[0])
            msg_del = f"Удалить пример:\n{orig}"
            if messagebox.askyesno("Удалить?", msg_del, parent=win):
                ok = self.ai.remove_example(lbl, orig)
                if ok:
                    refresh_stats()
                    refresh_list()
                    result_lbl.config(text=f"Удалено: {orig[:40]}", fg=C["warning"])
                else:
                    messagebox.showerror("Ошибка", "Не удалось удалить", parent=win)

        tk.Button(
            right_panel, text="Удалить выбранное",
            command=do_delete,
            bg=C["error"], fg="white", bd=0,
            padx=8, pady=5,
            font=("Segoe UI", 8, "bold"),
            cursor="hand2", relief="flat",
        ).pack(padx=14, pady=(0, 10))

        refresh_list()

    # ────────────────────────────────────────────
    # Чтение лога
    # ────────────────────────────────────────────
    def _monitor_loop(self):
        path = self.log_path
        f = None
        last_size = 0

        while not self.stop_event.is_set():
            try:
                if not path.exists():
                    time.sleep(0.2)
                    continue

                if f is None:
                    f = open(path, "rb")
                    f.seek(0, os.SEEK_END)
                    last_size = f.tell()
                    debug_log(f"Файл открыт, позиция: {last_size}")

                raw = f.readline()
                if raw:
                    line = decode_line(raw).rstrip("\r\n")
                    if line:
                        self._process_line(line)
                    continue

                # Проверка ротации файла
                try:
                    cur_size = path.stat().st_size
                    if cur_size < last_size:
                        debug_log("Ротация лога обнаружена")
                        f.close()
                        f = None
                        last_size = 0
                        continue
                    last_size = cur_size
                except Exception:
                    pass

                time.sleep(0.03)

            except Exception as e:
                debug_log(f"Ошибка чтения: {e}")
                try:
                    if f: f.close()
                except Exception:
                    pass
                f = None
                time.sleep(0.3)

        try:
            if f: f.close()
        except Exception:
            pass
        debug_log("Поток мониторинга завершён")

    def _process_line(self, line: str):
        self.processed_lines += 1

        result = parse_chat_line(line)
        if not result:
            return

        time_str, nick, msg = result

        if self.processed_lines % 20 == 0:
            debug_log(f"Сообщение #{self.processed_lines}: [{time_str}] {nick}: {msg[:60]}")

        now  = time.time()
        found = False

        # ── 1. Мат ──
        hit, details = self._check_mat(msg)
        if hit:
            self._enqueue_violation(time_str, nick, "Мат", msg, details)
            found = True

        # ── 2. Оскорбления ──
        if not found:
            hit, details = self._check_insults(msg)
            if hit:
                self._enqueue_violation(time_str, nick, "Оскорбления", msg, details)
                found = True

        # ── 3. Подозрительное ──
        if not found:
            hit, details = self._check_suspicious(msg)
            if hit:
                self._enqueue_violation(time_str, nick, "Подозрительное", msg, details)
                found = True

        # ── 4. Капс ──
        if not found:
            hit, details = self._check_caps(msg, now, nick)
            if hit:
                self._enqueue_violation(time_str, nick, "Капс", msg, details)
                found = True

        # ── 5. Флуд символами ──
        if not found:
            hit, details = self._check_symbol_flood(msg, now, nick)
            if hit:
                self._enqueue_violation(time_str, nick, "Флуд символами", msg, details)
                found = True

        # ── 6. Флуд ──
        if not found:
            hit, details = self._check_flood(msg, now, nick)
            if hit:
                self._enqueue_violation(time_str, nick, "Флуд", msg, details)
                found = True

        # ── ИИ (только если ничего не найдено правилами) ──
        if not found and self.ai_enabled_var.get():
            msg_id = os.urandom(8).hex()
            self.ai_pending[msg_id] = (time_str, nick, msg)
            try:
                self.ai.predict_async(msg_id, msg)
            except Exception as e:
                debug_log(f"AI predict error: {e}")

    # ────────────────────────────────────────────
    # Проверки нарушений
    # ────────────────────────────────────────────
    def _check_word_list(self, msg: str, word_list: list[str]) -> tuple[bool, str]:
        """
        Универсальная проверка по списку слов.
        Нормализует текст перед проверкой для обхода попыток скрыть слово.
        """
        norm = normalize_for_check(msg)
        for word in word_list:
            if not word:
                continue
            norm_word = normalize_for_check(word)
            if contains_word(norm_word, norm):
                return True, word
        return False, ""

    def _check_mat(self, msg: str) -> tuple[bool, str]:
        hit, w = self._check_word_list(msg, self.mat_ru)
        if hit:
            debug_log(f"Мат RU: '{w}' в '{msg[:50]}'")
            return True, f"слово: {w}"
        hit, w = self._check_word_list(msg, self.mat_en)
        if hit:
            debug_log(f"Мат EN: '{w}' в '{msg[:50]}'")
            return True, f"слово: {w}"
        return False, ""

    def _check_insults(self, msg: str) -> tuple[bool, str]:
        hit, w = self._check_word_list(msg, self.insults)
        if hit:
            return True, f"слово: {w}"
        return False, ""

    def _check_suspicious(self, msg: str) -> tuple[bool, str]:
        hit, w = self._check_word_list(msg, self.suspicious)
        if hit:
            return True, f"слово: {w}"
        return False, ""

    def _check_caps(self, msg: str, now: float, nick: str) -> tuple[bool, str]:
        """
        Суммирует капс-слова в окне 5 минут.
        Слово считается CAPS если: длина ≥ 2, все буквы заглавные, есть буквы.
        """
        words = re.findall(r'[^\W\d_]+', msg, flags=re.UNICODE)
        caps_words = [w for w in words if len(w) >= 2 and w.isupper()]
        caps_count = len(caps_words)

        if caps_count == 0:
            return False, ""

        st = self.caps_storage[nick]
        st.append((now, caps_count))

        win = int(self.cfg["window_seconds"])
        while st and now - st[0][0] > win:
            st.popleft()

        total = sum(c for _, c in st)
        threshold = int(self.cfg["caps_threshold"])

        if total >= threshold:
            debug_log(f"КАПС: {nick} — {total} слов за окно")
            return True, f"{total} капс-слов за 5 мин"

        return False, ""

    def _check_symbol_flood(self, msg: str, now: float, nick: str) -> tuple[bool, str]:
        """
        Суммирует повторяющиеся символы за окно 5 минут.
        Считает серии 4+ одинаковых символов.
        """
        total_run = 0
        for m in re.finditer(r'(.)\1{3,}', msg, flags=re.UNICODE):
            total_run += len(m.group(0))

        if total_run == 0:
            return False, ""

        st = self.symbol_storage[nick]
        st.append((now, total_run))

        win = int(self.cfg["window_seconds"])
        while st and now - st[0][0] > win:
            st.popleft()

        total = sum(c for _, c in st)
        threshold = int(self.cfg["symbol_threshold"])

        if total >= threshold:
            debug_log(f"СИМВОЛЫ: {nick} — {total} за окно")
            return True, f"{total} символов-повторов за 5 мин"

        return False, ""

    def _check_flood(self, msg: str, now: float, nick: str) -> tuple[bool, str]:
        """
        Флуд: 3+ похожих/одинаковых сообщений за 5 минут.
        """
        clean = re.sub(r'[^\w\s]', '', msg.lower())
        clean = re.sub(r'\s+', ' ', clean).strip()

        if not clean or len(clean) <= 1:
            return False, ""

        st = self.flood_storage[nick]
        st.append((now, clean))

        win = int(self.cfg["window_seconds"])
        th  = int(self.cfg["flood_threshold"])

        # Актуальное окно
        recent = [(t, m) for t, m in st if now - t <= win]
        if len(recent) < th:
            return False, ""

        last_msgs = [m for _, m in recent[-th:]]

        # Случай 1: одинаковые
        if len(set(last_msgs)) == 1:
            debug_log(f"ФЛУД одинаковые: {nick} — '{last_msgs[0][:30]}'")
            return True, f"одинаковые ({th} раз)"

        # Случай 2: очень короткие (≤3 символов)
        if all(len(m) <= 3 for m in last_msgs):
            return True, f"короткие ({th} раз)"

        # Случай 3: похожие по SequenceMatcher
        sim_count = 1
        base = last_msgs[-1]
        for m in reversed(last_msgs[:-1]):
            if similarity(base, m) >= float(self.cfg["similarity_threshold"]):
                sim_count += 1
            else:
                break
        if sim_count >= th:
            debug_log(f"ФЛУД похожие: {nick}")
            return True, f"похожие ({sim_count} раз)"

        # Случай 4: числовой флуд
        if all(re.fullmatch(r'[\d\s]+', m) for m in last_msgs):
            return True, f"цифровой флуд ({th} раз)"

        # Случай 5: однобуквенный
        if all(len(m) == 1 for m in last_msgs):
            return True, f"однобуквенный флуд ({th} раз)"

        return False, ""

    # ────────────────────────────────────────────
    # Выход
    # ────────────────────────────────────────────
    def destroy(self):
        debug_log("Завершение работы")
        try: self.stop_event.set()
        except Exception: pass
        try:
            if hasattr(self, "ai") and self.ai:
                self.ai.stop()
        except Exception: pass
        super().destroy()


if __name__ == "__main__":
    app = ModernChatModerator()
    app.mainloop()
