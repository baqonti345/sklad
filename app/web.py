"""Веб-портал: API + страницы. Открывается с компьютера и телефона."""
import asyncio
import time
from contextlib import asynccontextmanager
from datetime import datetime
from io import BytesIO

import qrcode
import qrcode.image.svg
from fastapi import Depends, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.middleware.sessions import SessionMiddleware

from . import auth, config, db, excel, tunnel

STATIC = config.resource_dir() / "app" / "static"


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    auth.ensure_password()
    bot_app = None
    if config.TELEGRAM_TOKEN:
        from . import bot
        try:
            bot_app = await bot.start()
        except Exception as e:
            print("[бот] не запустился:", e)
    yield
    if bot_app:
        from . import bot
        await bot.stop(bot_app)


app = FastAPI(title="Склад", lifespan=lifespan, docs_url=None, redoc_url=None)
app.add_middleware(
    SessionMiddleware, secret_key=config.secret_key(), session_cookie="sklad_session",
    max_age=60 * 60 * 24 * 30, same_site="lax", https_only=False,
)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.exception_handler(db.SkladError)
async def sklad_error(_: Request, exc: db.SkladError):
    return JSONResponse({"detail": str(exc)}, status_code=400)


def user(request: Request) -> str:
    name = request.session.get("user")
    if not name:
        raise HTTPException(401, "Нужно войти")
    return name


# ---------- вход ----------

_fails: dict[str, list[float]] = {}


class LoginIn(BaseModel):
    username: str
    password: str


@app.post("/api/login")
async def login(data: LoginIn, request: Request):
    ip = request.headers.get("cf-connecting-ip") or (request.client.host if request.client else "?")
    recent = [t for t in _fails.get(ip, []) if time.time() - t < 600]
    if len(recent) >= 10:
        raise HTTPException(429, "Слишком много попыток. Подождите 10 минут")
    if not auth.check(data.username, data.password):
        recent.append(time.time())
        _fails[ip] = recent
        await asyncio.sleep(1)
        raise HTTPException(401, "Неверный логин или пароль")
    _fails.pop(ip, None)
    request.session["user"] = data.username.strip()
    return {"ok": True}


@app.post("/api/logout")
async def logout(request: Request):
    request.session.clear()
    return {"ok": True}


class PasswordIn(BaseModel):
    old: str
    new: str


@app.post("/api/password")
def change_password(data: PasswordIn, who: str = Depends(user)):
    if not auth.check(config.ADMIN_USER, data.old):
        raise HTTPException(400, "Старый пароль неверный")
    auth.set_password(data.new)
    pw_file = config.DATA_DIR / "ПАРОЛЬ.txt"
    if pw_file.exists():
        pw_file.unlink()
    return {"ok": True}


@app.get("/api/me")
def me(who: str = Depends(user)):
    return {"user": who, "public_url": tunnel.public_url}


# ---------- товары ----------

class ItemIn(BaseModel):
    name: str | None = None
    barcode: str | None = None
    brand: str | None = None
    qty: float | str | None = None
    cost_price: float | str | None = None
    markup: float | str | None = None
    min_qty: float | str | None = None
    cell: str | None = None
    note: str | None = None


class QtyIn(BaseModel):
    qty: float | str
    comment: str = ""


class MoveIn(BaseModel):
    cell: str | None = None


@app.get("/api/items")
def items(q: str = "", cell: str = "", low: bool = False, _: str = Depends(user)):
    return db.search_items(q=q, cell=cell, low_only=low)


@app.get("/api/items/by-code/{code:path}")
def by_code(code: str, _: str = Depends(user)):
    item = db.find_by_code(code)
    if item:
        return {"type": "item", "item": item}
    cell = db.get_cell(code)
    if cell:
        return {"type": "cell", "cell": cell, "items": db.search_items(cell=cell["code"])}
    return {"type": "none", "code": code}


@app.get("/api/items/{item_id}")
def item(item_id: int, _: str = Depends(user)):
    it = db.get_item(item_id)
    if not it:
        raise HTTPException(404, "Товар не найден")
    return {"item": it, "movements": db.movements(30, item_id)}


@app.post("/api/items")
def create(data: ItemIn, who: str = Depends(user)):
    return db.create_item(data.model_dump(exclude_none=True), who)


@app.put("/api/items/{item_id}")
def update(item_id: int, data: ItemIn, who: str = Depends(user)):
    return db.update_item(item_id, data.model_dump(exclude_unset=True), who)


@app.delete("/api/items/{item_id}")
def delete(item_id: int, who: str = Depends(user)):
    db.delete_item(item_id, who)
    return {"ok": True}


@app.post("/api/items/{item_id}/in")
def s_in(item_id: int, data: QtyIn, who: str = Depends(user)):
    return db.stock_in(item_id, data.qty, who, data.comment)


@app.post("/api/items/{item_id}/out")
def s_out(item_id: int, data: QtyIn, who: str = Depends(user)):
    return db.stock_out(item_id, data.qty, who, data.comment)


@app.post("/api/items/{item_id}/adjust")
def s_adjust(item_id: int, data: QtyIn, who: str = Depends(user)):
    return db.adjust_qty(item_id, data.qty, who, data.comment or "Инвентаризация")


@app.post("/api/items/{item_id}/move")
def s_move(item_id: int, data: MoveIn, who: str = Depends(user)):
    return db.move_item(item_id, data.cell, who)


# ---------- ячейки, журнал, сводка ----------

class CellIn(BaseModel):
    rack: int
    level: int
    note: str = ""


@app.get("/api/cells")
def cells(_: str = Depends(user)):
    return db.list_cells()


@app.post("/api/cells")
def add_cell(data: CellIn, _: str = Depends(user)):
    return db.add_cell(data.rack, data.level, data.note)


@app.delete("/api/cells/{code}")
def del_cell(code: str, _: str = Depends(user)):
    db.delete_cell(code)
    return {"ok": True}


@app.get("/api/movements")
def movs(limit: int = 100, _: str = Depends(user)):
    return db.movements(min(limit, 1000))


@app.get("/api/summary")
def summ(_: str = Depends(user)):
    return db.summary()


class MarkupIn(BaseModel):
    value: float


@app.put("/api/settings/markup")
def markup(data: MarkupIn, _: str = Depends(user)):
    db.set_default_markup(data.value)
    return {"ok": True}


# ---------- Excel ----------

@app.get("/api/export.xlsx")
def export(_: str = Depends(user)):
    name = f"sklad_{datetime.now():%Y-%m-%d}.xlsx"
    return Response(
        excel.export_xlsx(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


@app.post("/api/import")
async def imp(file: UploadFile = File(...), who: str = Depends(user)):
    content = await file.read()
    if len(content) > 20 * 1024 * 1024:
        raise HTTPException(400, "Файл больше 20 МБ")
    return excel.import_xlsx(content, who)


# ---------- QR-этикетки ----------

def qr_svg(text: str) -> str:
    img = qrcode.make(text, image_factory=qrcode.image.svg.SvgPathImage, box_size=8, border=1)
    buf = BytesIO()
    img.save(buf)
    svg = buf.getvalue().decode()
    return svg[svg.find("<svg"):]


@app.get("/labels", response_class=HTMLResponse)
def labels(kind: str = "cells", ids: str = "", request: Request = None):
    if not request.session.get("user"):
        return RedirectResponse("/login")
    from html import escape
    cards = []
    if kind == "items":
        wanted = {int(x) for x in ids.split(",") if x.strip().isdigit()}
        for it in db.search_items(limit=100000):
            if (not wanted or it["id"] in wanted) and it.get("barcode"):
                cards.append((it["barcode"], it["name"], it.get("cell") or ""))
    else:
        for c in db.list_cells():
            cards.append((c["code"], f"Ячейка {c['code']}", f"Стеллаж {c['rack']}, полка {c['level']}"))
    body = "".join(
        f'<div class="l">{qr_svg(code)}<b>{escape(title)}</b><span>{escape(sub)}</span>'
        f'<code>{escape(code)}</code></div>'
        for code, title, sub in cards
    ) or "<p>Нет этикеток для печати. У товаров должен быть заполнен штрихкод.</p>"
    return f"""<!doctype html><html lang="ru"><meta charset="utf-8"><title>Этикетки</title>
<style>body{{font-family:Arial,sans-serif;margin:10mm}}
.g{{display:grid;grid-template-columns:repeat(4,1fr);gap:4mm}}
.l{{border:1px dashed #999;padding:3mm;text-align:center;break-inside:avoid;display:flex;flex-direction:column;align-items:center;gap:1mm}}
.l svg{{width:32mm;height:32mm}} .l b{{font-size:12pt}} .l span,.l code{{font-size:9pt;color:#444}}
.no-print{{margin-bottom:5mm}} @media print{{.no-print{{display:none}}}}</style>
<div class="no-print"><button onclick="print()">🖨 Печать</button> <a href="/">← Назад</a></div>
<div class="g">{body}</div></html>"""


# ---------- страницы ----------

@app.get("/login", response_class=HTMLResponse)
def login_page():
    return FileResponse(STATIC / "login.html")


@app.get("/manifest.webmanifest")
def manifest():
    return FileResponse(STATIC / "manifest.webmanifest", media_type="application/manifest+json")


@app.get("/")
def index(request: Request):
    if not request.session.get("user"):
        return RedirectResponse("/login")
    return FileResponse(STATIC / "index.html")
