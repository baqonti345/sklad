"""Настройки приложения. Читаются из файла .env рядом с программой."""
import os
import secrets
import sys
from pathlib import Path


def base_dir() -> Path:
    """Папка, где лежит программа (.exe или исходники)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def resource_dir() -> Path:
    """Папка с ресурсами (static) — внутри .exe это временная папка PyInstaller."""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS"))
    return Path(__file__).resolve().parent.parent


def _load_env(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


BASE_DIR = base_dir()
_load_env(BASE_DIR / ".env")

DATA_DIR = Path(os.environ.get("SKLAD_DATA_DIR", BASE_DIR / "data"))
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "sklad.db"

HOST = os.environ.get("SKLAD_HOST", "127.0.0.1")
PORT = int(os.environ.get("SKLAD_PORT", "8000"))

# Логин и пароль для входа в портал
ADMIN_USER = os.environ.get("ADMIN_USER", "admin")
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")

# Структура склада по умолчанию (создаётся при первом запуске)
RACKS = int(os.environ.get("RACKS", "9"))
LEVELS = int(os.environ.get("LEVELS", "4"))
DEFAULT_MARKUP = float(os.environ.get("DEFAULT_MARKUP", "20"))

# Телеграм-бот
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "")
TELEGRAM_ALLOWED_IDS = {
    int(x) for x in os.environ.get("TELEGRAM_ALLOWED_IDS", "").replace(" ", "").split(",") if x
}

# Туннель Cloudflare для доступа из интернета (1 = включить)
TUNNEL = os.environ.get("TUNNEL", "0") == "1"


def secret_key() -> str:
    """Ключ для подписи сессий: генерируется один раз и хранится в data/."""
    path = DATA_DIR / ".secret_key"
    if path.exists():
        return path.read_text().strip()
    key = secrets.token_urlsafe(48)
    path.write_text(key)
    return key
