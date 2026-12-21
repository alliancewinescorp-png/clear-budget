# ClearBudget Desktop (Windows — 100% Browser-Free & Zero-Network)

A standalone, native Windows home budgeting, cash-flow, subscription tracker, and offline receipt OCR studio with **zero browser, zero WebView, zero cookies, zero extensions, and zero network calls**.

## Quick Start (Zero Setup Required)

1. Open `dist\` and double-click **`ClearBudget.exe`**.
2. You can copy or move **`ClearBudget.exe`** anywhere on Windows (Desktop, `Antigravity Apps`, or a USB flash drive) — it is completely self-contained and does **not** require Python, Node.js, or any web browser.
3. **Portable USB Mode (Optional):** Create an empty folder named **`ClearBudget-Data`** right next to `ClearBudget.exe`. ClearBudget will store its local vault inside that folder so your app and all data travel together! (Otherwise your vault is stored cleanly in `Documents\ClearBudget\clearbudget-vault.json`.)

## Privacy Guarantees (Verify Yourself)

- **Zero browser / zero WebView:** Built on native Win32/Tk GUI + local `Pillow` + local `cryptography` (AES-256-GCM) + native Windows offline `Windows.Media.Ocr`.
- **Zero networking libraries imported:** Verified on every test run (`tests/test_engine.py`) via AST inspection (`socket`, `http`, `urllib`, `requests`, `webbrowser`, `ftplib`, `ssl`, `httpx`, `aiohttp` are never imported).
- **In-app audit:** Click the green **`● Zero-Network Proof`** button in the top-right header anytime.
- **Windows Firewall test:** Add an Outbound Block rule for `ClearBudget.exe` in Windows Defender Firewall — every single feature (including offline Receipt OCR, CSV/OFX import, and 2-Way Folder Sync) continues working at 100%.

## Rebuilding From Source (Optional)

```powershell
.\.venv\Scripts\pytest.exe -v
.\.venv\Scripts\pyinstaller.exe --noconfirm --clean ClearBudget.spec
```
The refreshed standalone executable is written to `dist\ClearBudget.exe`.
