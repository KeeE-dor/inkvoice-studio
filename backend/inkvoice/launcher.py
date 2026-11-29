"""InkVoice Studio 智能启动器：自动检测空闲端口，服务就绪后自动打开浏览器。"""

from __future__ import annotations

import argparse
import os
import socket
import threading
import time
import urllib.request
import webbrowser

import uvicorn


def find_available_port(host: str, preferred_port: int) -> int:
    """按优先级探测可实际 bind 的端口，避开占用或 WinError 10013 冲突。"""
    candidates = [preferred_port, *range(preferred_port + 1, preferred_port + 20), 0]
    for port in candidates:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind((host, port))
                return int(s.getsockname()[1])
            except OSError:
                continue
    raise RuntimeError(f"未能在 {host} 上找到可用端口（起始端口: {preferred_port}）")


def _open_browser_when_ready(url: str, health_url: str, stop_event: threading.Event) -> None:
    deadline = time.monotonic() + 15.0
    while time.monotonic() < deadline and not stop_event.is_set():
        try:
            with urllib.request.urlopen(health_url, timeout=1.0) as resp:
                if resp.status == 200:
                    webbrowser.open(url)
                    return
        except Exception:
            pass
        time.sleep(0.25)


def main() -> None:
    parser = argparse.ArgumentParser(description="InkVoice Studio Launcher")
    parser.add_argument("--host", default=os.environ.get("INKVOICE_HOST", "127.0.0.1"))
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("INKVOICE_PORT", "18765")),
    )
    parser.add_argument("--no-browser", action="store_true", help="Do not auto-open browser")
    args = parser.parse_args()

    port = find_available_port(args.host, args.port)
    if port != args.port:
        print(f"[InkVoice] Port {args.port} is busy, switched to available port {port}.", flush=True)

    base_url = f"http://{args.host}:{port}"
    health_url = f"{base_url}/api/health"
    print(f"[InkVoice] Starting InkVoice Studio at {base_url}", flush=True)

    stop_event = threading.Event()
    if not args.no_browser:
        t = threading.Thread(
            target=_open_browser_when_ready,
            args=(base_url, health_url, stop_event),
            daemon=True,
        )
        t.start()

    try:
        uvicorn.run("inkvoice.main:app", host=args.host, port=port)
    finally:
        stop_event.set()


if __name__ == "__main__":
    main()
