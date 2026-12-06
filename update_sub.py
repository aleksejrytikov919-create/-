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

SOURCES = [
    "https://cdn.jsdelivr.net/gh/indelingDanil/MyAppVPN-subs@output/reality.txt",
    "https://raw.githubusercontent.com/igareck/vpn-configs-for-russia/main/BLACK_VLESS_RUS.txt",
    "https://raw.githubusercontent.com/igareck/vpn-configs-for-russia/main/BLACK_VLESS_RUS_mobile.txt",
    "https://raw.githubusercontent.com/igareck/vpn-configs-for-russia/main/Vless-Reality-White-Lists-Rus-Mobile.txt",
    "https://raw.githubusercontent.com/aviamastersgh/vpn-free-russia/main/verified_configs.txt",
]

BLOCKED_EXIT_COUNTRIES = {"RU", "BY", "CN", "IR", "HK", "MO", "KP", "SY"}
ALLOWED_SECURITY = {"reality", "tls"}
ALLOWED_TYPES = {"tcp", "grpc", "ws", "xhttp"}

MAX_CANDIDATES = 1000
TARGET_NODES = 50
MAX_WORKERS = 40
XRAY_BIN = "xray.exe" if platform.system() == "Windows" else "./xray"


def fetch_raw_links(url):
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


def get_free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_for_port(port, timeout=2.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                return True
        except OSError:
            time.sleep(0.1)
    return False


def normalize_and_filter(link):
    try:
        parsed = urlparse(link)
        if parsed.scheme != "vless" or not parsed.hostname or not parsed.username:
            return None

        params = {k: v[0] for k, v in parse_qs(parsed.query, keep_blank_values=True).items()}
        security = params.get("security", "").lower()
        net_type = params.get("type", "tcp").lower()

        if security not in ALLOWED_SECURITY or net_type not in ALLOWED_TYPES:
            return None

        if security == "reality":
            pbk = params.get("pbk", "").strip()
            sni = params.get("sni", "").strip()
            if len(pbk) < 30 or not sni:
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
            "security": security,
            "net_type": net_type,
        }
    except Exception:
        return None


def build_xray_config(meta, socks_port):
    p = meta["params"]
    security = meta["security"]
    net_type = meta["net_type"]

    stream_settings = {
        "network": net_type,
        "security": security,
    }

    if security == "reality":
        stream_settings["realitySettings"] = {
            "serverName": p["sni"],
            "fingerprint": p["fp"],
            "publicKey": p["pbk"],
            "shortId": p.get("sid", ""),
            "spiderX": p.get("spx", "/"),
        }
    elif security == "tls":
        stream_settings["tlsSettings"] = {
            "serverName": p.get("sni") or p.get("host") or meta["host"],
            "allowInsecure": True,
            "fingerprint": p["fp"],
        }

    if net_type == "grpc":
        stream_settings["grpcSettings"] = {
            "serviceName": p.get("serviceName", ""),
        }
    elif net_type == "ws":
        ws_headers = {"Host": p["host"]} if p.get("host") else {}
        stream_settings["wsSettings"] = {
            "path": p.get("path", "/"),
            "headers": ws_headers,
        }
    elif net_type == "xhttp":
        stream_settings["xhttpSettings"] = {
            "path": p.get("path", "/"),
            "host": p.get("host", ""),
            "mode": p.get("mode", "auto"),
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


def verify_node(item):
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

        if not wait_for_port(socks_port, timeout=2.0):
            return None

        start_time = time.monotonic()
        trace_cmd = [
            "curl", "-s", "--max-time", "4",
            "--socks5-hostname", f"127.0.0.1:{socks_port}",
            "https://www.cloudflare.com/cdn-cgi/trace",
        ]
        trace_res = subprocess.run(trace_cmd, capture_output=True, text=True, timeout=5)
        match = re.search(r"loc=([A-Z]{2})", trace_res.stdout)
        if not match:
            return None

        country = match.group(1)
        if country in BLOCKED_EXIT_COUNTRIES:
            return None

        yt_cmd = [
            "curl", "-s", "-o", os.devnull, "-w", "%{http_code}",
            "--max-time", "4",
            "--socks5-hostname", f"127.0.0.1:{socks_port}",
            "https://www.youtube.com/generate_204",
        ]
        yt_res = subprocess.run(yt_cmd, capture_output=True, text=True, timeout=5)
        if yt_res.stdout.strip() != "204":
            return None

        gem_cmd = [
            "curl", "-s", "-o", os.devnull,
            "-w", "%{http_code} %{redirect_url}",
            "--max-time", "5",
            "--socks5-hostname", f"127.0.0.1:{socks_port}",
            "https://gemini.google.com/app",
        ]
        gem_res = subprocess.run(gem_cmd, capture_output=True, text=True, timeout=6)
        parts = gem_res.stdout.strip().split(" ", 1)
        code = parts[0] if parts else ""
        redirect_url = parts[1].lower() if len(parts) > 1 else ""

        if code in {"200", "301", "302"} and "unsupported" not in redirect_url:
            latency = round((time.monotonic() - start_time) * 1000)
            final_link = f"{clean_url}#{country}_Gemini_{latency}ms"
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
        links = fetch_raw_links(src)
        print(f"[SRC] {len(links)} шт. из {src}")
        raw_links.update(links)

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
    candidates = candidates[:MAX_CANDIDATES]

    print(f"Уникальных кандидатов: {len(filtered_by_endpoint)}, тестируем: {len(candidates)}")

    verified = []
    pool = ThreadPoolExecutor(max_workers=MAX_WORKERS)
    try:
        futures = [pool.submit(verify_node, c) for c in candidates]
        for fut in as_completed(futures):
            res = fut.result()
            if res:
                verified.append(res)
                print(f"[OK] {res[1].split('#')[1]}")
                if len(verified) >= TARGET_NODES:
                    break
    finally:
        pool.shutdown(wait=False, cancel_futures=True)

    verified.sort(key=lambda x: x[0])
    final_links = [item[1] for item in verified]
    print(f"Итого отобрано: {len(final_links)} узлов")

    if final_links:
        b64_sub = base64.b64encode("\n".join(final_links).encode("utf-8")).decode("utf-8")
        with open("sub.txt", "w", encoding="utf-8") as f:
            f.write(b64_sub)
        print("Файл sub.txt обновлен.")
    else:
        print("Рабочих узлов не найдено, старый sub.txt сохранен.")


if __name__ == "__main__":
    main()
