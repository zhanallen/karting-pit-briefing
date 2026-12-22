import time
from playwright.sync_api import sync_playwright

def main():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1440, "height": 900})
        page = context.new_page()

        print("Navigating to http://localhost:8090...")
        page.goto("http://localhost:8090", wait_until="networkidle")
        time.sleep(2)

        # 1. Capture stint with heart rate
        page.screenshot(path="outputs/web_stint_with_hr.png")
        print("Captured outputs/web_stint_with_hr.png")

        # 2. Select user's stationary stint: stint_1791654349877
        select = page.locator("select")
        if select.count() > 0:
            print("Selecting stint_1791654349877...")
            select.select_option("stint_1791654349877")
            time.sleep(2)
            page.screenshot(path="outputs/web_stationary_stint.png")
            print("Captured outputs/web_stationary_stint.png")

        # 3. Select Taroko benchmark session
        if select.count() > 0:
            print("Selecting taroko_stint_1791634752...")
            select.select_option("taroko_stint_1791634752")
            time.sleep(2)
            page.screenshot(path="outputs/web_taroko_benchmark.png")
            print("Captured outputs/web_taroko_benchmark.png")

        browser.close()

if __name__ == "__main__":
    main()
