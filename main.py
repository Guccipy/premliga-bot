"""Premliga UZ yangiliklar roboti.

Ish tartibi (har safar ishga tushganda):
  1. Har bir saytning yangiliklar ro'yxatini ochadi.
  2. Hali joylanmagan yangi maqolalarni topadi.
  3. Maqolani o'qiydi: sarlavha, matn, rasm.
  4. Gemini orqali o'zbekchaga tarjima qiladi (va boshqa saytdan allaqachon joylangan
     bir xil yangilik emasligini tekshiradi).
  5. Rasm + matnni Telegram kanalga yuboradi.
  6. Nimani joylaganini state.json fayliga yozib qo'yadi.

Kerakli muhit o'zgaruvchilari (GitHub Secrets):
  TELEGRAM_BOT_TOKEN  - BotFather bergan token
  TELEGRAM_CHANNEL    - kanal nomi, masalan @premliga_uz
  GEMINI_API_KEY      - Google AI Studio kaliti

Ixtiyoriy:
  GEMINI_MODEL        - default: gemini-3.8-flash (ishlamasa, robot mavjud modelni o'zi topadi)
  MAX_PER_SOURCE      - bir marta ishga tushganda har bir saytdan nechta post (default 3)
  CHANNEL_SIGNATURE   - post oxiridagi imzo (default: TELEGRAM_CHANNEL qiymati)
  DRY_RUN=1           - Telegramga yubormaydi, faqat ekranga chiqaradi
  NO_TRANSLATE=1      - Gemini'ni chaqirmaydi (sinov uchun)
"""

import html
import io
import json
import os
import re
import sys
import time
from pathlib import Path
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup
from PIL import Image

from sources import SOURCES

STATE_FILE = Path(__file__).parent / "state.json"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0 Safari/537.36",
    "Accept-Language": "ru-RU,ru;q=0.9,en;q=0.8",
}
CAPTION_LIMIT = 1024  # Telegram rasm ostidagi matn chegarasi
KEEP_IDS = 300
KEEP_TITLES = 40

DRY_RUN = os.getenv("DRY_RUN") == "1"
NO_TRANSLATE = os.getenv("NO_TRANSLATE") == "1"
MAX_PER_SOURCE = int(os.getenv("MAX_PER_SOURCE", "3"))
RUN_BUDGET = int(os.getenv("RUN_BUDGET", "240"))  # bir ish ko'pi bilan necha soniya davom etadi
START = time.monotonic()


class TranslatorUnavailable(Exception):
    """Gemini ishlamayapti (limit tugagan yoki kalit xato) - bu safar to'xtaymiz."""


class TelegramError(Exception):
    """Telegram postni qabul qilmadi - Gemini limitini bekorga sarflamaslik uchun to'xtaymiz."""


# ---------------------------------------------------------------- holat (xotira)

def load_state():
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    return {"seen": {}, "recent_titles": []}


def save_state(state):
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def mark_seen(state, key, article_id):
    ids = state["seen"].setdefault(key, [])
    if article_id not in ids:
        ids.append(article_id)
    state["seen"][key] = ids[-KEEP_IDS:]


# ---------------------------------------------------------------- saytlarni o'qish

class SiteUnreachable(Exception):
    """Sayt javob bermayapti - bu safar shu saytni tashlab o'tamiz."""


def time_left():
    return RUN_BUDGET - (time.monotonic() - START)


def fetch(url, attempts=2):
    """Sahifani yuklaydi; sayt sekin javob bersa, bir marta qayta urinadi."""
    for attempt in range(1, attempts + 1):
        try:
            r = requests.get(url, headers=HEADERS, timeout=(10, 25))
            r.raise_for_status()
            return r
        except (requests.ConnectionError, requests.Timeout) as e:
            if attempt == attempts or time_left() < 60:
                raise SiteUnreachable(f"{type(e).__name__}: {url[:70]}") from e
            print(f"  {url[:60]}... javob bermadi ({type(e).__name__}), qayta urinilmoqda")
            time.sleep(5)


def list_articles(source):
    """Ro'yxat sahifasidagi maqolalar: [(id, url), ...] eng yangisi birinchi."""
    soup = BeautifulSoup(fetch(source["list_url"]).content, "lxml")
    area = soup.select_one(source["list_selector"]) if source["list_selector"] else soup
    if area is None:
        area = soup
    pattern = re.compile(source["link_regex"])
    found = {}
    for a in area.find_all("a", href=True):
        url = urljoin(source["list_url"], a["href"].split("#")[0].split("?")[0])
        m = pattern.search(url)
        if m:
            found[int(m.group(1))] = url
    return sorted(found.items(), reverse=True)[:20]


def meta(soup, prop):
    tag = soup.find("meta", property=prop) or soup.find("meta", attrs={"name": prop})
    return (tag.get("content") or "").strip() if tag else ""


def parse_article(source, url):
    soup = BeautifulSoup(fetch(url).content, "lxml")
    h1 = soup.find("h1")
    title = meta(soup, "og:title") or (h1.get_text(" ", strip=True) if h1 else "")
    image = meta(soup, "og:image")
    if image:
        image = urljoin(url, image)

    body = ""
    block = soup.select_one(source["body_selector"])
    if block:
        for junk in block.select("script, style, figure, figcaption, iframe"):
            junk.decompose()
        parts = [p.get_text(" ", strip=True) for p in block.find_all(["p", "li", "blockquote"])]
        body = "\n".join(p for p in parts if p) or block.get_text("\n", strip=True)
    if not body:
        body = meta(soup, "og:description")
    return {"title": title, "body": body[:5000], "image": image, "url": url}


# ---------------------------------------------------------------- tarjima (Gemini)

PROMPT = """You are the editor of "Premliga UZ", an Uzbek Telegram channel about the English Premier League.

Rewrite the news article below in UZBEK (Latin script, modern literary Uzbek as used in Uzbek sports media).
Rules:
- Do not translate word-for-word: retell it in your own words, clearly and engagingly, keeping every fact, number, score and quote accurate.
- Use the common Uzbek spellings of clubs and players (e.g. "Manchester Yunayted", "Arsenal", "Chelsi", "Liverpul", "Manchester Siti", "Tottenxem").
- "title": one short headline, starting with ONE fitting emoji.
- "body": 2-4 short paragraphs, maximum 650 characters in total. No hashtags, no links, no source mention.
- "duplicate": true ONLY if this article reports the same event as one of the already-published headlines listed below; otherwise false.

Already-published headlines (most recent last):
{recent}

Article title: {title}

Article text:
{body}

Answer with JSON only: {{"duplicate": false, "title": "...", "body": "..."}}"""


def translate(article, recent_titles):
    from google import genai
    from google.genai import types

    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise TranslatorUnavailable("GEMINI_API_KEY berilmagan")
    client = genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=60_000))
    prompt = PROMPT.format(
        recent="\n".join(f"- {t}" for t in recent_titles) or "(none)",
        title=article["title"],
        body=article["body"],
    )
    global _working_model
    models = [_working_model, os.getenv("GEMINI_MODEL"), DEFAULT_MODEL]
    models = [m for m in dict.fromkeys(models) if m]
    last_error = None
    tried = set()
    while models:
        model = models.pop(0)
        tried.add(model)
        for attempt in range(2):
            try:
                resp = client.models.generate_content(
                    model=model,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json", temperature=0.5
                    ),
                )
                data = json.loads(resp.text)
                if not data.get("title") or not data.get("body"):
                    raise ValueError(f"Bo'sh javob: {resp.text[:200]}")
                _working_model = model
                return data
            except Exception as e:  # noqa: BLE001 - keyingi urinish yoki modelga o'tamiz
                last_error = e
                print(f"  Gemini xatosi ({model}, {attempt + 1}-urinish): {e}")
                if "404" in str(e) or "NOT_FOUND" in str(e):
                    break  # bu model yo'q - qayta urinishning foydasi yo'q
                time.sleep(20 if "429" in str(e) else 3)
        if not models and _working_model is None:
            # Hech biri ishlamadi: Google'dan mavjud modellar ro'yxatini so'raymiz
            models = [m for m in discover_flash_models(client) if m not in tried][:3]
            if models:
                print(f"  Mavjud modellar sinab ko'riladi: {models}")
    raise TranslatorUnavailable(str(last_error))


DEFAULT_MODEL = "gemini-3.8-flash"
_working_model = None


def discover_flash_models(client):
    """Kalit uchun ochiq bo'lgan 'flash' modellar, eng yangisi birinchi."""
    names = []
    try:
        for m in client.models.list():
            name = (m.name or "").removeprefix("models/")
            actions = getattr(m, "supported_actions", None) or []
            if "flash" not in name or (actions and "generateContent" not in actions):
                continue
            if any(bad in name for bad in ("image", "tts", "audio", "live", "embedding", "thinking")):
                continue
            names.append(name)
    except Exception as e:  # noqa: BLE001
        print(f"  Modellar ro'yxatini olib bo'lmadi: {e}")

    def rank(name):
        version = [int(x) for x in re.findall(r"\d+", name.split("-flash")[0])] or [0]
        stable = "preview" not in name and "exp" not in name
        return (stable, version, "lite" not in name)

    return sorted(names, key=rank, reverse=True)


# ---------------------------------------------------------------- Telegram

def build_caption(title, body, source_name):
    signature = os.getenv("CHANNEL_SIGNATURE") or os.getenv("TELEGRAM_CHANNEL", "")
    head = f"<b>{html.escape(title)}</b>\n\n"
    tail = f"\n\n📰 Manba: {html.escape(source_name)}"
    if signature:
        tail += f"\n👉 {html.escape(signature)}"
    room = CAPTION_LIMIT - len(head) - len(tail)
    body = body.strip()
    if len(body) > room:
        body = body[: room - 1].rsplit(" ", 1)[0] + "…"
    return head + html.escape(body) + tail


def download_image(url):
    """Rasmni yuklab olib, Telegram tushunadigan JPEG holiga keltiradi."""
    data = fetch(url).content
    img = Image.open(io.BytesIO(data))
    if img.mode != "RGB":
        img = img.convert("RGB")
    out = io.BytesIO()
    img.save(out, "JPEG", quality=90)
    return out.getvalue()


def telegram(method, **kwargs):
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    try:
        r = requests.post(f"https://api.telegram.org/bot{token}/{method}", timeout=60, **kwargs)
        result = r.json()
    except Exception as e:  # noqa: BLE001
        raise TelegramError(f"Telegram'ga ulanib bo'lmadi: {type(e).__name__}") from None
    if not result.get("ok"):
        raise TelegramError(f"Telegram xatosi: {result}")
    return result


def post(caption, image_url):
    if DRY_RUN:
        print("  [DRY_RUN] rasm:", image_url)
        print("  " + caption.replace("\n", "\n  "))
        return
    chat_id = os.environ["TELEGRAM_CHANNEL"]
    if image_url:
        try:
            photo = download_image(image_url)
            telegram(
                "sendPhoto",
                data={"chat_id": chat_id, "caption": caption, "parse_mode": "HTML"},
                files={"photo": ("photo.jpg", photo, "image/jpeg")},
            )
            return
        except TelegramError as e:
            if "chat not found" in str(e) or "Unauthorized" in str(e) or "rights" in str(e) \
                    or "kicked" in str(e) or "not a member" in str(e):
                raise  # bot/kanal muammosi - matn bilan ham o'tmaydi
            print(f"  Rasm bilan yuborilmadi ({e}), faqat matn yuboriladi")
        except Exception as e:  # noqa: BLE001 - rasm bo'lmasa matnni yuboramiz
            print(f"  Rasm bilan yuborilmadi ({e}), faqat matn yuboriladi")
    telegram("sendMessage", data={"chat_id": chat_id, "text": caption, "parse_mode": "HTML"})


# ---------------------------------------------------------------- asosiy ish

def process_source(source, state):
    key = source["key"]
    articles = list_articles(source)
    print(f"{source['name']}: ro'yxatda {len(articles)} ta maqola")
    if not articles:
        return

    if key not in state["seen"]:
        # Birinchi marta: eskilarini "ko'rilgan" deb belgilaymiz, faqat eng yangisini joylaymiz
        for article_id, _ in articles[1:]:
            mark_seen(state, key, article_id)
        save_state(state)

    seen = set(state["seen"].get(key, []))
    new = [(i, u) for i, u in articles if i not in seen]
    new = sorted(new)[-MAX_PER_SOURCE:]  # eng yangi N tasi, eskirog'idan boshlab
    if not new:
        print("  Yangi maqola yo'q")
        return

    for article_id, url in new:
        if time_left() < 45:
            print("  Vaqt tugadi, qolgani keyingi safar")
            return
        print(f"  -> {url}")
        try:
            article = parse_article(source, url)
        except SiteUnreachable:
            raise  # sayt javob bermayapti - maqolani "ko'rilgan" demaymiz, keyin qayta uriniladi
        except Exception as e:  # noqa: BLE001
            print(f"  Maqolani o'qib bo'lmadi: {e}")
            mark_seen(state, key, article_id)
            save_state(state)
            continue

        if NO_TRANSLATE:
            result = {"duplicate": False, "title": article["title"], "body": article["body"][:600]}
        else:
            result = translate(article, state["recent_titles"])

        if result.get("duplicate"):
            print(f"  Takroriy yangilik, o'tkazib yuborildi: {result['title']}")
        else:
            post(build_caption(result["title"], result["body"], source["name"]), article["image"])
            state["recent_titles"] = (state["recent_titles"] + [result["title"]])[-KEEP_TITLES:]
            print(f"  Joylandi: {result['title']}")
            time.sleep(3)

        mark_seen(state, key, article_id)
        save_state(state)


def main():
    state = load_state()
    failures = 0
    for source in SOURCES:
        if time_left() < 45:
            print(f"Vaqt tugadi, {source['name']} keyingi safar tekshiriladi")
            break
        try:
            process_source(source, state)
        except SiteUnreachable as e:
            print(f"{source['name']}: javob bermadi, bu safar o'tkazib yuborildi ({e})")
            failures += 1
        except TranslatorUnavailable as e:
            print(f"Gemini ishlamayapti, keyingi safar davom etamiz: {e}")
            failures += 1
            break
        except TelegramError as e:
            print(f"!!! TELEGRAM POSTNI QABUL QILMADI: {e}")
            print("!!! Tekshiring: bot kanalda adminmi, TELEGRAM_BOT_TOKEN va TELEGRAM_CHANNEL to'g'rimi")
            save_state(state)
            sys.exit(1)
        except Exception as e:  # noqa: BLE001 - bitta sayt buzilsa, qolganlari ishlayversin
            print(f"{source['name']}: xato - {e}")
            failures += 1
    save_state(state)
    if failures == len(SOURCES):
        sys.exit(1)


if __name__ == "__main__":
    main()
