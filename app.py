from __future__ import annotations

import argparse
import asyncio
import ipaddress
import json
import os
import platform
import re
import socket
import subprocess
import tempfile
import time
from dataclasses import asdict, dataclass
from datetime import datetime
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Iterable
from urllib.parse import urlparse
from uuid import uuid4

from inventory import ConflictError, edit_record, merge_observations, name_index, normalize_records
from storage import StorageError, locked, parse_json, read_store, write_store
from subnet import tool_subnet


ROOT = Path(__file__).resolve().parent
STATIC_DIR = ROOT / "static"
NAMES_FILE = ROOT / "device_names.json"
INVENTORY_FILE = ROOT / "inventory.json"
HISTORY_FILE = ROOT / "scan_history.json"
PROFILES_FILE = ROOT / "scan_profiles.json"
MAX_HOSTS = 1024
MAX_HISTORY_ITEMS = 50
DEFAULT_PORTS = [22, 80, 135, 139, 443, 445, 515, 631, 3389, 5000, 5985, 8000, 8080, 9100]
MAX_TOOL_OUTPUT = 12000


@dataclass
class Device:
    ip: str
    device_name: str | None
    name_source: str | None
    hostname: str | None
    mac: str | None
    latency_ms: float | None
    open_ports: list[int]
    last_seen: str


def set_data_directory(directory: Path) -> None:
    global NAMES_FILE, INVENTORY_FILE, PROFILES_FILE, HISTORY_FILE
    base = directory.resolve()
    if base.is_relative_to(STATIC_DIR.resolve()):
        raise ValueError("Каталог данных не должен находиться в static.")
    base.mkdir(parents=True, exist_ok=True)
    NAMES_FILE = base / "device_names.json"
    INVENTORY_FILE = base / "inventory.json"
    HISTORY_FILE = base / "scan_history.json"
    PROFILES_FILE = base / "scan_profiles.json"


@locked
def load_device_names() -> dict:
    legacy = read_store(NAMES_FILE, {"by_ip": {}, "by_mac": {}})
    return name_index(legacy, load_inventory()["devices"])


def load_inventory() -> dict:
    data = read_store(INVENTORY_FILE, {"devices": {}})
    try:
        data["devices"] = normalize_records(data["devices"])
    except ValueError as exc:
        raise StorageError("Проверьте формат и дубликаты карточек в inventory.json.") from exc
    return data


def load_history() -> dict:
    return read_store(HISTORY_FILE, {"scans": []})


@locked
def save_history(history: dict) -> None:
    write_store(HISTORY_FILE, {**history, "scans": history["scans"][:MAX_HISTORY_ITEMS]})


@locked
def append_scan_history(result: dict) -> None:
    devices = result.get("devices", [])
    open_port_total = sum(len(device.get("open_ports", [])) for device in devices)
    entry = {
        "id": uuid4().hex,
        "cidr": result.get("cidr"),
        "hostCount": result.get("hostCount", 0),
        "activeCount": result.get("activeCount", 0),
        "openPortTotal": open_port_total,
        "durationSeconds": result.get("durationSeconds", 0),
        "scannedAt": result.get("scannedAt"),
        "ports": result.get("ports", []),
        "devices": devices,
    }
    history = load_history()
    scans = [entry, *history.get("scans", [])]
    history["scans"] = scans[:MAX_HISTORY_ITEMS]
    save_history(history)


@locked
def clear_history() -> None:
    history = load_history()
    history["scans"] = []
    save_history(history)


def default_profiles() -> list[dict]:
    return [
        {
            "id": "office-default",
            "name": "Офисная сеть",
            "cidr": guess_local_cidr(),
            "ports": DEFAULT_PORTS,
            "timeoutMs": 700,
            "concurrency": 96,
            "updatedAt": datetime.now().isoformat(timespec="seconds"),
        },
        {
            "id": "printers",
            "name": "Принтеры",
            "cidr": guess_local_cidr(),
            "ports": [80, 443, 515, 631, 9100],
            "timeoutMs": 900,
            "concurrency": 64,
            "updatedAt": datetime.now().isoformat(timespec="seconds"),
        },
        {
            "id": "windows-admin",
            "name": "Windows/RDP/SMB",
            "cidr": guess_local_cidr(),
            "ports": [135, 139, 445, 3389, 5985],
            "timeoutMs": 900,
            "concurrency": 96,
            "updatedAt": datetime.now().isoformat(timespec="seconds"),
        },
    ]


@locked
def load_profiles() -> dict:
    if not PROFILES_FILE.exists():
        save_profiles({"profiles": default_profiles()})
    return read_store(PROFILES_FILE, {"profiles": []})


def save_profiles(data: dict) -> None:
    write_store(PROFILES_FILE, data)


def slugify(value: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9А-Яа-яёЁ_-]+", "-", value.strip()).strip("-").lower()
    return slug or f"profile-{int(time.time())}"


@locked
def upsert_profile(payload: dict) -> dict:
    if not all(isinstance(payload.get(key, ""), str) for key in ("name", "id")):
        raise ValueError("Проверьте название и идентификатор профиля.")
    name = payload.get("name", "").strip()
    cidr = str(payload.get("cidr", "")).strip()
    ports = parse_ports(payload.get("ports"))
    timeout_ms = int(payload.get("timeoutMs", 700))
    concurrency = int(payload.get("concurrency", 96))

    if not name:
        raise ValueError("Название профиля обязательно.")
    validate_network(cidr)
    if not 100 <= timeout_ms <= 5000:
        raise ValueError("Таймаут должен быть от 100 до 5000 мс.")

    requested_id = payload.get("id", "").strip()
    profile_id = requested_id or slugify(name)
    profile = {
        "id": profile_id,
        "name": name,
        "cidr": cidr,
        "ports": ports,
        "timeoutMs": timeout_ms,
        "concurrency": max(1, min(concurrency, 256)),
        "updatedAt": datetime.now().isoformat(timespec="seconds"),
    }

    data = load_profiles()
    if requested_id and not any(p["id"] == requested_id for p in data["profiles"]):
        raise ConflictError("Профиль удалён. Обновите список профилей.")
    if any(p["id"] != requested_id and (p["id"] == profile_id or p["name"].casefold() == name.casefold())
           for p in data["profiles"]):
        raise ConflictError("Профиль с таким названием уже существует.")
    profiles = [item for item in data.get("profiles", []) if item.get("id") != profile_id]
    profiles.append(profile)
    data["profiles"] = sorted(profiles, key=lambda item: item.get("name", ""))
    save_profiles(data)
    return profile


@locked
def delete_profile(profile_id: str) -> dict:
    data = load_profiles()
    profiles = [item for item in data.get("profiles", []) if item.get("id") != profile_id]
    if len(profiles) == len(data["profiles"]):
        raise ConflictError("Профиль уже удалён. Обновите список профилей.")
    data["profiles"] = profiles
    save_profiles(data)
    return data


@locked
def merge_scan_into_inventory(devices: list[Device]) -> None:
    if devices:
        inventory = load_inventory()
        merge_observations(inventory["devices"], devices)
        write_store(INVENTORY_FILE, inventory)


def inventory_list() -> list[dict]:
    records = load_inventory()["devices"]
    return sorted(records.values(), key=lambda item: (item.get("device_name") or item["ip"]).casefold())


@locked
def update_inventory_item(payload: dict) -> dict:
    inventory = load_inventory()
    record = edit_record(inventory["devices"], payload)
    write_store(INVENTORY_FILE, inventory)
    return record


@locked
def update_device_name(payload: dict) -> dict:
    name = payload.get("name")
    if not isinstance(name, str) or len(name.strip()) > 80:
        raise ValueError("Название устройства должно быть не длиннее 80 символов.")
    legacy = read_store(NAMES_FILE, {"by_ip": {}, "by_mac": {}})
    inventory = load_inventory()
    device = edit_record(inventory["devices"], {
        "ip": payload.get("ip"), "mac": payload.get("mac"), "device_name": name,
    })
    names = name_index(legacy, inventory["devices"])
    write_store(INVENTORY_FILE, inventory)
    return {"ok": True, "device": device, "names": names}


def choose_device_name(ip: str, mac: str | None, hostname: str | None, netbios_name: str | None, names: dict) -> tuple[str | None, str | None]:
    by_ip = names.get("by_ip", {})
    by_mac = names.get("by_mac", {})

    if mac and mac in by_mac and by_mac[mac].strip():
        return by_mac[mac].strip(), "manual_mac"
    if ip in by_ip and by_ip[ip].strip():
        return by_ip[ip].strip(), "manual_ip"
    if netbios_name:
        return netbios_name, "netbios"
    if hostname:
        return hostname.split(".")[0], "dns"
    return None, None


def guess_local_cidr() -> str:
    candidates: list[str] = []
    try:
        host = socket.gethostname()
        candidates.extend(socket.gethostbyname_ex(host)[2])
    except OSError:
        pass

    for ip in candidates:
        try:
            address = ipaddress.ip_address(ip)
        except ValueError:
            continue
        if address.version == 4 and address.is_private and not address.is_loopback:
            network = ipaddress.ip_network(f"{ip}/24", strict=False)
            return str(network)

    return "192.168.1.0/24"


def read_json_body(handler: SimpleHTTPRequestHandler) -> dict:
    if handler.headers.get_content_type() != "application/json":
        raise ValueError("Ожидается запрос в формате JSON.")
    lengths = handler.headers.get_all("Content-Length", [])
    if len(lengths) != 1 or not lengths[0].isdecimal() or "Transfer-Encoding" in handler.headers:
        raise ValueError("Некорректный размер запроса.")
    size = int(lengths[0])
    if not 0 < size <= 65536:
        raise ValueError("Допустимый размер запроса — от 1 байта до 64 КиБ.")
    try:
        data = parse_json(handler.rfile.read(size))
    except (ValueError, RecursionError) as exc:
        raise ValueError("Некорректный JSON.") from exc
    if not isinstance(data, dict):
        raise ValueError("Ожидается JSON-объект.")
    return data


def run_command(command: list[str], timeout: int = 12) -> dict:
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        output = (completed.stdout or completed.stderr or "").strip()
        return {
            "ok": completed.returncode == 0,
            "returnCode": completed.returncode,
            "command": " ".join(command),
            "output": output[:MAX_TOOL_OUTPUT],
        }
    except FileNotFoundError:
        return {"ok": False, "returnCode": None, "command": " ".join(command), "output": "Команда не найдена."}
    except subprocess.TimeoutExpired:
        return {"ok": False, "returnCode": None, "command": " ".join(command), "output": "Команда превысила лимит времени."}


def validate_host(value: str) -> str:
    host = value.strip()
    if not host:
        raise ValueError("Укажите хост или IP-адрес.")
    if len(host) > 253:
        raise ValueError("Слишком длинное имя хоста.")
    if host.startswith("-") or not re.fullmatch(r"[A-Za-z0-9А-Яа-яёЁ._:-]+", host):
        raise ValueError("Хост содержит недопустимые символы.")
    return host


def parse_ports(raw_ports: str | Iterable[int] | None) -> list[int]:
    if raw_ports is None or raw_ports == "":
        return DEFAULT_PORTS

    if isinstance(raw_ports, str):
        pieces = re.split(r"[\s,;]+", raw_ports.strip())
        ports = [int(piece) for piece in pieces if piece]
    else:
        ports = [int(port) for port in raw_ports]

    unique = sorted({port for port in ports if 1 <= port <= 65535})
    if not unique:
        raise ValueError("Нужно указать хотя бы один TCP-порт от 1 до 65535.")
    return unique


def validate_network(cidr: str) -> ipaddress.IPv4Network:
    try:
        network = ipaddress.ip_network(cidr, strict=False)
    except ValueError as exc:
        raise ValueError(f"Некорректный CIDR-диапазон: {cidr}") from exc

    if network.version != 4:
        raise ValueError("Поддерживаются только IPv4-диапазоны.")

    if network.num_addresses > MAX_HOSTS:
        raise ValueError(f"Диапазон слишком большой: {network.num_addresses} адресов. Максимум: {MAX_HOSTS}.")

    private = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8")
    if not any(network.subnet_of(ipaddress.ip_network(block)) for block in private):
        raise ValueError("Разрешены только частные сети RFC 1918 и loopback.")

    return network


async def ping_host(ip: str, timeout_ms: int) -> float | None:
    is_windows = platform.system().lower().startswith("win")
    if is_windows:
        command = ["ping", "-n", "1", "-w", str(timeout_ms), ip]
        timeout_seconds = max(1.0, timeout_ms / 1000 + 0.5)
    else:
        command = ["ping", "-c", "1", "-W", str(max(1, round(timeout_ms / 1000))), ip]
        timeout_seconds = max(1.0, timeout_ms / 1000 + 0.5)

    started = time.perf_counter()
    proc = await asyncio.create_subprocess_exec(
        *command,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        await asyncio.wait_for(proc.communicate(), timeout=timeout_seconds)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.communicate()
        return None

    if proc.returncode == 0:
        return round((time.perf_counter() - started) * 1000, 1)
    return None


async def check_port(ip: str, port: int, timeout_ms: int) -> bool:
    try:
        conn = asyncio.open_connection(ip, port)
        reader, writer = await asyncio.wait_for(conn, timeout=timeout_ms / 1000)
        writer.close()
        await writer.wait_closed()
        return True
    except (OSError, asyncio.TimeoutError):
        return False


async def reverse_dns(ip: str) -> str | None:
    loop = asyncio.get_running_loop()
    try:
        hostname, _, _ = await loop.run_in_executor(None, socket.gethostbyaddr, ip)
        return hostname
    except OSError:
        return None


def get_mac_from_arp(ip: str) -> str | None:
    try:
        output = subprocess.check_output(["arp", "-a", ip], text=True, stderr=subprocess.DEVNULL, timeout=2)
    except (OSError, subprocess.SubprocessError):
        return None

    match = re.search(r"(?i)([0-9a-f]{2}[:-]){5}[0-9a-f]{2}", output)
    if not match:
        return None
    return match.group(0).replace("-", ":").upper()


def get_netbios_name(ip: str) -> str | None:
    if not platform.system().lower().startswith("win"):
        return None

    try:
        output = subprocess.check_output(["nbtstat", "-A", ip], text=True, stderr=subprocess.DEVNULL, timeout=3)
    except (OSError, subprocess.SubprocessError):
        return None

    for line in output.splitlines():
        if "<00>" not in line or "UNIQUE" not in line.upper():
            continue
        name = line.split("<00>", 1)[0].strip()
        if name and not name.startswith("__"):
            return name
    return None


async def scan_one(ip: str, ports: list[int], timeout_ms: int, semaphore: asyncio.Semaphore, names: dict) -> Device | None:
    async with semaphore:
        latency = await ping_host(ip, timeout_ms)
        open_checks = await asyncio.gather(*(check_port(ip, port, timeout_ms) for port in ports))
        open_ports = [port for port, is_open in zip(ports, open_checks) if is_open]

        if latency is None and not open_ports:
            return None

        hostname, mac, netbios_name = await asyncio.gather(
            reverse_dns(ip),
            asyncio.to_thread(get_mac_from_arp, ip),
            asyncio.to_thread(get_netbios_name, ip),
        )
        device_name, name_source = choose_device_name(ip, mac, hostname, netbios_name, names)
        return Device(
            ip=ip,
            device_name=device_name,
            name_source=name_source,
            hostname=hostname,
            mac=mac,
            latency_ms=latency,
            open_ports=open_ports,
            last_seen=datetime.now().isoformat(timespec="seconds"),
        )


async def scan_network(cidr: str, ports: list[int], timeout_ms: int, concurrency: int) -> dict:
    network = validate_network(cidr)
    hosts = [str(ip) for ip in network.hosts()]
    semaphore = asyncio.Semaphore(max(1, min(concurrency, 256)))
    names = load_device_names()

    started = time.perf_counter()
    results = await asyncio.gather(*(scan_one(ip, ports, timeout_ms, semaphore, names) for ip in hosts))
    devices = sorted((device for device in results if device), key=lambda item: ipaddress.ip_address(item.ip))
    merge_scan_into_inventory(devices)
    result = {
        "cidr": str(network),
        "hostCount": len(hosts),
        "activeCount": len(devices),
        "durationSeconds": round(time.perf_counter() - started, 2),
        "scannedAt": datetime.now().isoformat(timespec="seconds"),
        "ports": ports,
        "devices": [asdict(device) for device in devices],
    }
    append_scan_history(result)
    return result


async def check_ports_for_host(host: str, ports: list[int], timeout_ms: int = 900) -> list[dict]:
    async def check(port: int) -> dict:
        is_open = await check_port(host, port, timeout_ms)
        return {"port": port, "state": "open" if is_open else "closed"}

    return await asyncio.gather(*(check(port) for port in ports))


def tool_ping(host: str, count: int = 4) -> dict:
    safe_host = validate_host(host)
    count = max(1, min(int(count), 10))
    if platform.system().lower().startswith("win"):
        command = ["ping", "-n", str(count), safe_host]
    else:
        command = ["ping", "-c", str(count), safe_host]
    return run_command(command, timeout=max(8, count * 3))


def tool_trace(host: str) -> dict:
    safe_host = validate_host(host)
    if platform.system().lower().startswith("win"):
        command = ["tracert", "-d", "-h", "16", safe_host]
    else:
        command = ["traceroute", "-n", "-m", "16", safe_host]
    return run_command(command, timeout=25)


def tool_dns(host: str) -> dict:
    safe_host = validate_host(host)
    addresses: list[str] = []
    reverse: str | None = None
    error: str | None = None

    try:
        for family, _, _, _, sockaddr in socket.getaddrinfo(safe_host, None):
            if family in (socket.AF_INET, socket.AF_INET6):
                addresses.append(sockaddr[0])
    except OSError as exc:
        error = str(exc)

    try:
        reverse = socket.gethostbyaddr(safe_host)[0]
    except OSError:
        reverse = None

    return {
        "host": safe_host,
        "addresses": sorted(set(addresses)),
        "reverse": reverse,
        "error": error,
    }




def parse_arp_table() -> list[dict]:
    result = run_command(["arp", "-a"], timeout=8)
    rows: list[dict] = []
    if not result["output"]:
        return rows

    for line in result["output"].splitlines():
        match = re.search(r"(?P<ip>\d+\.\d+\.\d+\.\d+)\s+(?P<mac>([0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2})\s+(?P<kind>\S+)", line)
        if match:
            rows.append({
                "ip": match.group("ip"),
                "mac": match.group("mac").replace("-", ":").upper(),
                "type": match.group("kind"),
            })
    return rows


def local_system_info() -> dict:
    addresses: list[dict] = []
    try:
        hostname = socket.gethostname()
        for ip in sorted(set(socket.gethostbyname_ex(hostname)[2])):
            address = ipaddress.ip_address(ip)
            addresses.append({"ip": ip, "isPrivate": address.is_private, "isLoopback": address.is_loopback})
    except OSError:
        hostname = socket.gethostname()

    return {
        "hostname": hostname,
        "platform": platform.platform(),
        "system": platform.system(),
        "release": platform.release(),
        "machine": platform.machine(),
        "python": platform.python_version(),
        "addresses": addresses,
        "arp": parse_arp_table(),
    }


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(STATIC_DIR), **kwargs)

    def end_headers(self) -> None:
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        super().end_headers()

    def do_GET(self) -> None:
        path = urlparse(self.path).path
        if path.startswith("/api/"):
            self.handle_api(path)
        elif path == "/favicon.ico":
            self.send_response(204)
            self.end_headers()
        else:
            super().do_GET()

    def do_POST(self) -> None:
        self.handle_api(urlparse(self.path).path)

    def handle_api(self, path: str) -> None:
        port = self.server.server_port
        suffix = "" if port == 80 else f":{port}"
        hosts = {f"{host}{suffix}" for host in ("localhost", self.server.server_address[0])}
        host = self.headers.get("Host", "").lower()
        origin = self.headers.get("Origin")
        if host not in hosts or (origin and origin.lower() != f"http://{host}") or self.headers.get("Sec-Fetch-Site") == "cross-site":
            self.send_json({"error": "Откройте приложение по его локальному адресу."}, 403)
            return
        try:
            if self.command == "POST":
                data = self.post_api(path, read_json_body(self))
            else:
                data = self.get_api(path)
        except ConflictError as exc:
            self.send_json({"error": str(exc)}, 409)
        except StorageError as exc:
            self.send_json({"error": str(exc)}, 500)
        except ValueError as exc:
            self.send_json({"error": str(exc)}, 400)
        except (OverflowError, TypeError):
            self.send_json({"error": "Проверьте значения полей."}, 400)
        except Exception as exc:
            self.log_error("API error: %r", exc)
            self.send_json({"error": "Не удалось выполнить запрос. Проверьте журнал приложения."}, 500)
        else:
            if data is None:
                self.send_json({"error": "Неизвестный метод API."}, 404)
            else:
                self.send_json(data)

    @property
    def demo(self) -> bool:
        return getattr(self.server, "demo", False)

    def get_api(self, path: str) -> dict | None:
        if path == "/api/defaults":
            return {"cidr": "192.168.10.0/24" if self.demo else guess_local_cidr(),
                    "ports": DEFAULT_PORTS, "demo": self.demo}
        if path == "/api/names":
            return load_device_names()
        if path == "/api/inventory":
            return {"devices": inventory_list()}
        if path == "/api/history":
            return load_history()
        if path == "/api/profiles":
            return load_profiles()
        if path == "/api/tools/system":
            if self.demo:
                raise ValueError("Сведения о системе недоступны в деморежиме.")
            return local_system_info()
        return None

    def post_api(self, path: str, payload: dict) -> dict | None:
        if path == "/api/device-name":
            return update_device_name(payload)
        if path == "/api/inventory-item":
            return {"ok": True, "device": update_inventory_item(payload)}
        if path == "/api/history-clear":
            clear_history()
            return {"ok": True, "scans": []}
        if path == "/api/profile":
            profile = upsert_profile(payload)
            return {"ok": True, "profile": profile, "profiles": load_profiles()["profiles"]}
        if path == "/api/profile-delete":
            return delete_profile(str(payload.get("id", "")).strip())
        if path == "/api/tools/subnet":
            return tool_subnet(payload.get("cidr"))
        if self.demo:
            raise ValueError("Сетевые и системные команды недоступны в деморежиме.")
        if path == "/api/tools/arp":
            return {"rows": parse_arp_table()}
        host = str(payload.get("host", ""))
        if path == "/api/tools/ping":
            return tool_ping(host, int(payload.get("count", 4)))
        if path == "/api/tools/trace":
            return tool_trace(host)
        if path == "/api/tools/dns":
            return tool_dns(host)
        if path in ("/api/tools/ports", "/api/scan"):
            timeout_ms = int(payload.get("timeoutMs", 900 if path.endswith("ports") else 700))
            if not 100 <= timeout_ms <= 5000:
                raise ValueError("Таймаут должен быть от 100 до 5000 мс.")
            ports = parse_ports(payload.get("ports"))
            if path == "/api/tools/ports":
                host = validate_host(host)
                return {"host": host, "ports": asyncio.run(check_ports_for_host(host, ports, timeout_ms))}
            cidr = str(payload.get("cidr", "")).strip()
            concurrency = int(payload.get("concurrency", 96))
            return asyncio.run(scan_network(cidr, ports, timeout_ms, concurrency))
        return None

    def send_json(self, data: dict, status: int = 200) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args) -> None:
        if os.environ.get("SCANNER_DEBUG"):
            super().log_message(format, *args)


def serve(host: str, port: int, demo: bool = False) -> None:
    with ThreadingHTTPServer((host, port), Handler) as server:
        server.demo = demo
        page = "/#inventory" if demo else "/"
        print(f"Helper for SysAdmins — http://{host}:{server.server_port}{page}", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


def main() -> None:
    parser = argparse.ArgumentParser(description="Helper for SysAdmins")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--data-dir", type=Path, default=ROOT, help="Local JSON directory")
    mode.add_argument("--demo", action="store_true", help="Temporary sample inventory, no network commands")
    args = parser.parse_args()
    if args.host != "localhost":
        try:
            local = ipaddress.IPv4Address(args.host).is_loopback
        except ValueError:
            local = False
        if not local:
            parser.error("Укажите localhost или адрес 127.0.0.0/8.")
    if not 0 <= args.port <= 65535:
        parser.error("Укажите порт от 0 до 65535.")
    if args.demo:
        from demo import seed_demo
        with tempfile.TemporaryDirectory(prefix="helper-demo-") as directory:
            set_data_directory(Path(directory))
            seed_demo(Path(directory))
            serve(args.host, args.port, demo=True)
    else:
        set_data_directory(args.data_dir)
        serve(args.host, args.port)


if __name__ == "__main__":
    main()
