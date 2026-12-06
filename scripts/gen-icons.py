"""Renders media/icon.svg to PNG at every size using Playwright (Chromium)."""
import pathlib
from playwright.sync_api import sync_playwright

media = pathlib.Path(__file__).resolve().parent.parent / "media"
svg = (media / "icon.svg").read_text()
sizes = [16, 32, 48, 64, 128, 256, 512]
with sync_playwright() as p:
    b = p.chromium.launch()
    for s in sizes:
        pg = b.new_page(viewport={"width": s, "height": s}, device_scale_factor=1)
        pg.set_content('<html><body style="margin:0;background:transparent">' + svg.replace('<svg ', '<svg width="%d" height="%d" ' % (s, s), 1) + "</body></html>")
        pg.screenshot(path=str(media / ("icon.png" if s == 128 else "icon-%d.png" % s)), omit_background=True)
    b.close()
print("icons written")
