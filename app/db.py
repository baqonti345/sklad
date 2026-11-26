"""База данных и вся бизнес-логика склада.

Используется и веб-порталом, и телеграм-ботом — правила одни и те же.
"""
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime

from . import config

_lock = threading.RLock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS cells (
    id      INTEGER PRIMARY KEY,
    code    TEXT NOT NULL UNIQUE,      -- например С1-П2 (стеллаж 1, полка 2)
    rack    INTEGER NOT NULL,
    level   INTEGER NOT NULL,
    note    TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS items (
    id          INTEGER PRIMARY KEY,
    barcode     TEXT UNIQUE,           -- штрихкод / QR товара
    name        TEXT NOT NULL,
    brand       TEXT DEFAULT '',
    qty         REAL NOT NULL DEFAULT 0,
    cost_price  REAL NOT NULL DEFAULT 0,
    markup      REAL,                  -- % наценки; NULL = по умолчанию
    min_qty     REAL NOT NULL DEFAULT 0,  -- порог «заканчивается»
    cell_id     INTEGER REFERENCES cells(id) ON DELETE SET NULL,
    note        TEXT DEFAULT '',
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS movements (
    id        INTEGER PRIMARY KEY,
    item_id   INTEGER REFERENCES items(id) ON DELETE SET NULL,
    item_name TEXT NOT NULL,
    kind      TEXT NOT NULL,           -- in / out / move / adjust / create
    qty       REAL NOT NULL DEFAULT 0,
    qty_after REAL,
    cell_from TEXT,
    cell_to   TEXT,
    who       TEXT DEFAULT '',
    comment   TEXT DEFAULT '',
    ts        TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_items_name ON items(name);
CREATE INDEX IF NOT EXISTS idx_mov_ts ON movements(ts);
"""


class SkladError(Exception):
    """Ошибка, понятная пользователю (выводится как есть)."""


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def cell_code(rack: int, level: int) -> str:
    return f"С{rack}-П{level}"


@contextmanager
def connect():
    with _lock:
        con = sqlite3.connect(config.DB_PATH)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys = ON")
        try:
            yield con
            con.commit()
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()


def init_db() -> None:
    with connect() as con:
        con.executescript(SCHEMA)
        if con.execute("SELECT COUNT(*) FROM cells").fetchone()[0] == 0:
            for r in range(1, config.RACKS + 1):
                for lv in range(1, config.LEVELS + 1):
                    con.execute(
                        "INSERT INTO cells(code, rack, level) VALUES (?,?,?)",
                        (cell_code(r, lv), r, lv),
                    )
        con.execute(
            "INSERT OR IGNORE INTO settings(key, value) VALUES ('default_markup', ?)",
            (str(config.DEFAULT_MARKUP),),
        )


# ---------- настройки ----------

def get_default_markup() -> float:
    with connect() as con:
        row = con.execute("SELECT value FROM settings WHERE key='default_markup'").fetchone()
        return float(row["value"]) if row else config.DEFAULT_MARKUP


def set_default_markup(value: float) -> None:
    if value < 0 or value > 1000:
        raise SkladError("Наценка должна быть от 0 до 1000%")
    with connect() as con:
        con.execute(
            "INSERT INTO settings(key,value) VALUES('default_markup',?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (str(value),),
        )


# ---------- ячейки ----------

def normalize_cell_code(code: str) -> str:
    """Принимает «С1-П2», «c1-p2», «1-2», «1/2», «C1 П2» и приводит к С1-П2."""
    import re

    s = (code or "").strip().upper()
    s = s.replace("C", "С").replace("P", "П")  # латиница → кириллица
    nums = re.findall(r"\d+", s)
    if len(nums) == 2:
        return cell_code(int(nums[0]), int(nums[1]))
    return s


def list_cells() -> list[dict]:
    with connect() as con:
        rows = con.execute(
            """SELECT c.*, COUNT(i.id) AS items, COALESCE(SUM(i.qty),0) AS total_qty
               FROM cells c LEFT JOIN items i ON i.cell_id = c.id
               GROUP BY c.id ORDER BY c.rack, c.level"""
        ).fetchall()
        return [dict(r) for r in rows]


def get_cell(code: str) -> dict | None:
    with connect() as con:
        row = con.execute(
            "SELECT * FROM cells WHERE code=?", (normalize_cell_code(code),)
        ).fetchone()
        return dict(row) if row else None


def add_cell(rack: int, level: int, note: str = "") -> dict:
    if rack < 1 or level < 1:
        raise SkladError("Номер стеллажа и полки должен быть больше нуля")
    code = cell_code(rack, level)
    with connect() as con:
        if con.execute("SELECT 1 FROM cells WHERE code=?", (code,)).fetchone():
            raise SkladError(f"Ячейка {code} уже есть")
        con.execute(
            "INSERT INTO cells(code, rack, level, note) VALUES (?,?,?,?)",
            (code, rack, level, note),
        )
    return get_cell(code)


def delete_cell(code: str) -> None:
    cell = get_cell(code)
    if not cell:
        raise SkladError("Ячейка не найдена")
    with connect() as con:
        if con.execute("SELECT 1 FROM items WHERE cell_id=? AND qty>0", (cell["id"],)).fetchone():
            raise SkladError("В ячейке есть товар — сначала переместите его")
        con.execute("DELETE FROM cells WHERE id=?", (cell["id"],))


def _cell_id(con, code: str | None) -> int | None:
    if not code:
        return None
    norm = normalize_cell_code(code)
    row = con.execute("SELECT id FROM cells WHERE code=?", (norm,)).fetchone()
    if not row:
        raise SkladError(f"Ячейки «{code}» нет. Пример правильного кода: С1-П2")
    return row["id"]


# ---------- товары ----------

ITEM_SELECT = """
SELECT i.*, c.code AS cell
FROM items i LEFT JOIN cells c ON c.id = i.cell_id
"""


def _decorate(row, default_markup: float) -> dict:
    d = dict(row)
    markup = d["markup"] if d["markup"] is not None else default_markup
    d["markup_effective"] = markup
    d["min_price"] = round(d["cost_price"] * (1 + markup / 100), 2)
    d["low"] = d["min_qty"] > 0 and d["qty"] <= d["min_qty"]
    return d


def search_items(q: str = "", cell: str = "", low_only: bool = False, limit: int = 200) -> list[dict]:
    dm = get_default_markup()
    sql = ITEM_SELECT + " WHERE 1=1"
    args: list = []
    if q:
        like = f"%{q.strip().lower()}%"
        sql += (" AND (lower(i.name) LIKE ? OR lower(i.brand) LIKE ? "
                "OR lower(COALESCE(i.barcode,'')) LIKE ? OR lower(COALESCE(c.code,'')) LIKE ?)")
        args += [like, like, like, like]
    if cell:
        sql += " AND c.code = ?"
        args.append(normalize_cell_code(cell))
    if low_only:
        sql += " AND i.min_qty > 0 AND i.qty <= i.min_qty"
    sql += " ORDER BY i.name LIMIT ?"
    args.append(limit)
    with connect() as con:
        # lower() в SQLite не понимает кириллицу — регистрируем свою функцию
        con.create_function("lower", 1, lambda s: s.lower() if isinstance(s, str) else s)
        return [_decorate(r, dm) for r in con.execute(sql, args).fetchall()]


def get_item(item_id: int) -> dict | None:
    with connect() as con:
        row = con.execute(ITEM_SELECT + " WHERE i.id=?", (item_id,)).fetchone()
    return _decorate(row, get_default_markup()) if row else None


def find_by_code(code: str) -> dict | None:
    """Ищет товар по штрихкоду/QR. Возвращает None, если не найден."""
    code = (code or "").strip()
    if not code:
        return None
    with connect() as con:
        row = con.execute(ITEM_SELECT + " WHERE i.barcode=?", (code,)).fetchone()
    return _decorate(row, get_default_markup()) if row else None


def _num(value, field: str, allow_none: bool = False):
    if value is None or value == "":
        if allow_none:
            return None
        return 0.0
    try:
        v = float(str(value).replace(",", ".").replace(" ", ""))
    except ValueError:
        raise SkladError(f"Поле «{field}» должно быть числом")
    if v < 0:
        raise SkladError(f"Поле «{field}» не может быть отрицательным")
    return v


def create_item(data: dict, who: str = "") -> dict:
    name = (data.get("name") or "").strip()
    if not name:
        raise SkladError("Укажите название товара")
    barcode = (data.get("barcode") or "").strip() or None
    qty = _num(data.get("qty"), "Количество")
    ts = now()
    with connect() as con:
        if barcode and con.execute("SELECT 1 FROM items WHERE barcode=?", (barcode,)).fetchone():
            raise SkladError(f"Товар со штрихкодом {barcode} уже есть")
        cur = con.execute(
            """INSERT INTO items(barcode,name,brand,qty,cost_price,markup,min_qty,cell_id,note,created_at,updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (
                barcode, name, (data.get("brand") or "").strip(), qty,
                _num(data.get("cost_price"), "Себестоимость"),
                _num(data.get("markup"), "Наценка", allow_none=True),
                _num(data.get("min_qty"), "Мин. остаток"),
                _cell_id(con, data.get("cell")), (data.get("note") or "").strip(), ts, ts,
            ),
        )
        item_id = cur.lastrowid
        _log(con, item_id, name, "create", qty, qty, None, data.get("cell"), who, "Новый товар")
    return get_item(item_id)


UPDATABLE = {"barcode", "name", "brand", "cost_price", "markup", "min_qty", "note"}


def update_item(item_id: int, data: dict, who: str = "") -> dict:
    item = get_item(item_id)
    if not item:
        raise SkladError("Товар не найден")
    sets, args = [], []
    for key in UPDATABLE & data.keys():
        val = data[key]
        if key in ("cost_price", "min_qty"):
            val = _num(val, key)
        elif key == "markup":
            val = _num(val, "Наценка", allow_none=True)
        elif key == "barcode":
            val = (val or "").strip() or None
        else:
            val = (val or "").strip()
            if key == "name" and not val:
                raise SkladError("Название не может быть пустым")
        sets.append(f"{key}=?")
        args.append(val)
    with connect() as con:
        if "barcode" in data and data["barcode"]:
            dup = con.execute(
                "SELECT 1 FROM items WHERE barcode=? AND id<>?", (data["barcode"].strip(), item_id)
            ).fetchone()
            if dup:
                raise SkladError("Такой штрихкод уже у другого товара")
        if sets:
            sets.append("updated_at=?")
            args += [now(), item_id]
            con.execute(f"UPDATE items SET {', '.join(sets)} WHERE id=?", args)
    if "cell" in data and (data["cell"] or None) != item["cell"]:
        move_item(item_id, data["cell"], who)
    if "qty" in data and _num(data["qty"], "Количество") != item["qty"]:
        adjust_qty(item_id, _num(data["qty"], "Количество"), who, "Правка карточки")
    return get_item(item_id)


def delete_item(item_id: int, who: str = "") -> None:
    item = get_item(item_id)
    if not item:
        raise SkladError("Товар не найден")
    with connect() as con:
        _log(con, item_id, item["name"], "delete", item["qty"], 0, item["cell"], None, who, "Удалён")
        con.execute("DELETE FROM items WHERE id=?", (item_id,))


def stock_in(item_id: int, qty, who: str = "", comment: str = "") -> dict:
    qty = _num(qty, "Количество")
    if qty <= 0:
        raise SkladError("Количество должно быть больше нуля")
    item = get_item(item_id)
    if not item:
        raise SkladError("Товар не найден")
    new_qty = item["qty"] + qty
    with connect() as con:
        con.execute("UPDATE items SET qty=?, updated_at=? WHERE id=?", (new_qty, now(), item_id))
        _log(con, item_id, item["name"], "in", qty, new_qty, None, item["cell"], who, comment)
    return get_item(item_id)


def stock_out(item_id: int, qty, who: str = "", comment: str = "") -> dict:
    qty = _num(qty, "Количество")
    if qty <= 0:
        raise SkladError("Количество должно быть больше нуля")
    item = get_item(item_id)
    if not item:
        raise SkladError("Товар не найден")
    if qty > item["qty"]:
        raise SkladError(f"На складе только {fmt(item['qty'])} шт. — нельзя списать {fmt(qty)}")
    new_qty = item["qty"] - qty
    with connect() as con:
        con.execute("UPDATE items SET qty=?, updated_at=? WHERE id=?", (new_qty, now(), item_id))
        _log(con, item_id, item["name"], "out", qty, new_qty, item["cell"], None, who, comment)
    return get_item(item_id)


def adjust_qty(item_id: int, new_qty, who: str = "", comment: str = "Инвентаризация") -> dict:
    new_qty = _num(new_qty, "Количество")
    item = get_item(item_id)
    if not item:
        raise SkladError("Товар не найден")
    with connect() as con:
        con.execute("UPDATE items SET qty=?, updated_at=? WHERE id=?", (new_qty, now(), item_id))
        _log(con, item_id, item["name"], "adjust", new_qty - item["qty"], new_qty,
             None, None, who, comment)
    return get_item(item_id)


def move_item(item_id: int, cell: str | None, who: str = "") -> dict:
    item = get_item(item_id)
    if not item:
        raise SkladError("Товар не найден")
    with connect() as con:
        cid = _cell_id(con, cell)
        new_code = normalize_cell_code(cell) if cell else None
        con.execute("UPDATE items SET cell_id=?, updated_at=? WHERE id=?", (cid, now(), item_id))
        _log(con, item_id, item["name"], "move", 0, item["qty"], item["cell"], new_code, who, "")
    return get_item(item_id)


# ---------- журнал и сводка ----------

def _log(con, item_id, name, kind, qty, qty_after, cell_from, cell_to, who, comment):
    con.execute(
        """INSERT INTO movements(item_id,item_name,kind,qty,qty_after,cell_from,cell_to,who,comment,ts)
           VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (item_id, name, kind, qty, qty_after,
         normalize_cell_code(cell_from) if cell_from else None,
         normalize_cell_code(cell_to) if cell_to else None, who, comment or "", now()),
    )


def movements(limit: int = 100, item_id: int | None = None) -> list[dict]:
    sql, args = "SELECT * FROM movements", []
    if item_id:
        sql += " WHERE item_id=?"
        args.append(item_id)
    sql += " ORDER BY id DESC LIMIT ?"
    args.append(limit)
    with connect() as con:
        return [dict(r) for r in con.execute(sql, args).fetchall()]


def summary() -> dict:
    dm = get_default_markup()
    with connect() as con:
        rows = con.execute("SELECT qty, cost_price, markup, min_qty FROM items").fetchall()
        cells_used = con.execute(
            "SELECT COUNT(DISTINCT cell_id) FROM items WHERE cell_id IS NOT NULL AND qty>0"
        ).fetchone()[0]
        cells_total = con.execute("SELECT COUNT(*) FROM cells").fetchone()[0]
    cost = sum(r["qty"] * r["cost_price"] for r in rows)
    sale = sum(
        r["qty"] * r["cost_price"] * (1 + (r["markup"] if r["markup"] is not None else dm) / 100)
        for r in rows
    )
    low = sum(1 for r in rows if r["min_qty"] > 0 and r["qty"] <= r["min_qty"])
    return {
        "items": len(rows),
        "total_qty": sum(r["qty"] for r in rows),
        "cost_value": round(cost, 2),
        "sale_value": round(sale, 2),
        "low": low,
        "cells_used": cells_used,
        "cells_total": cells_total,
        "default_markup": dm,
    }


KIND_RU = {
    "in": "Приход", "out": "Расход", "move": "Перемещение",
    "adjust": "Корректировка", "create": "Создан", "delete": "Удалён",
}


def fmt(x: float) -> str:
    """12.0 → «12», 12.5 → «12,5», 1500000 → «1 500 000»."""
    if x is None:
        return ""
    if float(x).is_integer():
        return f"{int(x):,}".replace(",", " ")
    return f"{x:,.2f}".replace(",", " ").replace(".", ",").rstrip("0").rstrip(",")
