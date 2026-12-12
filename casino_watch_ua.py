
import os, time, sqlite3, threading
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
SHOT_DIR = "screenshots"
DEFAULT_URL = "https://betking.com.ua"

class DB:
    def __init__(self):
        self.conn = sqlite3.connect(DB_NAME, check_same_thread=False)
        self.lock = threading.Lock()
        with self.lock:
            c = self.conn.cursor()
            c.execute("CREATE TABLE IF NOT EXISTS logs (id INTEGER PRIMARY KEY, ts TEXT, url TEXT, code INT, ms REAL, err INT, note TEXT)")
            c.execute("CREATE TABLE IF NOT EXISTS txs (id INTEGER PRIMARY KEY, ts TEXT, tp TEXT, amt REAL, game TEXT, shot TEXT)")
            self.conn.commit()

    def add_log(self, url, code, ms, err, note):
        with self.lock:
            self.conn.execute("INSERT INTO logs (ts, url, code, ms, err, note) VALUES (?,?,?,?,?,?)",
                              (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), url, code, ms, err, note))
            self.conn.commit()

    def get_logs(self, limit=100):
        with self.lock:
            return self.conn.execute("SELECT ts, url, code, ms, note FROM logs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()

    def add_tx(self, tp, amt, game, shot):
        with self.lock:
            self.conn.execute("INSERT INTO txs (ts, tp, amt, game, shot) VALUES (?,?,?,?,?)",
                              (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), tp, amt, game, shot))
            self.conn.commit()

    def get_txs(self):
        with self.lock:
            return self.conn.execute("SELECT ts, tp, amt, game, shot FROM txs ORDER BY id DESC").fetchall()

class App:
    def __init__(self, root):
        self.root = root
        self.root.title("CASINO WATCH UA — Мониторинг и учёт (v1.0)")
        self.root.geometry("920x620")
        os.makedirs(SHOT_DIR, exist_ok=True)
        self.db = DB()
        self.mon = False
        self.build_ui()
        self.upd_logs()
        self.upd_fin()

    def build_ui(self):
        nb = ttk.Notebook(self.root)
        nb.pack(fill="both", expand=True, padx=10, pady=10)

        t1 = ttk.Frame(nb)
        nb.add(t1, text="1. Мониторинг сайта и сбоев")
        f1 = ttk.LabelFrame(t1, text="Параметры проверки")
        f1.pack(fill="x", padx=10, pady=8)

        ttk.Label(f1, text="Адрес:").grid(row=0, column=0, padx=5, pady=8)
        self.url_v = tk.StringVar(value=DEFAULT_URL)
        ttk.Entry(f1, textvariable=self.url_v, width=36).grid(row=0, column=1, padx=5)

        ttk.Label(f1, text="Интервал (сек):").grid(row=0, column=2, padx=5)
        self.int_v = tk.IntVar(value=30)
        ttk.Entry(f1, textvariable=self.int_v, width=8).grid(row=0, column=3, padx=5)

        self.btn_m = ttk.Button(f1, text="Запустить мониторинг", command=self.toggle_mon)
        self.btn_m.grid(row=0, column=4, padx=8)
        ttk.Button(f1, text="Проверить сейчас", command=lambda: threading.Thread(target=self.check, daemon=True).start()).grid(row=0, column=5, padx=5)
        ttk.Button(f1, text="Скриншот экрана", command=self.shot).grid(row=0, column=6, padx=5)

        self.tr_l = ttk.Treeview(t1, columns=("t", "u", "c", "m", "n"), show="headings", height=18)
        for col, txt, w in [("t","Дата и время",140),("u","Адрес",220),("c","Код",80),("m","Ответ (мс)",90),("n","Статус / Ошибка",330)]:
            self.tr_l.heading(col, text=txt)
            self.tr_l.column(col, width=w)
        self.tr_l.pack(fill="both", expand=True, padx=10, pady=5)

        t2 = ttk.Frame(nb)
        nb.add(t2, text="2. Депозиты, ставки и анализ RTP")
        f2 = ttk.LabelFrame(t2, text="Добавить запись")
        f2.pack(fill="x", padx=10, pady=8)

        ttk.Label(f2, text="Операция:").grid(row=0, column=0, padx=5, pady=8)
        self.tp_v = tk.StringVar(value="Ставка")
        ttk.Combobox(f2, textvariable=self.tp_v, values=["Депозит", "Ставка", "Выигрыш", "Вывод"], state="readonly", width=12).grid(row=0, column=1, padx=5)

        ttk.Label(f2, text="Сумма (₴):").grid(row=0, column=2, padx=5)
        self.amt_v = tk.StringVar()
        ttk.Entry(f2, textvariable=self.amt_v, width=12).grid(row=0, column=3, padx=5)

        ttk.Label(f2, text="Игра / Заметка:").grid(row=0, column=4, padx=5)
        self.gm_v = tk.StringVar()
        ttk.Entry(f2, textvariable=self.gm_v, width=25).grid(row=0, column=5, padx=5)
        ttk.Button(f2, text="Сохранить (+ скриншот)", command=self.save_tx).grid(row=0, column=6, padx=8)

        self.sum_v = tk.StringVar()
        ttk.Label(t2, textvariable=self.sum_v, font=("Segoe UI", 10, "bold")).pack(fill="x", padx=12, pady=5)

        self.tr_f = ttk.Treeview(t2, columns=("t", "tp", "a", "g", "s"), show="headings", height=16)
        for col, txt, w in [("t","Дата и время",140),("tp","Операция",100),("a","Сумма (₴)",100),("g","Игра / Примечание",260),("s","Скриншот",240)]:
            self.tr_f.heading(col, text=txt)
            self.tr_f.column(col, width=w)
        self.tr_f.pack(fill="both", expand=True, padx=10, pady=5)

        bf = ttk.Frame(self.root)
        bf.pack(fill="x", padx=10, pady=6)
        ttk.Button(bf, text="Экспортировать доказательства и отчёт в PDF", command=self.pdf).pack(side="right")

    def shot(self, silent=False):
        fp = os.path.join(SHOT_DIR, f"shot_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png")
        ImageGrab.grab().save(fp)
        if not silent:
            messagebox.showinfo("Готово", f"Скриншот сохранён:\n{fp}")
        return fp

    def check(self):
        url = self.url_v.get().strip()
        st = time.perf_counter()
        try:
            r = requests.get(url, headers={"User-Agent": "Mozilla/5.0 CasinoWatchUA/1.0"}, timeout=10)
            ms = round((time.perf_counter() - st) * 1000, 1)
            err = 1 if r.status_code >= 400 else 0
            self.db.add_log(url, r.status_code, ms, err, "OK (Доступен)" if not err else f"Ошибка HTTP {r.status_code}")
        except Exception as e:
            ms = round((time.perf_counter() - st) * 1000, 1)
            self.db.add_log(url, 0, ms, 1, f"Сбой: {str(e)[:60]}")
        self.root.after(0, self.upd_logs)

    def toggle_mon(self):
        self.mon = not self.mon
        self.btn_m.config(text="Остановить мониторинг" if self.mon else "Запустить мониторинг")
        if self.mon:
            threading.Thread(target=self.loop, daemon=True).start()

    def loop(self):
        while self.mon:
            self.check()
            for _ in range(max(5, self.int_v.get())):
                if not self.mon:
                    break
                time.sleep(1)

    def upd_logs(self):
        self.tr_l.delete(*self.tr_l.get_children())
        for row in self.db.get_logs():
            self.tr_l.insert("", "end", values=row)

    def save_tx(self):
        try:
            amt = float(self.amt_v.get().replace(",", "."))
        except ValueError:
            messagebox.showerror("Ошибка", "Введите числовую сумму.")
            return
        self.db.add_tx(self.tp_v.get(), amt, self.gm_v.get().strip(), self.shot(silent=True))
        self.amt_v.set("")
        self.upd_fin()

    def upd_fin(self):
        self.tr_f.delete(*self.tr_f.get_children())
        rows = self.db.get_txs()
        dep = sum(r[2] for r in rows if r[1] == "Депозит")
        wd = sum(r[2] for r in rows if r[1] == "Вывод")
        bets = sum(r[2] for r in rows if r[1] == "Ставка")
        wins = sum(r[2] for r in rows if r[1] == "Выигрыш")
        rtp = (wins / bets * 100) if bets > 0 else 0.0
        self.sum_v.set(f"Депозиты: {dep:.2f} ₴ | Выводы: {wd:.2f} ₴ | Ставки: {bets:.2f} ₴ | Выигрыши: {wins:.2f} ₴ | Фактический RTP: {rtp:.2f}%")
        for r in rows:
            self.tr_f.insert("", "end", values=r)

    def pdf(self):
        sp = filedialog.asksaveasfilename(defaultextension=".pdf", filetypes=[("PDF", "*.pdf")], initialfile=f"CasinoWatchUA_{datetime.now().strftime('%Y%m%d_%H%M')}.pdf")
        if not sp:
            return
        c = canvas.Canvas(sp, pagesize=A4)
        fp = r"C:\Windows\Fonts\arial.ttf"
        if os.path.exists(fp):
            pdfmetrics.registerFont(TTFont("Arial", fp))
            c.setFont("Arial", 11)
        y = 800
        c.drawString(40, y, f"CASINO WATCH UA — Отчёт ({datetime.now().strftime('%Y-%m-%d %H:%M')})")
        y -= 22
        c.drawString(40, y, self.sum_v.get())
        y -= 28
        c.drawString(40, y, "Журнал доступности и сбоев:")
        y -= 18
        for l in self.db.get_logs(15):
            c.drawString(45, y, f"{l[0]} | Код: {l[2]} | {l[3]} мс | {l[4]}"[:95])
            y -= 15
        y -= 15
        c.drawString(40, y, "Операции и ставки:")
        y -= 18
        for t in self.db.get_txs()[:20]:
            c.drawString(45, y, f"{t[0]} | {t[1]}: {t[2]:.2f} UAH | {t[3]} | {os.path.basename(t[4])}"[:95])
            y -= 15
        c.save()
        messagebox.showinfo("Готово", f"PDF сохранён:\n{sp}")

if __name__ == "__main__":
    root = tk.Tk()
    App(root)
    root.mainloop()
