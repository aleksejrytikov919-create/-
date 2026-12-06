import base64
import json
import os
import platform
import random
import re
import socket
import subprocess
import tempfile
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

# Источники, уже отфильтрованные под работу из РФ
SOURCES = [
    "https://cdn.jsdelivr.net/gh/indelingDanil/MyAppVPN-subs@output/reality.txt",
    "https://raw.githubusercontent.com/igareck/vpn-configs-for-russia/main/BLACK_VLESS_RUS.txt",
    "https://raw.githubusercontent.com/igareck/vpn-configs-for-russia/main/BLACK_VLESS_RUS_mobile.txt",
    "https://raw.githubusercontent.com/igareck/vpn-configs-for-russia/main/Vless-Reality-White-Lists-Rus-Mobile.txt",
    "https://raw.githubusercontent.com/aviamastersgh/vpn-free-russia/main/verified_configs.txt",
]

# Страны ВЫХОДНОГО IP, где заблокирован Gemini (SNI .ru при этом НЕ блокируем)
BLOCKED_EXIT_COUNTRIES = {"RU", "BY", "CN", "IR", "HK", "MO", "KP", "SY"}
ALLOWED_SECURITY = {"reality", "tls"}
ALLOWED_TYPES = {"tcp", "grpc", "ws", "xhttp"}

MAX_CANDIDATES = 1000
TARGET_NODES = 50
MAX_WORKERS = 40
XRAY_BIN = "xray.exe" if platform.system() == "Windows" else "./xray"


def fetch_raw_links(url: str) -> list[str]:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            content = resp.read().decode("utf-8", errors="ignore").strip()
            if "vless://" not in content:
                try:
                    padded = content + "=" * (-len(content) % 4)
                    content = base64.b64decode(padded).decode("utf-8", errors="ignore")
                except Exception:
                    pass
            return re.findall(r"vless://[^\s\"'<>]+", content)
    except Exception as e:
        print(f"[WARN] Ошибка загрузки {url}: {e}")
        return []


def get_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_for_port(port: int, timeout: float = 2.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return True
        except OSError:
            time.sleep(0.1)
    return False


def normalize_and_filter(link: str) -> tuple

if __name__ == "__main__":
    main()
