"""InkVoice Studio 智能启动器：默认启动原生桌面应用窗口，也支持浏览器与无头模式。"""

from __future__ import annotations

import argparse
import os
import socket
import threading
import time
import urllib.request
import webbrowser

import uvicorn

from inkvoice.config import get_data_dir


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


def wait_until_ready(
    health_url: str,
    timeout: float = 20.0,
    stop_event: threading.Event | None = None,
) -> bool:
    """轮询本地健康检查接口，直到返回 200 或超时。"""
    deadline = time.monotonic() + max(0.5, float(timeout))
    while time.monotonic() < deadline and (stop_event is None or not stop_event.is_set()):
        try:
            with urllib.request.urlopen(health_url, timeout=1.0) as resp:
                if resp.status == 200:
                    return True
        except Exception:
            pass
        time.sleep(0.2)
    return False


def _open_browser_when_ready(url: str, health_url: str, stop_event: threading.Event) -> None:
    if wait_until_ready(health_url, timeout=15.0, stop_event=stop_event):
        webbrowser.open(url)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="InkVoice Studio Launcher")
    parser.add_argument("--host", default=os.environ.get("INKVOICE_HOST", "127.0.0.1"))
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("INKVOICE_PORT", "18765")),
    )
    parser.add_argument("--browser", action="store_true", help="Open in default web browser instead of desktop window")
    parser.add_argument("--no-browser", action="store_true", help="Run headless server without opening UI")
    return parser


def _launch_desktop_window(host: str, port: int, base_url: str, health_url: str) -> None:
    import webview  # noqa: PLC0415

    config = uvicorn.Config("inkvoice.main:app", host=host, port=port)
    server = uvicorn.Server(config)
    # 后端跑在守护线程，屏蔽 uvicorn 默认的信号处理器注册以免报 main thread 错误
    server.install_signal_handlers = lambda: None  # type: ignore[method-assign]

    server_thread = threading.Thread(target=server.run, daemon=True)
    server_thread.start()

    try:
        if not wait_until_ready(health_url, timeout=20.0):
            raise RuntimeError(f"InkVoice Studio 服务在 {health_url} 启动超时")

        storage_dir = get_data_dir() / "webview_profile"
        storage_dir.mkdir(parents=True, exist_ok=True)
        webview.settings["ALLOW_DOWNLOADS"] = True

        webview.create_window(
            "墨声工坊 · InkVoice Studio",
            url=base_url,
            width=1380,
            height=860,
            min_size=(1024, 680),
            resizable=True,
            text_select=True,
        )
        try:
            webview.start(gui="edgechromium", private_mode=False, storage_path=str(storage_dir))
        except Exception as exc:
            print(f"[InkVoice] Edge WebView2 启动受阻 ({exc})，尝试默认桌面后端...", flush=True)
            webview.start(private_mode=False, storage_path=str(storage_dir))
    finally:
        server.should_exit = True
        server_thread.join(timeout=5.0)


def main() -> None:
    args = build_parser().parse_args()

    port = find_available_port(args.host, args.port)
    if port != args.port:
        print(f"[InkVoice] Port {args.port} is busy, switched to available port {port}.", flush=True)

    base_url = f"http://{args.host}:{port}"
    health_url = f"{base_url}/api/health"
    print(f"[InkVoice] Starting InkVoice Studio at {base_url}", flush=True)

    if not args.browser and not args.no_browser:
        try:
            _launch_desktop_window(args.host, port, base_url, health_url)
            return
        except ImportError:
            print("[InkVoice] pywebview 未安装，自动回退为浏览器打开。", flush=True)
        except Exception as exc:
            print(f"[InkVoice] 原生桌面窗口启动失败 ({exc})，自动回退为浏览器打开。", flush=True)

    stop_event = threading.Event()
    if args.browser or not args.no_browser:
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
