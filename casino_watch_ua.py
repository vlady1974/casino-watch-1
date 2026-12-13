import asyncio, csv, json, re, threading
from datetime import datetime
from tkinter import filedialog, messagebox, ttk
from urllib.parse import urlparse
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

    async def scan_site(self, url: str, max_slots: int = 15, deep_demo: bool = True, show_browser: bool = False):
        self.is_running = True
        self.results.clear()
        if not url.startswith("http"):
            url = "https://" + url.strip()
        self.log(f"🚀 Запуск Chromium для анализа: {url}")
        api_games = []
        async with async_playwright() as p:
            browser = await p.chromium.launch(
                headless=not show_browser,
                args=["--disable-blink-features=AutomationControlled", "--no-sandbox"],
            )
            context = await browser.new_context(
                viewport={"width": 1366, "height": 768},
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
                locale="uk-UA",
            )
            page = await context.new_page()
            await page.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")

            async def sniff_lobby_api(response):
                try:
                    if "json" not in response.headers.get("content-type", ""):
                        return
                    u = response.url.lower()
                    if any(k in u for k in ["game", "slot", "lobby", "catalog", "casino", "collection", "provider"]):
                        text = await response.text()
                        if len(text) > 500:
                            self._extract_games_from_json(json.loads(text), url, api_games)
                except Exception:
                    pass

            page.on("response", sniff_lobby_api)
            try:
                self.log("🌐 Загрузка страницы и прогрузка витрины (~10 сек)...")
                await page.goto(url, wait_until="domcontentloaded", timeout=50000)
                await asyncio.sleep(5)
                for _ in range(5):
                    await page.mouse.wheel(0, 1400)
                    await asyncio.sleep(1.0)
                self.log("🔍 Сбор карточек слотов с витрины и API...")
                dom_games = await page.evaluate("""(baseUrl) => {
                    const items = [];
                    const seen = new Set();
                    const origin = new URL(baseUrl).origin;
                    const candidates = Array.from(document.querySelectorAll('a, div[class*="game" i], div[class*="slot" i], article, li'));
                    for (const el of candidates) {
                        const img = el.querySelector('img');
                        if (!img) continue;
                        const rect = el.getBoundingClientRect();
                        if (rect.width < 80 || rect.width > 450 || rect.height < 80 || rect.height > 450) continue;
                        let title = (img.alt || img.title || '').trim();
                        const text = (el.innerText || '').trim();
                        if (!title) {
                            const lines = text.split('\\n').map(s => s.trim()).filter(Boolean);
                            title = lines.find(l => !l.toUpperCase().includes('RTP') && !l.toLowerCase().includes('демо') && !l.toLowerCase().includes('грати') && l.length > 2) || '';
                        }
                        if (!title || title.length < 3 || seen.has(title.toLowerCase())) continue;

                        const a = el.tagName === 'A' ? el : el.querySelector('a');
                        let href = a ? a.href : '';
                        if (!href || href.endsWith('#') || href === baseUrl) {
                            const slug = title.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '');
                            // Формат Betking: /casino/?game=slug
                            href = origin + '/casino/?game=' + slug;
                        }
                        const m = text.match(/RTP\\s*[:\\-]?\\s*(\\d{1,3}(?:[.,]\\d{1,2})?)\\s*%/i);
                        const liveRtp = m ? m[1].replace(',', '.') + '%' : '—';
                        const html = el.innerHTML.toLowerCase();
                        if (href.includes('game=') || href.includes('/game') || href.includes('/slot') || liveRtp !== '—' || html.includes('demo') || html.includes('демо') || html.includes('грати')) {
                            seen.add(title.toLowerCase());
                            items.push({ title, href, liveRtp, provider: '' });
                        }
                    }
                    return items;
                }""", url)

                combined = []
                seen_titles = set()
                for g in (api_games + dom_games):
                    key = g["title"].strip().lower()
                    if key and key not in seen_titles:
                        seen_titles.add(key)
                        combined.append(g)

                self.log(f"✅ Найдено слотов: {len(combined)} (API: {len(api_games)}, витрина: {len(dom_games)})")
                if not combined:
                    self.log("❌ Слоты не обнаружены. Проверьте ссылку на раздел казино.")
                    await browser.close()
                    return

                target = combined[:max_slots]
                for idx, g in enumerate(target, 1):
                    if not self.is_running:
                        break
                    self.log(f"[{idx}/{len(target)}] Проверка: {g['title']}...")
                    theo_rtp = g.get("theoRtp") or "Не проверено"
                    provider = g.get("provider") or "Автоопределение"
                    rgs_host = "—"
                    status = "Только витрина"

                    if deep_demo:
                        info = await self._sniff_demo(context, g["href"])
                        if info["provider"]:
                            provider = info["provider"]
                        if info["rgs_host"]:
                            rgs_host = info["rgs_host"]
                        if info["rtp"]:
                            theo_rtp = f"{info['rtp']}%"
                            v = float(info["rtp"])
                            status = "✅ Высокий (Оригинал)" if v >= 96.0 else ("⚠️ Средний пул" if v >= 94.0 else "🔻 Заниженный пул")
                        elif info["rgs_host"]:
                            theo_rtp = "Скрыт в RGS"
                            status = f"🌐 RGS: {info['rgs_host']}"
                        else:
                            theo_rtp = "Нет ответа RGS"
                            status = "ℹ️ Требуется вход"

                    row = {
                        "name": g["title"],
                        "provider": provider,
                        "live_rtp": g["liveRtp"],
                        "theo_rtp": theo_rtp,
                        "status": f"{status} ({rgs_host})" if rgs_host != "—" and "RGS:" not in status else status,
                        "url": g["href"],
                    }
                    self.results.append(row)
                    self.add_row(row)
                    self.set_progress(idx / len(target))
                self.log(f"🏁 Готово! Проверено слотов: {len(self.results)}")
            except Exception as e:
                self.log(f"❌ Ошибка: {e}")
            finally:
                await browser.close()
                self.is_running = False


    def _extract_games_from_json(self, obj, base_url: str, out_list: list):
        if isinstance(obj, list):
            for item in obj:
                self._extract_games_from_json(item, base_url, out_list)
        elif isinstance(obj, dict):
            title = obj.get("title") or obj.get("name") or obj.get("gameName")
            slug = obj.get("slug") or obj.get("identifier") or obj.get("code") or obj.get("id")
            if isinstance(title, str) and len(title) > 2 and slug:
                rtp_val = obj.get("rtp") or obj.get("theoreticalRtp") or obj.get("liveRtp") or obj.get("currentRtp")
                prov = obj.get("provider") or obj.get("vendor") or obj.get("studio") or ""
                if isinstance(prov, dict):
                    prov = prov.get("name") or prov.get("title") or ""
                origin = "/".join(base_url.split("/")[:3])
                href = f"{origin}/casino/?game={slug}" if not str(slug).startswith("http") else str(slug)
                out_list.append({"title": title.strip(), "href": href, "liveRtp": f"{rtp_val}%" if rtp_val else "—", "provider": str(prov)})
            else:
                for v in obj.values():
                    if isinstance(v, (dict, list)):
                        self._extract_games_from_json(v, base_url, out_list)

    async def _sniff_demo(self, context, game_url: str) -> dict:
        data = {"rtp": None, "provider": None, "rgs_host": None}
        gp = await context.new_page()
        patterns = [
            re.compile(r'"(?:theoretical_?)?rtp"\s*:\s*"?(\d{2}(?:\.\d{1,2})?)"?', re.I),
            re.compile(r'"rtp_value"\s*:\s*"?(\d{2}(?:\.\d{1,2})?)"?', re.I),
            re.compile(r'<rtp>(\d{2}(?:\.\d{1,2})?)</rtp>', re.I),
            re.compile(r'RTP\s*(?:is|of|:|=)\s*(\d{2}(?:\.\d{1,2})?)\s*%', re.I),
        ]
        async def on_resp(resp):
            try:
                u = resp.url.lower()
                if any(k in u for k in ["gs2c", "pragmatic", "3oaks", "booongo", "endorphina", "bgaming", "amusnet", "hacksaw", "playson", "rgs", "game"]):
                    host = resp.url.split("/")[2]
                    if "betking" not in host and not data["rgs_host"]:
                        data["rgs_host"] = host
                if not data["provider"]:
                    for k, v in [("pragmatic", "Pragmatic Play"), ("3oaks", "3 Oaks"), ("booongo", "3 Oaks"), ("endorphina", "Endorphina"), ("bgaming", "BGaming"), ("amusnet", "Amusnet"), ("egt", "Amusnet"), ("hacksaw", "Hacksaw"), ("netgame", "NetGame"), ("playson", "Playson")]:
                        if k in u:
                            data["provider"] = v
                            break
                if data["rtp"]:
                    return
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
            await asyncio.sleep(2.5)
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
        self.geometry("1120x720")
        self.engine = RTPScannerEngine(self.append_log, self.update_progress, self.insert_row)
        self._build_ui()

    def _build_ui(self):
        top = ctk.CTkFrame(self)
        top.pack(fill="x", padx=15, pady=(15, 10))
        ctk.CTkLabel(top, text="URL:", font=("Segoe UI", 13, "bold")).grid(row=0, column=0, padx=(10, 5), pady=12)
        self.url_entry = ctk.CTkEntry(top, width=320)
        self.url_entry.insert(0, "https://betking.com.ua")
        self.url_entry.grid(row=0, column=1, padx=5, pady=12)
        self.url_entry.bind("<Control-KeyPress>", self._on_ctrl_key)
        self.url_entry.bind("<Button-3>", lambda e: self.paste_url())
        ctk.CTkButton(top, text="📋 Вставить", width=85, command=self.paste_url).grid(row=0, column=2, padx=4)
        ctk.CTkLabel(top, text="Лимит:").grid(row=0, column=3, padx=(8, 4))
        self.limit_var = ctk.StringVar(value="15")
        ctk.CTkOptionMenu(top, values=["5", "15", "30", "50", "100"], variable=self.limit_var, width=70).grid(row=0, column=4, padx=4)
        self.deep_var = ctk.BooleanVar(value=True)
        ctk.CTkCheckBox(top, text="RGS Demo", variable=self.deep_var).grid(row=0, column=5, padx=8)
        self.show_browser_var = ctk.BooleanVar(value=False)
        ctk.CTkCheckBox(top, text="Окно браузера", variable=self.show_browser_var).grid(row=0, column=6, padx=8)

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
        self.append_log("Готов к работе. Нажмите «📋 Вставить» или правую кнопку мыши в поле URL.")

    def _on_ctrl_key(self, event):
        if event.keycode == 86:
            self.paste_url()
            return "break"
        elif event.keycode == 65:
            self.url_entry.select_range(0, "end")
            return "break"

    def paste_url(self):
        try:
            clip = self.clipboard_get().strip()
            if clip:
                self.url_entry.delete(0, "end")
                self.url_entry.insert(0, clip)
        except Exception:
            pass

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
        threading.Thread(
            target=lambda: (
                asyncio.run(self.engine.scan_site(url, int(self.limit_var.get()), self.deep_var.get(), self.show_browser_var.get())),
                self.after(0, self._done),
            ),
            daemon=True,
        ).start()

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
        
