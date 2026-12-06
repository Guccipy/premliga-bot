"""Premliga UZ yangiliklar roboti.

Ish tartibi (har 5 daqiqada ishga tushadi):
  1. NAVBATDA tayyor post bo'lsa - bittasini Telegram kanalga joylaydi.
  2. Navbat tugay deb qolganda va Gemini'ni chaqirish vaqti kelganda (har 75 daqiqada,
     yangilik ko'p to'planib qolsa har 40 daqiqada):
       - saytlardan yangi maqolalarni ESKISIDAN boshlab yig'adi (sarlavha, matn, rasm),
         8 ta joyni saytlar orasida teng bo'ladi;
       - hammasini BITTA so'rovda Gemini'ga yuboradi: o'zbekchaga qayta yozadi va
         takroriy yangiliklarni ajratadi;
       - tayyor postlarni navbatga qo'yadi.
  3. Hammasini state.json fayliga yozib qo'yadi.

Takrorlanishga qarshi ikki qavat himoya:
  - Gemini'dan oldin: yangi maqola sarlavhasi oxirgi 150 ta asl sarlavha bilan solishtiriladi,
    asosiy so'zlarning ko'pi bir xil bo'lsa, maqola tashlanadi (Gemini limiti ham tejaladi);
  - Gemini: oxirgi 80 ta joylangan sarlavhani ko'rib, mazmuni bir xil yangilikni belgilaydi.

Kunlik ro'yxat (Toshkent vaqti bilan): 23:52 dan keyin tarjima ham, oddiy post ham chiqmaydi.
23:52-23:59 oralig'ida rasm ostida kun davomidagi hamma postlar ro'yxati joylanadi (har rasmda
15 tadan, raqamlash davom etadi: 1-15, 16-30, ...), har bir qisqa sarlavha o'sha postga havola bo'ladi. Navbatda qolgan postlar yarim tundan keyin chiqadi.
Rasm: papkada digest.jpg bo'lsa o'sha, bo'lmasa robot sanali rasmni o'zi yasaydi.

Nega shunday: Gemini bepul tarifida bir modelga kuniga atigi ~20 ta so'rov beriladi.
Bitta so'rovda 8 tagacha yangilik tarjima qilinsa, kuniga ~150 ta post sig'adi,
navbat esa postlarni kanalga tekis (har 5 daqiqada bittadan) chiqaradi.

Kerakli muhit o'zgaruvchilari (GitHub Secrets):
  TELEGRAM_BOT_TOKEN  - BotFather bergan token
  TELEGRAM_CHANNEL    - kanal nomi, masalan @premliga_uz
  GEMINI_API_KEY      - Google AI Studio kaliti

Ixtiyoriy:
  GEMINI_MODEL          - default: gemini-3.8-flash (ishlamasa, robot boshqa modelni o'zi topadi)
  GEMINI_INTERVAL_MIN   - Gemini'ni necha daqiqada bir chaqirish (default 75)
  MAX_BATCH             - bitta so'rovdagi eng ko'p yangilik soni (default 8)
  BACKLOG_INTERVAL_MIN  - saytlarda yangilik ko'p to'planib qolsa, keyingi chaqiruvgacha daqiqa (default 40)
  MAX_WAITING           - har bir saytda kutib turadigan eng ko'p maqola, eskilari tashlanadi (default 8)
  POSTS_PER_RUN         - har ishga tushishda navbatdan nechta post joylanadi (default 1)
  CHANNEL_SIGNATURE     - post oxiridagi imzo (default: TELEGRAM_CHANNEL qiymati)
  DRY_RUN=1             - Telegramga yubormaydi, faqat ekranga chiqaradi
  NO_TRANSLATE=1        - Gemini'ni chaqirmaydi (sinov uchun)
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
KEEP_TITLES = 80
KEEP_ORIGINALS = 150  # takrorni aniqlash uchun saqlanadigan asl (ruscha) sarlavhalar
MAX_QUEUE = 30
TASHKENT = 5 * 3600  # Toshkent vaqti = UTC+5
DIGEST_FROM = 23 * 60 + 52  # 23:52 dan keyin tarjima yo'q, kunlik ro'yxat chiqadi
DIGEST_GRACE = 30  # 23:52-23:59 o'tkazib yuborilsa, ro'yxat 00:30 gacha chiqariladi
DIGEST_PER_POST = 15  # bitta rasm ostidagi yangiliklar soni
SHORT_MAX = 55  # ro'yxatdagi qisqa sarlavhaning eng ko'p uzunligi (15 tasi 1024 belgiga sig'adi)

DRY_RUN = os.getenv("DRY_RUN") == "1"
NO_TRANSLATE = os.getenv("NO_TRANSLATE") == "1"
GEMINI_INTERVAL = int(os.getenv("GEMINI_INTERVAL_MIN", "75")) * 60
MAX_BATCH = int(os.getenv("MAX_BATCH", "8"))
BACKLOG_INTERVAL = int(os.getenv("BACKLOG_INTERVAL_MIN", "40")) * 60
MAX_WAITING = int(os.getenv("MAX_WAITING", "8"))  # har bir saytda kutib turadigan eng ko'p maqola
POSTS_PER_RUN = int(os.getenv("POSTS_PER_RUN", "1"))
RUN_BUDGET = int(os.getenv("RUN_BUDGET", "240"))  # bir ish ko'pi bilan necha soniya davom etadi
START = time.monotonic()

DEFAULT_MODEL = "gemini-3.8-flash"


class TranslatorUnavailable(Exception):
    """Gemini ishlamayapti (limit tugagan yoki kalit xato)."""

    def __init__(self, message, quota=False):
        super().__init__(message)
        self.quota = quota


class TelegramError(Exception):
    """Telegram postni qabul qilmadi."""


class SiteUnreachable(Exception):
    """Sayt javob bermayapti - bu safar shu saytni tashlab o'tamiz."""


def time_left():
    return RUN_BUDGET - (time.monotonic() - START)


# ---------------------------------------------------------------- holat (xotira)

def load_state():
    state = {}
    if STATE_FILE.exists():
        state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    state.setdefault("seen", {})
    state.setdefault("recent_titles", [])
    state.setdefault("queue", [])
    state.setdefault("gemini_next", 0)
    state.setdefault("recent_originals", [])
    state.setdefault("daily", {})  # {"2026-12-06": [{"short", "link"}, ...]}
    state.setdefault("digest_sent", "")
    return state


def save_state(state):
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def mark_seen(state, key, article_id):
    ids = state["seen"].setdefault(key, [])
    if article_id not in ids:
        ids.append(article_id)
    state["seen"][key] = ids[-KEEP_IDS:]


# ---------------------------------------------------------------- takrorni aniqlash

# Ko'p sarlavhada uchraydigan, ma'no bermaydigan so'zlar (5 harfgacha qisqartirilgan holda)
_STOP_STEMS = {
    "котор", "после", "также", "будет", "может", "этого", "более", "очень", "своей", "свое",
    "заяви", "сообщ", "счита", "назва", "расск", "говор", "ответ", "проти", "перед", "время",
    "матч", "матча", "матче", "игры", "игре", "клуб", "клуба", "клубе", "команд", "сезон",
    "сезона", "тренер", "главн", "англи", "премь", "лиги", "лига", "футбо", "with", "after",
    "from", "that", "this", "have", "will", "says", "said", "over",
}


def title_stems(text):
    """Sarlavhaning asosiy so'zlari (kelishik qo'shimchalari farq qilmasligi uchun 5 harfgacha)."""
    words = re.findall(r"[a-zа-я0-9]+", (text or "").lower().replace("ё", "е"))
    stems = {w[:5] for w in words if len(w) >= 4}
    return stems - _STOP_STEMS


def same_story(a, b):
    """Ikki sarlavha bitta yangilik haqidami: asosiy so'zlarning ko'pchiligi bir xil."""
    common = a & b
    return len(common) >= 3 and len(common) >= 0.6 * min(len(a), len(b))


def find_local_duplicate(title, recent_originals):
    stems = title_stems(title)
    for other in reversed(recent_originals):
        if same_story(stems, title_stems(other)):
            return other
    return None


def remember_original(state, title):
    state["recent_originals"] = (state["recent_originals"] + [title])[-KEEP_ORIGINALS:]


# ---------------------------------------------------------------- saytlarni o'qish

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
    return {"title": title, "body": body[:2500], "image": image, "url": url}


# "19:30 мск", "(22:00 МСК)", "19:30–21:00 по московскому времени", "в 18.00 по Москве" ...
_TIME = r"\d{1,2}[:.]\d{2}"
_MSK_AFTER = re.compile(
    rf"((?:{_TIME}\s*(?:[-–—,/]|и)\s*)*{_TIME})(\s*(?:по\s+)?"
    rf"(?:мск|московскому\s+времени|москве|moscow\s+time|msk)\b)",
    re.IGNORECASE,
)
_MSK_BEFORE = re.compile(
    rf"(по\s+(?:московскому\s+времени|москве|мск))(\s*(?:в|с|—|–|-)?\s*)({_TIME})",
    re.IGNORECASE,
)


def _shift(match_time, hours=2):
    """'23:30' -> ('01:30', True)  - True: keyingi kunga o'tdi."""
    h, m = re.split(r"[:.]", match_time)
    total = int(h) + hours
    return f"{total % 24:02d}:{m}", total >= 24


def moscow_to_tashkent(text):
    """Matndagi Moskva vaqtini (UTC+3) Toshkent vaqtiga (UTC+5) o'giradi."""
    if not text:
        return text

    def after(m):
        next_day = False

        def one(t):
            nonlocal next_day
            new, nd = _shift(t.group(0))
            next_day = next_day or nd
            return new

        times = re.sub(_TIME, one, m.group(1))
        return f"{times} по ташкентскому времени" + (", следующего дня" if next_day else "")

    def before(m):
        new, nd = _shift(m.group(3))
        return f"по ташкентскому времени{m.group(2) or ' '}{new}" + (", следующего дня" if nd else "")

    text = _MSK_AFTER.sub(after, text)
    return _MSK_BEFORE.sub(before, text)


def unseen_articles(source, state):
    """Saytdagi hali olinmagan maqolalar: [(id, url), ...] ESKISI birinchi.

    Eskisi birinchi bo'lishi muhim: aks holda yangi maqolalar doim oldinga o'tib,
    eskiroqlari hech qachon navbatga kelmay, ro'yxatdan tushib yo'qolib ketadi.
    """
    key = source["key"]
    articles = list_articles(source)
    if key not in state["seen"]:
        # Birinchi marta: eskilarini "ko'rilgan" deb belgilaymiz, faqat eng yangisini olamiz
        for article_id, _ in articles[1:]:
            mark_seen(state, key, article_id)
    seen = set(state["seen"].get(key, []))
    new = sorted((i, u) for i, u in articles if i not in seen)
    print(f"{source['name']}: ro'yxatda {len(articles)} ta maqola, yangisi {len(new)} ta")
    if len(new) > MAX_WAITING:
        # Juda ko'p to'planib qolgan bo'lsa, eng eskilari eskirgan - ularni tashlaymiz
        for article_id, _ in new[:-MAX_WAITING]:
            mark_seen(state, key, article_id)
        print(f"  {len(new) - MAX_WAITING} ta eski maqola tashlab yuborildi (eskirib qolgan)")
        new = new[-MAX_WAITING:]
    return new


def share_slots(counts, total):
    """Joylarni saytlar orasida navbatma-navbat bo'ladi: [5, 1, 4], 8 -> [4, 1, 3]."""
    slots = [0] * len(counts)
    while total > 0 and any(s < c for s, c in zip(slots, counts)):
        for i, c in enumerate(counts):
            if total > 0 and slots[i] < c:
                slots[i] += 1
                total -= 1
    return slots


def read_articles(source, state, new):
    """Tanlangan maqolalarni o'qiydi: [(key, id, article), ...]."""
    key = source["key"]
    result = []
    for article_id, url in new:
        if time_left() < 60:
            break
        print(f"  -> {url}")
        try:
            article = parse_article(source, url)
        except SiteUnreachable:
            print("  Sayt javob bermadi, qolgani keyingi safar")
            break
        except Exception as e:  # noqa: BLE001
            print(f"  Maqolani o'qib bo'lmadi: {e}")
            mark_seen(state, key, article_id)
            continue
        article["title"] = moscow_to_tashkent(article["title"])
        article["body"] = moscow_to_tashkent(article["body"])
        article["source_name"] = source["name"]
        result.append((key, article_id, article))
    return result


# ---------------------------------------------------------------- tarjima (Gemini)

PROMPT = """You are the editor of "Premliga UZ", an Uzbek Telegram channel about the English Premier League.

Below are {count} news articles (in Russian or English). For EACH article, write a Telegram post in UZBEK
(Latin script, modern literary Uzbek as used in Uzbek sports media).
ACCURACY IS THE MOST IMPORTANT RULE. A post that changes the meaning is worse than no post.
Rules:
- "title": translate the ORIGINAL title faithfully - the same meaning, the same facts, the same people, nothing added.
  Start it with ONE fitting emoji. Keep negations exactly: "не", "нет", "ни", "без", "отказался", "not", "no", "won't"
  must stay negative in Uzbek ("emas", "-ma-", "yo'q", "rad etdi"...). Example: «Челси» не собирается продавать
  Эстевао -> «Chelsi» Estevaoni sotmoqchi emas (NOT "sotmoqda").
- "body": retell the article text in your own words, clearly and engagingly, 2-4 short paragraphs, maximum 650 characters.
  Keep every fact, number, score, name and quote accurate; never add facts that are not in the text.
  No hashtags, no links, no source mention.
- Before answering, re-read each title and body against the original and make sure they say the same thing
  and do not contradict each other.
- Use the common Uzbek spellings of clubs and players (e.g. "Manchester Yunayted", "Arsenal", "Chelsi", "Liverpul", "Manchester Siti", "Tottenxem").
- TIME ZONES: readers live in Tashkent (UTC+5). Every clock time in the post must be Tashkent time, written as
  "Toshkent vaqti bilan HH:MM". Times already marked "по ташкентскому времени" are correct - keep them as they are
  ("следующего дня" means the next day - say so, e.g. "ertasi kuni"). Convert any other time: Moscow time (MSK, UTC+3)
  -> add 2 hours; UK time (GMT in winter: add 5 hours; BST in summer: add 4 hours); CET (Central Europe):
  add 4 hours in winter, 3 in summer. These sources are Russian media: a clock time of a match or event with NO
  time zone (e.g. "матч начнётся в 20:00") is Moscow time - add 2 hours. Match minutes (45:00) and scores (2:1)
  are not clock times - leave them. Never mention Moscow or London time.
- "short": a very short version of the title for a daily news list: 3-7 words, at most 55 characters, no emoji,
  the same meaning (keep negations). Example: "Pochettino MYu muxlislariga va'da berdi".
- DUPLICATES - the channel must never publish the same story twice. Different sites write the same news with
  different wording, different quotes, extra details or another angle - that is STILL the same story.
  An article is a duplicate when its main subject (the same person or club) AND its core news are the same as in
  one of the already-published headlines below, OR as in an EARLIER article in this same list. Examples of the
  same story: two reports of the same statement, interview or press conference; the same transfer rumour or
  interest; the same injury; the same match result or the same player's performance in that match; the same
  official decision and reports about its content. NOT a duplicate: a genuinely new development (a rumour becomes
  an official signing, a new goal in a live match, a different person's reaction).
  "duplicate_of": copy the headline (or the id of the earlier article) it repeats, or "" if none.
  "duplicate": true if "duplicate_of" is not empty. When in doubt, mark it as a duplicate.

Already-published headlines (most recent last):
{recent}

Articles:
{articles}

Answer with JSON only, one item per article, in the same order, keeping each "id":
{{"items": [{{"id": "...", "duplicate_of": "", "duplicate": false, "title": "...", "short": "...", "body": "..."}}]}}"""

_working_model = None


def discover_flash_models(client):
    """Kalit uchun ochiq bo'lgan 'flash' modellar, barqaror va eng yangisi birinchi."""
    names = []
    try:
        for m in client.models.list():
            name = (m.name or "").removeprefix("models/")
            actions = getattr(m, "supported_actions", None) or []
            if "flash" not in name or (actions and "generateContent" not in actions):
                continue
            # "lite" modellar o'zbek tilida zaif - noto'g'ri post chiqargandan ko'ra kutgan yaxshi
            if any(bad in name for bad in ("lite", "image", "tts", "audio", "live", "embedding", "thinking")):
                continue
            names.append(name)
    except Exception as e:  # noqa: BLE001
        print(f"  Modellar ro'yxatini olib bo'lmadi: {e}")

    def rank(name):
        version = [int(x) for x in re.findall(r"\d+", name.split("-flash")[0])] or [0]
        stable = "preview" not in name and "exp" not in name
        return (stable, version, "lite" not in name)

    return sorted(names, key=rank, reverse=True)


def translate_batch(batch, recent_titles):
    """batch: [(key, id, article)] -> {"key:id": {"duplicate", "title", "body"}}"""
    global _working_model
    from google import genai
    from google.genai import types

    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise TranslatorUnavailable("GEMINI_API_KEY berilmagan")
    client = genai.Client(api_key=api_key, http_options=types.HttpOptions(timeout=120_000))

    articles_text = "\n\n".join(
        f"=== id: {key}:{aid}\nTitle: {a['title']}\nText:\n{a['body']}" for key, aid, a in batch
    )
    prompt = PROMPT.format(
        count=len(batch),
        recent="\n".join(f"- {t}" for t in recent_titles[-KEEP_TITLES:]) or "(none)",
        articles=articles_text,
    )

    models = [m for m in dict.fromkeys([_working_model, os.getenv("GEMINI_MODEL"), DEFAULT_MODEL]) if m]
    # all_quota: hamma ishlaydigan modellarning limiti tugaganmi ("404 - model yo'q" hisobga kirmaydi)
    tried, last_error, all_quota, discovered = set(), None, True, False
    while models:
        model = models.pop(0)
        tried.add(model)
        for attempt in range(2):
            try:
                resp = client.models.generate_content(
                    model=model,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        response_mime_type="application/json", temperature=0.2
                    ),
                )
                items = json.loads(resp.text)["items"]
                result = {str(it["id"]): it for it in items if it.get("id")}
                if not result:
                    raise ValueError(f"Bo'sh javob: {resp.text[:200]}")
                _working_model = model
                print(f"  Gemini ({model}): {len(result)} ta yangilik tayyor")
                return result
            except Exception as e:  # noqa: BLE001 - keyingi urinish yoki modelga o'tamiz
                text = str(e)
                print(f"  Gemini xatosi ({model}, {attempt + 1}-urinish): {text[:300]}")
                quota = "429" in text or "RESOURCE_EXHAUSTED" in text
                missing = "404" in text or "NOT_FOUND" in text
                if not missing:
                    last_error = f"{model}: {text}"
                    all_quota = all_quota and quota
                elif last_error is None:
                    last_error = f"{model}: {text}"
                if quota or missing:
                    break  # bu modelning limiti tugagan yoki u yo'q - keyingi modelga
                time.sleep(5)
        if not models and not discovered:
            discovered = True
            models = [m for m in discover_flash_models(client) if m not in tried][:4]
            if models:
                print(f"  Boshqa modellar sinab ko'riladi: {models}")
    raise TranslatorUnavailable(str(last_error)[:300], quota=all_quota)


# ---------------------------------------------------------------- Telegram

def build_caption(title, body):
    signature = os.getenv("CHANNEL_SIGNATURE") or os.getenv("TELEGRAM_CHANNEL", "")
    head = f"<b>{html.escape(title)}</b>\n\n"
    tail = f"\n\n👉 {html.escape(signature)}" if signature else ""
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


FATAL_TELEGRAM = ("chat not found", "Unauthorized", "rights", "kicked", "not a member")


def post(caption, image_url=None, photo=None):
    """Postni joylaydi va uning raqamini (message_id) qaytaradi."""
    if DRY_RUN:
        print("  [DRY_RUN] rasm:", image_url or ("(yasalgan rasm)" if photo else None))
        print("  " + caption.replace("\n", "\n  "))
        return None
    chat_id = os.environ["TELEGRAM_CHANNEL"]
    if image_url or photo:
        try:
            if photo is None:
                photo = download_image(image_url)
            result = telegram(
                "sendPhoto",
                data={"chat_id": chat_id, "caption": caption, "parse_mode": "HTML"},
                files={"photo": ("photo.jpg", photo, "image/jpeg")},
            )
            return result["result"]["message_id"]
        except TelegramError as e:
            if any(word in str(e) for word in FATAL_TELEGRAM):
                raise  # bot/kanal muammosi - matn bilan ham o'tmaydi
            print(f"  Rasm bilan yuborilmadi ({e}), faqat matn yuboriladi")
        except Exception as e:  # noqa: BLE001 - rasm bo'lmasa matnni yuboramiz
            print(f"  Rasm bilan yuborilmadi ({e}), faqat matn yuboriladi")
    result = telegram(
        "sendMessage",
        data={"chat_id": chat_id, "text": caption, "parse_mode": "HTML",
              "link_preview_options": json.dumps({"is_disabled": True})},
    )
    return result["result"]["message_id"]


# ---------------------------------------------------------------- kunlik ro'yxat (23:52-23:59)

def tashkent_now():
    return time.gmtime(time.time() + TASHKENT)


def tashkent_date(offset_days=0):
    return time.strftime("%Y-%m-%d", time.gmtime(time.time() + TASHKENT + offset_days * 86400))


def post_link(message_id):
    """Kanal postiga havola: https://t.me/premliga_uz/123"""
    channel = os.getenv("TELEGRAM_CHANNEL", "")
    if not message_id or not channel:
        return ""
    if channel.startswith("@"):
        return f"https://t.me/{channel[1:]}/{message_id}"
    if channel.startswith("-100"):
        return f"https://t.me/c/{channel[4:]}/{message_id}"
    return ""


def short_title(item):
    """Ro'yxat uchun qisqa sarlavha: Gemini bergan 'short', bo'lmasa sarlavhaning o'zi (emoji'siz)."""
    text = (item.get("short") or "").strip()
    if not text:
        text = re.sub(r"^[^\w«\"']+", "", item["title"]).strip()
    return cut(text, SHORT_MAX)


def cut(text, limit):
    if len(text) > limit:
        text = text[: limit - 1].rsplit(" ", 1)[0] + "…"
    return text


def remember_posted(state, item, message_id):
    link = post_link(message_id)
    if not link:
        return
    day = tashkent_date()
    state["daily"].setdefault(day, []).append({"short": short_title(item), "link": link})
    # Faqat bugun va kechagi kun kerak
    for old in sorted(state["daily"])[:-2]:
        del state["daily"][old]


def _visible_len(text):
    """Telegram matn uzunligini UTF-16 birliklarida, HTML teglarisiz sanaydi."""
    plain = html.unescape(re.sub(r"<[^>]+>", "", text))
    return len(plain.encode("utf-16-le")) // 2


def digest_parts(day, items):
    """Ro'yxatni 15 tadan bo'laklarga ajratadi, har biri alohida rasm ostiga (1024 belgi) sig'adi.

    Raqamlash bo'laklar bo'ylab davom etadi: 1-15, 16-30, 31-45, ...
    """
    d = time.strptime(day, "%Y-%m-%d")
    header = f"<b>📅 {time.strftime('%d.%m.%Y', d)} - kundagi yangiliklar!</b>\n\n"
    signature = os.getenv("CHANNEL_SIGNATURE") or os.getenv("TELEGRAM_CHANNEL", "")
    tail = f"\n\n👉 {html.escape(signature)}" if signature else ""
    parts = []
    for start in range(0, len(items), DIGEST_PER_POST):
        chunk = items[start:start + DIGEST_PER_POST]
        limit = SHORT_MAX
        while True:
            lines = [
                f'{n}. <a href="{html.escape(it["link"], quote=True)}">'
                f'{html.escape(cut(it["short"], limit))}</a>'
                for n, it in enumerate(chunk, start + 1)
            ]
            text = header + "\n".join(lines) + tail
            # Ehtiyot uchun: baribir sig'masa, sarlavhalarni yana qisqartiramiz
            if _visible_len(text) <= CAPTION_LIMIT or limit <= 20:
                break
            limit -= 5
        parts.append(text)
    return parts


def make_digest_image(day):
    """Ro'yxat uchun rasm: papkada digest.jpg bo'lsa o'sha, bo'lmasa sanali oddiy rasm yasaladi."""
    custom = Path(__file__).parent / "digest.jpg"
    if custom.exists():
        return custom.read_bytes()
    from PIL import ImageDraw, ImageFont

    w, h = 1280, 720
    img = Image.new("RGB", (w, h), (56, 0, 60))  # to'q binafsha
    draw = ImageDraw.Draw(img)
    for i in range(h):  # pastga qarab ochiladigan fon
        draw.line([(0, i), (w, i)], fill=(56 + i // 12, 0, 60 + i // 10))

    def font(size):
        for path in ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "C:/Windows/Fonts/arialbd.ttf"):
            try:
                return ImageFont.truetype(path, size)
            except OSError:
                continue
        return ImageFont.load_default(size=size)

    d = time.strptime(day, "%Y-%m-%d")
    texts = [
        ("PREMLIGA UZ", font(64), (0, 255, 133)),
        ("KUN YANGILIKLARI", font(96), (255, 255, 255)),
        (time.strftime("%d.%m.%Y", d), font(72), (255, 255, 255)),
    ]
    y = 150
    for text, f, color in texts:
        box = draw.textbbox((0, 0), text, font=f)
        draw.text(((w - (box[2] - box[0])) / 2, y), text, font=f, fill=color)
        y += (box[3] - box[1]) + 80
    out = io.BytesIO()
    img.save(out, "JPEG", quality=90)
    return out.getvalue()


def send_digest(state, day):
    """Kunning hamma postlarini bitta rasm ostida ro'yxat qilib joylaydi."""
    items = state["daily"].get(day, [])
    if not items:
        print(f"{day}: kunlik ro'yxat uchun post yo'q")
        state["digest_sent"] = day
        return
    parts = digest_parts(day, items)
    try:
        photo = make_digest_image(day)
    except Exception as e:  # noqa: BLE001 - rasm yasalmasa ham ro'yxat chiqsin
        print(f"  Ro'yxat rasmi yasalmadi ({e})")
        photo = None
    state["digest_sent"] = day  # xato bo'lsa ham qayta-qayta yubormaslik uchun
    try:
        for i, part in enumerate(parts):
            if i:
                time.sleep(3)
            post(part, photo=photo)  # har bir bo'lak bir xil rasm ostida
    except TelegramError as e:
        if any(word in str(e) for word in FATAL_TELEGRAM):
            raise
        print(f"Kunlik ro'yxat to'liq joylanmadi: {e}")
        return
    print(f"Kunlik ro'yxat joylandi: {day}, {len(items)} ta yangilik")


# ---------------------------------------------------------------- asosiy ish

def post_from_queue(state):
    for _ in range(POSTS_PER_RUN):
        if not state["queue"]:
            return
        item = state["queue"][0]
        try:
            message_id = post(build_caption(item["title"], item["body"]), item.get("image"))
            remember_posted(state, item, message_id)
            print(f"Joylandi: {item['title']}  (navbatda yana {len(state['queue']) - 1} ta)")
        except TelegramError as e:
            if any(word in str(e) for word in FATAL_TELEGRAM):
                raise  # bot yoki kanal muammosi - postni navbatda qoldirib, to'xtaymiz
            print(f"Bu post o'tmadi va tashlab yuborildi ({e}): {item['title']}")
        state["queue"].pop(0)
        save_state(state)
        if state["queue"]:
            time.sleep(3)


def refill_queue(state):
    """Saytlardan yangiliklarni yig'ib, Gemini orqali tarjima qilib, navbatga qo'yadi."""
    found = []
    for source in SOURCES:
        if time_left() < 90:
            break
        try:
            found.append((source, unseen_articles(source, state)))
        except SiteUnreachable as e:
            print(f"{source['name']}: javob bermadi, bu safar o'tkazib yuborildi ({e})")
        except Exception as e:  # noqa: BLE001 - bitta sayt buzilsa, qolganlari ishlayversin
            print(f"{source['name']}: xato - {e}")

    # 8 ta joy saytlar orasida bo'linadi: bir sayt tinch bo'lsa, bo'sh joyini boshqasi oladi
    slots = share_slots([len(new) for _, new in found], MAX_BATCH)
    backlog = sum(len(new) for _, new in found) > MAX_BATCH
    batch = []
    for (source, new), n in zip(found, slots):
        if n and time_left() >= 90:
            try:
                batch += read_articles(source, state, new[:n])
            except Exception as e:  # noqa: BLE001
                print(f"{source['name']}: xato - {e}")

    # Boshqa saytda allaqachon chiqqan (yoki shu to'plamda bor) yangilikni Gemini'ga yubormaymiz
    unique = []
    for key, article_id, article in batch:
        twin = find_local_duplicate(
            article["title"], state["recent_originals"] + [a["title"] for _, _, a in unique]
        )
        if twin:
            print(f"  Takroriy (boshqa saytda bor: {twin[:60]}), o'tkazib yuborildi: {article['title']}")
            mark_seen(state, key, article_id)
            continue
        unique.append((key, article_id, article))
    batch = unique
    save_state(state)
    if not batch:
        return

    if NO_TRANSLATE:
        results = {
            f"{k}:{i}": {"duplicate": False, "title": a["title"], "body": a["body"][:600]}
            for k, i, a in batch
        }
    else:
        try:
            results = translate_batch(batch, state["recent_titles"])
        except TranslatorUnavailable as e:
            pause = 3600 if e.quota else 600
            state["gemini_next"] = time.time() + pause
            # Oxirgi xatoni xotiraga yozamiz: GitHub'dagi state.json'da login'siz ko'rinadi
            state["last_error"] = f"{time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime())} | {e}"[:500]
            print(f"Gemini ishlamayapti, {pause // 60} daqiqadan keyin qayta urinamiz: {e}")
            return
        # Saytlarda yana kutib turgan maqolalar bo'lsa, Gemini'ni tezroq qayta chaqiramiz
        interval = BACKLOG_INTERVAL if backlog else GEMINI_INTERVAL
        state["gemini_next"] = time.time() + interval
        state.pop("last_error", None)
        if backlog:
            print(f"Saytlarda yana yangiliklar kutib turibdi, keyingi tarjima {interval // 60} daqiqadan keyin")

    added = 0
    for key, article_id, article in batch:
        r = results.get(f"{key}:{article_id}")
        if not r or not r.get("title") or not r.get("body"):
            print(f"  Gemini javobida yo'q, keyingi safar: {article['url']}")
            continue
        mark_seen(state, key, article_id)
        remember_original(state, article["title"])
        dup_of = str(r.get("duplicate_of") or "").strip()
        if dup_of.lower() in ("none", "null", "no", "false", "-", "—"):
            dup_of = ""
        if str(r.get("duplicate")).lower() == "true" or dup_of:
            print(f"  Takroriy ({dup_of[:60]}), o'tkazib yuborildi: {r['title']}")
            continue
        state["queue"].append(
            {"title": r["title"], "short": r.get("short") or "", "body": r["body"],
             "image": article["image"], "source": article["source_name"], "url": article["url"]}
        )
        state["recent_titles"] = (state["recent_titles"] + [r["title"]])[-KEEP_TITLES:]
        added += 1
    state["queue"] = state["queue"][-MAX_QUEUE:]
    print(f"Navbatga {added} ta post qo'shildi, jami navbatda: {len(state['queue'])}")


def main():
    state = load_state()
    try:
        now = tashkent_now()
        minute = now.tm_hour * 60 + now.tm_min
        if minute >= DIGEST_FROM:
            # 23:52-23:59: tarjima ham, oddiy post ham yo'q - faqat kunlik ro'yxat
            today = tashkent_date()
            if state["digest_sent"] != today:
                send_digest(state, today)
            else:
                print("Kunlik ro'yxat joylangan, yangi kungacha tanaffus")
            save_state(state)
            return
        yesterday = tashkent_date(-1)
        if minute < DIGEST_GRACE and state["digest_sent"] < yesterday and state["daily"].get(yesterday):
            # 23:52-23:59 dagi ishga tushish o'tkazib yuborilgan bo'lsa (GitHub kechiksa)
            send_digest(state, yesterday)
            save_state(state)

        post_from_queue(state)

        wait = state["gemini_next"] - time.time()
        if len(state["queue"]) > 1:
            print(f"Navbatda {len(state['queue'])} ta post bor, yangi yangilik keyinroq yig'iladi")
        elif wait > 0 and not NO_TRANSLATE:
            print(f"Gemini'ni keyingi chaqirishgacha {int(wait // 60)} daqiqa bor")
        else:
            refill_queue(state)
            post_from_queue(state)
    except TelegramError as e:
        print(f"!!! TELEGRAM POSTNI QABUL QILMADI: {e}")
        print("!!! Tekshiring: bot kanalda adminmi, TELEGRAM_BOT_TOKEN va TELEGRAM_CHANNEL to'g'rimi")
        save_state(state)
        sys.exit(1)
    save_state(state)


if __name__ == "__main__":
    main()
