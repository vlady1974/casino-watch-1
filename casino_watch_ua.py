
import os
import time
import sqlite3
import threading
from datetime import datetime
import tkinter as tk
from tkinter import ttk, messagebox, filedialog

import requests
from PIL import ImageGrab
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont

DB_NAME = "casino_watch.db"
SCREENSHOT_DIR = "screenshots"
DEFAULT_URL = "https://betking.com.ua"


class Database:
    def __init__(self, db_name=DB_NAME):
        self.conn = sqlite3.connect(db_name, check_same_thread=False)
        self.lock = threading.Lock()
        self.create_tables()

    def create_tables(self):
        with self.lock:
            cur = self.conn.cursor()
            cur.execute("""
                CREATE TABLE IF NOT EXISTS availability_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT,
                    url TEXT,
                    status_code INTEGER,
                    response_ms REAL,
                    is_error INTEGER,
                    note TEXT
                )
            """)
            cur.execute("""
                CREATE TABLE IF NOT EXISTS transactions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT,
                    tx_type TEXT,
                    amount REAL,
                    game_name TEXT,
                    screenshot_path TEXT
                )
            """)
            self.conn.commit()

    def add_log(self, url, status_code, response_ms, is_error, note=""):
        with self.lock:
            cur = self.conn.cursor()
            cur.execute(
                "INSERT INTO availability_logs (timestamp, url, status_code, response_ms, is_error, note) VALUES (?, ?, ?, ?, ?, ?)",
                (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), url, status_code, response_ms, is_error, note)
            )
            self.conn.commit()

    def get_logs(self, limit=100):
        with self.lock:
            cur = self.conn.cursor()
            cur.execute("SELECT timestamp, url, status_code, response_ms, note FROM availability_logs ORDER BY id DESC LIMIT ?", (limit,))
            return cur.fetchall()

    def add_transaction(self, tx_type, amount, game_name="", screenshot_path=""):
        with self.lock:
            cur = self.conn.cursor()
            cur.execute(
                "INSERT INTO transactions (timestamp, tx_type, amount, game_name, screenshot_path) VALUES (?, ?, ?, ?, ?)",
                (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), tx_type, amount, game_name, screenshot_path)
            )
            self.conn.commit()

    def get_transactions(self):
        with self.lock:
            cur = self.conn.cursor()
            cur.execute("SELECT timestamp, tx_type, amount, game_name, screenshot_path FROM transactions ORDER BY id DESC")
            return cur.fetchall()


class CasinoWatchApp:
    def __init__(self, root):
        self.root = root
        self.root.title("CASINO WATCH UA — Мониторинг и учёт сессий (v1.0)")
        self.root.geometry("920x620")
        os.makedirs(SCREENSHOT_DIR, exist_ok=True)

        self.db = Database()
        self.monitoring = False

        self._build_ui()
        self.refresh_logs_table()
        self.refresh_finance_table()

    def _build_ui(self):
        notebook = ttk.Notebook(self.root)
        notebook.pack(fill="both", expand=True, padx=10, pady=10)

        tab_mon = ttk.Frame(notebook)
        notebook.add(tab_mon, text="1. Мониторинг сайта и сбоев")

        ctrl_frame = ttk.LabelFrame(tab_mon, text="Параметры проверки")
        ctrl_frame.pack(fill="x", padx=10, pady=8)

        ttk.Label(ctrl_frame, text="Адрес сайта:").grid(row=0, column=0, padx=5, pady=8)
        self.url_var = tk.StringVar(value=DEFAULT_URL)
        ttk.Entry(ctrl_frame, textvariable=self.url_var, width=36).grid(row=0, column=1, padx=5)

        ttk.Label(ctrl_frame, text="Интервал (сек):").grid(row=0, column=2, padx=5)
        self.interval_var = tk.IntVar(value=30)
        ttk.Entry(ctrl_frame, textvariable=self.interval_var, width=8).grid(row=0, column=3, padx=5)

        self.btn_toggle_mon = ttk.Button(ctrl_frame, text="Запустить мониторинг", command=self.toggle_monitoring)
        self.btn_toggle_mon.grid(row=0, column=4, padx=8)

        ttk.Button(ctrl_frame, text="Проверить сейчас", command=self.check_once_async).grid(row=0, column=5, padx=5)
        ttk.Button(ctrl_frame, text="Скриншот экрана", command=self.take_screenshot).grid(row=0, column=6, padx=5)

        cols_log = ("time", "url", "code", "ms", "note")
        self.tree_logs = ttk.Treeview(tab_mon, columns=cols_log, show="headings", height=18)
        self.tree_logs.heading("time", text="Дата и время")
        self.tree_logs.heading("url", text="Адрес")
        self.tree_logs.heading("code", text="Код ответа")
        self.tree_logs.heading("ms", text="Ответ (мс)")
        self.tree_logs.heading("note", text="Статус / Ошибка")
        self.tree_logs.column("time", width=140)
        self.tree_logs.column("url", width=220)
        self.tree_logs.column("code", width=80, anchor="center")
        self.tree_logs.column("ms", width=90, anchor="center")
        self.tree_logs.column("note", width=330)
        self.tree_logs.pack(fill="both", expand=True, padx=10, pady=5)

        tab_fin = ttk.Frame(notebook)
        notebook.add(tab_fin, text="2. Депозиты, ставки и анализ RTP")

        form_frame = ttk.LabelFrame(tab_fin, text="Добавить запись")
        form_frame.pack(fill="x", padx=10, pady=8)

        ttk.Label(form_frame, text="Тип операции:").grid(row=0, column=0, padx=5, pady=8)
        self.tx_type_var = tk.StringVar(value="Ставка")
        tx_combo = ttk.Combobox(form_frame, textvariable=self.tx_type_var, values=["Депозит", "Ставка", "Выигрыш", "Вывод"], state="readonly", width=12)
        tx_combo.grid(row=0, column=1, padx=5)

        ttk.Label(form_frame, text="Сумма (₴):").grid(row=0, column=2, padx=5)
        self.amount_var = tk.StringVar()
        ttk.Entry(form_frame, textvariable=self.amount_var, width=12).grid(row=0, column=3, padx=5)

        ttk.Label(form_frame, text="Игра / Комментарий:").grid(row=0, column=4, padx=5)
        self.game_var = tk.StringVar()
        ttk.Entry(form_frame, textvariable=self.game_var, width=25).grid(row=0, column=5, padx=5)

        ttk.Button(form_frame, text="Сохранить (+ скриншот)", command=self.save_transaction).grid(row=0, column=6, padx=8)

        self.summary_var = tk.StringVar(value="Депозиты: 0 ₴ | Выводы: 0 ₴ | Ставки: 0 ₴ | Выигрыши: 0 ₴ | Фактический RTP: 0.00%")
        lbl_summary = ttk.Label(tab_fin, textvariable=self.summary_var, font=("Segoe UI", 10, "bold"))
        lbl_summary.pack(fill="x", padx=12, pady=5)

        cols_fin = ("time", "type", "amount", "game", "screen")
        self.tree_fin = ttk.Treeview(tab_fin, columns=cols_fin, show="headings", height=16)
        self.tree_fin.heading("time", text="Дата и время")
        self.tree_fin.heading("type", text="Операция")
        self.tree_fin.heading("amount", text="Сумма (₴)")
        self.tree_fin.heading("game", text="Игра / Примечание")
        self.tree_fin.heading("screen", text="Файл скриншота")
        self.tree_fin.column("time", width=140)
        self.tree_fin.column("type", width=100, anchor="center")
        self.tree_fin.column("amount", width=100, anchor="e")
        self.tree_fin.column("game", width=260)
        self.tree_fin.column("screen", width=240)
        self.tree_fin.pack(fill="both", expand=True, padx=10, pady=5)

        bottom_frame = ttk.Frame(self.root)
        bottom_frame.pack(fill="x", padx=10, pady=6)
        ttk.Button(bottom_frame, text="Экспортировать доказательства и отчёт в PDF", command=self.export_pdf).pack(side="right")

    def take_screenshot(self, silent=False):
        filename = f"shot_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png"
        filepath = os.path.join(SCREENSHOT_DIR, filename)
        img = ImageGrab.grab()
        img.save(filepath)
        if not silent:
            messagebox.showinfo("Скриншот сохранён", f"Снимок экрана сохранён:\n{filepath}")
        return filepath

    def check_site(self):
        url = self.url_var.get().strip()
        start = time.perf_counter()
        try:
            headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) CasinoWatchUA/1.0"}
            resp = requests.get(url, headers=headers, timeout=10)
            elapsed_ms = round((time.perf_counter() - start) * 1000, 1)
            is_err = 1 if resp.status_code >= 400 else 0
            note = "OK (Доступен)" if not is_err else f"Ошибка HTTP {resp.status_code}"
            self.db.add_log(url, resp.status_code, elapsed_ms, is_err, note)
        except Exception as e:
            elapsed_ms = round((time.perf_counter() - start) * 1000, 1)
            self.db.add_log(url, 0, elapsed_ms, 1, f"Сбой соединения: {str(e)[:60]}")
        self.root.after(0, self.refresh_logs_table)

    def check_once_async(self):
        threading.Thread(target=self.check_site, daemon=True).start()

    def toggle_monitoring(self):
        if not self.monitoring:
            self.monitoring = True
            self.btn_toggle_mon.config(text="Остановить мониторинг")
            threading.Thread(target=self._monitor_loop, daemon=True).start()
        else:
            self.monitoring = False
            self.btn_toggle_mon.config(text="Запустить мониторинг")

    def _monitor_loop(self):
        while self.monitoring:
            self.check_site()
            delay = max(5, self.interval_var.get())
            for _ in range(delay):
                if not self.monitoring:
                    break
                time.sleep(1)

    def refresh_logs_table(self):
        for row in self.tree_logs.get_children():
            self.tree_logs.delete(row)
        for item in self.db.get_logs():
