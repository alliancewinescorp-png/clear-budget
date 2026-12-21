# ClearBudget User Guide (Standalone Desktop & Android)

Welcome to **ClearBudget** — your 100% browser-free, zero-network budgeting, cash-flow, subscription, and offline receipt studio.

---

## 1. Getting Started on Windows (`ClearBudget.exe`)

1. Open `ClearBudget-Desktop\dist\` and double-click **`ClearBudget.exe`** (no browser, no installer, no account).
2. Open the **Sync, Trip & Privacy** tab:
   - Set your **Device Name** (e.g., `Home Desktop`).
   - Choose your **Currency** and enter your current **Starting Balance** (checking / cash on hand) so **True Safe-to-Spend** and the **30-Day Cash-Flow Runway** start from your real balance.
   - Click **Save Settings**.
3. *(Optional)* Click **Load Sample Household** on the Overview tab to explore realistic budgets, subscriptions, price-hike alerts, and household splits before entering your own data. Click **Wipe Local Vault** whenever you want a clean slate.
4. *(Optional)* Click **Set / Remove PIN Lock** to require a local startup PIN/passphrase.

### Where Are My Files Stored? (Accessible Local Data)
- By default, your vault is stored cleanly at:
  `C:\Users\<YourName>\Documents\ClearBudget\clearbudget-vault.json`
- Click **Open Local Vault Folder** in the **Sync, Trip & Privacy** tab anytime to view, copy, or back up your file directly in Windows Explorer.
- **Portable USB / Travel Laptop Mode:** Create a folder named **`ClearBudget-Data`** right next to `ClearBudget.exe`. ClearBudget automatically uses that folder so your executable and full database travel together on a USB stick!

---

## 2. Leaving Home, Entering Data on a Trip, and Syncing Back Home

ClearBudget is built so your data is **current before you leave home**, easy to capture **offline on the run**, and **merges cleanly with zero duplicates when you get home**.

### A. Before Leaving Home (Take Current Data With You)
- **Using a Local Sync Folder (Recommended — e.g. free peer-to-peer Syncthing, LAN share, or USB stick):**
  1. On **Home Desktop (`ClearBudget.exe`)** → **Sync, Trip & Privacy** → click **Choose Sync Folder** and pick your Syncthing/USB folder.
  2. ClearBudget writes `clearbudget-live-sync.clearbudget` containing your latest balances, budgets, and bills.
  3. On your **Android phone (`ClearBudget`)** → **Home Sync** tab → tap **Import & Merge Home Sync Pack** and pick that file from your synced folder. Your phone now holds 100% current home numbers completely offline!
- **Or without a Sync Folder:** Click **Export Sync Pack (.clearbudget)** on desktop, transfer the file to your phone (USB cable, Nearby Share / Quick Share, or local Wi-Fi), and import it on Android.

### B. While Away From Home / On a Trip (100% Offline)
- Set an **Active Trip Tag** (e.g. `Madrid-Trip` or `Roadtrip`) so every new entry is automatically grouped under `#Madrid-Trip`.
- **Quick Text / Voice Entry:** Type naturally (or tap your phone keyboard's offline microphone):
  - `"$14.50 lunch chipotle #trip"` → auto-fills amount, merchant, Dining category, and `#trip`
  - `"Netflix 17.99 monthly"` → auto-checks tracking as a monthly subscription
  - `"+3200 paycheck"` → logs Income
- **Offline Receipt OCR:**
  - On **Android:** Tap **Scan Receipt (OCR)** → snap a photo with the camera → bundled on-device OCR reads the merchant, date, and grand total offline and saves a compressed receipt photo locally.
  - On **Windows (`ClearBudget.exe`):** Click **Scan Receipt (Offline OCR)** → choose any receipt photo (`.jpg`, `.png`, `.webp`, etc.) → Windows' built-in offline `Windows.Media.Ocr` engine extracts merchant, date, and total with 0 bytes uploaded.

### C. Returning Home (Zero-Duplicate Smart Merge)
1. On **Android** → **Home Sync** tab → *(optional: enter an AES-256 passphrase if moving the file over messaging/shared folders)* → tap **Export Sync Pack for Home (.clearbudget)** into your Syncthing folder or transfer via USB / Nearby Share.
2. On **Home Desktop (`ClearBudget.exe`)** → **Sync, Trip & Privacy**:
   - Click **2-Way Sync Now** (if using a Sync Folder) — it automatically merges **all** `.clearbudget` files in the folder AND publishes the newly combined snapshot back so your phone can pull the updated home state!
   - Or click **Import & Merge Sync Pack** and pick the file from your phone.
3. ClearBudget merges by unique **UUID + timestamp + deletion tombstones** so edits, receipts, and deletions from both devices combine cleanly with **zero duplicates**.

---

## 3. Banks & Auto-Import (Zero Bank Passwords · Zero Trackers)

ClearBudget **never** asks for or stores your bank username or password, and never uses third-party data aggregators.

1. Open the **Banks & Auto-Import** tab and click **+ Add Bank** to save your bank's **Name, Address, Phone, Email, and Online Banking Website**.
2. Select your bank and click **Open Online Banking ↗** — this opens your bank's official website directly in your system browser so you sign in privately with your bank.
3. Download your account activity as **CSV**, **OFX**, or **QFX** (these are pure plain-text data files — they cannot contain tracking pixels, cookies, or executable code).
4. Back in ClearBudget, click **Scan Downloads Now** (or check **Auto-watch Downloads every 5s**): ClearBudget automatically detects new bank statements in your Downloads folder, skips previously imported duplicates, auto-categorizes each transaction locally, and imports them in 1 click!

---

## 4. Credit Cards (Debt & Carryover) and Auto Loans / Leases

Open the **Cards & Auto** tab (or **Banks → Credit Cards / Auto** on Android):

### Credit Cards
1. Click **+ Add Credit Card** to store each card's **Name, Address, Phone Number, Email, Website**, **Carryover Balance** (unpaid revolving balance from prior statements), Credit Limit, and APR %.
2. **Entering Card Purchases:** Click **+ Card Charge** on any card (or choose a card under **Account / Credit Card** in Quick Add). Card purchases count against your monthly category budget and increase that card's **Current Debt** without double-draining checking cash.
3. **Logging Card Payments:** Click **Log Card Payment** to record a payment from Checking — ClearBudget reduces both your Checking balance and your Card Debt automatically.
4. Your **Total Credit Card Debt** and **Carryover Balance** are displayed live in both **Cards & Auto** and on the **Overview** strip.

### Auto Loans & Leases
1. Click **+ Add Auto Loan / Lease** and select **Loan** or **Lease**.
2. Enter **Monthly Payment**, **Term (months)**, and **Remaining Payments** — plus **Remaining Loan Balance** and **Interest Rate (APR %)** for Loans.
3. Click **Log Monthly Payment** each month to record the expense, reduce **Remaining Payments** by 1, and (for Loans) automatically amortize interest vs. principal off your **Remaining Loan Balance**.

---

## 5. Overview & Upcoming Bills (Zero Push Servers)

- Your **Overview & Runway** tab shows **True Safe-to-Spend**, **Monthly Income & Spent**, the **30-Day Cash-Flow Runway**, and **Upcoming Bills & Trials**.
- Click **+ Add Bill** right inside the Upcoming Bills card to track scheduled due dates (rent, utilities, streaming plans, free trials), **Log Paid** when a bill clears, or **.ics Alerts** to export 3-day advance calendar alarms into Outlook, Thunderbird, Apple Calendar, or Google Calendar.

---

## 6. Monthly Budgets & Categories

1. Open **Budgets & Categories** to see all spending categories listed alphabetically (A–Z) with monthly caps, spent amounts, remaining balance, and usage %.
2. Click **+ Add Category** to create a custom category and enter its monthly budget amount in one popup.
3. Double-click any category (or click **Edit Budget**) to adjust its monthly cap, click **Toggle Rollover** for uneven categories like Health or Travel, or click **Delete Category** to remove unused ones.

---

## 7. Customizing Display (Colors, Fonts & Oval Buttons) & Privacy Verification

- Click **Display** in the top-right header (or **Display & Theme...** in **Sync, Trip & Privacy**) to switch between presets (**SERA Classic**, **Midnight Slate**, **Charcoal Gold**, **Ocean Teal**, **Crisp Light**), pick custom colors for the Window/Title Bar, Card Surface, Continuous Border, Text, and Oval Buttons, and adjust **Font Family**, **Base Font Size (8–14)**, **Font Weight**, and **Button Oval Radius** with live preview.
- **Export CSV Spreadsheet** (`Transactions` or `Sync, Trip & Privacy` tab) — opens directly in Excel or LibreOffice Calc.
- **Export `.ics` Renewal Alerts** — opens in any desktop or mobile calendar.
- **Click `● Zero-Network Proof`** in the top-right header anytime to confirm live that **zero networking modules** are loaded in the process.
