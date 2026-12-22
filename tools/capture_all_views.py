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

        # 1. Desktop view with newly synced stint
        page.set_viewport_size({"width": 1920, "height": 1080})
        url = f"http://localhost:8090/?cache_bust={int(time.time())}"
        print(f"Navigating to {url}...")
        page.goto(url, wait_until="networkidle")
        time.sleep(2.5)

        # Ensure latest stint is selected
        page.select_option("select", value="stint_1791650345039")
        time.sleep(2.0)
        shot1 = os.path.join(output_dir, "e2e_dashboard_new_stint.png")
        page.screenshot(path=shot1)
        print(f"Captured: {shot1}")

        # 2. Select the 10-lap Taroko track session to verify full telemetry & comparisons
        page.select_option("select", value="taroko_stint_1791634752")
        time.sleep(2.5)
        shot2 = os.path.join(output_dir, "e2e_dashboard_taroko_analysis.png")
        page.screenshot(path=shot2)
        print(f"Captured: {shot2}")

        # 3. Interactive Comparison on Taroko: Compare Best Lap 5 with Lap 2
        vs_buttons = page.locator("button:has-text('VS')")
        if vs_buttons.count() > 1:
            vs_buttons.nth(1).click()
            time.sleep(2.5)
            shot3 = os.path.join(output_dir, "e2e_dashboard_taroko_compare.png")
            page.screenshot(path=shot3)
            print(f"Captured: {shot3}")

        # 4. iPad Pro Landscape View (1194 x 834)
        page.set_viewport_size({"width": 1194, "height": 834})
        time.sleep(2.0)
        shot4 = os.path.join(output_dir, "e2e_dashboard_ipad.png")
        page.screenshot(path=shot4)
        print(f"Captured: {shot4}")

        print("All UI verifications complete!")

if __name__ == "__main__":
    main()
