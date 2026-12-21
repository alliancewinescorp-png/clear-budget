# ClearBudget Android (Pure Native Kotlin — Zero WebView · Zero Internet Permission)

A **100% browser-free, zero-WebView, zero-network** native Android companion for **ClearBudget Desktop (`ClearBudget.exe`)**, built with Kotlin + Jetpack Compose + bundled on-device ML Kit offline receipt OCR.

## Privacy Architecture (OS-Enforced)

- **NO `android.permission.INTERNET`** — Intentionally omitted from `AndroidManifest.xml`. Android's Linux kernel physically blocks the app from opening any network socket over Wi-Fi or cellular.
- **NO WebView / NO Browser** — Pure native Jetpack Compose UI. Zero cookies, zero browser extensions, zero ad/telemetry SDKs.
- **NO Cloud Backup** — `android:allowBackup="false"` and `data_extraction_rules.xml` prevent Android from uploading your financial vault to Google Cloud Backup.
- **100% Sync-Compatible with `ClearBudget.exe`** — Uses the exact same `.clearbudget` JSON & AES-256-GCM encrypted sync pack format (PBKDF2-SHA256, 210,000 iterations) so trip entries and camera-scanned receipts merge cleanly into your Home Desktop when you return.
- **In-app audit:** Tap **`● Zero Net`** in the top-right bar to inspect the app's live `PackageManager` permission list on your phone.

## How to Build the `.apk` (2 Free Ways)

### Option A: Automatic Free Build via GitHub Actions (No Android Studio Needed)
1. Push `ClearBudget-Android` to a free GitHub repository (public or private).
2. Open the **Actions** tab → click **Build ClearBudget Android APK** → **Run workflow**.
3. The workflow verifies `AndroidManifest.xml` has zero `INTERNET` permission and outputs **`ClearBudget-Android-APK`** (`app-debug.apk`).
4. Copy `app-debug.apk` to your Android phone and tap it to install.

### Option B: Local Build in Android Studio
1. Open the `ClearBudget-Android` folder in Android Studio and let Gradle sync.
2. Click **Build → Build Bundle(s) / APK(s) → Build APK(s)**.
3. Install `app/build/outputs/apk/debug/app-debug.apk` on your phone.
