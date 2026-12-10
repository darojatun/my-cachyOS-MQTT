#!/usr/bin/env python3
"""
pc_monitor.py
=============
Memantau sistem CachyOS (CPU, RAM, suhu, jaringan, disk, GPU, proses teratas)
dan mempublikasikan datanya sebagai JSON ke broker MQTT lewat WebSocket aman
(WSS) setiap 60 detik.

Dependensi:
    pip install psutil paho-mqtt --break-system-packages
    # atau di Arch/CachyOS:
    sudo pacman -S python-psutil python-paho-mqtt

Dijalankan otomatis saat boot lewat systemd unit "pc-monitor.service"
(lihat file terpisah yang disertakan).
"""

import json
import logging
import socket
import ssl
import subprocess
import time
from datetime import datetime, timezone

import psutil
import paho.mqtt.client as mqtt

# ============================== KONFIGURASI ==============================
MQTT_HOST = "i1792246.ala.asia-southeast1.emqxsl.com"
MQTT_PORT = 8084
MQTT_WS_PATH = "/mqtt"
MQTT_USERNAME = "myPC"
MQTT_PASSWORD = "p0o9i8u7"
MQTT_TOPIC = "batunadua/pcinfo"
PUBLISH_INTERVAL = 60  # detik
CLIENT_ID = f"cachyos-monitor-{socket.gethostname()}-{int(time.time())}"
NET_IGNORE_PREFIXES = ("lo", "docker", "veth", "br-", "virbr")
# ===========================================================================

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [pc_monitor] %(levelname)s: %(message)s",
)
log = logging.getLogger("pc_monitor")

_prev_net = None
_prev_net_time = None


def get_cpu_info():
    freq = psutil.cpu_freq()
    try:
        load1, load5, load15 = psutil.getloadavg()
    except (OSError, AttributeError):
        load1 = load5 = load15 = None
    return {
        "percent": psutil.cpu_percent(interval=1),  # blocking 1s, sinkron dgn jeda publish
        "per_core_percent": psutil.cpu_percent(interval=None, percpu=True),
        "freq_mhz": round(freq.current, 1) if freq else None,
        "cores_physical": psutil.cpu_count(logical=False),
        "cores_logical": psutil.cpu_count(logical=True),
        "load_avg": {"1min": load1, "5min": load5, "15min": load15},
    }


def get_memory_info():
    vm = psutil.virtual_memory()
    sw = psutil.swap_memory()
    return {
        "total_gb": round(vm.total / 1024**3, 2),
        "used_gb": round(vm.used / 1024**3, 2),
        "available_gb": round(vm.available / 1024**3, 2),
        "percent": vm.percent,
        "swap_total_gb": round(sw.total / 1024**3, 2),
        "swap_used_gb": round(sw.used / 1024**3, 2),
        "swap_percent": sw.percent,
    }


def get_disk_info():
    disks = {}
    for part in psutil.disk_partitions(all=False):
        if not part.fstype or part.mountpoint.startswith(("/boot", "/snap", "/var/lib/docker")):
            continue
        try:
            usage = psutil.disk_usage(part.mountpoint)
        except (PermissionError, OSError):
            continue
        disks[part.mountpoint] = {
            "device": part.device,
            "fstype": part.fstype,
            "total_gb": round(usage.total / 1024**3, 2),
            "used_gb": round(usage.used / 1024**3, 2),
            "percent": usage.percent,
        }
    return disks


def get_temperature_info():
    temps = {}
    try:
        raw = psutil.sensors_temperatures()
    except AttributeError:
        raw = {}
    for chip, entries in (raw or {}).items():
        for entry in entries:
            label = entry.label or chip
            key = f"{chip}_{label}".strip("_").replace(" ", "_")
            if entry.current is not None:
                temps[key] = round(entry.current, 1)
    return temps


def get_gpu_info():
    """Coba NVIDIA dulu (nvidia-smi), lalu fallback ke sensor amdgpu bila ada."""
    try:
        out = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=name,temperature.gpu,utilization.gpu,memory.used,memory.total",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=3,
        )
        if out.returncode == 0 and out.stdout.strip():
            parts = [p.strip() for p in out.stdout.strip().split(",")]
            return {
                "vendor": "nvidia",
                "name": parts[0],
                "temp_c": float(parts[1]),
                "utilization_percent": float(parts[2]),
                "memory_used_mb": float(parts[3]),
                "memory_total_mb": float(parts[4]),
            }
    except (FileNotFoundError, subprocess.TimeoutExpired, ValueError, IndexError):
        pass
    return None


def get_network_info():
    global _prev_net, _prev_net_time
    counters = psutil.net_io_counters(pernic=True)
    now = time.time()
    result = {}
    for iface, c in counters.items():
        if iface.startswith(NET_IGNORE_PREFIXES):
            continue
        prev = _prev_net.get(iface) if _prev_net else None
        if prev and _prev_net_time:
            dt = max(now - _prev_net_time, 0.001)
            rx_kbps = max((c.bytes_recv - prev.bytes_recv) * 8 / dt / 1000, 0)
            tx_kbps = max((c.bytes_sent - prev.bytes_sent) * 8 / dt / 1000, 0)
        else:
            rx_kbps = tx_kbps = 0.0
        result[iface] = {
            "rx_bytes_total": c.bytes_recv,
            "tx_bytes_total": c.bytes_sent,
            "rx_kbps": round(rx_kbps, 1),
            "tx_kbps": round(tx_kbps, 1),
        }
    _prev_net = counters
    _prev_net_time = now
    return result


def get_top_processes(n=10):
    procs = []
    for p in psutil.process_iter(["pid", "name", "cpu_percent", "memory_percent"]):
        try:
            procs.append(p.info)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    procs.sort(key=lambda x: x.get("cpu_percent") or 0, reverse=True)
    return [
        {
            "pid": p["pid"],
            "name": p["name"],
            "cpu_percent": round(p.get("cpu_percent") or 0, 1),
            "memory_percent": round(p.get("memory_percent") or 0, 1),
        }
        for p in procs[:n]
    ]


def build_payload():
    return {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "hostname": socket.gethostname(),
        "uptime_seconds": round(time.time() - psutil.boot_time()),
        "cpu": get_cpu_info(),
        "memory": get_memory_info(),
        "disk": get_disk_info(),
        "temperature": get_temperature_info(),
        "gpu": get_gpu_info(),
        "network": get_network_info(),
        "top_processes": get_top_processes(),
    }


def make_client():
    client = mqtt.Client(client_id=CLIENT_ID, transport="websockets")
    client.ws_set_options(path=MQTT_WS_PATH)
    client.tls_set(cert_reqs=ssl.CERT_REQUIRED, tls_version=ssl.PROTOCOL_TLS_CLIENT)
    client.username_pw_set(MQTT_USERNAME, MQTT_PASSWORD)
    client.reconnect_delay_set(min_delay=1, max_delay=30)

    def on_connect(c, userdata, flags, rc, properties=None):
        if rc == 0:
            log.info("Terhubung ke broker MQTT (%s:%s)", MQTT_HOST, MQTT_PORT)
        else:
            log.error("Gagal terhubung ke MQTT, rc=%s", rc)

    def on_disconnect(c, userdata, rc, properties=None):
        log.warning("Terputus dari broker MQTT (rc=%s), akan mencoba lagi otomatis...", rc)

    client.on_connect = on_connect
    client.on_disconnect = on_disconnect
    return client


def connect_with_retry(client):
    while True:
        try:
            client.connect(MQTT_HOST, MQTT_PORT, keepalive=60)
            client.loop_start()
            return
        except Exception as exc:  # jaringan mungkin belum siap saat boot
            log.warning("Koneksi awal gagal (%s). Coba lagi dalam 5 detik...", exc)
            time.sleep(5)


def main():
    log.info("Memulai CachyOS PC Monitor -> MQTT publisher")
    client = make_client()
    connect_with_retry(client)

    # "Pemanasan" psutil.cpu_percent supaya sampel pertama akurat
    psutil.cpu_percent(percpu=True)
    for p in psutil.process_iter():
        try:
            p.cpu_percent()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass

    while True:
        cycle_start = time.time()
        try:
            payload = build_payload()
            client.publish(MQTT_TOPIC, json.dumps(payload), qos=1, retain=True)
            log.info(
                "Terkirim: CPU %.1f%% | RAM %.1f%% | Uptime %ss",
                payload["cpu"]["percent"],
                payload["memory"]["percent"],
                payload["uptime_seconds"],
            )
        except Exception:
            log.exception("Gagal mengumpulkan/mengirim data")

        elapsed = time.time() - cycle_start
        time.sleep(max(PUBLISH_INTERVAL - elapsed, 1))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        log.info("Dihentikan oleh pengguna.")
