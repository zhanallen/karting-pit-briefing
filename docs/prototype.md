> 這是既有個人原型的操作說明，**不屬於本次作業的六份繳交文件**。作業入口請看 [README](../README.md)。
>
> 測試需安裝 `server/requirements.txt` 與 `pytest`，在根目錄執行 `pytest`。其中兩項測試需要未公開的個人駕駛紀錄，在 clone 下來的環境會失敗。

# 🏎️ Kart Telemetry System (卡丁車高頻遙測與數據分析平台)

專為卡丁車手打造的高頻賽車數據記錄與分析平台：
- **賽道端**：配戴 **Pixel Watch 4 (Wear OS)** 獨立離線採集 1Hz GPS + 25Hz 六軸 IMU + 1Hz 光學心率。
- **中繼端**：**Pixel 10 (Android)** 透過 Google Play Services `Wearable.ChannelClient` 背景接收手錶紀錄，並經由 VPN 自動推送至主機。
- **主機端**：**Windows 11 + Docker** 容器化運行賽車運算引擎（Gate Crossing 跨線內插、三次樣條走線平滑、Delta-T 時間差分析）。
- **分析端**：**iPad (Safari PWA)** 橫向雙欄專業賽車儀表板，支援衛星走線熱區、多通道同步滾動、理論最佳圈與 G-G 摩擦圓分析。

---

## 🚀 快速啟動 (Quick Start)

### 1. 啟動主機 Docker 服務
在 Windows 11 電腦的專案目錄下：

```powershell
docker compose up -d
```

* **Web 分析儀表板**：`http://localhost:8090` (或透過區網 / VPN 存取 `http://<主機-IP>:8090`)
* **後端 REST API**：`http://localhost:8000/docs` (Swagger 互動式文件)

### 2. 在 iPad 上開啟分析面板
1. 確保 iPad 已連上家中 VPN（如 WireGuard / Tailscale / Radmin VPN）。
2. 在 iPad 打開 Safari，網址列輸入：
   ```
   http://<主機 VPN IP>:8090
   或
   http://<主機區網 IP>:8090
   ```
3. 點擊 Safari 分享按鈕 ➔ **「加入主畫面 (Add to Home Screen)」**。
4. 從主畫面開啟即可享有全螢幕、無網址列干擾的專業賽車遙測座艙！

### 3. 本機測試數據重放 (無需手錶即可驗證)
執行內建的賽道模擬器，模擬 10 圈桃園大魯閣卡丁車場的高頻遙測並自動上傳：

```powershell
python tools/mock_generator.py --upload http://localhost:8090/api/v1/sessions/upload
```

---

## 📁 專案架構目錄

```
racing_log/
├── docker-compose.yml              # Docker 一鍵啟動配置
├── .env                            # 環境變數 (連接埠 PORT=8090)
├── data/                           # 持久化資料庫與日誌 (掛載至 Docker)
│   ├── sessions/                   # 存放各節 Stint 原始與解析檔案
│   └── tracks/                     # 卡丁車賽道起終點 Gate 座標庫
├── server/                         # 家中主機後端核心 (Python FastAPI)
│   ├── Dockerfile
│   ├── app/
│   │   ├── main.py                 # FastAPI 入口
│   │   ├── api/routes.py           # REST 路由 (上傳、單圈、對比)
│   │   ├── core/lap_engine.py      # Gate Crossing 跨線線性內插
│   │   ├── core/spline_filter.py   # 三次樣條插值與 IMU 低通濾波
│   │   ├── core/delta_t.py         # Delta-T 距離基準時間差計算
│   │   └── core/track_db.py        # 台灣卡丁車場座標資料庫
├── web/                            # iPad 專業分析網頁面板 (React + Tailwind + ECharts)
│   ├── Dockerfile
│   ├── nginx.conf                  # Nginx 反向代理
│   ├── src/
│   │   ├── components/TrackMap.tsx # 走線熱區與煞車點圖
│   │   ├── components/TelemetryCharts.tsx # 多通道同步滾動遙測圖
│   │   ├── components/LapTable.tsx # 單圈榜與理論最佳圈
│   │   └── components/GGDiagram.tsx# 摩擦極限圓 (Traction Circle)
├── android/                        # Android / Wear OS 原始碼與部署說明
│   ├── README.md                   # Wi-Fi ADB 無線除錯與燒錄教學
│   ├── wear-logger/                # Pixel Watch 4 專用採集專案
│   └── mobile-gateway/             # Pixel 10 專用中繼上傳專案
└── tools/
    └── mock_generator.py           # 虛擬卡丁車賽道數據生成腳本
```

---

## 🌟 核心特色

1. **零震動風險**：手機不上車，徹底免除相機 OIS 被卡丁車硬震損毀的疑慮。
2. **手腕轉向數據**：藉由手錶陀螺儀在方向盤上的旋轉，直接獲取入彎方向盤修正頻率與平順度。
3. **心率與圈速交叉分析**：清楚看見體力極限對單圈成績與煞車失誤點的直接影響。
4. **自訂賽道門檻**：支援自由新增與劃定起終點線，任何小型卡丁車場皆可自動精確計時。
