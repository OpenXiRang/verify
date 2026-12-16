#!/usr/bin/env python3
"""Verify real Chromium and Firefox rendering, JS fetch, user input events, and Canvas/DOM updates against live EVM HTTP server."""
import pathlib
import socket
import subprocess
import sys
import time
from PIL import Image
from playwright.sync_api import sync_playwright

ROOT = pathlib.Path(__file__).resolve().parent.parent
SRC = ROOT / "apps/evm_http_suite.c"
BUILD = ROOT / "build/web_browser_evm"


def pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def count_rgb_hits(png_path: pathlib.Path, pred) -> int:
    im = Image.open(png_path).convert("RGB")
    pixels = im.get_flattened_data() if hasattr(im, "get_flattened_data") else im.getdata()
    return sum(1 for r, g, b in pixels if pred(r, g, b))


def verify_browser(srv_bin: pathlib.Path, browser_name: str, launcher) -> None:
    port = pick_free_port()
    proc = subprocess.Popen(
        [str(srv_bin), "--serve", str(port)],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    try:
        ready = False
        t0 = time.monotonic()
        while time.monotonic() - t0 < 10:
            line = proc.stdout.readline()
            if "EVM_HTTP_SERVING" in line:
                ready = True
                break
        assert ready, f"[{browser_name}] EVM HTTP server failed to start"
        url = f"http://127.0.0.1:{port}/"
        print(f"[web_browser_evm] Launching {browser_name} -> {url}", flush=True)
        browser = launcher.launch(headless=True)
        try:
            page = browser.new_page(viewport={"width": 800, "height": 600})
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
            page.on("console", lambda m: errors.append(f"console.{m.type}: {m.text}") if m.type == "error" else None)

            page.goto(url, wait_until="networkidle", timeout=30000)
            assert "XiRang EVM Contract Engine" in page.inner_text("#title")
            svg_box = page.locator("svg").bounding_box()
            assert svg_box and svg_box["width"] >= 40 and svg_box["height"] >= 24, f"Bad SVG box: {svg_box}"

            p_init = BUILD / f"{browser_name}_init.png"
            page.screenshot(path=str(p_init))
            blue_hits = count_rgb_hits(p_init, lambda r, g, b: r < 70 and g < 110 and b > 100)
            assert blue_hits > 5000, f"[{browser_name}] initial Canvas blue hits too low: {blue_hits}"

            page.fill("#amt", "")
            page.click("#amt")
            page.keyboard.type("250")
            page.mouse.wheel(0, 60)
            page.click("#btn-transfer")
            page.wait_for_function(
                "() => document.getElementById('balances').innerText.includes('Alice: 750') && document.getElementById('logs').innerText.includes('LOG3 Transfer')",
                timeout=15000,
            )

            p_post = BUILD / f"{browser_name}_post.png"
            page.screenshot(path=str(p_post))
            green_hits = count_rgb_hits(p_post, lambda r, g, b: r < 70 and g > 130 and b < 110)
            assert green_hits > 5000, f"[{browser_name}] post-transfer Canvas green hits too low: {green_hits}"

            page.click("#btn-revert")
            page.wait_for_function(
                "() => document.getElementById('status').innerText.includes('REVERTED')",
                timeout=15000,
            )
            bal_after = page.inner_text("#balances")
            assert "Alice: 750" in bal_after and "Bob: 250" in bal_after, f"Unexpected balances after revert: {bal_after}"
            assert not errors, f"[{browser_name}] browser console/page errors: {errors}"
            print(f"[web_browser_evm] WEB_{browser_name.upper()}_EVM_RENDER_INTERACT_PASS blue={blue_hits} green={green_hits}", flush=True)
        finally:
            browser.close()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()


def main() -> int:
    BUILD.mkdir(parents=True, exist_ok=True)
    srv_bin = BUILD / "evm_http_server"
    subprocess.run(["gcc", "-O2", "-pthread", str(SRC), "-o", str(srv_bin)], check=True)
    with sync_playwright() as pw:
        verify_browser(srv_bin, "chromium", pw.chromium)
        verify_browser(srv_bin, "firefox", pw.firefox)
    print("[web_browser_evm] WEB_BROWSER_EVM_ALL_PASS", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
