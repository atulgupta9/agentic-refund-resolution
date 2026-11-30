"""Drive the split prototype and the original through the same journey in Chromium.

Needs Playwright, which is not in requirements.txt: pip install playwright && playwright install chromium.
Run: python tests/web/browser_check.py file:///ABS/PATH/web/index.html split <out_dir>

Usage: browser_check.py <url> <label> <out_dir>
Checks: no page errors, presenter control absent, timeout toggle visible, orders render,
a return runs to the result card, and the supervisor console renders.
"""
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

url, label, out_dir = sys.argv[1], sys.argv[2], Path(sys.argv[3])
out_dir.mkdir(parents=True, exist_ok=True)
errors: list[str] = []
results: dict[str, object] = {}

with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    page.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
    page.on("console", lambda m: errors.append(f"console.error: {m.text}") if m.type == "error" else None)
    page.route("**/fonts.googleapis.com/**", lambda r: r.abort())
    page.goto(url, wait_until="load")
    page.wait_for_timeout(300)

    results["presenter_checkbox_present"] = page.locator("#pres").count() > 0
    results["timeout_toggle_visible"] = page.locator("#inject").is_visible()
    results["order_cards"] = page.locator("article.ord").count()
    page.screenshot(path=str(out_dir / f"{label}_orders.png"), full_page=False)

    # Start a return on the shirt (ORD-004871): eligible, below the INR 5,000 limit.
    card = page.locator("article.ord", has=page.locator("text=ORD-004871"))
    card.locator("button", has_text="Return / Claim refund").click()

    def click_chip(text: str, timeout: int = 15000) -> None:
        page.locator("#chips button.chip", has_text=text).first.click(timeout=timeout)

    click_chip("Size or fit issue")
    click_chip("Unused, tags attached")
    # Eligibility check takes about 2 s, then the resolution chips appear.
    click_chip("Refund ₹1,299", timeout=20000)
    click_chip("Pickup: Tue, 1 Dec, 10 am to 12 pm", timeout=20000)
    click_chip("Confirm return", timeout=20000)
    page.wait_for_selector("text=Return approved", timeout=20000)
    results["result_card_shown"] = page.locator("text=Return approved").count() > 0
    page.screenshot(path=str(out_dir / f"{label}_result.png"), full_page=False)

    # Supervisor console.
    page.locator("#roleS").click()
    page.wait_for_timeout(300)
    results["console_queue_title"] = page.locator("h1", has_text="Approvals and reviews").count() > 0
    page.screenshot(path=str(out_dir / f"{label}_console.png"), full_page=False)

    browser.close()

print(f"[{label}]")
for k, v in results.items():
    print(f"  {k}: {v}")
print(f"  errors: {len(errors)}")
for e in errors[:10]:
    print("   ", e)
