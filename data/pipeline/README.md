# 賽程與賽果

在專案根目錄執行。使用 Python 3.12 以上、既有的 requests 和 opencc-python-reimplemented。所有日期以台灣時間判斷。網站只讀 JSON。

```text
日本棋院 ─┐
海峰棋院 ─┼─ 抓取 → 解析 → 逐筆來源紀錄 ─┐
野狐兩表 ─┘                             ├─ SQLite → 合併與檢查 → out/live_schedule.json → 首頁、賽程
棋手主檔、賽事名稱、人工對照 ──────────────┤                 └─ out/health.json → /status/
GoRatings 的 games.json ────────────────┘                          └─ 嚴重時讓 Actions 失敗
```

## 離線驗收

```powershell
python -X utf8 data/pipeline/test_pipeline.py --site
python -X utf8 data/pipeline/run.py --samples D:/GO/data/work/source_samples
python -X utf8 data/pipeline/run.py --rebuild
Set-Location site
$env:FETCH_DATA = '0'
npm.cmd run build
node scripts/check-site.mjs --dist
```

第一行可獨立執行。測試在工作區的臨時目錄複製樣本、注入故障、執行完整匯入、逐位元組比對文字檔、重建資料庫，再讀建置出的 HTML。可用 GO_SAMPLES 指定其他樣本目錄。測試以 SCHEDULE_DATE 固定建置日，瀏覽器仍用台灣今天。省略 --site 只跑資料測試。

--samples 不連網，以 2026-12-19 18:03 為這批樣本的共同重播時間，並非每個原始檔的實際抓取秒數。相同時間視為同一次執行，重跑不累加紀錄。正式更新採每次啟動的台灣時間，保留每次執行紀錄及各筆內容首次讀到的時間。正式更新第一次會排除離線樣本。已有正式資料時，重播請另指定 --state 和 --out，可用 SCHEDULE_DIR 指向測試輸出。

## 正式接線

1. 將 data/pipeline 的程式、設定、schema.sql 和 catalog.jsonl 放進公開資料庫專案同一路徑。首次正式執行不需複製離線 state、out、原始 HTML 或 SQLite。正式執行用 `python -X utf8 data/pipeline/run.py`。
2. 在 daily.yml 現有的 check_update.py 之後、Commit 之前插入 workflow_steps.yml 前兩步。保留原本 Commit 與 Pages hook。在 hook 後面加第三步。可把 `data/pipeline/**` 加進 push.paths。原工作流程已安裝所需套件，已將 out 納入提交。新增步驟會加入兩個 state 文字檔。
3. 正常情況沿用原本的發布步驟。若上游戰績失敗，備用步驟從 HEAD 讀取已發布的棋手主檔，略過新戰績，僅提交賽程、狀態與兩個 state 檔。先前的失敗依然有效。這條路徑仍需要 checkout、Python 與套件可用。程式意外中斷或無法取得一致的輸出時不發布。
4. 網站沿用現有的 FETCH_DATA=1 和 Pages hook。fetch-data.mjs 已會複製 out 內容。FETCH_DATA=0 時優先讀專案根目錄的 out，其次讀 site/src/data。兩者都沒有時保留人工賽程。建議在測試分支先用 workflow_dispatch 看工作摘要，再確認 main 的 Pages 重建與 GitHub Actions 失敗郵件設定。
5. 工作失敗是否寄信取決於收件人的 GitHub 通知設定。這裡沒有獨立寄信服務。如果整個排程沒啟動，就沒有工作可報錯。/status/ 會在開啟時檢查上次執行時間，超過 48 小時提醒站長。

## 為什麼分開存

- Git 追蹤既有 data/master、精簡的 catalog.jsonl、可編輯對照與 state/*.jsonl。觀測紀錄按內容固定排序，同一來源相同資料只存一次。觀測與執行摘要保留約 90 天，舊版本仍可從 Git 找回。GoRatings 只留核對到的對局，避免重複存整份戰績。未收錄新聞全文、圖片或原始網頁。
- SQLite 適合使用外鍵、對照與多來源查詢。二進位檔不便審查，所以 state/schedule.sqlite 排除於 Git。--rebuild 只用上述文字檔重建資料表，不抓網頁、不讀 games.json、不修改輸出。observations 記錄網址、時間與原始欄位，可循 game 查到所有支持或反對的證據。windows 是公告賽期，和單盤分開。
- out/live_schedule.json 依日期列出前 14 天至後 60 天的對局，另含與這段期間相交的公告賽期。空對局保留名額，不補人名。賽程頁對同一屆、同日期優先採用自動資料，其餘日期與賽事說明、分級仍取自 schedule.json。這不保證資料已涵蓋未來 60 天。
- out/health.json 列出來源成功時間、最晚日期、筆數、未對上筆數、候選、矛盾、逾期未報賽果與整體狀態。每個來源的計數以當次有效列為準，待確認清單以目前顯示區間內保存的證據為準。對照率以每次出現的名稱計算，空白欄位不算。GoRatings 的 count 是本機戰績總數，checked 是保存期間能比對的筆數。

## 來源能力與限制

|來源|可讀內容|逾期判準|
|---|---|---|
|日本棋院 2week|六欄為賽果，左勝、△ 執黑。四欄為預告。無年分時取最靠近執行日的月日。|最新賽果超過 8 天。原頁說明每週五更新，假日順延。|
|海峰棋院|首頁前十篇非公告、簡章文章中，有屆次和日期小標的「持黑／白…勝」段落。|最新賽果超過 14 天。|
|野狐月表|從新聞列表找每月全國賽程，取日期區間和賽事。跨月區間不展開為虛構對局。|公告的最晚日期已過 7 天。|
|野狐新聞|列表前十篇符合標題的文章，僅讀明確的隔日 VS 清單和「分別淘汰」的有序名單。敘述性的戰況不推斷勝負。|最晚資料日期已過 10 天。|
|韓國圍棋新聞網 cyberoro|新聞列表最新 12 篇裡「■ … 결과 (왼쪽이 승자)」的賽果表和「대진」的下一輪對陣，比賽當天傍晚就有。表上沒寫日期的賽果，要對得上已排定的那盤才算那一天。整週沒有大賽不算故障。|連網站都讀不到才算失敗。|
|GoRatings|讀現有 data/work/games.json，按日期及雙方編號核對黑白與勝方。缺漏不等同戰績矛盾。|最新戰績超過 5 天。|

抓取有明確 User-Agent，間隔至少 1.2 秒，連線與讀取逾時分別 5、20 秒，最多三次嘗試，重試延長等待。同次執行共用野狐列表。新聞列表可能移除舊文章，版型改變也可能導致少抓。抓不到新資料時保留先前的紀錄。尚未辨識賽事取消或改期，已具名預告可能需要人工核對。

日本棋院月曆樣本顯示載入中，引用 /common_static_page/js/fullCalendar.js，未取得實際事件資料。日本棋院的 match 樣本用來確認縮寫全名。韓國棋院頁面只有載入提示，pageMoveParent 指向下列相對路徑，尚未驗證方法、參數及回應格式，不計入正常來源。

- /record/schedule_in.asp
- /record/diary_in.asp?foreignKey=
- /news/report_in.asp

## 對照與異常處理

- NFKC、已知字形、簡繁、段位與頭銜正規化後，僅接受主檔、人工確認的別名或賽事對照表唯一命中。alias_index 中無法從已核准資料證實的建議不採用。李小溪等同名情形保留所有候選。請核對原文，確定別名唯一才加入 data/master/aliases_manual.json。若同名者需要逐盤判定，切勿加全域別名。
- japan.json 的 events 和 rounds 分別處理日本棋院的賽名、輪次，by_event 處理個別賽事。events.json 補充額外賽事、別名和屆次。屆次連結依序是屆數、起日、迄日、網站事件編號，必要時在賽事編號後加斜線和輪次。超出範圍又沒有屆次就標為未知。更新站內 tournaments.json 後，在網站專案執行 `python -X utf8 data/pipeline/registry.py` 重新匯出精簡名稱表，再同步到公開專案。terms.csv 為四地用語參考，不自動用作別名。
- 合併鍵包含賽事與屆次、日期、正規化輪次、排序後的雙方編號。未定黑白不影響配對。沒有對手的列按同輪次序記錄，成功刷新時替換空名額。同一天同一對棋手有多盤時，無法分辨輪次的 GoRatings 紀錄不硬配。黑白、勝方或目數矛盾就保留各方紀錄，將對局標為 review 並隱藏賽果，待核對原文及修正來源對照或錯誤觀測後重跑。
- run.py 的 LIMITS 可調各來源門檻。歸零、低於上次正常筆數的一半、最新日期倒退、未對上比例增加超過 20 個百分點都會列出。未來賽果、倒置區間及超出抓取範圍的日期會略過。世界大賽逾兩個日曆日仍有缺漏就提示。
- 以下情況結束碼為 2，包括日本棋院歸零或過期、兩個以上網頁來源失效或過期、任一來源連續無資料超過門檻或資料年齡超過門檻兩倍、顯示區間完全沒有對局、世界大賽同日同輪已過三個日曆日仍全部沒有賽果。小問題結束碼為 0，仍寫入狀態頁。確認是賽事空窗期或延期時，請以原始公告為準。
