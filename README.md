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
- **Navbat:** robot har 5 daqiqada navbatdan **bitta** tayyor postni kanalga joylaydi,
  shuning uchun postlar kanalga tekis tushadi.
- **Gemini taxminan har 75 daqiqada bir marta** chaqiriladi, saytlarda yangilik ko'p to'planib
  qolsa har 40 daqiqada. Robot saytlardan 8 tagacha yangi maqolani yig'adi va hammasini
  **bitta so'rovda** tarjima qildiradi. Bepul tarifda bir modelga kuniga ~20 ta so'rov beriladi,
  shuning uchun limit shunday tejaladi.
- **Tartib:** maqolalar eskisidan boshlab olinadi, shuning uchun hech biri o'tkazib yuborilmaydi.
  8 ta joy saytlar orasida teng bo'linadi. Bitta saytda 8 tadan ko'p maqola to'planib qolsa,
  eng eskilari eskirgan deb tashlanadi.
- **Limit tugasa,** robot boshqa bepul "flash" modelga o'tadi. Ular ham ishlamasa, bir soat kutadi.
- **Takrorlanishga qarshi (2 qavat):** avval robot yangi sarlavhani boshqa saytlarda chiqqan
  sarlavhalar bilan o'zi solishtiradi va asosiy so'zlari bir xil bo'lsa tashlaydi. Keyin Gemini oxirgi
  80 ta joylangan sarlavhani ko'rib, so'zlari boshqa bo'lsa ham mazmuni bir xil yangilikni tashlab yuboradi.
- **Kunlik ro'yxat:** Toshkent vaqti bilan 23:52 dan keyin yangi tarjima ham, oddiy post ham chiqmaydi.
  23:52–23:59 da bitta rasm ostida kun davomidagi hamma yangiliklar ro'yxati joylanadi, har bir qisqa
  sarlavha o'sha postga havola. Bitta rasm ostiga 15 ta yangilik sig'adi: ko'p bo'lsa, xuddi shu rasm
  bilan yana post chiqadi va raqamlash davom etadi (1–15, 16–30, 31–45, ...). O'z rasmingizni ishlatmoqchi bo'lsangiz, repoga `digest.jpg` nomli rasm yuklang.
- **Xotira:** ko'rilgan maqolalar va navbat `state.json` faylida saqlanadi, GitHub uni har safar yangilaydi.
- ⚠️ **`main.py`ni GitHub'da qo'lda tahrirlamang.** Bitta qator o'chib ketsa ham robot to'xtab qoladi.
  O'zgartirish kerak bo'lsa, Claude'dan so'rang.

## O'zgartirish mumkin bo'lgan narsalar
- **Post uslubi:** `main.py` ichidagi `PROMPT` matni.
- **Saytlar:** `sources.py`.
- **Tezlik:** `.github/workflows/news.yml` ichidagi `cron`.
- **Gemini modeli:** Settings → Secrets and variables → Actions → **Variables** bo'limida
  `GEMINI_MODEL` qo'shing (masalan `gemini-3.8-flash`).
  Default holatda `gemini-3.8-flash` ishlatiladi. Agar Google uni ham yopsa,
  robot mavjud "flash" modellar ro'yxatini o'zi so'rab, eng yangisini tanlaydi.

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
