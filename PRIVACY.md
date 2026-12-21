# ClearBudget Privacy Policy & Zero-Data Guarantee

**Short version:** ClearBudget collects, transmits, stores, sells, or shares **zero data**. No browser, no cookies, no accounts, no email, no memberships, no bank logins, no tracking pixels, and no network traffic — nothing.

## Technical Enforcement

1. **No Backend Servers:** ClearBudget has zero servers, databases, API endpoints, or accounts.
2. **No Browser / No WebView:** Neither the Windows desktop app (`ClearBudget.exe`) nor the Android companion uses Chrome, Edge, Safari, or WebView — completely eliminating browser cookies, browsing history, and third-party browser extensions.
3. **Windows Desktop (`ClearBudget-Desktop/`):**
   - Imports zero networking libraries (`socket`, `http`, `urllib`, `requests`, `webbrowser`, `ftplib`, `ssl`, `httpx`, `aiohttp`).
   - Enforced on every test run via automated AST inspection in `ClearBudget-Desktop/tests/test_engine.py`, and inspectable live in-app via **`● Zero-Network Proof`**.
   - Offline Receipt OCR runs purely locally via Windows' built-in `Windows.Media.Ocr` engine with zero network access.
   - Local vault is saved as a plain, accessible JSON file in `Documents\ClearBudget\clearbudget-vault.json` (or `ClearBudget-Data\` next to `ClearBudget.exe` for portable USB mode).
4. **Android (`ClearBudget-Android/`):**
   - `android.permission.INTERNET` and `android.permission.ACCESS_NETWORK_STATE` are intentionally omitted from `AndroidManifest.xml`, so the Android OS kernel physically forbids network sockets.
   - `android:allowBackup="false"` and `data_extraction_rules.xml` block Google Cloud Backup.
   - Receipt OCR uses the bundled on-device ML Kit Latin model directly on the phone.
5. **Encrypted Zero-Server Sync:** Optional `.clearbudget` sync pack encryption uses `PBKDF2-SHA256` (210,000 iterations) + `AES-256-GCM` locally on both Windows and Android so you can safely move sync files via Syncthing, USB, LAN, or Nearby Share.
