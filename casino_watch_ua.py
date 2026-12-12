import asyncio
import csv
import re
import threading
from datetime import datetime
from tkinter import filedialog, messagebox, ttk
import customtkinter as ctk
from playwright.async_api import async_playwright

ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")


class RTPScannerEngine:
    """Движок перехвата теоретического и витринного RTP через Playwright."""

    def __init__(self, log_callback, progress_callback, row_callback):
        self.log = log_callback
        self.set_progress = progress_callback
        self.add_row = row_callback
        self.is_running = False
        self.results = []

    def stop(self):
        self.is_running = False
        self.log("⏹ Остановка сканирования по запросу пользователя...")

    async def scan_site(self, url: str, max_slots: int = 20, deep_demo_scan: bool = True):
        self.is_running = True
        self.results.clear()

        if not url.startswith("http"):
            url = "https://" + url.strip()

        self.log(f"🚀 Запуск движка Chromium для анализа: {url}")

        async with async_playwright() as p:
            browser = await p.chromium.launch(
                headless=True,
                args=[
                    "--disable-blink-features=AutomationControlled",
                    "--no-sandbox",
                    "--disable-dev-shm-usage",
                ],
            )
            context = await browser.new_context(
                viewport={"width": 1366, "height": 768},
                user_agent=(
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/131.0.0.0 Safari/537.36"
                ),
                locale="uk-UA",
            )
            page = await context.new_page()

            await page.add_init_script(
                "Object.defineProperty(navigator, 'webdriver', {get: () => undefined})"
            )

            try:
                self.log("🌐 Загрузка страницы и обход защиты...")
                await page.goto(url, wait_until="domcontentloaded", timeout=45000)
                await asyncio.sleep(4)

                for _ in range(3):
                    await page.mouse.wheel(0, 1200)
                    await asyncio.sleep(1)

                self.log("🔍 Поиск карточек слотов и витринных показателей RTP...")

                games_data = await page.evaluate("""() => {
                    const items = [];
                    const links = Array.from(document.querySelectorAll('a[href*="/game/"], a[href*="/slots/"], a[href*="/play/"]'));
                    const seen = new Set();

                    for (const a of links) {
                        const href = a.href;
                        if (!href || seen.has(href)) continue;
                        
                        const img = a.querySelector('img');
                        let title = img ? (img.alt || '').trim() : '';
                        const card = a.closest('div, article, li') || a;
                        const cardText = (card.innerText || '').trim();

                        if (!title) {
                            const lines = cardText.split('\\n').map(s => s.trim()).filter(Boolean);
                            title = lines.find(l => !l.includes('RTP') && l.length > 2) || 'Неизвестный слот';
                        }

                        const rtpMatch = cardText.match(/RTP\\s*[:\\-]?\\s*(\\d{1,3}(?:[.,]\\d{1,2})?)\\s*%/i);
                        const liveRtp = rtpMatch ? rtpMatch[1].replace(',', '.') + '%' : '—';

                        if (href.split('/').filter(Boolean).length >= 4) {
                            seen.add(href);
                            items.push({ title, href, liveRtp });
                        }
                    }
                    return items;
                }""")

                if not games_data:
                    self.log("⚠️ Прямые ссылки не найдены, пробуем поиск по изображениям игр...")
                    games_data = await page.evaluate("""() => {
                        const items = [];
                        const imgs = Array.from(document.querySelectorAll('img[src*="games"], img[alt]'));
                        for (const img of imgs) {
                            const alt = (img.alt || '').trim();
                            const parentLink = img.closest('a');
                            if (alt.length > 2 && parentLink && parentLink.href) {
                                const cardText = (parentLink.parentElement?.innerText || '');
                                const rtpMatch = cardText.match(/RTP\\s*[:\\-]?\\s*(\\d{1,3}(?:[.,]\\d{1,2})?)\\s*%/i);
                                items.push({
                                    title: alt,
                                    href: parentLink.href,
                                    liveRtp: rtpMatch ? rtpMatch[1] + '%' : '—'
                                });
                            }
                        }
                        return items;
                    }""")

                total_found = len(games_data)
                self.log(f"✅ Найдено слотов на витрине: {total_found}")

                if total_found == 0:
                    self.log("❌ Каталог слотов не обнаружен. Укажите прямую ссылку на раздел со слотами.")
                    await browser.close()
                    return

                target_games = games_data[:max_slots]
                total_to_process = len(target_games)

                for idx, game in enumerate(target_games, start=1):
                    if not self.is_running:
                        break

                    title = game["title"]
                    game_url = game["href"]
                    live_rtp = game["liveRtp"]
                    theo_rtp = "Не проверено"
                    provider = "Автоопределение"
                    status = "Только витрина"

                    self.log(f"[{idx}/{total_to_process}] Анализ: {title}...")

                    if deep_demo_scan:
                        detected = await self._sniff_demo_rtp(context, game_url)
                        if detected["rtp"]:
                            theo_rtp = f"{detected['rtp']}%"
                            val = float(detected["rtp"])
                            if val >= 96.0:
                                status = "✅ Высокий (Оригинал)"
                            elif val >= 94.0:
                                status = "⚠️ Средний пул"
                            else:
                                status = "🔻 Заниженный пул"
                        else:
                            theo_rtp = "Скрыт / Нет демо"
                            status = "ℹ️ Требуется вход"

                        if detected["provider"]:
                            provider = detected["provider"]

                    row_item = {
                        "name": title,
                        "provider": provider,
                        "live_rtp": live_rtp,
                        "theo_rtp": theo_rtp,
                        "status": status,
                        "url": game_url,
                    }
                    self.results.append(row_item)
                    self.add_row(row_item)
                    self.set_progress(idx / total_to_process)

                self.log(f"🏁 Сканирование завершено! Обработано слотов: {len(self.results)}")

            except Exception as e:
                self.log(f"❌ Ошибка при сканировании: {str(e)}")
            finally:
                await browser.close()
                self.is_running = False

    async def _sniff_demo_rtp(self, context, game_url: str) -> dict:
        found_data = {"rtp": None, "provider": None}
        game_page = await context.new_page()

        rtp_patterns = [
            re.compile(r'"(?:theoretical_?)?rtp"\s*:\s*"?(\d{2}(?:\.\d{1,2})?)"?', re.IGNORECASE),
            re.compile(r'"rtp_value"\s*:\s*"?(\d{2}(?:\.\d{1,2})?)"?', re.IGNORECASE),
            re.compile(r'<rtp>(\d{2}(?:\.\d{1,2})?)</rtp>', re.IGNORECASE),
            re.compile(r'RTP\s*(?:is|of|:|=)\s*(\d{2}(?:\.\d{1,2})?)\s*%', re.IGNORECASE),
        ]

        async def handle_response(response):
            if found_data["rtp"]:
                return
            try:
                url_lower = response.url.lower()
                if not found_data["provider"]:
                    if "pragmatic" in url_lower:
                        found_data["provider"] = "Pragmatic Play"
                    elif "3oaks" in url_lower or "booongo" in url_lower:
                        found_data["provider"] = "3 Oaks Gaming"
                    elif "endorphina" in url_lower:
                        found_data["provider"] = "Endorphina"
                    elif "bgaming" in url_lower:
                        found_data["provider"] = "BGaming"
                    elif "amusnet" in url_lower or "egt" in url_lower:
                        found_data["provider"] = "Amusnet"
                    elif "hacksaw" in url_lower:
                        found_data["provider"] = "Hacksaw Gaming"
                    elif "netgame" in url_lower:
                        found_data["provider"] = "NetGame"
                    elif "playson" in url_lower:
                        found_data["provider"] = "Playson"

                content_type = response.headers.get("content-type", "")
                if any(t in content_type for t in ["json", "text", "xml", "javascript"]):
                    if any(k in url_lower for k in ["init", "config", "game", "settings", "rules", "info", "paytable", "help", "launch"]):
                        body = await response.text()
                        for pat in rtp_patterns:
                            match = pat.search(body)
                            if match:
                                val = float(match.group(1))
                                if 80.0 <= val <= 99.5:


   
       
