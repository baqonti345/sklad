"""Доступ из интернета через бесплатный туннель Cloudflare (cloudflared).

Программа сама запускает cloudflared и узнаёт публичную ссылку вида
https://что-то.trycloudflare.com. Ссылка меняется при каждом запуске —
бот присылает актуальную по команде /link.
"""
import re
import shutil
import subprocess
import threading

from . import config

public_url: str | None = None
_proc: subprocess.Popen | None = None
_listeners = []

URL_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com")


def find_cloudflared() -> str | None:
    local = config.BASE_DIR / "cloudflared.exe"
    if local.exists():
        return str(local)
    return shutil.which("cloudflared")


def on_url(callback) -> None:
    """Вызвать callback(url), когда ссылка станет известна."""
    _listeners.append(callback)


def start(port: int) -> bool:
    global _proc
    exe = find_cloudflared()
    if not exe:
        print("[туннель] cloudflared не найден — доступ только с этого компьютера/сети.")
        print("          Скачайте cloudflared.exe и положите рядом с программой (см. README).")
        return False
    flags = subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0
    _proc = subprocess.Popen(
        [exe, "tunnel", "--no-autoupdate", "--url", f"http://127.0.0.1:{port}"],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, creationflags=flags,
    )
    threading.Thread(target=_read_output, daemon=True).start()
    return True


def _read_output() -> None:
    global public_url
    assert _proc and _proc.stdout
    for line in _proc.stdout:
        m = URL_RE.search(line)
        if m and not public_url:
            public_url = m.group(0)
            print(f"\n[туннель] Ссылка для телефона: {public_url}\n")
            for cb in _listeners:
                try:
                    cb(public_url)
                except Exception as e:  # уведомление не должно ронять программу
                    print("[туннель] ошибка уведомления:", e)


def stop() -> None:
    if _proc and _proc.poll() is None:
        _proc.terminate()
