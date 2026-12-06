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
from urllib.parse import parse_qs, unquote, urlencode, urlparse, urlunparse

SOURCES = [
    "https://raw.githubusercontent.com/barry-far/V2ray-Config/main/Sub1.txt",
    "https://raw.githubusercontent.com/barry-far/V2ray-Config/main/Sub2.txt",
    "https://raw.githubusercontent.com/Epodonios/v2ray-configs/main/Sub1-VLESS.txt",
    "https://raw.githubusercontent.com/mahdibland/V2RayAggregator/master/sub/splitted/vless.txt",
    "https://raw.githubusercontent.com/yebekhe/TVC/main/subscriptions/xray/normal/vless",
]

BLOCKED_TAGS = [
    "RU", "BY", "KZ", "CN", "IR", "HK", "MO",
    "Russia", "Belarus", "China", "Iran", "Hong Kong",
]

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
    try:
        parsed = urlparse(link)
        if parsed.scheme != "vless" or not parsed.hostname or not parsed.username:
            return None

        remark = unquote(parsed.fragment or "")
        if any(tag.lower() in remark.lower() for tag in BLOCKED_TAGS):
            return None

        params = {k: v[0] for k, v in parse_qs(parsed.query, keep_blank_values=True).items()}

        if params.get("security", "").lower() != "reality":
            return None

        net_type = params.get("type", "tcp").lower()
        if net_type not in ALLOWED_TYPES:
            return None

        pbk = params.get("pbk", "").strip()
        sni = params.get("sni", "").strip().lower()
        if len(pbk) < 40 or not sni:
            return None

        if any(bad in sni for bad in BLOCKED_SNI):
            return None

        if not params.get("fp", "").strip():
            params["fp"] = "chrome"

        clean_query = urlencode(params)
        clean_url = urlunparse((
            parsed.scheme,
            parsed.netloc,
            parsed.path,
            parsed.params,
            clean_query,
            "",
        ))

        return clean_url, {
            "host": parsed.hostname,
            "port": parsed.port or 443,
            "uuid": parsed.username,
            "params": params,
            "net_type": net_type,
        }
    except Exception:
        return None


def build_xray_config(meta: dict, socks_port: int) -> dict:
    p = meta["params"]
    stream_settings = {
        "network": meta["net_type"],
        "security": "reality",
        "realitySettings": {
            "serverName": p["sni"],
            "fingerprint": p["fp"],
            "publicKey": p["pbk"],
            "shortId": p.get("sid", ""),
            "spiderX": p.get("spx", "/"),
        },
    }

    if meta["net_type"] == "grpc":
        stream_settings["grpcSettings"] = {
            "serviceName": p.get("serviceName", ""),
        }

    user_obj = {
        "id": meta["uuid"],
        "encryption": p.get("encryption", "none") or "none",
    }
    if p.get("flow"):
        user_obj["flow"] = p["flow"]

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
                            "address": meta["host"],
                            "port": meta["port"],
                            "users": [user_obj],
                        }
                    ]
                },
                "streamSettings": stream_settings,
            }
        ],
    }


def verify_node(item: tuple[str, dict]) -> tuple[int, str] | None:
    clean_url, meta = item
    socks_port = get_free_port()
    config = build_xray_config(meta, socks_port)

    fd, cfg_path = tempfile.mkstemp(prefix="xray_", suffix=".json")
    os.close(fd)
    proc = None

    try:
        with open(cfg_path, "w", encoding="utf-8") as f:
            json.dump(config, f)

        proc = subprocess.Popen(
            [XRAY_BIN, "run", "-c", cfg_path],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

        if not wait_for_port(socks_port, timeout=2.5):
            return None

        yt_cmd = [
            "curl", "-s", "-o", os.devnull, "-w", "%{http_code}",
            "--max-time", "4",
            "--socks5-hostname", f"127.0.0.1:{socks_port}",
            "https://www.youtube.com/generate_204",
        ]
        yt_res = subprocess.run(yt_cmd, capture_output=True, text=True, timeout=6)
        if yt_res.stdout.strip() != "204":
            return None

        start_time = time.monotonic()
        gem_cmd = [
            "curl", "-s", "-L",
            "--max-time", "6",
            "--socks5-hostname", f"127.0.0.1:{socks_port}",
            "-A", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
            "https://gemini.google.com/app",
        ]
        gem_res = subprocess.run(gem_cmd, capture_output=True, text=True, timeout=8)
        latency = round((time.monotonic() - start_time) * 1000)

        html = gem_res.stdout
        if gem_res.returncode == 0 and len(html) > 2000 and "not available in your country" not in html.lower():
            final_link = f"{clean_url}#Gemini_{latency}ms"
            return (latency, final_link)

    except Exception:
        pass
    finally:
        if proc:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
        if os.path.exists(cfg_path):
            os.remove(cfg_path)

    return None


def main():
    raw_links = set()
    for src in SOURCES:
        raw_links.update(fetch_raw_links(src))

    print(f"Всего скачано уникальных VLESS: {len(raw_links)}")

    filtered_by_endpoint = {}
    for link in raw_links:
        res = normalize_and_filter(link)
        if res:
            _, meta = res
            key = f"{meta['host']}:{meta['port']}"
            if key not in filtered_by_endpoint:
                filtered_by_endpoint[key] = res

    candidates = list(filtered_by_endpoint.values())
    random.shuffle(candidates)
    candidates = candidates[:600]

    print(f"После строгого фильтра Reality + дедупликации: {len(filtered_by_endpoint)} (тестируем {len(candidates)})")

    verified = []
    pool = ThreadPoolExecutor(max_workers=30)
    try:
        futures = [pool.submit(verify_node, c) for c in candidates]
        for fut in as_completed(futures):
            res = fut.result()
            if res:
                verified.append(res)
                print(f"[OK] {res[1].split('#')[1]}")
                if len(verified) >= 25:
                    break
    finally:
        pool.shutdown(wait=False, cancel_futures=True)

    verified.sort(key=lambda x: x[0])
    final_links = [item[1] for item in verified]
    print(f"Итого отобрано рабочих узлов: {len(final_links)}")

    if final_links:
        b64_sub = base64.b64encode("\n".join(final_links).encode("utf-8")).decode("utf-8")
        with open("sub.txt", "w", encoding="utf-8") as f:
            f.write(b64_sub)
        print("Файл sub.txt успешно обновлен.")
    else:
        print("Рабочих узлов не найдено, старый sub.txt не перезаписан.")


if __name__ == "__main__":
    main()
