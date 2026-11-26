"""Выгрузка и загрузка остатков и цен в Excel."""
from io import BytesIO

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from . import db

COLUMNS = [
    ("barcode", "Штрихкод"),
    ("name", "Название"),
    ("brand", "Бренд"),
    ("qty", "Количество"),
    ("cell", "Ячейка"),
    ("cost_price", "Себестоимость"),
    ("markup", "Наценка %"),
    ("min_price", "Мин. цена продажи"),
    ("min_qty", "Мин. остаток"),
    ("note", "Примечание"),
]

# Синонимы заголовков при загрузке — чтобы подходили и чужие таблицы
ALIASES = {
    "barcode": ["штрихкод", "штрих-код", "код", "barcode", "qr", "артикул"],
    "name": ["название", "наименование", "товар", "name"],
    "brand": ["бренд", "марка", "производитель", "brand"],
    "qty": ["количество", "кол-во", "остаток", "qty"],
    "cell": ["ячейка", "место", "место хранения", "cell"],
    "cost_price": ["себестоимость", "закупочная цена", "закупка", "цена закупки", "cost"],
    "markup": ["наценка %", "наценка", "markup"],
    "min_qty": ["мин. остаток", "минимальный остаток", "min_qty"],
    "note": ["примечание", "комментарий", "note"],
}


def export_xlsx() -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Остатки"
    ws.append([title for _, title in COLUMNS])
    head_fill = PatternFill("solid", fgColor="1F4E78")
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = head_fill
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

    dm = db.get_default_markup()
    for item in db.search_items(limit=100000):
        row = []
        for key, _ in COLUMNS:
            val = item.get(key)
            if key == "markup" and val is None:
                val = None  # пусто = наценка по умолчанию
            row.append(val)
        ws.append(row)
        r = ws.max_row
        # мин. цена — формулой, чтобы пересчитывалась в Excel
        ws.cell(r, 8).value = f"=ROUND(F{r}*(1+IF(G{r}=\"\",{dm},G{r})/100),2)"
        if item["low"]:
            ws.cell(r, 4).fill = PatternFill("solid", fgColor="F8CBAD")

    widths = [18, 40, 16, 12, 10, 15, 12, 18, 13, 30]
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    for r in range(2, ws.max_row + 1):
        for c in (6, 8):
            ws.cell(r, c).number_format = "#,##0.00"

    info = wb.create_sheet("Справка")
    info.append(["Наценка по умолчанию, %", dm])
    info.append(["Пустая «Наценка %» в строке = используется наценка по умолчанию"])
    info.append(["При загрузке товары ищутся по штрихкоду, а без него — по названию"])

    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _match_headers(header_row) -> dict[int, str]:
    mapping = {}
    for idx, value in enumerate(header_row):
        h = str(value or "").strip().lower()
        for key, names in ALIASES.items():
            if h in names and key not in mapping.values():
                mapping[idx] = key
                break
    return mapping


def import_xlsx(content: bytes, who: str = "") -> dict:
    """Загружает таблицу. Существующие товары обновляет, новые создаёт.

    Количество из файла считается фактическим остатком (как при инвентаризации).
    """
    try:
        wb = load_workbook(BytesIO(content), data_only=True)
    except Exception:
        raise db.SkladError("Не удалось открыть файл. Нужен Excel в формате .xlsx")
    ws = wb.worksheets[0]
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        raise db.SkladError("Файл пустой")
    mapping = _match_headers(rows[0])
    if "name" not in mapping.values() and "barcode" not in mapping.values():
        raise db.SkladError("Не найден столбец «Название» или «Штрихкод» в первой строке")

    created = updated = 0
    errors: list[str] = []
    for n, row in enumerate(rows[1:], start=2):
        data = {}
        for idx, key in mapping.items():
            if idx < len(row):
                val = row[idx]
                if isinstance(val, float) and key == "barcode" and val.is_integer():
                    val = int(val)  # Excel превращает штрихкоды в числа
                data[key] = "" if val is None else str(val).strip() if key in (
                    "barcode", "name", "brand", "cell", "note") else val
        if not any(str(v).strip() for v in data.values() if v is not None):
            continue
        try:
            existing = db.find_by_code(data.get("barcode", ""))
            if not existing and data.get("name") and not data.get("barcode"):
                same = [i for i in db.search_items(q=data["name"], limit=50)
                        if i["name"].lower() == data["name"].lower()]
                existing = same[0] if len(same) == 1 else None
            if existing:
                db.update_item(existing["id"], data, who)
                updated += 1
            else:
                db.create_item(data, who)
                created += 1
        except db.SkladError as e:
            errors.append(f"Строка {n}: {e}")
    return {"created": created, "updated": updated, "errors": errors[:50]}
