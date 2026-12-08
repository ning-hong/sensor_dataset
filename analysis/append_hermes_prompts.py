"""Append this conversation's user messages, without altering existing bytes."""
from pathlib import Path
import hashlib
import json

ROOT = Path(__file__).resolve().parent.parent
TARGET = ROOT / 'prompt.md'
# User text transcribed verbatim from the current conversation, not reconstructed.
ENTRIES = [
('''請切換到 ~/all_the_thing/code/人工智慧概論/sensor_dataset，
列出這個資料夾的檔案，並印出 mapping.csv 的前 5 列。''', '讀取資料夾清單與 mapping.csv 前 5 列。'),
('''在開始之前，請遵守以下規則：

【可以做的】
- 讀取 sensor_dataset 資料夾裡的任何檔案
- 在 sensor_dataset/analysis/ 資料夾裡建立新檔案（程式、輸出結果、圖片都放這裡，資料夾不存在就建立）
- 執行你在 analysis/ 裡寫的 Python 程式

【絕對不可以做的】
- 修改、刪除、移動或重新命名 raw/、mapping.csv、all.csv、bot.py、.env、state.json
- 讀取或顯示 .env 的內容
- 執行 rm、mv、chmod 等會改動既有檔案的指令
- 安裝或解除安裝套件（如果需要新套件，先告訴我名稱，由我決定）

【執行前要先問我的】
- 任何會覆寫既有檔案的動作
- 預計執行超過 5 分鐘的程式

如果某個任務需要違反以上規則，請停下來說明原因，等我同意。
請回覆「了解」並重述規則重點後再開始。''', ''),
('''在 sensor_dataset 資料夾裡，寫一個 check_data.py，讀 mapping.csv，輸出以下資訊：

1. 每個 label（走路／腳踏車／大眾運輸）各有幾筆資料、涵蓋幾個不同日期（從 record_start 取日期）
2. 每個 label 的總錄製時間（分鐘）
3. 列出有問題的檔案：duration_s 小於 300 秒，或 max_gap_s 大於 0.5 秒
4. 每個 label 距離「9 個不同日期」還差幾天

寫完後執行，用表格呈現結果，並簡短說明哪個動作最需要補錄。''', '建立並執行 analysis/check_data.py；此初版仍將問題檔案納入統計。'),
('請問有問題的檔案你也放進去了嗎？', ''),
('有問題的檔案不可以納入統計', '調整 analysis/check_data.py，問題檔案不納入筆數、日期及錄製時間統計。'),
('只要gap五秒內仍可視為有效資料 重新整粒', '將 check_data.py 的 gap 門檻調整為 5 秒，仍保留錄製至少 300 秒的條件。'),
('''🚶 走路（7 筆）
• S001｜2026-11-26｜5分20秒
• S016｜2026-11-30｜8分22秒
• S017｜2026-12-01｜6分50秒
• S030｜2026-12-02｜8分28秒
• S031｜2026-11-25｜5分26秒
• S033｜2026-12-02｜8分28秒
• S038｜2026-12-04｜8分13秒

這些走路資料哪些不行''', '查核指定 ID：S016、S017 的最大 gap 超過 5 秒；指出 S030/S033 重複。'),
('可以幫我把它整理一下 把不連續的地方裁剪掉嗎 原始資料不動 複製出來然後重新編號', ''),
('針對s016 s017做就好', ''),
('''修改一下剛剛的做法：不要把 gap 前後的資料直接接起來。
請在 analysis/ 裡寫 clean_gaps.py：
1. 讀 raw/ 的每個檔案（只讀，不修改）
2. 相鄰兩筆時間差超過 0.5 秒就視為 gap
3. 保留原本的 time 欄位，新增 segment 欄位，每遇到一個 gap 就 +1
4. 長度不到 2 秒的 segment 直接刪除
5. 輸出到 analysis/cleaned/，檔名與原檔相同
6. 另外輸出 analysis/cleaned/gap_report.csv，欄位：id、gap 數量、每個 gap 的位置與長度、刪除的資料秒數、剩餘總秒數

追加一條規則：
- 處理完 gap 後，若某檔案所有 segment 加總的剩餘秒數 < 300 秒，視為不合格：
  不要輸出到 analysis/cleaned/，但仍要列在 gap_report.csv，
  新增 status 欄位標示「合格」或「不合格（剩餘 xxx 秒）」。
- 最後依 label 統計：合格檔案數、合格的不同日期數、距離 9 個日期還差幾天。

執行後用表格列出每個檔案的處理結果。''', '建立 analysis/clean_gaps.py；首次執行停在自我測試，未產生清理輸出。'),
('好', '同意修正 clean_gaps.py 測試資料；重跑全部 38 個原始檔，輸出 25 個合格檔案及 gap_report.csv、label_summary.csv。'),
('請讓我知道我目前的資料哪些可以用', '依清理報告列出可用資料，提醒 S010/S011 與 S030/S033 為重複檔案。'),
('''接下來做窗格處理，產生處理後資料 (b)。

請在 analysis/ 裡寫 process.py：
1. 讀 analysis/cleaned/ 裡所有合格的檔案（只讀，不修改）
2. 每個檔案、每個 segment 分別處理，窗格不可以跨 segment，也不可以跨檔案
3. 窗格長度 0.25 秒，每次往後移動 0.125 秒（50% overlap）
   - 用 time 欄位依「時間」切窗格，不要用固定筆數（取樣率不一定剛好 99 Hz）
   - segment 結尾不滿 0.25 秒的窗格直接捨棄
4. 每個窗格對 gFx、gFy、gFz、gFTotal 各計算：平均值（mean）、總和（sum）
5. 每個檔案輸出到 analysis/processed/，檔名與原檔相同，欄位：
   id, label, segment, window_start, window_end, n_samples,
   gFx_mean, gFy_mean, gFz_mean, gFTotal_mean,
   gFx_sum, gFy_sum, gFz_sum, gFTotal_sum
6. 另外合併成 analysis/processed/processed_all.csv

先只用一個檔案測試，印出前 10 列和 n_samples 的分布（最小、最大、平均），
等我確認沒問題後再處理全部檔案。''', '建立 analysis/process.py，以 S017.csv 試跑，輸出 2,992 個窗格。'),
('確認產生', '嘗試全量處理，遇到 S001 的空窗格而停止，尚未新增全量輸出或合併檔。'),
('''可以修改 process.py，但請改成以下規則：

1. 略過 n_samples < 20 的窗格（包含 n_samples = 0），不補值。
   原因：sum 會隨樣本數變小，樣本不足的窗格會產生誤導的 sum 值。
2. 其他窗格維持原本的時間位置與 0.125 秒步距。
3. 把窗格長度（0.25）、步距（0.125）、最少樣本數（20）設成程式開頭的參數，
   方便之後調整，不要寫死在程式裡。
4. 每個檔案回報：
   - 略過的窗格數、其中 n_samples = 0 的有幾個、略過窗格佔總窗格的比例
   - 有效窗格對應的有效秒數（有效窗格數 × 0.125），並標出低於 300 秒的檔案
5. 另外統計所有 cleaned 檔案中，0.25～0.5 秒之間的 gap 共有幾個、分布在哪些檔案。

修改後先重跑 S001 與 S017，確認 S017 的結果與之前一致（共 2,992 個窗格），
回報給我確認後，再處理全部檔案並建立 processed_all.csv。''', '修改 process.py 並試跑 S001、S017：有效窗格分別為 2,550、2,992；唯讀掃描 25 個 cleaned 檔案，找到 2 個 0.25～0.5 秒 gap。'),
('好', '執行 process.py --all：處理 25 個檔案，共 78,261 個有效窗格，建立 processed_all.csv；略過 15 個窗格，未去重。'),
('可以簡單跟我說處理後的資料跟原資料的差別嗎？', ''),
('''請幫我把我在 Hermes 上對你下過的指令，補進 sensor_dataset/prompt.md。

【這次特別允許】
- 只能在 prompt.md 的最後面「新增」內容，不可以修改或刪除檔案裡已經有的任何文字
- 除了 prompt.md，其他檔案的規則不變（不可修改 raw/、mapping.csv、.env 等）

【要做的事】
1. 先找出你的對話紀錄裡，跟這個 G-Sensor 作業有關的對話（大約從 2026-12-04 開始）。
   如果你讀不到過去的對話紀錄，請停下來告訴我，不要憑記憶重寫。
2. 只取「我」下的指令，保留原文，不要改寫或摘要。
3. 跟 prompt.md 裡已經記錄的指令重複的，就不要再寫。
4. 格式照 prompt.md 現有的寫法：
   - 依日期分段：## YYYY-MM-DD（Hermes）
   - 每條指令一行：- HH:MM　原文（台灣時間）
   - 「好」「可以」這類確認也要記
   - 重要的處理（例如寫了哪個程式、處理了哪些檔案）在該指令下方用一行縮排簡短註記
5. 這些內容要放在「## 分析程式摘要」那一段的「前面」，讓指令紀錄維持依時間排列。
   如果做不到只插入、不動到其他內容，就改放在檔案最後面。

【寫入前】
先把你打算新增的內容完整列給我看，等我確認後再寫入。''', ''),
('這份對話就是', ''),
('你認真看 對話明明可以看到時間', ''),
('算了你先把prompt寫上去時間我自己弄', '依本次授權將這份對話的指令追加於 prompt.md 末尾，日期與時間留待使用者補齊。'),
]


def main():
    original = TARGET.read_bytes()
    text = original.decode('utf-8-sig')
    marker = '<!-- hermes-sensor-current-conversation-prompts-v1 -->'
    if marker in text:
        raise SystemExit('This conversation block already exists; refusing duplicate append.')
    # Existing dated entries are different events. Repeated short confirmations
    # must not be collapsed merely because unrelated earlier sessions say 好.
    import re
    existing = set(re.findall(r'^- \d{2}:\d{2}　(.*)$', text, re.M))
    short_confirmations = {'好','可以','確認產生'}
    additions, skipped = [], []
    for message, note in ENTRIES:
        rendered = message.replace('\n','<br>')
        assert rendered.replace('<br>','\n') == message
        if rendered in existing and message not in short_confirmations:
            skipped.append(message)
            continue
        additions.append('- HH:MM　' + rendered)
        if note:
            additions.append('  - 處理註記：' + note)
    block = ('\n\n' + marker + '\n## 日期待補（Hermes）\n\n'
             '> 以下依本次對話的訊息順序追加；日期與 HH:MM 由使用者補齊。多行原文的換行以 <br> 表示，其餘文字不改寫。相同的「好」若確認不同操作，分別保留；下方處理註記為 agent 補充，不屬於使用者原文。\n\n'
             + '\n'.join(additions) + '\n')
    data = block.encode('utf-8')
    assert TARGET.read_bytes() == original, 'File changed before append; aborting'
    with TARGET.open('ab') as f:
        f.write(data)
    after = TARGET.read_bytes()
    assert after == original + data
    assert after[:len(original)] == original
    print(json.dumps({'appended_user_messages':len(ENTRIES)-len(skipped),
                      'skipped_existing_messages':len(skipped),
                      'original_bytes':len(original), 'appended_bytes':len(data),
                      'original_prefix_sha256':hashlib.sha256(original).hexdigest(),
                      'existing_content_unchanged':True, 'append_readback_verified':True,
                      'path':str(TARGET)}, ensure_ascii=False,indent=2))


if __name__ == '__main__':
    main()
