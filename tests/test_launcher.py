"""启动器与桌面端窗口入口单元测试。"""

from __future__ import annotations

import threading

from inkvoice import launcher


def test_build_parser_modes():
    args_default = launcher.build_parser().parse_args([])
    assert args_default.browser is False
    assert args_default.no_browser is False

    args_browser = launcher.build_parser().parse_args(["--browser", "--port", "19000"])
    assert args_browser.browser is True
    assert args_browser.port == 19000

    args_headless = launcher.build_parser().parse_args(["--no-browser"])
    assert args_headless.no_browser is True


def test_find_available_port_returns_bindable_port():
    port = launcher.find_available_port("127.0.0.1", 18765)
    assert isinstance(port, int)
    assert 1 <= port <= 65535


def test_wait_until_ready_succeeds_and_respects_stop_event(monkeypatch):
    class FakeResp:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    attempts = {"count": 0}

    def fake_urlopen(url, timeout=1.0):
        attempts["count"] += 1
        if attempts["count"] < 2:
            raise OSError("not ready yet")
        return FakeResp()

    monkeypatch.setattr(launcher.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(launcher.time, "sleep", lambda _: None)
    assert launcher.wait_until_ready("http://127.0.0.1:18765/api/health", timeout=5.0) is True
    assert attempts["count"] == 2

    stop = threading.Event()
    stop.set()
    assert launcher.wait_until_ready("http://127.0.0.1:18765/api/health", timeout=5.0, stop_event=stop) is False


def test_main_routes_desktop_browser_and_fallback(monkeypatch):
    calls: list[str] = []

    monkeypatch.setattr(launcher, "find_available_port", lambda host, port: 18765)
    monkeypatch.setattr(launcher.uvicorn, "run", lambda *a, **kw: calls.append("uvicorn.run"))

    # 1. 默认走原生桌面窗口模式
    monkeypatch.setattr(launcher, "_launch_desktop_window", lambda *a, **kw: calls.append("desktop"))
    monkeypatch.setattr("sys.argv", ["inkvoice.launcher"])
    launcher.main()
    assert calls == ["desktop"]

    # 2. --browser 跳过桌面窗口，走 uvicorn.run
    calls.clear()
    monkeypatch.setattr(launcher, "_open_browser_when_ready", lambda *a, **kw: None)
    monkeypatch.setattr("sys.argv", ["inkvoice.launcher", "--browser"])
    launcher.main()
    assert calls == ["uvicorn.run"]

    # 3. 桌面窗口异常时自动回退到浏览器模式
    calls.clear()

    def broken_desktop(*a, **kw):
        calls.append("desktop_failed")
        raise RuntimeError("no gui")

    monkeypatch.setattr(launcher, "_launch_desktop_window", broken_desktop)
    monkeypatch.setattr("sys.argv", ["inkvoice.launcher"])
    launcher.main()
    assert calls == ["desktop_failed", "uvicorn.run"]
