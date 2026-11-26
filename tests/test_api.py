"""Проверка основных сценариев. Запуск: python -m pytest tests"""
import os
import tempfile

os.environ["SKLAD_DATA_DIR"] = tempfile.mkdtemp()
os.environ["ADMIN_PASSWORD"] = "secret123"
os.environ["TELEGRAM_TOKEN"] = ""

from fastapi.testclient import TestClient  # noqa: E402

from app import db, excel  # noqa: E402
from app.web import app  # noqa: E402


def client():
    c = TestClient(app)
    c.__enter__()
    return c


c = client()


def test_login_required():
    anon = TestClient(app)
    assert anon.get("/api/items").status_code == 401
    assert anon.post("/api/login", json={"username": "admin", "password": "wrong"}).status_code == 401
    r = c.post("/api/login", json={"username": "admin", "password": "secret123"})
    assert r.status_code == 200


def test_cells_created():
    cells = c.get("/api/cells").json()
    assert len(cells) == 36
    assert cells[0]["code"] == "С1-П1"


def test_item_flow():
    r = c.post("/api/items", json={"name": "Фильтр масляный", "barcode": "4600001", "brand": "Mann",
                                    "qty": "10", "cost_price": "2500", "cell": "c1-p2", "min_qty": 3})
    assert r.status_code == 200, r.text
    it = r.json()
    assert it["cell"] == "С1-П2"
    assert it["min_price"] == 3000.0  # наценка 20% по умолчанию

    # поиск по коду, по названию (кириллица в любом регистре), по ячейке
    assert c.get("/api/items/by-code/4600001").json()["type"] == "item"
    assert len(c.get("/api/items", params={"q": "ФИЛЬТР"}).json()) == 1
    cell = c.get("/api/items/by-code/С1-П2").json()
    assert cell["type"] == "cell" and len(cell["items"]) == 1
    assert c.get("/api/items/by-code/999").json()["type"] == "none"

    # приход / расход / защита от минуса
    assert c.post(f"/api/items/{it['id']}/in", json={"qty": 5}).json()["qty"] == 15
    assert c.post(f"/api/items/{it['id']}/out", json={"qty": 13}).json()["low"] is True
    bad = c.post(f"/api/items/{it['id']}/out", json={"qty": 100})
    assert bad.status_code == 400 and "только" in bad.json()["detail"]

    # перемещение и своя наценка
    assert c.post(f"/api/items/{it['id']}/move", json={"cell": "С9-П4"}).json()["cell"] == "С9-П4"
    upd = c.put(f"/api/items/{it['id']}", json={"markup": 50}).json()
    assert upd["min_price"] == 3750.0

    # дубликат штрихкода и несуществующая ячейка
    assert c.post("/api/items", json={"name": "X", "barcode": "4600001"}).status_code == 400
    assert c.post("/api/items", json={"name": "Y", "cell": "С99-П1"}).status_code == 400

    hist = c.get(f"/api/items/{it['id']}").json()["movements"]
    assert [m["kind"] for m in hist][:4] == ["move", "out", "in", "create"]


def test_excel_roundtrip():
    data = c.get("/api/export.xlsx").content
    assert data[:2] == b"PK"
    from io import BytesIO
    from openpyxl import load_workbook
    wb = load_workbook(BytesIO(data))
    ws = wb.active
    ws.append(["4600002", "Свеча зажигания", "NGK", 40, "С2-П1", 1200, None, None, 10, ""])
    ws["D2"] = 7  # меняем остаток существующего товара
    buf = BytesIO()
    wb.save(buf)
    r = c.post("/api/import", files={"file": ("s.xlsx", buf.getvalue())}).json()
    assert r == {"created": 1, "updated": 1, "errors": []}, r
    assert db.find_by_code("4600001")["qty"] == 7
    assert db.find_by_code("4600002")["cell"] == "С2-П1"


def test_summary_and_labels():
    s = c.get("/api/summary").json()
    assert s["items"] == 2 and s["cells_total"] == 36
    page = c.get("/labels?kind=cells")
    assert page.status_code == 200 and page.text.count("<svg") == 36


def test_bot_decoder():
    """Бот должен читать штрихкод с фото."""
    from io import BytesIO

    import qrcode

    from app.bot import decode_image
    buf = BytesIO()
    qrcode.make("4600001").save(buf, format="PNG")
    assert decode_image(buf.getvalue()) == ["4600001"]
