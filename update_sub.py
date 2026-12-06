import base64
import json
import os
import re
import socket
import subprocess
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import parse_qs, unquote, urlparse

# Расширенный пул открытых источников VLESS
SOURCES = [
    "https://raw.githubusercontent.com/barry-far/V2ray-Config/main/Sub1.txt",
    "https://raw.githubusercontent.com/barry-far/V2ray-Config/main/Sub2.txt",
    "https://raw.githubusercontent.com/Epodonios/v2ray-configs/main/Sub1-VLESS.txt",
    "https://raw.githubusercontent.com/mahdibland/V2RayAggregator/master/sub/splitted/vless.txt",
    "https://raw.githubusercontent.com/yebekhe/TVC/main/subscriptions/xray/normal/vless",
]

# Регионы, которые отсекаем сразу до проверки
BLOCKED_TAGS = ["RU", "BY", "KZ", "CN", "IR", "HK", "MO", "Russia", "Belarus", "China", "Iran", "Hong Kong"]
XRAY_BIN = "./xray"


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
    except Exception:
        return []


def get_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def build_xray_config(link: str, socks_port: int) -> dict | None:
    try:
        parsed = urlparse(link)
        if parsed.scheme != "vless" or not parsed.hostname or not parsed.username:
            return None

        params = {k: v[0] for k, v in parse_qs(parsed.query).items()}
        security = params.get("security", "none")
        net_type = params.get("type", "tcp")

        stream_settings = {
            "network": net_type,
            "security": security,
        }

        if security == "tls":
            stream_settings["tlsSettings"] = {
                "serverName": params.get("sni", parsed.hostname),
                "allowInsecure": False,
                "fingerprint": params.get("fp", "chrome"),
            }
        elif security == "reality":
            pbk = params.get("pbk", "")
            if not pbk:
                return None
            stream_settings["realitySettings"] = {
                "serverName": params.get("sni", parsed.hostname),
                "fingerprint": params.get("fp", "chrome"),
                "publicKey": pbk,
                "shortId": params.get("sid", ""),
                "spiderX": params.get("spx", "/"),
            }

        if net_type == "ws":
            stream_settings["wsSettings"] = {
                "path": params.get("path", "/"),
                "headers": {"Host": params.get("host", params.get("sni", parsed.hostname))},
            }
        elif net_type == "grpc":
            stream_settings["grpcSettings"] = {
                "serviceName": params.get("serviceName", ""),
            }

        user_obj = {
            "id": parsed.username,
            "encryption": params.get("encryption", "none"),
        }
        if params.get("flow"):
            user_obj["flow"] = params["flow"]

        return {
            "log": {"loglevel": "none"},
            "inbounds": [
                {
                    "port": socks_port,
                    "listen": "127.0.0.1",
                    "protocol": "socks",
                    "settings": {"udp": True},
                }
            ],
            "outbounds": [
                {
                    "protocol": "vless",
                    "settings": {
                        "vnext": [
                            {
                                "address": parsed.hostname,
                                "port": parsed.port or 443,
                                "users": [user_obj],
                            }
                        ]
                    },
                    "streamSettings": stream_settings,
                }
            ],
        }
    except Exception:
        return None


def verify_gemini_access(link: str) -> tuple[float, str] | None:
    remark = unquote(urlparse(link).fragment or "")
    if any(tag.lower() in remark.lower() for tag in BLOCKED_TAGS):
        return None

    socks_port = get_free_port()
    config = build_xray_config(link, socks_port)
    if not config:
        return None

    cfg_path = f"/tmp/xray_{socks_port}.json"
    proc = None
    try:
        with open(cfg_path, "w", encoding="utf-8") as f:
            json.dump(config, f)

        proc = subprocess.Popen(
            [XRAY_BIN, "run", "-c", cfg_path],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        time.sleep(0.6)  # Даем ядру время поднять локальный порт

        start_time = time.monotonic()
        # Проверяем реальный ответ от Gemini через curl + socks5h (с резолвингом DNS на стороне прокси)
        cmd = [
            "curl",
            "-s",
            "-L",
            "--max-time",
            "6",
            "--socks5-hostname",
            f"127.0.0.1:{socks_port}",
            "-A",
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "https://gemini.google.com/app",
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=8)
        latency = round((time.monotonic() - start_time) * 1000)

        html = res.stdout
        # Отсекаем пустые ответы и страницы с геоблокировкой Google
        if res.returncode == 0 and len(html) > 2000 and "not available in your country" not in html.lower():
            # Переименовываем тег узла для красоты в Happ (добавляем реальный пинг)
            clean_link = link.split("#")[0] + f"#Gemini_{latency}ms"
            return (latency, clean_link)
    except Exception:
        pass
    finally:
        if proc:
            proc.terminate()
            proc.wait(timeout=2)
        if os.path.exists(cfg_path):
            os.remove(cfg_path)

    return None


def main():
    raw_links = set()
    for src in SOURCES:
        raw_links.update(fetch_raw_links(src))

    print(f"Всего найдено уникальных VLESS: {len(raw_links)}")

    # Проверяем до 250 кандидатов параллельно
    candidates = list(raw_links)[:250]
    verified = []

    with ThreadPoolExecutor(max_workers=20) as pool:
        for res in pool.map(verify_gemini_access, candidates):
            if res:
                verified.append(res)
                print(f"[OK] {res[1].split('#')[1]}")
            if len(verified) >= 25:  # Нам хватит 25 железобетонных серверов
                break

    # Сортируем от самого быстрого к более медленному
    verified.sort(key=lambda x: x[0])
    final_links = [item[1] for item in verified]

    print(f"Итого в подписку попало: {len(final_links)} узлов")

    if final_links:
        b64_sub = base64.b64encode("\n".join(final_links).encode("utf-8")).decode("utf-8")
        with open("sub.txt", "w", encoding="utf-8") as f:
            f.write(b64_sub)


if __name__ == "__main__":
    main()