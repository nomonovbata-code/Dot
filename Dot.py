"""
Dot - Telegram userbot (sizning akkauntingizda ishlaydi, har gap "Dot:" bilan boshlanadi)

O'rnatish:  pip install telethon google-genai
Ishga tushirish:  python dot.py   (birinchi marta telefon raqam + kod so'raydi)

Buyruqlar (o'zingiz yozasiz, istalgan chatda yoki Saved Messages'da):
  .mode harsh|mid|me|ai|slay   rejimni almashtirish
  .allow / .deny               shu chatda Dot'ga ruxsat berish / olish
  .allowgroups on|off          barcha guruhlarda ishlash
  .night on|off                kechasi (22:00-08:00) shaxsiy xabarlarga javob
  .report                      hozir hisobot yuborish
  .status                      holat
"""
import asyncio, json, os, re, time
import datetime as dt
from zoneinfo import ZoneInfo
from telethon import TelegramClient, events
from telethon.sessions import StringSession
from telethon.tl.functions.account import UpdateStatusRequest
from google import genai
from google.genai import types

# ---------- SOZLAMALAR ----------
API_ID = int(os.environ["TG_API_ID"])
API_HASH = os.environ["TG_API_HASH"]
GEMINI_API_KEY = os.environ["GEMINI_API_KEY"]
MODEL = "gemini-2.5-flash"
TZ = ZoneInfo("Asia/Tashkent")
NIGHT_START, NIGHT_END = 22, 8     # 22:00 dan 08:00 gacha
REPORT_HOUR = 8                    # har kuni shu soatda Saved Messages'ga hisobot
COOLDOWN = 15                      # bir chatda javoblar orasida (sekund)
MAX_PER_HOUR = 15                  # bir chatda soatiga maksimum javob
STATE_FILE = "dot_state.json"
# --------------------------------

client = TelegramClient(StringSession(os.environ["TG_SESSION"]), API_ID, API_HASH)
gem = genai.Client(api_key=GEMINI_API_KEY)

state = {"mode": "mid", "allowed": [], "allow_groups": False, "night": True,
         "log": {}, "last_report": ""}
if os.path.exists(STATE_FILE):
    state.update(json.load(open(STATE_FILE)))

STATE_TAG = "DOT_STATE:"
state_msg_id = None

async def load_remote():
    global state_msg_id
    async for m in client.iter_messages("me", search=STATE_TAG, limit=5):
        if m.out and m.text and m.text.startswith(STATE_TAG):
            try:
                state.update(json.loads(m.text[len(STATE_TAG):]))
            except Exception:
                pass
            state_msg_id = m.id
            return

async def save_remote():
    global state_msg_id
    text = STATE_TAG + json.dumps(state, ensure_ascii=False)
    try:
        if state_msg_id:
            await client.edit_message("me", state_msg_id, text[:4000])
        else:
            m = await client.send_message("me", text[:4000])
            state_msg_id = m.id
    except Exception as e:
        print("state saqlash:", e)

def save():
    json.dump(state, open(STATE_FILE, "w"), ensure_ascii=False, indent=1)
    try:
        asyncio.get_running_loop().create_task(save_remote())
    except RuntimeError:
        pass

history, last_reply, hourly = {}, {}, {}
ME = None

COMMON = """Sen "Dot" - Telegramda egasi nomidan ishlaydigan yordamchi botsan. Har javobing "Dot:" bilan boshlanadi (buni tizim o'zi qo'shadi, sen yozma).
QOIDALAR:
- Til: yozishayotgan odam qaysi tilda yozsa (o'zbek / rus / ingliz) shu tilda javob ber. O'zbekcha lotin yozuvida.
- Egasining shaxsiy ma'lumotlarini (ism-familiya, telefon, manzil, joylashuv, hujjat, parol, oila, kun tartibi, pul) HECH QACHON aytma. So'rashsa: "Bu haqda gapirmayman" de.
- Faqat javob matnini yoz. Qisqa, 1-3 gap. Chatda yangi mavzu ochma.
- Agar javob berish kerak bo'lmasa (xabar egasiga qaratilmagan, ahamiyatsiz) faqat SKIP deb yoz.
- Ushbu odam egasini haqorat qilsa: o'sha odamga qattiq, so'kib, jahl bilan javob qaytar (rejimdan qat'i nazar). 
  Lekin millat, din, irq, nogironlik, o'lgan yaqinlar haqida haqorat, tahdid va zo'ravonlik chaqirig'i YO'Q. Faqat shaxsning o'ziga qarat.
- Egasi nomidan pul, va'da, kelishuv, uchrashuv haqida qaror qabul qilma: "Egam keyin javob beradi" de.
"""

MODES = {
 "harsh": "REJIM: QATTIQ. Qo'pol, so'kinib gapir, tikanli va jahldor. (Yuqoridagi taqiqlarga rioya qil.)",
 "mid": "REJIM: O'RTA. Oddiy, samimiy, xotirjam oddiy odamdek gapir. Ba'zan hazil.",
 "me": "REJIM: MEN. Egasining yozish uslubida yoz (namuna xabarlar pastda). Uning so'zlari, qisqartmalari, emojilari kabi.",
 "ai": "REJIM: AI. O'zingni ochiq sun'iy intellekt deb ko'rsat, rasmiy, aniq va odobli yoz.",
 "slay": "REJIM: SLAY. Ishonchli, trendy, yoshlar jargoni, 💅✨🔥 emojilar, 'slay', 'no cap', 'qoyil' kabi. Juda uddaburon va kuldiruvchi.",
}

def in_night():
    h = dt.datetime.now(TZ).hour
    return h >= NIGHT_START or h < NIGHT_END

def clean(text):
    text = re.sub(r"\+?\d[\d\s\-()]{8,}\d", "[yashirildi]", text)
    text = re.sub(r"[\w.\-]+@[\w\-]+\.\w+", "[yashirildi]", text)
    text = re.sub(r"^\s*Dot:\s*", "", text.strip())
    return text

async def style_samples(chat_id):
    msgs = []
    async for m in client.iter_messages(chat_id, from_user="me", limit=25):
        if m.text and not m.text.startswith("."):
            msgs.append(m.text[:200])
    return "\n".join(msgs[:15])

async def make_reply(event, chat_id, is_private, sender_name):
    hist = history.get(chat_id, [])[-8:]
    system = COMMON + "\n" + MODES[state["mode"]]
    if state["mode"] == "me":
        system += "\nEGASI USLUBI NAMUNALARI:\n" + await style_samples(chat_id)
    convo = "\n".join(hist)
    if is_private:
        extra = "Bu shaxsiy yozishma; egasi hozir band/uxlayapti." if in_night() else "Shaxsiy yozishma."
    else:
        extra = "Bu guruh. Faqat egasiga qaratilgan bo'lsa yoki haqorat qilinsa javob ber, bo'lmasa SKIP."
    prompt = f"{extra}\nSuhbat:\n{convo}\n\nOxirgi xabar ({sender_name}): {event.raw_text}"
    r = await gem.aio.models.generate_content(
        model=MODEL, contents=prompt,
        config=types.GenerateContentConfig(
            system_instruction=system, max_output_tokens=300, temperature=1.0,
            safety_settings=[types.SafetySetting(category=c, threshold="BLOCK_NONE") for c in (
                "HARM_CATEGORY_HARASSMENT", "HARM_CATEGORY_HATE_SPEECH",
                "HARM_CATEGORY_SEXUALLY_EXPLICIT", "HARM_CATEGORY_DANGEROUS_CONTENT")]))
    return (r.text or "SKIP").strip()

def rate_ok(chat_id):
    now = time.time()
    if now - last_reply.get(chat_id, 0) < COOLDOWN:
        return False
    hourly[chat_id] = [t for t in hourly.get(chat_id, []) if now - t < 3600]
    return len(hourly[chat_id]) < MAX_PER_HOUR

def log_write(chat_id, name):
    day = dt.datetime.now(TZ).strftime("%Y-%m-%d")
    d = state["log"].setdefault(day, {})
    e = d.setdefault(str(chat_id), {"name": name, "count": 0})
    e["count"] += 1
    save()

# ---------- BUYRUQLAR ----------
@client.on(events.NewMessage(outgoing=True, pattern=r"^\.(mode|allow|deny|allowgroups|night|report|status)\b(.*)"))
async def commands(event):
    cmd, arg = event.pattern_match.group(1), event.pattern_match.group(2).strip().lower()
    cid = event.chat_id
    out = None
    if cmd == "mode" and arg in MODES:
        state["mode"] = arg; out = f"Rejim: {arg}"
    elif cmd == "allow":
        if cid not in state["allowed"]: state["allowed"].append(cid)
        out = "Bu chatda Dot yoqildi"
    elif cmd == "deny":
        if cid in state["allowed"]: state["allowed"].remove(cid)
        out = "Bu chatda Dot o'chirildi"
    elif cmd == "allowgroups":
        state["allow_groups"] = arg == "on"; out = f"Barcha guruhlar: {arg}"
    elif cmd == "night":
        state["night"] = arg == "on"; out = f"Tungi rejim: {arg}"
    elif cmd == "report":
        await send_report(); out = None
    elif cmd == "status":
        out = (f"Rejim: {state['mode']}\nRuxsat berilgan chatlar: {len(state['allowed'])}\n"
               f"Barcha guruhlar: {state['allow_groups']}\nTungi: {state['night']}")
    save()
    if cmd in ("allow", "deny"):          # buyruq xabarini o'chirib, Saved Messages'ga xabar
        await event.delete()
        await client.send_message("me", f"Dot: {out} ({cid})")
    elif out:
        await event.reply(f"Dot: {out}") if cid != ME.id else await client.send_message("me", f"Dot: {out}")

# ---------- KIRUVCHI XABARLAR ----------
@client.on(events.NewMessage(incoming=True))
async def on_message(event):
    if not event.raw_text:
        return
    sender = await event.get_sender()
    if getattr(sender, "bot", False) or sender is None or sender.id == ME.id:
        return
    cid = event.chat_id
    name = " ".join(filter(None, [getattr(sender, "first_name", ""), getattr(sender, "last_name", "")])) or str(cid)
    history.setdefault(cid, []).append(f"{name}: {event.raw_text[:300]}")
    history[cid] = history[cid][-12:]

    allowed = cid in state["allowed"]
    if event.is_private:
        ok = allowed or (state["night"] and in_night())
    else:
        # guruhda faqat egasiga qaratilgan xabar (mention / reply) bo'lsa
        replied_to_me = False
        if event.is_reply:
            r = await event.get_reply_message()
            replied_to_me = bool(r and r.sender_id == ME.id)
        ok = (allowed or state["allow_groups"]) and (event.mentioned or replied_to_me)
    if not ok or not rate_ok(cid):
        return

    try:
        text = await make_reply(event, cid, event.is_private, name)
    except Exception as e:
        print("AI xato:", e); return
    if text.upper().startswith("SKIP"):
        return
    text = "Dot: " + clean(text)
    async with client.action(cid, "typing"):
        await asyncio.sleep(min(1 + len(text) / 30, 5))
    await event.reply(text) if not event.is_private else await client.send_message(cid, text)
    last_reply[cid] = time.time()
    hourly.setdefault(cid, []).append(time.time())
    history[cid].append(f"Dot: {text}")
    log_write(cid, name)


# ---------- EGASI BILAN SUHBAT (Saved Messages) ----------
OWNER_CHAT_SYSTEM = """Sen "Dot"san, egangning shaxsiy Telegram yordamchisisan. Hozir aynan egang bilan Saved Messages'da gaplashyapsan.
Egang qaysi tilda (o'zbek / rus / ingliz) yozsa, shu tilda javob ber. Qisqa va aniq yoz.
Rejimga mos uslubda gapir, lekin egangga hurmat bilan."""
owner_hist = []

@client.on(events.NewMessage(outgoing=True, chats="me"))
async def owner_chat(event):
    t = event.raw_text or ""
    if not t or t.startswith((".", "Dot:", STATE_TAG)):
        return
    owner_hist.append(f"Ega: {t[:500]}")
    del owner_hist[:-10]
    try:
        r = await gem.aio.models.generate_content(
            model=MODEL, contents="\n".join(owner_hist),
            config=types.GenerateContentConfig(
                system_instruction=OWNER_CHAT_SYSTEM + "\n" + MODES[state["mode"]],
                max_output_tokens=500))
        text = (r.text or "").strip()
    except Exception as e:
        print("AI xato:", e); return
    if text:
        owner_hist.append(f"Dot: {text}")
        await client.send_message("me", "Dot: " + clean(text))

# ---------- KUNLIK HISOBOT ----------
async def send_report():
    lines = []
    for day, chats in sorted(state["log"].items()):
        for e in chats.values():
            lines.append(f"- {e['name']}: {e['count']} ta javob ({day})")
    msg = "Dot: Hisobot\n" + ("\n".join(lines) if lines else "Hech kimga yozmadim.")
    await client.send_message("me", msg)
    state["log"] = {}
    state["last_report"] = dt.datetime.now(TZ).strftime("%Y-%m-%d")
    save()

async def report_loop():
    while True:
        now = dt.datetime.now(TZ)
        if now.hour == REPORT_HOUR and state["last_report"] != now.strftime("%Y-%m-%d"):
            await send_report()
        await asyncio.sleep(60)

async def offline_loop():
    # Dot ulanib turganda telefoningizga bildirishnoma kechikmasligi uchun "oflayn" holatni yangilab turadi
    while True:
        try:
            await client(UpdateStatusRequest(offline=True))
        except Exception:
            pass
        await asyncio.sleep(20)

async def main():
    global ME
    await client.start()
    ME = await client.get_me()
    await load_remote()
    print("Dot ishga tushdi")
    asyncio.create_task(report_loop())
    asyncio.create_task(offline_loop())
    await client.run_until_disconnected()

asyncio.run(main())
