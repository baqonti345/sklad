"""Телеграм-бот склада.

Что умеет:
  • прислать фото штрихкода/QR или сам код → карточка товара (остаток, ячейка, цена)
  • кнопки +1 / −1 / приход / расход / переместить
  • код не найден → пошаговое добавление нового товара
  • текст → поиск по названию, бренду, ячейке
  • /low — что заканчивается, /link — ссылка на портал
Доступ только у ID из TELEGRAM_ALLOWED_IDS.
"""
import asyncio
from io import BytesIO

from telegram import InlineKeyboardButton as Btn, InlineKeyboardMarkup as Kb, Update
from telegram.constants import ParseMode
from telegram.ext import (
    Application, CallbackQueryHandler, CommandHandler, ContextTypes, MessageHandler, filters,
)

from . import config, db, tunnel

f = db.fmt


def h(s) -> str:
    """Экранирование для HTML-разметки Telegram."""
    return str(s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def who(update: Update) -> str:
    u = update.effective_user
    return f"tg:{u.username or u.first_name or u.id}"


async def allowed(update: Update) -> bool:
    uid = update.effective_user.id if update.effective_user else None
    if uid in config.TELEGRAM_ALLOWED_IDS:
        return True
    msg = (f"⛔ Нет доступа.\nВаш Telegram ID: <code>{uid}</code>\n"
           "Добавьте его в файл .env в строку TELEGRAM_ALLOWED_IDS и перезапустите программу.")
    if update.callback_query:
        await update.callback_query.answer("Нет доступа", show_alert=True)
    elif update.effective_message:
        await update.effective_message.reply_text(msg, parse_mode=ParseMode.HTML)
    return False


# ---------- карточки ----------

def item_text(it: dict) -> str:
    lines = [f"📦 <b>{h(it['name'])}</b>"]
    if it.get("brand"):
        lines.append(f"Бренд: {h(it['brand'])}")
    lines.append(f"Остаток: <b>{f(it['qty'])} шт.</b>" + ("  ⚠️ заканчивается" if it["low"] else ""))
    lines.append(f"Ячейка: <b>{h(it['cell'] or '—')}</b>")
    if it["cost_price"]:
        lines.append(f"Себестоимость: {f(it['cost_price'])} ₸")
        lines.append(f"Мин. цена: <b>{f(it['min_price'])} ₸</b> (наценка {f(it['markup_effective'])}%)")
    if it.get("barcode"):
        lines.append(f"Код: <code>{h(it['barcode'])}</code>")
    return "\n".join(lines)


def item_kb(it: dict) -> Kb:
    i = it["id"]
    return Kb([
        [Btn("➕ 1", callback_data=f"in1:{i}"), Btn("➖ 1", callback_data=f"out1:{i}")],
        [Btn("➕ Приход…", callback_data=f"in:{i}"), Btn("➖ Расход…", callback_data=f"out:{i}")],
        [Btn("📍 Переместить", callback_data=f"mv:{i}"), Btn("🔢 Пересчёт", callback_data=f"adj:{i}")],
    ])


async def send_item(update: Update, it: dict, edit: bool = False):
    if edit and update.callback_query:
        await update.callback_query.edit_message_text(
            item_text(it), parse_mode=ParseMode.HTML, reply_markup=item_kb(it))
    else:
        await update.effective_message.reply_text(
            item_text(it), parse_mode=ParseMode.HTML, reply_markup=item_kb(it))


def list_text(items: list[dict], title: str) -> str:
    rows = [f"<b>{h(title)}</b>"]
    for it in items[:30]:
        rows.append(f"• {h(it['name'])} — <b>{f(it['qty'])}</b> шт. [{h(it['cell'] or '—')}]"
                    + (" ⚠️" if it["low"] else ""))
    if len(items) > 30:
        rows.append(f"…и ещё {len(items) - 30}. Уточните запрос.")
    return "\n".join(rows)


def list_kb(items: list[dict]) -> Kb | None:
    if not items:
        return None
    return Kb([[Btn(f"{it['name'][:40]} · {f(it['qty'])}", callback_data=f"show:{it['id']}")]
               for it in items[:10]])


# ---------- команды ----------

HELP = (
    "📦 <b>Бот склада</b>\n\n"
    "• Пришлите <b>фото штрихкода или QR</b> — покажу товар\n"
    "• Пришлите <b>код</b> или <b>название</b> — найду\n"
    "• Код ячейки (например <code>С1-П2</code>) — покажу, что в ней\n"
    "• Неизвестный код — предложу добавить товар\n\n"
    "/low — что заканчивается\n/stats — сводка\n/link — ссылка на портал\n/cancel — отменить действие"
)


async def cmd_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if await allowed(update):
        await update.message.reply_text(HELP, parse_mode=ParseMode.HTML)


async def cmd_link(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await allowed(update):
        return
    if tunnel.public_url:
        await update.message.reply_text(f"🌐 Портал: {tunnel.public_url}\nЛогин: {config.ADMIN_USER}")
    else:
        await update.message.reply_text(
            "Ссылки из интернета нет: туннель выключен или cloudflared не найден.\n"
            f"С компьютера склада: http://127.0.0.1:{config.PORT}")


async def cmd_low(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await allowed(update):
        return
    items = db.search_items(low_only=True)
    if not items:
        await update.message.reply_text("✅ Ничего не заканчивается")
        return
    await update.message.reply_text(list_text(items, "⚠️ Заканчивается:"),
                                    parse_mode=ParseMode.HTML, reply_markup=list_kb(items))


async def cmd_stats(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await allowed(update):
        return
    s = db.summary()
    await update.message.reply_text(
        f"📊 Позиций: <b>{f(s['items'])}</b>\nШтук всего: <b>{f(s['total_qty'])}</b>\n"
        f"По себестоимости: <b>{f(round(s['cost_value']))} ₸</b>\n"
        f"По мин. цене продажи: <b>{f(round(s['sale_value']))} ₸</b>\n"
        f"Заканчивается: <b>{s['low']}</b>\nЗанято ячеек: {s['cells_used']} из {s['cells_total']}",
        parse_mode=ParseMode.HTML)


async def cmd_cancel(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    ctx.user_data.clear()
    await update.message.reply_text("Отменено")


# ---------- код / поиск ----------

async def handle_code(update: Update, ctx: ContextTypes.DEFAULT_TYPE, code: str):
    it = db.find_by_code(code)
    if it:
        return await send_item(update, it)
    cell = db.get_cell(code)
    if cell:
        items = db.search_items(cell=cell["code"])
        text = list_text(items, f"🗄 Ячейка {cell['code']}:") if items else f"🗄 Ячейка {cell['code']} пустая"
        return await update.message.reply_text(text, parse_mode=ParseMode.HTML, reply_markup=list_kb(items))
    items = db.search_items(q=code)
    if len(items) == 1:
        return await send_item(update, items[0])
    if items:
        return await update.message.reply_text(list_text(items, f"🔎 Найдено: {len(items)}"),
                                               parse_mode=ParseMode.HTML, reply_markup=list_kb(items))
    ctx.user_data["new_code"] = code
    await update.message.reply_text(
        f"Ничего не нашёл по «{h(code)}».", parse_mode=ParseMode.HTML,
        reply_markup=Kb([[Btn("➕ Добавить товар с этим кодом", callback_data="new")]]))


def decode_image(data: bytes) -> list[str]:
    import zxingcpp
    from PIL import Image

    img = Image.open(BytesIO(data))
    img.thumbnail((1600, 1600))
    return [r.text for r in zxingcpp.read_barcodes(img) if r.text]


async def on_photo(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await allowed(update):
        return
    photo = update.message.photo[-1] if update.message.photo else update.message.document
    file = await photo.get_file()
    data = bytes(await file.download_as_bytearray())
    try:
        codes = await asyncio.to_thread(decode_image, data)
    except Exception:
        codes = []
    if not codes:
        await update.message.reply_text(
            "Не смог прочитать код на фото 😕\nСфотографируйте ближе, ровно и при хорошем свете, "
            "или пришлите цифры кода текстом.")
        return
    if ctx.user_data.get("step") == "barcode":
        return await wizard(update, ctx, codes[0])
    await handle_code(update, ctx, codes[0])


# ---------- пошаговые действия ----------

STEPS = [
    ("name", "Название товара?"),
    ("brand", "Бренд? (или «-», если нет)"),
    ("qty", "Сколько штук поступило?"),
    ("cost_price", "Себестоимость за 1 шт., ₸? (или «-»)"),
    ("cell", "В какую ячейку положили? Например С1-П2 (или «-»)"),
]


async def wizard(update: Update, ctx: ContextTypes.DEFAULT_TYPE, text: str):
    ud = ctx.user_data
    step = ud.get("step")
    val = text.strip()
    if val == "-":
        val = ""
    if step == "barcode":
        ud["draft"]["barcode"] = val
        ud["step"] = STEPS[0][0]
        return await update.message.reply_text(STEPS[0][1])
    if step in ("qty", "cost_price"):
        try:
            db._num(val, "число")
        except db.SkladError:
            return await update.message.reply_text("Нужно число, например 10 или 2500. Ещё раз:")
    ud["draft"][step] = val
    keys = [k for k, _ in STEPS]
    if step == "cell" and val and not db.get_cell(val):
        return await update.message.reply_text("Такой ячейки нет. Пример: С1-П2. Или «-».")
    idx = keys.index(step)
    if idx + 1 < len(STEPS):
        ud["step"] = keys[idx + 1]
        return await update.message.reply_text(STEPS[idx + 1][1])
    draft = ud.pop("draft")
    ud.pop("step", None)
    try:
        it = db.create_item(draft, who(update))
    except db.SkladError as e:
        return await update.message.reply_text(f"❌ {e}\nНачните заново: пришлите код ещё раз.")
    await update.message.reply_text("✅ Товар добавлен")
    await send_item(update, it)


async def on_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await allowed(update):
        return
    text = update.message.text.strip()
    ud = ctx.user_data
    if ud.get("step"):
        return await wizard(update, ctx, text)
    if ud.get("await"):
        action, item_id = ud.pop("await")
        try:
            if action == "mv":
                it = db.move_item(item_id, None if text == "-" else text, who(update))
            elif action == "in":
                it = db.stock_in(item_id, text, who(update), "Телеграм")
            elif action == "out":
                it = db.stock_out(item_id, text, who(update), "Телеграм")
            else:
                it = db.adjust_qty(item_id, text, who(update), "Пересчёт (Телеграм)")
        except db.SkladError as e:
            ud["await"] = (action, item_id)  # даём ввести ещё раз
            return await update.message.reply_text(f"❌ {e}\nВведите ещё раз или /cancel")
        await update.message.reply_text("✅ Готово")
        return await send_item(update, it)
    await handle_code(update, ctx, text)


async def on_button(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not await allowed(update):
        return
    q = update.callback_query
    data = q.data
    if data == "new":
        await q.answer()
        code = ctx.user_data.get("new_code", "")
        ctx.user_data["draft"] = {"barcode": code}
        ctx.user_data["step"] = STEPS[0][0]
        return await q.message.reply_text(f"Новый товар с кодом {code}.\n{STEPS[0][1]}\n(/cancel — отмена)")
    action, _, raw_id = data.partition(":")
    item_id = int(raw_id)
    it = db.get_item(item_id)
    if not it:
        return await q.answer("Товар не найден", show_alert=True)
    try:
        if action == "show":
            await q.answer()
            return await q.message.reply_text(item_text(it), parse_mode=ParseMode.HTML, reply_markup=item_kb(it))
        if action == "in1":
            it = db.stock_in(item_id, 1, who(update), "Телеграм")
            await q.answer(f"+1 → {f(it['qty'])} шт.")
            return await send_item(update, it, edit=True)
        if action == "out1":
            it = db.stock_out(item_id, 1, who(update), "Телеграм")
            await q.answer(f"−1 → {f(it['qty'])} шт." + (" ⚠️ заканчивается" if it["low"] else ""))
            return await send_item(update, it, edit=True)
    except db.SkladError as e:
        return await q.answer(str(e), show_alert=True)
    prompts = {
        "in": "Сколько пришло?", "out": "Сколько списать?",
        "mv": "В какую ячейку переместить? Например С3-П1 (или «-» — без ячейки)",
        "adj": f"Сколько фактически на полке? Сейчас в системе {f(it['qty'])}",
    }
    ctx.user_data["await"] = (action, item_id)
    await q.answer()
    await q.message.reply_text(f"{h(it['name'])}\n{prompts[action]}\n(/cancel — отмена)")


# ---------- запуск ----------

async def start() -> Application:
    app = Application.builder().token(config.TELEGRAM_TOKEN).build()
    app.add_handler(CommandHandler(["start", "help"], cmd_start))
    app.add_handler(CommandHandler("link", cmd_link))
    app.add_handler(CommandHandler("low", cmd_low))
    app.add_handler(CommandHandler("stats", cmd_stats))
    app.add_handler(CommandHandler("cancel", cmd_cancel))
    app.add_handler(MessageHandler(filters.PHOTO | filters.Document.IMAGE, on_photo))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    app.add_handler(CallbackQueryHandler(on_button))
    await app.initialize()
    await app.start()
    await app.updater.start_polling(drop_pending_updates=True)

    loop = asyncio.get_running_loop()

    def notify(url: str):
        for uid in config.TELEGRAM_ALLOWED_IDS:
            asyncio.run_coroutine_threadsafe(
                app.bot.send_message(uid, f"🟢 Склад запущен\n🌐 Портал: {url}"), loop)

    tunnel.on_url(notify)
    if tunnel.public_url:
        notify(tunnel.public_url)
    print("[бот] запущен")
    if not config.TELEGRAM_ALLOWED_IDS:
        print("[бот] TELEGRAM_ALLOWED_IDS пуст — напишите боту /start, он покажет ваш ID")
    return app


async def stop(app: Application) -> None:
    await app.updater.stop()
    await app.stop()
    await app.shutdown()
