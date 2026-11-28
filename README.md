# Premliga UZ yangiliklar roboti 🤖⚽

Robot har 15 daqiqada futbol saytlarini ko'zdan kechiradi, yangi maqolani topsa, uni
Gemini orqali o'zbekchaga qayta yozadi va rasmi bilan Telegram kanalga joylaydi.
U GitHub serverlarida bepul ishlaydi, shuning uchun kompyuteringizni yoqib qo'yish shart emas.

**Saytlar:** Britball.net, Sports.ru, Championat.com.
Sport-Express hozircha o'chirilgan, chunki u DDoS-Guard himoyasi ortida va robotlarni kiritmaydi.

---

## Sozlash: 4 qadam

### 1. Telegram bot
1. Telegramda **@BotFather** ga kiring, `/newbot` deb yozing, botga nom va username bering.
2. BotFather bergan **tokenni** saqlab qo'ying (`123456789:AA...`).
3. Kanalingiz → **Administratorlar** → **Admin qo'shish** → botingizni toping → **"Xabar joylash"** huquqini yoqing.

### 2. Gemini kaliti (bepul)
1. https://aistudio.google.com/apikey saytiga Google akkauntingiz bilan kiring.
2. **Create API key** tugmasini bosing va kalitni nusxalab oling.
3. Billing (karta) ulamang, shunda bepul tarifda qolasiz va hech narsa to'lamaysiz.

### 3. GitHub'ga yuklash
1. https://github.com da akkaunt oching (bepul).
2. **New repository** → nomi masalan `premliga-bot` → **Public** → **Create**.
   > Nega Public? Public repoda GitHub Actions cheksiz bepul. Private repoda oyiga
   > 2000 daqiqa beriladi, har 15 daqiqalik ish esa oyiga ~2900 daqiqa sarflaydi.
   > Kalitlaringiz baribir yashirin turadi (Secrets'da), ularni hech kim ko'rmaydi.
   > Private repo xohlasangiz, `news.yml` ichida `*/15` ni `*/30` ga o'zgartiring.
3. Repo sahifasida **uploading an existing file** havolasini bosing va shu papkadagi
   hamma fayllarni sudrab tashlang (`.github` papkasi ham albatta yuklanishi kerak),
   keyin **Commit changes** tugmasini bosing.

### 4. Kalitlarni GitHub'ga berish
Repo → **Settings** → **Secrets and variables** → **Actions** → **New repository secret**.
Uchta secret qo'shing:

| Nomi | Qiymati |
|---|---|
| `TELEGRAM_BOT_TOKEN` | BotFather bergan token |
| `TELEGRAM_CHANNEL` | `@premliga_uz` |
| `GEMINI_API_KEY` | AI Studio bergan kalit |

Keyin **Settings** → **Actions** → **General** → **Workflow permissions** bo'limida
**Read and write permissions** ni tanlab, **Save** tugmasini bosing.
Bu robotga o'z xotirasini (`state.json`) saqlashga ruxsat beradi.

### ✅ Ishga tushirish
**Actions** bo'limi → **Premliga yangiliklari** → **Run workflow**.
Bir daqiqa ichida kanalda har bir saytning eng so'nggi yangiligi paydo bo'ladi.
Shundan keyin robot har 15 daqiqada o'zi ishlaydi.

---

## Qanday ishlaydi
- **Birinchi ishga tushishda** har bir saytdan faqat eng yangi bitta maqola joylanadi,
  qolganlari "ko'rilgan" deb belgilanadi. Shunday qilib kanal eski yangiliklar bilan to'lib ketmaydi.
- **Keyingi safarlar** har bir saytdan ko'pi bilan 3 ta yangi maqola joylanadi.
- **Takrorlanishga qarshi:** Gemini oxirgi joylangan sarlavhalarni ko'radi. Agar boshqa saytdan
  kelgan maqola o'sha voqea haqida bo'lsa, uni o'tkazib yuboradi.
- **Xotira:** joylangan maqolalar `state.json` faylida saqlanadi, GitHub uni har safar yangilaydi.

## O'zgartirish mumkin bo'lgan narsalar
- **Post uslubi:** `main.py` ichidagi `PROMPT` matni.
- **Saytlar:** `sources.py`.
- **Tezlik:** `.github/workflows/news.yml` ichidagi `cron`.
- **Gemini modeli:** Settings → Secrets and variables → Actions → **Variables** bo'limida
  `GEMINI_MODEL` qo'shing (masalan `gemini-2.5-flash`).
  Default holatda `gemini-flash-latest` ishlatiladi.

## Kompyuterda sinash (ixtiyoriy)
```powershell
pip install -r requirements.txt
$env:DRY_RUN="1"; $env:NO_TRANSLATE="1"; python main.py
```
`DRY_RUN=1` bo'lsa robot Telegramga hech narsa yubormaydi, postlarni faqat ekranga chiqaradi.
Sinovdan keyin `state.json` faylini o'chiring.

## Muammo bo'lsa
**Actions** bo'limida qizil ❌ belgisini bosing va xato matnini o'qing:
- `Telegram xatosi: chat not found`: `TELEGRAM_CHANNEL` noto'g'ri yozilgan yoki bot kanalda admin emas.
- `Gemini xatosi ... 429`: bepul limit tugagan. Robot keyingi safar o'zi davom etadi.
- `Sports.ru: xato - 403`: sayt GitHub serverini to'sib qo'ygan. Qolgan saytlar ishlashda davom etadi.
