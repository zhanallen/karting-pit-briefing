# 卡丁車中場簡報：下一節先改哪個彎？

> **一句話**：上傳剛跑完的一節紀錄，馬上知道下一節最值得先改的彎，以及自己曾經做到的最佳做法。

**狀態：Design Only（尚未實作）**。本次作業交付的是 `docs/` 中的設計文件，文件定義的 API 尚未實作。Repository 內的程式碼是先前完成的個人原型，介面與這份設計不同，不屬於作業交付內容，差異列在[架構文件第 5 節](docs/04-architecture-data-model.md#5-與個人原型的差異)。

## 使用者與問題

業餘卡丁車手在兩節之間只有幾分鐘。圈速表說得出「慢了幾秒」，說不出「慢在哪個彎」；逐圈翻遙測圖又來不及。

## 主要使用情境

車手下場後，手機把手錶的紀錄檔傳到主機。車手打開平板，看到簡報：「T3 平常每圈比你自己的最佳慢 0.51 秒，最佳做法在第 4 圈。」下一節就先練 T3。

## 系統亮點

**跟自己做到過的最佳分段比，並依「平常每圈損失的秒數」排序，最多給 3 個彎。**

- **找得到最快圈看不出的機會**：某個彎的最佳做法不一定出現在最快圈。
- **目標有根據**：煞車點、彎中最低速和出彎速度，都來自車手自己開過的一圈。
- **不假裝準確**：可用圈少於 3 圈時仍提供簡報，但標記為低可信度。

亮點對應的設計：需求 FR-03、FR-04 → `GET /sessions/{session_id}/briefing` → `FocusCorner` → `CornerTime`。

## 核心使用流程

1. 車手跑完一節，手錶在離線狀態下存好遙測檔。
2. 下場後，手機以 `POST /sessions` 上傳檔案。
3. 系統辨識賽道、切圈、分段，並排除出場圈、暖胎圈與進站圈。
4. 車手以 `GET /sessions` 找到最新一節。
5. 車手以 `GET /sessions/{session_id}/briefing` 取得最多 3 個優先改善的彎。
6. 車手選一個彎，下一節照目標練習。

這是 Client–Server 架構：手機與平板是 Client，透過 HTTP 和 JSON 與主機上的 Web Service 溝通。

## 本次不做什麼

- 登入、多車手管理與排名
- 行駛中的即時回饋
- 心率與體能分析、兩圈走線比對、地圖畫面
- 新增或編輯賽道
- 依本設計產生程式碼、資料庫或自動化測試

完整範圍見[需求文件第 4 節](docs/01-requirements.md#4-scope)。

## 文件與閱讀順序

| 順序 | 文件 | 內容 |
|---|---|---|
| 1 | [需求](docs/01-requirements.md) | 問題、情境、範圍、FR、業務規則、驗收條件 |
| 2 | [API 設計](docs/02-api-design.md) | 資源、操作、狀態碼、需求對應 |
| 3 | [OpenAPI 契約](docs/03-openapi.yaml) | OpenAPI 3.1.0，可貼到 [Swagger Editor](https://editor.swagger.io/) 檢視 |
| 4 | [架構與資料模型](docs/04-architecture-data-model.md) | 分層責任、Request Flow、Entity、追蹤範例 |
| 5 | [AI 協作紀錄](docs/05-ai-collaboration.md) | 每輪的建議、判斷與修正 |

## Repository 結構

```
├── README.md      作業入口
├── docs/          作業文件（prototype.md 為原型說明，非作業文件）
├── server/        原型：FastAPI 後端
├── web/           原型：React 分析面板
├── android/       原型：手錶記錄與手機上傳
├── tests/         原型：測試
├── tools/、scripts/  原型：模擬資料與輔助腳本
└── data/tracks/   原型：賽道設定
```

真實駕駛紀錄含有位置與心率，不會放進這個 repository。文件範例使用我 2026-10-24 在 TKS 賽道的實際分段秒數，低可信度範例則為模擬資料。賽道幾何資料來自 © OpenStreetMap contributors（ODbL）。
