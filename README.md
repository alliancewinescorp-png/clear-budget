# ClearBudget — 100% Browser-Free, Zero-Network Standalone Home Budget & Finance

A free, completely standalone, **zero-browser, zero-WebView, zero-cookie, zero-network** personal & household finance suite for **Windows Desktop** and **Android**.

- **No browser / no WebView** — Native Win32/Tk executable on Windows (`ClearBudget.exe`) and pure native Kotlin + Jetpack Compose on Android. Zero browser cookies, zero tracking pixels, zero extensions, zero accounts, zero memberships, and zero bank logins.
- **Physically Zero Network** —
  - Windows Desktop imports **zero networking libraries** (enforced on every build via automated AST unit tests in `ClearBudget-Desktop/tests/test_engine.py` and inspectable live via **`● Zero-Network Proof`**).
  - Android omits `android.permission.INTERNET` and `ACCESS_NETWORK_STATE` from `AndroidManifest.xml`, so Android's kernel physically forbids network sockets.
- **Full Offline Receipt OCR** —
  - Windows Desktop uses Windows 10/11's built-in offline `Windows.Media.Ocr` engine (0 bytes uploaded, works even with Windows Defender Firewall outbound blocked).
  - Android uses bundled on-device ML Kit Latin Text Recognition directly from your phone camera.
- **Built for On-the-Run / Trips → Sync When Home → Accessible Files** —
  - Carry your current home balances, budgets, and offline receipt scanner on trips (Android or portable USB `ClearBudget.exe`), then merge cleanly back into your Home Desktop via **2-Way Local Folder Sync** (Syncthing / LAN / USB) or **AES-256-GCM Encrypted `.clearbudget` Sync Packs** with zero duplicates.

## Included Apps

| Folder | Platform | How to Run / Build |
|---|---|---|
| [`ClearBudget-Desktop/`](./ClearBudget-Desktop/README.md) | **Windows Standalone `.exe`** | Double-click **`ClearBudget-Desktop\dist\ClearBudget.exe`** (already built — portable, zero install, works even from a USB stick!) |
| [`ClearBudget-Android/`](./ClearBudget-Android/README.md) | **Native Android `.apk`** | Pure Kotlin + Jetpack Compose (zero WebView, zero `INTERNET` permission). Build free via GitHub Actions or Android Studio. |

## Documentation

- [USER_GUIDE.md](./USER_GUIDE.md) — Step-by-step instructions for daily use, leaving home & syncing when back home, portable USB mode, offline receipt OCR, bank CSV/OFX imports, subscription alerts, and household splits.
- [PRIVACY.md](./PRIVACY.md) — Technical zero-data, zero-browser, zero-network guarantee.
