"""Запуск склада: портал + телеграм-бот + (по желанию) туннель в интернет.

    python main.py            — обычный запуск
    python main.py --no-browser
"""
import sys
import threading
import time
import webbrowser

import uvicorn

from app import auth, config, db, tunnel


def main() -> None:
    # консоль Windows по умолчанию не понимает эмодзи и кириллицу в UTF-8
    for stream in (sys.stdout, sys.stderr):
        if stream and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    db.init_db()
    new_password = auth.ensure_password()

    url = f"http://127.0.0.1:{config.PORT}"
    print("=" * 56)
    print("  📦 СКЛАД запущен")
    print(f"  На этом компьютере: {url}")
    print(f"  Логин: {config.ADMIN_USER}")
    if new_password:
        print(f"  Пароль: {new_password}   (сохранён в data/ПАРОЛЬ.txt)")
    print("  Телеграм-бот:", "включён" if config.TELEGRAM_TOKEN else "выключен (нет TELEGRAM_TOKEN в .env)")
    print("  Закрыть программу: закройте это окно или Ctrl+C")
    print("=" * 56)

    if config.TUNNEL:
        tunnel.start(config.PORT)

    if "--no-browser" not in sys.argv:
        threading.Thread(target=lambda: (time.sleep(1.5), webbrowser.open(url)), daemon=True).start()

    try:
        from app.web import app
        uvicorn.run(app, host=config.HOST, port=config.PORT, log_level="warning")
    finally:
        tunnel.stop()


if __name__ == "__main__":
    main()
