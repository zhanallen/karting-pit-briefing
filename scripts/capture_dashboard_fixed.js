import { chromium } from 'playwright';

(async () => {
  const browser = await chromium.launch({ headless: true });
  const context = await browser.newContext({
    viewport: { width: 1440, height: 900 }
  });
  const page = await context.newPage();

  console.log('Navigating to http://localhost:8090...');
  await page.goto('http://localhost:8090', { waitUntil: 'networkidle' });
  await page.waitForTimeout(1500);

  // Capture latest stint (stint_1791653142229 with heart rate)
  await page.screenshot({ path: 'outputs/web_stint_with_hr.png', fullPage: false });
  console.log('Saved outputs/web_stint_with_hr.png');

  // Select user's stint (stint_1791650772691)
  const select = await page.$('select');
  if (select) {
    await select.selectOption('stint_1791650772691');
    await page.waitForTimeout(1500);
    await page.screenshot({ path: 'outputs/web_user_stint_fixed.png', fullPage: false });
    console.log('Saved outputs/web_user_stint_fixed.png');
  }

  await browser.close();
})();
