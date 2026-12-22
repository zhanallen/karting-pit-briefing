# Android & Wear OS 模組開發與除錯指南

本目錄包含卡丁車遙測系統的兩個 Android 端組件：
1. **`wear-logger`**：運行於 **Pixel Watch 4 (Wear OS)**，負責高頻 GPS (1Hz) + IMU (25Hz) + 心率 (1Hz) 的獨立背景採集，離線寫入 `.json.gz`。
2. **`mobile-gateway`**：運行於 **Pixel 10 (Android)**，作為藍牙中繼站。當手錶靠近手機時，自動透過 Google Play Services `Wearable.ChannelClient` 接收紀錄，並透過 4G/5G + VPN 自動上傳至家中主機。

---

## 1. Pixel Watch 4 無線 Wi-Fi ADB 連線與除錯步驟

Pixel Watch 無需實體傳輸線，只要與電腦在同一個 Wi-Fi 網路（或手機熱點）下，即可透過無線 ADB 進行程式燒錄與除錯：

### 步驟 A：在手錶上開啟無線偵錯
1. 進入手錶「**設定**」➔「**系統**」➔「**關於**」➔「**版本**」。
2. 連續點擊「**版本號碼 (Build Number)**」7 次，直到螢幕跳出「您已成為開發人員！」。
3. 返回「設定」選單，進入新增的「**開發人員人員選項**」。
4. 開啟「**ADB 偵錯**」。
5. 向下滑動，開啟「**透過 Wi-Fi 偵錯**」。
6. 點選「**配對新裝置 (Pair new device)**」，手錶會顯示：
   - **IP 位址與通訊埠** (例如 `<手錶IP>:<配對埠>`)
   - **Wi-Fi 配對碼 (6位數)** (例如 `849201`)

### 步驟 B：在 Windows 11 電腦進行配對與連線
打開 PowerShell 或 Windows Terminal，輸入：

```powershell
# 1. 執行配對 (更換為手錶上顯示的 IP 與埠號)
adb pair <手錶IP>:<配對埠>
# 系統提示輸入 6 位數配對碼，輸入後按下 Enter (顯示 Successfully paired)

# 2. 連線至手錶 (此時手錶「透過 Wi-Fi 偵錯」底下會顯示另一個主要連線埠號，如 39871)
adb connect <手錶IP>:<連線埠>

# 3. 檢查連線狀態
adb devices
# 看到類似 <手錶IP>:<連線埠> device 即代表連線成功！
```

### 步驟 C：在 Android Studio 執行
1. 在 Android Studio 開啟 `android/` 目錄。
2. 在頂部裝置下拉選單中直接選取您的 Pixel Watch 4。
3. 點選綠色 **Run (Shift + F10)**，App 便會直接燒錄進手錶！

---

## 2. Pixel 10 手機 Gateway 部署與設定

1. Pixel 10 開啟 USB 偵錯或 Wi-Fi 偵錯連線電腦。
2. 在 Android Studio 選取 `mobile-gateway` 模組並點選 Run。
3. 安裝完成後開啟 App：
   - 設定家中主機的 **VPN IP**（或區網 IP；可在 `android/local.properties` 以 `gateway.defaultHost=` 設定預設值）。
   - 設定連接埠：`8090`。
   - 點擊「儲存設定」。
4. 此後 Gateway 將在背景監聽手錶連線，車手下場走回維修區時自動完成「手錶 ➔ 手機 ➔ 家中主機」的同步。

---

## 3. 無手錶/賽道時的本機演算法除錯
若平時在電腦前想要測試運算引擎或 iPad 儀表板：
直接在專案根目錄執行模擬腳本即可：
```powershell
python tools/mock_generator.py --upload http://localhost:8090/api/v1/sessions/upload
```
系統會自動模擬 10 圈真實桃園大魯閣卡丁車場的高頻遙測並推送到主機。
