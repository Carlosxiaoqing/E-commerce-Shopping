"""Optional offline DOM smoke test with Playwright and Chromium."""
from pathlib import Path
from shutil import which

from playwright.sync_api import sync_playwright
from samples import photo, TB, ALI

source = Path("extension/popup.js").read_text()
action = source[source.index("function pageAction"):source.index("async function execute")]
with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=which("chromium"))
    page = browser.new_page()
    page.route("**/*", lambda route: route.fulfill(content_type="text/html",body=f"""
      <input type=file accept="image/*" onchange="document.title=this.files[0].name">
      <a href="{TB}">商品1</a><a href="{ALI}">商品2</a>
      <a href="https://invalid.example/">其他</a>"""))
    for domain in ["www.taobao.com","www.1688.com"]:
        page.goto("https://" + domain)
        page.evaluate("("+action+")",photo())
        assert page.title()=="product.jpg"
        assert [r["url"] for r in page.evaluate("("+action+")", "")] == [TB,ALI]
    browser.close()
    print("Offline DOM OK")
