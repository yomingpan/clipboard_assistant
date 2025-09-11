# Clipboard Assistant (Windows MVP)

一個 Windows 平台的 Python 小工具：
- 全域熱鍵（預設 `Ctrl+Shift+V`）彈出 UI
- 讀取剪貼簿文字，支援 JSON Pretty Print
- 可選預設 Prompt（摘要、重寫）或自訂 Prompt
- 以 **Dummy API** 模擬 OpenAI-compatible 文字產生
- 結果可一鍵複製或直接貼回前一個應用

## 需求

- Windows 10/11
- Python 3.10+（建議）
- 依賴：PySide6、keyboard、pyperclip、pyyaml

## 安裝

```powershell
cd clipboard_assistant_mvp
py -3 -m venv .venv
.\.venv\Scripts\pip install -U pip
.\.venv\Scripts\pip install -r requirements.txt
```

## 執行

```powershell
.\.venv\Scripts\python main.py
```

在任何應用中按下 `Ctrl+Shift+V`，彈出視窗：
1. 選「摘要」或「重寫」，或切到「自訂」自行輸入 Prompt；
2. 點「產生結果」，下方會顯示 Dummy API 的模擬結果；
3. 可點「複製結果」或「直接貼上」。

- 若剪貼簿內容像 JSON，會自動以縮排美化；也可手動按「Pretty JSON」。

## 自訂熱鍵與 Prompt

編輯 `config.yaml`：

```yaml
hotkey: "ctrl+shift+v"
prompt_templates:
  摘要: "請以條列方式，精簡總結以下內容（最多5點）：\n\n{content}"
  重寫: "請改寫以下內容，使其更清晰、語氣自然，但保留原意：\n\n{content}"
  自訂: ""
```

## 打包為 EXE（PyInstaller）

```powershell
.\.venv\Scripts\pip install pyinstaller
.\.venv\Scripts\pyinstaller --onefile --windowed --name ClipboardAssistant main.py --add-data "config.yaml;."
```

產生 `dist\ClipboardAssistant.exe`。第一次執行可能會被 Windows Defender 警告，若你信任此檔，請允許執行。

## 注意

- `keyboard` 監聽全域熱鍵在部分環境可能需要以系統管理員身分執行。
- Dummy API 僅為離線模擬，未實際呼叫網路。
- 後續若要接 OpenAI-compatible 服務，請在 `api.py` 實作真實 HTTP 請求。


## 連接 Groq / Llama（Ollama）/ Together

編輯 `config.yaml`：

```yaml
openai_api:
  # dummy | openai | openai_compatible | groq | ollama | together
  provider: "groq"
  base_url: ""     # 留空則由 provider 自動帶入
  api_key: ""      # 也可用環境變數，如 GROQ_API_KEY / TOGETHER_API_KEY
  model: "llama-3.3-70b-versatile"  # 依各平台模型名調整
```

- **Groq**：OpenAI 相容 base_url = `https://api.groq.com/openai/v1`（會自動帶入）。請設定 `GROQ_API_KEY` 或在 `config.yaml` 內填 `api_key`。
- **Ollama（本機 Llama）**：設定 `provider: "ollama"`，預設 base_url = `http://localhost:11434/v1`。先在本機執行 `ollama run llama3` 等模型。
- **Together**：設定 `provider: "together"`，base_url = `https://api.together.xyz/v1`，並指定對應的 Llama 模型名。

若要直接指定其他 OpenAI-compatible 服務（如 Meta Llama API、DeepInfra、OpenRouter 等），可設 `provider: "openai_compatible"` 並手動填 `base_url` 與 `api_key`。

> 未安裝 `openai` 時，程式會改用 `requests` 呼叫 `/v1/chat/completions`。



## 產生exe檔案
```
Windows 打包指令（含托盤與圖示）

pyinstaller ^
  --onefile --windowed ^
  --name ClipboardAssistant ^
  --add-data "config.yaml;." ^
  --add-data "icon.png;." ^
  --icon "icon.ico" ^
  --collect-all PySide6 ^
  main.py

說明：
- `--icon icon.ico` 設定 EXE 的檔案圖示（Windows 需要 .ico）。
- `--add-data icon.png;.` 隨包帶入 UI 與系統托盤用到的 PNG 圖示（程式會透過 `_MEIPASS` 讀取）。
- `--windowed` 避免跳出主控台視窗。

注意事項：
- main.py 已呼叫 `app.setQuitOnLastWindowClosed(False)`，視窗隱藏或關閉時應保持在系統托盤常駐（Esc 只會隱藏視窗，不會結束程式）。
- 若托盤圖示仍未顯示，請確認 `icon.png` 與 `icon.ico` 存在於專案根目錄，且被如上指令一併打包。
```
