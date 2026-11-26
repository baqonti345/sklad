"""Пароль для входа в портал. Хранится только хэш."""
import hashlib
import hmac
import secrets

from . import config, db


def _hash(password: str, salt: bytes) -> str:
    dk = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 200_000)
    return salt.hex() + "$" + dk.hex()


def _get(key: str) -> str | None:
    with db.connect() as con:
        row = con.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row["value"] if row else None


def _set(key: str, value: str) -> None:
    with db.connect() as con:
        con.execute(
            "INSERT INTO settings(key,value) VALUES(?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )


def ensure_password() -> str | None:
    """При первом запуске задаёт пароль. Возвращает новый пароль, если он сгенерирован."""
    if _get("admin_hash"):
        return None
    password = config.ADMIN_PASSWORD
    generated = None
    if not password:
        password = generated = secrets.token_urlsafe(8)
        (config.DATA_DIR / "ПАРОЛЬ.txt").write_text(
            f"Логин: {config.ADMIN_USER}\nПароль: {password}\n"
            "Смените пароль в портале: Ещё → Сменить пароль. Потом удалите этот файл.\n",
            encoding="utf-8",
        )
    set_password(password)
    return generated


def set_password(password: str) -> None:
    if len(password) < 6:
        raise db.SkladError("Пароль должен быть не короче 6 символов")
    _set("admin_hash", _hash(password, secrets.token_bytes(16)))


def check(username: str, password: str) -> bool:
    stored = _get("admin_hash")
    if not stored or "$" not in stored:
        return False
    salt_hex, _ = stored.split("$", 1)
    ok_pass = hmac.compare_digest(_hash(password, bytes.fromhex(salt_hex)), stored)
    ok_user = hmac.compare_digest(username.strip().lower(), config.ADMIN_USER.lower())
    return ok_pass and ok_user
