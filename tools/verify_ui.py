import os
import time
from playwright.sync_api import sync_playwright

def main():
    output_dir = os.path.abspath("outputs")
    os.makedirs(output_dir, exist_ok=True)

    print("Connecting to Chrome over CDP (port 9222)...")
    with sync_playwright() as p:
        browser = p.chromium.connect_over_cdp("http://127.0.0.1:9222")
        context = browser.contexts[0]
        page = context.pages[-1] if context.pages else context.new_page()

        # Cache busting URL
        url = f"http://localhost:8090/?cache_bust={int(time.time())}"

        # 1. Desktop 1920x1080 View
        page.set_viewport_size({"width": 1920, "height": 1080})
        print(f"Navigating to {url}...")
        page.goto(url, wait_until="networkidle")
        time.sleep(3) # Wait for ECharts and Canvas rendering

        screenshot_desktop = os.path.join(output_dir, "kart_dashboard_desktop.png")
        page.screenshot(path=screenshot_desktop)
        print(f"Captured Desktop Screenshot: {screenshot_desktop}")

        # 2. iPad Pro Landscape View (1194 x 834)
        page.set_viewport_size({"width": 1194, "height": 834})
        time.sleep(1.5)
        screenshot_ipad = os.path.join(output_dir, "kart_dashboard_ipad.png")
        page.screenshot(path=screenshot_ipad)
        print(f"Captured iPad Screenshot: {screenshot_ipad}")

        # 3. Interactive Comparison Test (Click on Lap 2 'VS' button to trigger comparison)
        print("Testing interactive lap comparison...")
        try:
            vs_buttons = page.locator("button:has-text('VS')")
            if vs_buttons.count() > 1:
                vs_buttons.nth(1).click() # Click second VS button
                time.sleep(2.5)
                screenshot_compare = os.path.join(output_dir, "kart_dashboard_compare.png")
                page.screenshot(path=screenshot_compare)
                print(f"Captured Compare Screenshot: {screenshot_compare}")
        except Exception as e:
            print(f"Comparison click warning: {e}")

        print("Verification complete! Browser remains open.")

if __name__ == "__main__":
    main()
