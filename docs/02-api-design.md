# 02 RESTful API 設計

> 狀態：Design Only。完整 Schema 見 [03-openapi.yaml](03-openapi.yaml)。Base path：`/api/v1`。

## 1. 從需求找出資源

| 需求中的名詞 | 資源 | 說明 |
|---|---|---|
| 一節紀錄 | **Session**，`/sessions` | 上傳後建立的主要資源 |
| 中場簡報 | **Briefing**，`/sessions/{session_id}/briefing` | 每節一份的唯讀子資源；由圈資料計算，不另外儲存 |

圈與彎的分段是計算簡報的內部資料。車手在這條流程中不需要單獨讀取，所以沒有開放 API。

## 2. 操作

| Method | Path | 用途 | 成功 | 失敗 | FR |
|---|---|---|---|---|---|
| POST | `/sessions` | 上傳原始遙測檔，建立一節紀錄 | 201 `SessionSummary` | 400、409、422 | FR-01 |
| GET | `/sessions?limit=10` | 列出紀錄，最新在前 | 200 `SessionList` | 422 | FR-02 |
| GET | `/sessions/{session_id}/briefing` | 取得該節的中場簡報 | 200 `Briefing` | 404、409、422 | FR-03、FR-04 |

## 3. 錯誤回應

所有錯誤都使用同一個 `Error` 格式：`{ "code": "...", "message": "..." }`。程式依 `code` 判斷，`message` 顯示給車手。

| Status | code | 何時發生 | 用戶端該怎麼做 | AC |
|---|---|---|---|---|
| 400 | `INVALID_FILE` | 缺少檔案、gzip 損壞、不是 JSON | 重新傳送 | AC-02 |
| 422 | `INVALID_TELEMETRY` | 檔案可解析，但缺必要欄位或沒有資料 | 不要重送，檔案本身有問題 | AC-03 |
| 409 | `SESSION_ALREADY_EXISTS` | 同一節已上傳過 | 視為已同步完成 | AC-04 |
| 404 | `SESSION_NOT_FOUND` | 沒有這一節 | 重新整理清單 | AC-11 |
| 409 | `BRIEFING_UNAVAILABLE` | 紀錄存在，但沒有可用圈 | 顯示原因 | AC-10 |
| 422 | `INVALID_PARAMETER` | `limit` 或 `session_id` 格式錯誤 | 修正參數 | — |

## 4. 設計取捨

- **`POST /sessions`，不用 `/sessions/upload`**：Path 以資源為中心，「上傳」由 POST 表達。個人原型目前使用後者，屬於待調整的差異。
- **同步回傳 201**：上傳完成就代表已分析完，車手不必再輪詢進度。代價是上傳請求會等到分析結束。
- **重複上傳回 409，不覆寫**：手機在訊號差時可能重送。409 讓它知道資料已經在主機上，也避免舊紀錄被改掉。
- **簡報用 404 與 409 區分**：404 是「沒有這一節」，409 是「有這一節，但資料不足以計算」。兩者的處理方式不同。
- **低可信度回 200，不是錯誤**：FR-04 要求照樣提供簡報，所以可信度是回應內容的一部分（`confidence`）。
- **沒有 `GET /sessions/{session_id}`**：清單已經提供摘要的全部欄位，這條流程用不到。

## 5. 需求對應檢查

| FR | 操作 | Response Schema | 驗收 |
|---|---|---|---|
| FR-01 | `createSession` | `SessionSummary`、`Error` | AC-01～04、AC-12 |
| FR-02 | `listSessions` | `SessionList`、`Error` | AC-05 |
| FR-03 | `getSessionBriefing` | `Briefing`、`FocusCorner`、`Error` | AC-06、07、10～12 |
| FR-04 | `getSessionBriefing` | `Briefing.confidence` | AC-08、09 |

每項 FR 都有操作，每個操作也都有 FR，沒有多餘的 API。

上一份：[01 需求](01-requirements.md)｜下一份：[03 OpenAPI](03-openapi.yaml)、[04 架構與資料模型](04-architecture-data-model.md)
