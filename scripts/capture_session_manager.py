import time
from playwright.sync_api import sync_playwright

def main():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.goto("http://localhost:8090", wait_until="networkidle")
        time.sleep(2)

        # 1. Capture Header with new session manager pill
        page.screenshot(path="outputs/web_new_header_library.png")
        print("Captured outputs/web_new_header_library.png")

        # 2. Click Session Library button
        lib_btn = page.locator("button[title*='紀錄管理庫']")
        if lib_btn.count() == 0:
            lib_btn = page.locator("button:has-text('紀錄庫')")
        print("lib_btn count:", lib_btn.count())

        if lib_btn.count() > 0:
            lib_btn.click()
            time.sleep(1)
            page.screenshot(path="outputs/web_session_manager_modal.png")
            print("Captured outputs/web_session_manager_modal.png")

            # 3. Filter by track chip '靜態感測測試'
            chip = page.locator("button:has-text('靜態感測測試')")
            if chip.count() > 0:
                chip.last.click()
                time.sleep(1)
                page.screenshot(path="outputs/web_session_manager_filter.png")
                print("Captured outputs/web_session_manager_filter.png")

            # 4. Filter by track chip '全部場地' and search 'taroko'
            all_chip = page.locator("button:has-text('全部場地')")
            if all_chip.count() > 0:
                all_chip.click()
                time.sleep(0.5)

            search_input = page.locator("input[placeholder*='搜尋紀錄']")
            if search_input.count() > 0:
                search_input.fill("taroko")
                time.sleep(1)
                page.screenshot(path="outputs/web_session_manager_search.png")
                print("Captured outputs/web_session_manager_search.png")

        browser.close()

if __name__ == "__main__":
    main()
