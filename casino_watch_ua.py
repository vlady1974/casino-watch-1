import asyncio, csv, re, threading
from datetime import datetime
from tkinter import filedialog, messagebox, ttk
import customtkinter as ctk
from playwright.async_api import async_playwright

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")

class RTPScannerEngine:
    def __init__(self, log_cb, prog_cb, row_cb):
        self.log = log_cb
        self.set_progress = prog_cb
        self.add_row = row_cb
        self.is_running = False
        self.results = []

    def stop(self):
        self.is_running = False
        self.log("⏹ Остановка сканирования...")

    async def scan_site(self, url: str, max_slots: int = 15, deep_demo: bool = True):
        self.is_running = True
        self.results.clear()
        if not url.startswith("http"):
            url = "https://" + url.strip()
        self.log(f"🚀 Запуск Chromium для анализа: {url}")
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True, args=["--disable-blink-features=AutomationControlled", "--no-sandbox"])
            context = await browser.new_context(
                viewport={"width": 1366, "height": 768},
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
                locale="uk-UA",
            )
            page = await context.new_page()
            await page.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")
            try:
                self.log("🌐 Загрузка страницы и прогрузка витрины...")
                await page.goto(url, wait_until="domcontentloaded", timeout=45000)
                await asyncio.sleep(4)
                for _ in range(3):
                    await page.mouse.wheel(0, 1200)
                    await asyncio.sleep(1)
                self.log("🔍 Поиск слотов и витринного RTP...")
                games = await page.evaluate("""() => {
                    const items = [];
                    const seen = new Set();
                    const links = Array.from(document.querySelectorAll('a[href*="/game/"], a[href*="/slots/"], a[href*="/play/"], a[href]'));
                    for (const a of links) {
                        const href = a.href;
                        if (!href || seen.has(href)) continue;
                        const img = a.querySelector('img');
                        if (!img) continue;
                        let title = (img.alt || '').trim();
                        const card = a.closest('div, article, li') || a;
                        const text = (card.innerText || '').trim();
                        if (!title) {
                            const lines = text.split('\\n').map(s => s.trim()).filter(Boolean);
                            title = lines.find(l => !l.includes('RTP') && l.length > 2) || '';
                        }
                        if (!title || title.length < 3) continue;
                        const m = text.match(/RTP\\s*[:\\-]?\\s*(\\d{1,3}(?:[.,]\\d{1,2})?)\\s*%/i);
                        const liveRtp = m ? m[1].replace(',', '.') + '%' : '—';
                        if (href.includes('/game') || href.includes('/slot') || href.includes('/play') || liveRtp !== '—') {
                            seen.add(href);
                            items.push({ title, href, liveRtp });
                        }
                    }
                    return items;
                }""")
                self.log(f"✅ Найдено слотов: {len(games)}")
                if not games:
                    self.log("❌ Слоты не найдены. Укажите прямую ссылку на страницу со слотами.")
                    await browser.close()
                    return
                target = games[:max_slots]
                for idx, g in enumerate(target, 1):
                    if not self.is_running:
                        break
                    self.log(f"[{idx}/{len(target)}] Проверка: {g['title']}...")
                    theo_rtp, provider, status = "Не проверено", "Автоопределение", "Только витрина"
                    if deep_demo:
                        info = await self._sniff_demo(context, g["href"])
                        if info["rtp"]:
                            theo_rtp = f"{info['rtp']}%"
                            v = float(info["rtp"])
                            status = "✅ Высокий (Оригинал)" if v >= 96.0 else ("⚠️ Средний пул" if v >= 94.0 else "🔻 Заниженный пул")
                        else:
                            theo_rtp, status = "Скрыт / Нет демо", "ℹ️ Требуется вход"
                        if info["provider"]:
                            provider = info["provider"]
                    row = {"name": g["title"], "provider": provider, "live_rtp": g["liveRtp"], "theo_rtp": theo_rtp, "status": status, "url": g["href"]}
                    self.results.append(row)
                    self.add_row(row)
                    self.set_progress(idx / len(target))
                self.log(f"🏁 Готово! Проверено слотов: {len(self.results)}")
            except Exception as e:
                self.log(f"❌ Ошибка: {e}")
            finally:
                await browser.close()
                self.is_running = False

    async def _sniff_demo(self, context, game_url: str) -> dict:
        data = {"rtp": None, "provider": None}
        gp = await context.new_page()
        patterns = [
            re.compile(r'"(?:theoretical_?)?rtp"\s*:\s*"?(\d{2}(?:\.\d{1,2})?)"?', re.I),
            re.compile(r'"rtp_value"\s*:\s*"?(\d{2}(?:\.\d{1,2})?)"?', re.I),
            re.compile(r'<rtp>(\d{2}(?:\.\d{1,2})?)</rtp>', re.I),
            re.compile(r'RTP\s*(?:is|of|:|=)\s*(\d{2}(?:\.\d{1,2})?)\s*%', re.I),
        ]
        async def on_resp(resp):
            if data["rtp"]:
                return
            try:
                u = resp.url.lower()
                if not data["provider"]:
                    for k, v in [("pragmatic", "Pragmatic Play"), ("3oaks", "3 Oaks"), ("booongo", "3 Oaks"), ("endorphina", "Endorphina"), ("bgaming", "BGaming"), ("amusnet", "Amusnet"), ("egt", "Amusnet"), ("hacksaw", "Hacksaw"), ("netgame", "NetGame"), ("playson", "Playson")]:
                        if k in u:
                            data["provider"] = v
                            break
                ct = resp.headers.get("content-type", "")
                if any(t in ct for t in ["json", "text", "xml", "javascript"]) and any(k in u for k in ["init", "config", "game", "settings", "rules", "info", "paytable", "help", "launch"]):
                    body = await resp.text()
                    for p in patterns:
                        m = p.search(body)
                        if m and 80.0 <= float(m.group(1)) <= 99.5:
                            data["rtp"] = f"{float(m.group(1)):.2f}"
                            break
            except Exception:
                pass
        gp.on("response", on_resp)
        try:
            await gp.goto(game_url, wait_until="domcontentloaded", timeout=20000)
            await asyncio.sleep(2)
            btn = gp.locator("button:has-text('Демо'), button:has-text('Demo'), a:has-text('Демо'), [class*='demo' i]").first
            if await btn.count() > 0:
                await btn.click(timeout=3000)
            for _ in range(12):
                if data["rtp"]:
                    break
                await asyncio.sleep(0.5)
        except Exception:
            pass
        finally:
            await gp.close()
        return data

class CasinoWatchApp(ctk.CTk):
    def __init__(self):
        super().__init__()
        self.title("CASINO WATCH UA — Анализатор RTP слотов")
        self.geometry("1080x700")
        self.engine = RTPScannerEngine(self.append_log, self.update_progress, self.insert_row)
        self._build_ui()

    def _build_ui(self):
        top = ctk.CTkFrame(self)
        top.pack(fill="x", padx=15, pady=(15, 10))
        ctk.CTkLabel(top, text="URL сайта / слотов:", font=("Segoe UI", 13, "bold")).grid(row=0, column=0, padx=10, pady=12)
        self.url_entry = ctk.CTkEntry(top, width=360)
        self.url_entry.insert(0, "https://betking.com.ua")
        self.url_entry.grid(row=0, column=1, padx=5, pady=12)
        ctk.CTkLabel(top, text="Лимит:").grid(row=0, column=2, padx=(10, 4))
        self.limit_var = ctk.StringVar(value="15")
        ctk.CTkOptionMenu(top, values=["5", "15", "30", "50", "100"], variable=self.limit_var, width=75).grid(row=0, column=3, padx=5)
        self.deep_var = ctk.BooleanVar(value=True)
        ctk.CTkCheckBox(top, text="Перехват RGS RTP (Demo)", variable=self.deep_var).grid(row=0, column=4, padx=10)

        btns = ctk.CTkFrame(self, fg_color="transparent")
        btns.pack(fill="x", padx=15, pady=(0, 10))
        self.start_btn = ctk.CTkButton(btns, text="▶ Запустить RTP-сканер", command=self.start_scan, fg_color="#1f8b4c", hover_color="#176b3a", font=("Segoe UI", 13, "bold"), height=36)
        self.start_btn.pack(side="left", padx=(0, 10))
        self.stop_btn = ctk.CTkButton(btns, text="⏹ Стоп", command=self.stop_scan, fg_color="#b02a37", state="disabled", height=36)
        self.stop_btn.pack(side="left")
        ctk.CTkButton(btns, text="💾 Экспорт в CSV", command=self.export_csv, height=36).pack(side="right")

        self.progress = ctk.CTkProgressBar(self)
        self.progress.pack(fill="x", padx=15, pady=(0, 10))
        self.progress.set(0)

        tf = ctk.CTkFrame(self)
        tf.pack(fill="both", expand=True, padx=15, pady=(0, 10))
        style = ttk.Style()
        style.theme_use("clam")
        style.configure("Treeview", background="#1e1e1e", foreground="#ffffff", fieldbackground="#1e1e1e", rowheight=28)
        style.configure("Treeview.Heading", background="#2b2b2b", foreground="#ffffff", font=("Segoe UI", 10, "bold"))
        self.tree = ttk.Treeview(tf, columns=("name", "provider", "live", "theo", "status"), show="headings")




        for col, title, w in [("name", "Слот", 250), ("provider", "Провайдер", 150), ("live", "RTP витрины", 140), ("theo", "Теоретический RTP", 160), ("status", "Вердикт", 220)]:
            self.tree.heading(col, text=title)
            self.tree.column(col, width=w, anchor="w" if col == "name" else "center")
        self.tree.pack(fill="both", expand=True)
        self.log_box = ctk.CTkTextbox(self, height=130, font=("Consolas", 11))
        self.log_box.pack(fill="x", padx=15, pady=(0, 15))
        self.append_log("Готов к работе. Введите сайт и нажмите «Запустить RTP-сканер».")

    def append_log(self, msg: str):
        t = datetime.now().strftime("%H:%M:%S")
        self.after(0, lambda: (self.log_box.insert("end", f"[{t}] {msg}\n"), self.log_box.see("end")))

    def update_progress(self, val: float):
        self.after(0, lambda: self.progress.set(val))

    def insert_row(self, item: dict):
        self.after(0, lambda: self.tree.insert("", "end", values=(item["name"], item["provider"], item["live_rtp"], item["theo_rtp"], item["status"])))

    def start_scan(self):
        url = self.url_entry.get().strip()
        if not url:
            return
        for r in self.tree.get_children():
            self.tree.delete(r)
        self.progress.set(0)
        self.start_btn.configure(state="disabled")
        self.stop_btn.configure(state="normal")
        threading.Thread(target=lambda: (asyncio.run(self.engine.scan_site(url, int(self.limit_var.get()), self.deep_var.get())), self.after(0, self._done)), daemon=True).start()

    def _done(self):
        self.start_btn.configure(state="normal")
        self.stop_btn.configure(state="disabled")

    def stop_scan(self):
        self.engine.stop()
        self.stop_btn.configure(state="disabled")

    def export_csv(self):
        if not self.engine.results:
            return
        path = filedialog.asksaveasfilename(defaultextension=".csv", filetypes=[("CSV", "*.csv")], initialfile=f"RTP_{datetime.now().strftime('%Y%m%d_%H%M')}.csv")
        if path:
            with open(path, "w", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f, delimiter=";")
                w.writerow(["Слот", "Провайдер", "RTP витрины", "Теоретический RTP", "Статус", "Ссылка"])
                for r in self.engine.results:
                    w.writerow([r["name"], r["provider"], r["live_rtp"], r["theo_rtp"], r["status"], r["url"]])
            messagebox.showinfo("Готово", f"Сохранено: {path}")

if __name__ == "__main__":
    CasinoWatchApp().mainloop()

       
