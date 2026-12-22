# 04 架構與資料模型

> 狀態：Design Only。名稱與 [03-openapi.yaml](03-openapi.yaml) 一致。

## 1. 分層架構

```mermaid
flowchart LR
    C[Client<br/>手機／平板] -- HTTP --> R[SessionRouter]
    R --> SS[SessionService]
    R --> BS[BriefingService]
    SS --> LA[LapAnalyzer]
    SS --> TR[TrackRepository]
    SS --> SR[SessionRepository]
    BS --> TR
    BS --> SR
    SR --> D[(紀錄儲存)]
    TR --> P[(賽道設定檔)]
```

| 層 | Component | 負責 | 不負責 |
|---|---|---|---|
| Router | `SessionRouter` | 解析 HTTP 請求、驗證參數、把結果或錯誤轉成狀態碼 | 計算、讀寫檔案 |
| Service | `SessionService` | 解壓與驗證內容、檢查重複、辨識賽道、協調分析與儲存（BR-07～09） | HTTP 狀態碼、儲存格式 |
| Service | `LapAnalyzer` | 純計算：切圈、分段、判定可用圈（BR-01、BR-02） | 讀寫任何資料 |
| Service | `BriefingService` | 中位數、損失、排序、可信度、理論最佳（BR-03～06） | 重新切圈 |
| Repository | `SessionRepository` | 存取 Session、Lap、CornerTime 與原始檔 | 業務判斷 |
| Repository | `TrackRepository` | 讀取預設賽道（唯讀） | 辨識規則 |

`LapAnalyzer` 只接收資料、回傳結果，所以之後可以單獨用模擬資料測試。

## 2. Request Flow：`GET /sessions/{session_id}/briefing`

```mermaid
sequenceDiagram
    participant C as Client
    participant R as SessionRouter
    participant B as BriefingService
    participant S as SessionRepository
    participant T as TrackRepository
    C->>R: GET /sessions/stint_1792826729431/briefing
    R->>R: 檢查 session_id 格式（不符 → 422）
    R->>B: get_briefing(session_id)
    B->>S: find_session(session_id)
    S-->>B: Session（沒有 → 404）
    B->>S: list_laps_with_corner_times(session_id)
    S-->>B: Lap 與 CornerTime
    B->>B: 取可用圈（0 圈 → 409）
    B->>T: get_track(track_id)
    T-->>B: 彎道順序與方向
    B->>B: 中位數 → 損失 → 排序取前 3 → 可信度
    B-->>R: Briefing
    R-->>C: 200 Briefing
```

Service 丟出帶有 `code` 的領域錯誤，由 Router 統一轉成 `Error` 與狀態碼。

上傳（`POST /sessions`）的順序：Router 取出檔案 → `SessionService` 解壓（400）、驗證（422）、檢查重複（409）、辨識賽道 → `LapAnalyzer` 切圈與分段 → `SessionRepository` 一次存入原始檔與結果 → 201。

## 3. 資料模型

```mermaid
erDiagram
    SESSION ||--o{ LAP : "包含"
    LAP ||--o{ CORNER_TIME : "分成"
    SESSION {
        string session_id PK
        string track_id FK "可為 null"
        datetime started_at
        string raw_file_path
    }
    LAP {
        string session_id PK, FK
        int lap_number PK
        float lap_time_s
        string exclusion_reason "null 代表可用圈"
    }
    CORNER_TIME {
        string session_id PK, FK
        int lap_number PK, FK
        string corner_id PK
        float segment_time_s
        float brake_point_m
        float min_speed_kmh
        float exit_speed_kmh
    }
```

| Entity | 識別方式 | 說明 |
|---|---|---|
| Session | `session_id`（手錶產生） | 一節駕駛紀錄。不在已知賽道時 `track_id` 為 null，也沒有 Lap。 |
| Lap | `session_id` + `lap_number` | 一圈。`exclusion_reason` 的值與 OpenAPI `ExcludedLap.reason` 相同。 |
| CornerTime | `session_id` + `lap_number` + `corner_id` | 一圈在一個彎的分段時間與做法。可用圈一定有全部彎的資料（BR-02）。 |

**不是主要 Entity 的資料**

- **Track（參考資料）**：預先建立的唯讀設定檔，包含 `track_id`、名稱、起終點線，以及依序排列的彎道（`corner_id`、`direction`、起訖位置）。`Session.track_id` 指向它；本次沒有管理它的 API。
- **Briefing（計算結果）**：每次由 Lap 與 CornerTime 算出，不儲存，因此不會和來源資料不一致。
- **`total_lap_count`、`usable_lap_count`、`best_lap_time_s`**：同樣由 Lap 算出。

儲存方式未限定。一個人使用時檔案就夠；改用資料庫時只需要替換 Repository。

## 4. Traceability

**亮點的完整對應**

| FR | API | OpenAPI Schema | Component | Entity |
|---|---|---|---|---|
| FR-03 優先改善的彎 | `GET /sessions/{session_id}/briefing` | `Briefing` → `FocusCorner` → `CornerTarget` | `SessionRouter` → `BriefingService` → `SessionRepository` | `CornerTime`、`Lap` |

以範例中的 T3 為例：9 圈可用圈的 `CornerTime.segment_time_s`（9.219、9.173、8.664、8.731、8.960、8.925、9.234、9.195、9.209）→ `BriefingService` 算出中位數 9.173、最佳 8.664 → `FocusCorner.median_loss_s` = 0.509，`rank` = 1 → `target` 取自第 4 圈的 `CornerTime`。

**其他需求**

| FR | API | OpenAPI Schema | Component | Entity |
|---|---|---|---|---|
| FR-01 | `POST /sessions` | `TelemetryFile`、`SessionSummary` | `SessionService`、`LapAnalyzer` | Session、Lap、CornerTime |
| FR-02 | `GET /sessions` | `SessionList` | `SessionService` | Session、Lap |
| FR-04 | `GET /sessions/{session_id}/briefing` | `Briefing.confidence` | `BriefingService` | Lap |

## 5. 與個人原型的差異

這個 repository 另有一套先前完成的原型（見 [prototype.md](https://github.com/zhanallen/karting-pit-briefing/blob/main/docs/prototype.md)）。它提供了題目的實際經驗，但**不是這份設計的實作**。主要差異：

| 項目 | 本設計 | 原型現況 |
|---|---|---|
| 上傳 | `POST /sessions`，成功 201 | `POST /sessions/upload`，成功 200 |
| 重複上傳 | 409，不覆寫 | 直接覆寫 |
| 內容驗證失敗 | 422 | 沒有資料時 400，欄位錯誤時 500 |
| 錯誤格式 | `{code, message}` | FastAPI 預設的 `{detail}` |
| 圈數不足 | `confidence: low` | 沒有可信度標記 |
| 無法產生簡報 | 409 | 404 |
| 分層 | Router／Service／Repository | 路由函式直接讀寫 JSON 檔 |
| 功能範圍 | 3 個操作，只用時間、位置與速度 | 另有地圖對位、彎道設定、心率與兩圈比對等 |

上一份：[03 OpenAPI](03-openapi.yaml)｜下一份：[05 AI 協作紀錄](05-ai-collaboration.md)
