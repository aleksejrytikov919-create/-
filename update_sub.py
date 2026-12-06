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
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import parse_qs, unquote, urlencode, urlparse, urlunparse

# Открытые источники VLESS-конфигов
SOURCES = [
    "https://raw.githubusercontent.com/barry-far/V2ray-Config/main/Sub1.txt",
    "https://raw.githubusercontent.com/barry-far/V2ray-Config/main/Sub2.txt",
    "https://raw.githubusercontent.com/Epodonios/v2ray-configs/main/Sub1-VLESS.txt",
    "https://raw.githubusercontent.com/mahdibland/V2RayAggregator/master/sub/splitted/vless.txt",
    "https://raw.githubusercontent.com/yebekhe/TVC/main/subscriptions/xray/normal/vless",
]

# Регионы, которые не подходят для Gemini
BLOCKED_TAGS = [
    "RU", "BY", "KZ", "CN", "IR", "HK", "MO",
    "Russia", "Belarus", "China", "Iran", "Hong Kong",
]

# SNI, которые часто режет ТСПУ или которые ведут на мусорные узлы
BLOCKED_SNI = [
    "cloudflare.com", "yahoo.com", "telegram",
    ".ir", ".ru", ".cn", ".top", ".store", ".click", ".xyz", ".site",
]

ALLOWED_TYPES = {"tcp", "grpc"}
XRAY_BIN = "xray.exe" if platform.system() == "Windows" else "./xray"


def fetch_raw_links(url: str) -> list[str]:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=12) as resp:
            content = resp.read().decode("utf-8", errors="ignore").strip()
            if "vless://" not in content:
                try:
                    padded = content + "=" * (-len(content) % 4)
                    content = base64.b64decode(padded).decode("utf-8", errors="ignore")
                except Exception:
                    pass
            return re.findall(r"vless://[^\s\"'<>]+", content)
    except Exception as e:
        print(f"[WARN] Не удалось загрузить {url}: {e}")
        return []


def get_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_for_port(port: int, timeout: float = 2.5) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return True
        except OSError:
            time.sleep(0.1)
    return False


def normalize_and_filter(link: str) -> tuple[str, dict] | None:
    """Фильтрует ключ под РФ (только Reality + tcp/grpc + валидный SNI/pbk) и чинит fp."""
    try:
        parsed = urlparse(link)
        if parsed.scheme != "vless" or not parsed.hostname or not parsed.username:
            return None

        remark = unquote(parsed.fragment or "")
        if any(tag.lower() in remark.lower() for tag in BLOCKED_TAGS):
            return None

        params = {k: v[0] for k, v in parse_qs(parsed.query, keep_blank_values=True).items()}

        # Только Reality
        if params.get("security", "").lower() != "reality":
            return None

        # Только стабильный транспорт (без xhttp/ws)
        net_type = params.get("type", "tcp").lower()
        if net_type not in ALLOWED_TYPES:
            return None

        # Валидный публичный ключ Reality и SNI
        pbk = params.get("pbk", "").strip()
