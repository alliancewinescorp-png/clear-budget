"""Automated tests for ClearBudget Desktop engine, native offline OCR & zero-network guarantee."""

from __future__ import annotations

import ast
import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from clearbudget_app.engine import (
    apply_auto_monthly_payment,
    build_subscriptions_ics,
    compute_auto_summary,
    compute_cash_flow_summary,
    compute_category_budgets,
    compute_credit_card_summary,
    compute_household_settlement,
    create_empty_data,
    create_lock_verifier,
    create_sync_pack,
    decrypt_sync_pack,
    detect_recurring_charges,
    encrypt_sync_pack,
    export_transactions_csv,
    generate_id,
    merge_sync_pack,
    normalize_bank_url,
    parse_bank_statement_file,
    parse_quick_entry,
    parse_receipt_text,
    scan_downloads_for_statements,
    scan_receipt_offline,
    two_way_folder_sync,
    verify_lock_passphrase,
)


def test_zero_network_imports_in_app_code() -> None:
    forbidden_core = {
        "socket",
        "http",
        "urllib",
        "requests",
        "webbrowser",
        "ftplib",
        "ssl",
        "httpx",
        "aiohttp",
        "xmlrpc",
        "smtplib",
        "poplib",
        "imaplib",
    }
    forbidden_outbound = {
        "urllib",
        "requests",
        "webbrowser",
        "ftplib",
        "ssl",
        "httpx",
        "aiohttp",
        "xmlrpc",
        "smtplib",
        "poplib",
        "imaplib",
    }
    app_dir = Path(__file__).resolve().parent.parent / "clearbudget_app"
    py_files = list(app_dir.glob("*.py"))
    assert len(py_files) >= 3
    for py_file in py_files:
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        # lan_sync.py is our opt-in local Home Wi-Fi LAN receiver (strictly RFC-1918 private LAN, 0 outbound internet)
        blocked = forbidden_outbound if py_file.name == "lan_sync.py" else forbidden_core
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split(".")[0]
                    assert root not in blocked, f"Forbidden network import {root} in {py_file.name}"
            elif isinstance(node, ast.ImportFrom) and node.module:
                root = node.module.split(".")[0]
                assert root not in blocked, f"Forbidden network import {root} in {py_file.name}"
                # Ensure gui.py uses custom NoAnchors/SERA popups instead of standard Windows messagebox/simpledialog
                if py_file.name == "gui.py" and node.module == "tkinter":
                    imported_names = {a.name for a in node.names}
                    assert "messagebox" not in imported_names, "gui.py must use SERA custom popups, not messagebox"
                    assert "simpledialog" not in imported_names, "gui.py must use SERA custom popups, not simpledialog"


def test_quick_entry_parser() -> None:
    data = create_empty_data()
    lunch = parse_quick_entry("$14.50 lunch chipotle #madrid", data["rules"], data["categories"])
    assert lunch["amount"] == 14.5
    assert lunch["type"] == "expense"
    assert lunch["categoryId"] == "cat_dining"
    assert lunch["tripTag"] == "madrid"

    salary = parse_quick_entry("+3200 employer paycheck", data["rules"], data["categories"])
    assert salary["amount"] == 3200.0
    assert salary["type"] == "income"
    assert salary["categoryId"] == "cat_income_salary"

    sub = parse_quick_entry("Netflix 17,99 monthly", data["rules"], data["categories"])
    assert sub["amount"] == 17.99
    assert sub["cadence"] == "monthly"
    assert sub["categoryId"] == "cat_subscriptions"


def test_receipt_text_parser() -> None:
    raw = "\n".join(
        [
            "TRADER JOES #104",
            "123 MAIN ST",
            "Date: 04/18/2026",
            "Organic Milk        4.99",
            "Sourdough Bread     3.49",
            "SUBTOTAL            8.48",
            "TAX                 0.68",
            "GRAND TOTAL        $9.16",
            "CHANGE              0.84",
        ]
    )
    parsed = parse_receipt_text(raw)
    assert "TRADER JOES" in parsed["merchant"]
    assert parsed["total"] == 9.16
    assert parsed["date"] == "2026-04-18"


def test_native_windows_offline_ocr_on_synthetic_receipt(tmp_path: Path) -> None:
    img = Image.new("RGB", (760, 520), "white")
    draw = ImageDraw.Draw(img)
    try:
        font_lg = ImageFont.truetype("arial.ttf", 36)
        font_md = ImageFont.truetype("arial.ttf", 28)
    except Exception:
        font_lg = ImageFont.load_default()
        font_md = ImageFont.load_default()

    lines = [
        ("HARBOR GROCERY MARKET", font_lg, 40),
        ("DATE: 2026-05-12", font_md, 110),
        ("COFFEE BEANS     12.50", font_md, 175),
        ("FRESH FRUIT       8.25", font_md, 225),
        ("SUBTOTAL         20.75", font_md, 285),
        ("TAX               1.66", font_md, 335),
        ("GRAND TOTAL     $22.41", font_lg, 405),
    ]
    for text, fnt, y in lines:
        draw.text((48, y), text, fill="black", font=fnt)

    rcpt_path = tmp_path / "test_receipt.png"
    img.save(rcpt_path)

    res = scan_receipt_offline(rcpt_path)
    assert res["thumbnailDataUrl"].startswith("data:image/jpeg;base64,")
    assert "HARBOR" in res["rawText"].upper()
    assert res["total"] == 22.41
    assert res["date"] == "2026-05-12"


def test_csv_and_ofx_import_with_deduplication(tmp_path: Path) -> None:
    data = create_empty_data()
    csv_file = tmp_path / "bank.csv"
    csv_file.write_text(
        "Date,Description,Amount\n"
        "2026-04-01,NETFLIX.COM,-17.99\n"
        "2026-04-02,TRADER JOES MARKET,-84.50\n"
        "2026-04-03,EMPLOYER PAYROLL,3100.00\n",
        encoding="utf-8",
    )
    first = parse_bank_statement_file(csv_file, data["rules"], data["categories"], [])
    assert len(first) == 3
    assert first[0]["categoryId"] == "cat_subscriptions"
    assert first[1]["categoryId"] == "cat_groceries"
    assert first[2]["type"] == "income"
    assert all(not r["isDuplicate"] for r in first)

    existing = [
        {
            "id": generate_id("tx"),
            "date": r["date"],
            "merchant": r["merchant"],
            "amount": r["amount"],
            "type": r["type"],
            "categoryId": r["categoryId"],
            "paidByMemberId": "member_primary",
            "splitMode": "shared",
            "note": "",
            "importHash": r["importHash"],
            "updatedAt": 1000,
            "deviceId": data["settings"]["deviceId"],
        }
        for r in first
    ]
    second = parse_bank_statement_file(csv_file, data["rules"], data["categories"], existing)
    assert all(r["isDuplicate"] for r in second)

    ofx_file = tmp_path / "statement.ofx"
    ofx_file.write_text(
        "<OFX><STMTTRN><DTPOSTED>20260405<TRNAMT>-45.20<NAME>SHELL OIL 441</STMTTRN></OFX>",
        encoding="utf-8",
    )
    ofx_rows = parse_bank_statement_file(ofx_file, data["rules"], data["categories"], [])
    assert len(ofx_rows) == 1
    assert ofx_rows[0]["amount"] == 45.2
    assert ofx_rows[0]["categoryId"] == "cat_transport"


def test_recurring_detector_and_household_settlement() -> None:
    data = create_empty_data()
    data["members"] = [
        {"id": "m1", "name": "Alex", "color": "#10b981", "sharePercent": 60.0, "updatedAt": 1, "deviceId": "d1"},
        {"id": "m2", "name": "Sam", "color": "#38bdf8", "sharePercent": 40.0, "updatedAt": 1, "deviceId": "d1"},
    ]
    data["transactions"] = [
        {"id": "t1", "date": "2026-02-10", "merchant": "StreamBox HD", "amount": 14.99, "type": "expense", "categoryId": "cat_subscriptions", "paidByMemberId": "m1", "splitMode": "shared", "note": "", "updatedAt": 1, "deviceId": "d1"},
        {"id": "t2", "date": "2026-03-10", "merchant": "StreamBox HD", "amount": 14.99, "type": "expense", "categoryId": "cat_subscriptions", "paidByMemberId": "m1", "splitMode": "shared", "note": "", "updatedAt": 1, "deviceId": "d1"},
        {"id": "t3", "date": "2026-04-10", "merchant": "StreamBox HD", "amount": 17.99, "type": "expense", "categoryId": "cat_subscriptions", "paidByMemberId": "m1", "splitMode": "shared", "note": "", "updatedAt": 1, "deviceId": "d1"},
        {"id": "t4", "date": "2026-04-05", "merchant": "Rent", "amount": 1000.0, "type": "expense", "categoryId": "cat_housing", "paidByMemberId": "m1", "splitMode": "shared", "note": "", "updatedAt": 1, "deviceId": "d1"},
    ]

    radar = detect_recurring_charges(data["transactions"], [])
    assert len(radar) == 1
    assert radar[0]["cadence"] == "monthly"
    assert radar[0]["priceHike"] is True
    assert radar[0]["latestAmount"] == 17.99

    settle = compute_household_settlement(data, "2026-04")
    assert settle["totalSharedExpenses"] == 1017.99
    assert len(settle["transfers"]) == 1
    assert settle["transfers"][0]["fromName"] == "Sam"
    assert settle["transfers"][0]["toName"] == "Alex"

    summary = compute_cash_flow_summary(data, "2026-04", "2026-04-11")
    assert summary["expenses"] == 1017.99

    cat_names = [row["category"]["name"] for row in compute_category_budgets(data, "2026-04")]
    assert cat_names == sorted(cat_names, key=str.lower)


def test_multi_device_sync_encryption_and_two_way_folder_sync(tmp_path: Path) -> None:
    home = create_empty_data("Home Desktop")
    phone = create_empty_data("Travel Phone")

    phone["transactions"].append(
        {
            "id": "tx_trip_99",
            "date": "2026-04-09",
            "merchant": "Airport Coffee",
            "amount": 6.75,
            "type": "expense",
            "categoryId": "cat_dining",
            "paidByMemberId": "member_primary",
            "splitMode": "personal",
            "note": "Entered offline on trip",
            "tripTag": "Trip2026",
            "updatedAt": 5000,
            "deviceId": phone["settings"]["deviceId"],
        }
    )

    pack = create_sync_pack(phone)
    enc = encrypt_sync_pack(pack, "home-pass-2026")
    assert enc["format"] == "clearbudget-encrypted-v1"

    dec = decrypt_sync_pack(enc, "home-pass-2026")
    merged, summary = merge_sync_pack(home, dec)
    assert summary["transactionsAdded"] == 1
    assert any(t["id"] == "tx_trip_99" for t in merged["transactions"])

    # Drop phone pack into a sync folder and run 2-way folder sync from home
    sync_dir = tmp_path / "SyncthingClearBudget"
    sync_dir.mkdir()
    (sync_dir / "phone-return.clearbudget").write_text(json.dumps(pack), encoding="utf-8")

    merged2, sum2, live_file = two_way_folder_sync(sync_dir, home)
    assert live_file.exists()
    assert sum2 is not None and sum2["transactionsAdded"] == 1
    assert any(t["id"] == "tx_trip_99" for t in merged2["transactions"])

    # Verify PIN lock & CSV / ICS exports
    salt, verifier = create_lock_verifier("9284")
    assert verify_lock_passphrase("9284", salt, verifier) is True
    assert verify_lock_passphrase("1111", salt, verifier) is False

    csv_out = tmp_path / "export.csv"
    assert export_transactions_csv(merged2, csv_out) == 1
    assert "Airport Coffee" in csv_out.read_text(encoding="utf-8-sig")

    ics = build_subscriptions_ics(
        [
            {
                "id": "sub_1",
                "name": "Spotify Duo",
                "amount": 16.99,
                "cadence": "monthly",
                "nextDueDate": "2026-05-01",
                "status": "active",
                "reminderDaysBefore": 3,
                "note": "",
            }
        ],
        "$",
    )
    assert "BEGIN:VCALENDAR" in ics
    assert "TRIGGER:-P3D" in ics


def test_bank_url_validation_and_downloads_scanner(tmp_path: Path) -> None:
    from clearbudget_app.engine import detect_installed_browsers

    assert normalize_bank_url("online.mybank.com/login") == "https://online.mybank.com/login"
    assert normalize_bank_url("https://bank.example.org") == "https://bank.example.org"
    assert normalize_bank_url("chase.com?src=login") == "https://chase.com?src=login"
    try:
        normalize_bank_url("javascript:alert(1)")
        assert False, "Should reject non-http(s) URL"
    except ValueError:
        pass
    browsers = detect_installed_browsers()
    assert len(browsers) >= 1 and browsers[0]["name"] == "System Default Browser"

    data = create_empty_data()
    dl_dir = tmp_path / "Downloads"
    dl_dir.mkdir()
    (dl_dir / "clearbudget-transactions-2026-04-01.csv").write_text(
        "Date,Merchant,Amount\n2026-04-01,Test,-5.00\n", encoding="utf-8"
    )
    (dl_dir / "chase-april.csv").write_text(
        "Date,Description,Amount\n2026-04-04,COSTCO WHOLESALE,-142.10\n", encoding="utf-8"
    )
    found = scan_downloads_for_statements(dl_dir, data["rules"], data["categories"], [])
    assert len(found) == 1
    assert found[0]["name"] == "chase-april.csv"
    assert found[0]["newRows"] == 1

    # Verify credit card CSV with positive purchases & negative payments auto-normalizes cleanly
    cc_csv = dl_dir / "amex-statement.csv"
    cc_csv.write_text(
        "Date,Description,Amount\n"
        "2026-04-05,WHOLE FOODS MARKET,84.20\n"
        "2026-04-06,SHELL OIL,42.50\n"
        "2026-04-10,AUTOPAY PAYMENT - THANK YOU,-300.00\n",
        encoding="utf-8",
    )
    cc_rows = parse_bank_statement_file(cc_csv, data["rules"], data["categories"], [], is_credit_card=True)
    wf = next(r for r in cc_rows if "WHOLE FOODS" in r["merchant"])
    pay = next(r for r in cc_rows if "AUTOPAY" in r["merchant"])
    assert wf["type"] == "expense" and wf["amount"] == 84.20
    assert pay["type"] == "income" and pay["amount"] == 300.00

    # Verify relinking detection: if a CSV row already exists unassigned (creditCardId==""),
    # parse_bank_statement_file returns matchedTxId and matchedCardId=="" so UI can relink it to the card!
    data["transactions"].append(
        {
            "id": "tx_unassigned_wf",
            "date": "2026-04-05",
            "merchant": "WHOLE FOODS MARKET",
            "amount": 84.20,
            "type": "income",  # even with previously flipped sign!
            "categoryId": "cat_other",
            "creditCardId": "",
            "bankId": "",
            "updatedAt": 1000,
            "deviceId": data["settings"]["deviceId"],
        }
    )
    cc_rows2 = parse_bank_statement_file(
        cc_csv, data["rules"], data["categories"], data["transactions"], is_credit_card=True
    )
    wf2 = next(r for r in cc_rows2 if "WHOLE FOODS" in r["merchant"])
    assert wf2["isDuplicate"] is True
    assert wf2["matchedTxId"] == "tx_unassigned_wf"
    assert wf2["matchedCardId"] == ""


def test_credit_cards_debt_carryover_and_auto_loan_lease() -> None:
    data = create_empty_data()
    dev_id = data["settings"]["deviceId"]
    data["creditCards"].append(
        {
            "id": "cc_1",
            "name": "Sapphire Visa",
            "address": "PO Box 100",
            "phone": "800-555-0100",
            "email": "help@card.local",
            "website": "https://card.example.com",
            "carryoverBalance": 500.0,
            "creditLimit": 5000.0,
            "apr": 21.0,
            "updatedAt": 1000,
            "deviceId": dev_id,
        }
    )
    # Charge $120 on the credit card, then pay $200 from Checking
    data["transactions"].append(
        {
            "id": "tx_cc_chg",
            "date": "2026-04-06",
            "merchant": "Groceries",
            "amount": 120.0,
            "type": "expense",
            "categoryId": "cat_groceries",
            "creditCardId": "cc_1",
            "paidByMemberId": "member_primary",
            "splitMode": "personal",
            "note": "",
            "updatedAt": 1001,
            "deviceId": dev_id,
        }
    )
    data["transactions"].append(
        {
            "id": "tx_cc_pay",
            "date": "2026-04-10",
            "merchant": "Payment — Sapphire Visa",
            "amount": 200.0,
            "type": "card_payment",
            "categoryId": "cat_other",
            "creditCardId": "cc_1",
            "paidByMemberId": "member_primary",
            "splitMode": "personal",
            "note": "",
            "updatedAt": 1002,
            "deviceId": dev_id,
        }
    )

    cc_sum = compute_credit_card_summary(data)
    assert cc_sum["totalCarryover"] == 500.0
    assert cc_sum["totalNewCharges"] == 120.0
    assert cc_sum["totalPayments"] == 200.0
    assert cc_sum["totalDebt"] == 420.0

    # Checking balance started at 2500: only the $200 card payment left Checking (not the $120 card charge)
    cf = compute_cash_flow_summary(data, "2026-04", "2026-04-11")
    assert cf["currentBalance"] == 2300.0
    assert cf["expenses"] == 120.0
    assert cf["totalCreditCardDebt"] == 420.0
    assert cf["totalCreditCardCarryover"] == 500.0

    # Auto Loan amortization & Lease tracking
    loan = {
        "id": "auto_1",
        "name": "2024 SUV",
        "kind": "loan",
        "monthlyPayment": 500.0,
        "remainingBalance": 12000.0,
        "interestRate": 6.0,
        "termMonths": 60,
        "remainingPayments": 26,
        "updatedAt": 1000,
        "deviceId": dev_id,
    }
    lease = {
        "id": "auto_2",
        "name": "2025 EV Sedan",
        "kind": "lease",
        "monthlyPayment": 350.0,
        "remainingBalance": 0.0,
        "interestRate": 0.0,
        "termMonths": 36,
        "remainingPayments": 20,
        "updatedAt": 1000,
        "deviceId": dev_id,
    }
    data["autoAccounts"].extend([loan, lease])
    auto_before = compute_auto_summary(data)
    assert auto_before["totalMonthlyPayment"] == 850.0
    assert auto_before["totalRemainingLoanBalance"] == 12000.0
    assert auto_before["totalRemainingLeaseObligation"] == 7000.0

    # Apply one monthly payment to the 6% APR $12,000 loan: monthly interest = $60, principal = $440 -> new balance $11,560
    tx = apply_auto_monthly_payment(loan, dev_id)
    assert tx["amount"] == 500.0
    assert loan["remainingPayments"] == 25
    assert loan["remainingBalance"] == 11560.0


def test_sera_display_theme_presets_and_normalization() -> None:
    from clearbudget_app.theme import DISPLAY_PRESETS, default_display_prefs, normalize_display_prefs

    classic = default_display_prefs()
    assert classic["windowBg"] == "#000000"
    assert classic["windowBorder"] == "#80ffff"
    assert classic["cardCornerRadius"] == 14
    assert "SERA Classic" in DISPLAY_PRESETS
    assert "SERA Ocean Blue" in DISPLAY_PRESETS
    assert "Apple Soft White" in DISPLAY_PRESETS
    assert "Crisp Light" in DISPLAY_PRESETS

    clamped = normalize_display_prefs(
        {"baseFontSize": 99, "buttonCornerRadius": 1, "cardCornerRadius": 99, "fontWeightMode": "Invalid"}
    )
    assert clamped["baseFontSize"] == 14
    assert clamped["buttonCornerRadius"] == 4
    assert clamped["cardCornerRadius"] == 24
    assert clamped["fontWeightMode"] == "Standard"


def test_desktop_gui_startup_smoke(tmp_path: Path, monkeypatch) -> None:
    import tkinter as tk
    from clearbudget_app import gui, i18n
    from clearbudget_app.theme import RoundedCard, RoundedDropdown

    monkeypatch.setattr(gui, "get_default_vault_dir", lambda: tmp_path)
    monkeypatch.setattr(i18n, "_lang_config_path", lambda: tmp_path / "language.json")
    i18n.set_language("en")
    try:
        root = tk.Tk()
    except tk.TclError:
        return  # Headless environment without display
    root.withdraw()
    try:
        app = gui.ClearBudgetDesktopApp(root)
        root.update_idletasks()
        assert isinstance(app.shell_card, RoundedCard)
        assert not hasattr(app, "_tab_frames")  # Pure SERA Main Menu Container only!
        assert not hasattr(app, "kpi_labels")  # Balances live in OVERVIEW popup, not Main Menu!
        assert app.statement_folders["bank"].exists()
        assert app.statement_folders["card"].exists()

        # Load sample data & open OVERVIEW / BALANCES popup -> verifies Balances & Upcoming Expenses
        app.load_sample_data()
        app.open_overview_window()
        root.update_idletasks()
        assert set(app.kpi_labels.keys()) == {
            "cash_hand",
            "cash",
            "cds",
            "cc_debt",
            "brokerage",
            "brokerage_stocks",
            "ira",
            "ira_stocks",
            "roth_ira",
            "roth_ira_stocks",
        }
        # Test Cash in Hand 3-option editor: 1) Correction, 2) Add, 3) Delete (including $0.00)
        app._apply_cash_in_hand_change("correction", 100.0)
        assert app.kpi_labels["cash_hand"][0].cget("text") == "$100.00"
        app._apply_cash_in_hand_change("add", 50.0)
        assert app.kpi_labels["cash_hand"][0].cget("text") == "$150.00"
        app._apply_cash_in_hand_change("delete", 25.0)
        assert app.kpi_labels["cash_hand"][0].cget("text") == "$125.00"
        app._apply_cash_in_hand_change("delete", 0.0)
        assert app.kpi_labels["cash_hand"][0].cget("text") == "$0.00"
        monkeypatch.setattr(app, "_ask_float", lambda *a, **k: 12500.0)
        app._edit_brokerage_stocks()
        assert app.data["settings"]["brokerageStocksApprox"] == 12500.0
        assert app.kpi_labels["brokerage_stocks"][0].cget("text") == "$12,500.00"
        monkeypatch.setattr(app, "_ask_float", lambda *a, **k: 250000.0)
        app._edit_roth_ira_stocks()
        assert app.data["settings"]["rothIraStocksApprox"] == 250000.0
        assert app.kpi_labels["roth_ira_stocks"][0].cget("text") == "$250,000.00"
        monkeypatch.setattr(app, "_prompt_pick_account", lambda kind, items, parent=None: items[0])
        monkeypatch.setattr(app, "_ask_float", lambda *a, **k: 3400.0)
        app._edit_brokerage_cash()
        assert app.kpi_labels["brokerage"][0].cget("text") == "$3,400.00"

        app.open_all_expenses_window()
        app.open_accounts_hub_window()
        app.open_budget_sheet_window()
        root.update_idletasks()
        # Test Budget Sheet Edit Projected (0.00 allowed) & Edit Actual (0.00 and positive allowed)
        monkeypatch.setattr(app, "_info", lambda *a, **k: None)
        monkeypatch.setattr(app, "_ask_yesno", lambda *a, **k: True)
        groc_iid = next(i for i in app.budget_sheet_tree.get_children() if "cat_groceries" in i)
        app.budget_sheet_tree.selection_set(groc_iid)
        monkeypatch.setattr(app, "_ask_amount_and_currency", lambda *a, **k: (0.0, "EUR"))
        app._budget_edit_projected()
        groc_c = next(c for c in app.data["categories"] if c["id"] == "cat_groceries")
        assert groc_c["monthlyBudget"] == 0.0
        assert groc_c["currency"] == "EUR"
        monkeypatch.setattr(app, "_ask_float", lambda *a, **k: 225.50)
        app._budget_edit_actual()
        assert app.budget_sheet_tree.item(groc_iid, "values")[3] == "$225.50"
        monkeypatch.setattr(app, "_ask_float", lambda *a, **k: 0.0)
        app._budget_edit_actual()
        assert app.budget_sheet_tree.item(groc_iid, "values")[3] == "$0.00"
        app.open_expenses_income_menu()
        app.open_settings_menu()
        app.open_devices_menu()
        app.open_view_income_dialog()
        root.update_idletasks()
        assert hasattr(app, "budget_sheet_tree")
        bs_iids = set(app.budget_sheet_tree.get_children())
        assert {"hdr_inc", "tot_inc", "hdr_exp", "tot_exp", "net_bottom"}.issubset(bs_iids)
        assert hasattr(app, "accounts_hub_tree") and len(app.accounts_hub_tree.get_children()) >= 2
        assert hasattr(app, "fixed_income_tree")
        assert len(app.upcoming_tree.get_children()) >= 1

        # Verify Expenses window defaults to Regular Expense with all 15 day-to-day categories
        # and switches dynamically to Fixed Cost categories when toggled to Fixed/Recurring!
        app.data["categories"].append(
            {
                "id": "cat_fixed_smoke",
                "name": "Mortgage Payment",
                "monthlyBudget": 1800.0,
                "frequency": "monthly",
                "isFixedCost": True,
                "kind": "expense",
                "updatedAt": 5000,
                "deviceId": app.data["settings"]["deviceId"],
            }
        )
        app.open_enter_expense_dialog()
        root.update_idletasks()
        import re as _re
        reg_raw = list(app._expense_type_drop._values)
        assert all(_re.match(r"^\d{4}\s+", v) for v in reg_raw)
        reg_vals = {_re.sub(r"^\d{4}\s+", "", v) for v in reg_raw}
        for expected_reg in (
            "Groceries",
            "Cash Advances / Withdrawals",
            "Clothing",
            "Doctor Visit",
            "Medications / Prescriptions",
            "Restaurants/Meals",
            "Subscriptions",
            "Fees",
            "Misc",
            "Donations / Charitable Contributions",
            "Stock Purchases (Brokerage)",
            "Stock Purchases (IRA)",
            "Income Taxes Federal",
            "Income Taxes State",
            "Property Taxes",
            "Veh Taxes",
            "Other Taxes",
            "Health Insurance",
            "Dental Insurance",
            "Home/Rental Property Insurance",
            "Vehicle(s) Insurance",
            "Other Insurance",
            "Home Improvement/Construction",
            "Home Supplies",
            "Furnishings",
            "Yard Maintenance",
            "Fuel",
            "Oil Change",
            "Vehicle General Repairs",
            "Tires",
            "Vehicle Parts",
            "Other Veh Expense",
        ):
            assert expected_reg in reg_vals
        assert "General" not in reg_vals
        assert "Mortgage/Rent" not in reg_vals

        app._expense_mode_setter("fixed")
        fix_raw = list(app._expense_type_drop._values)
        assert all(_re.match(r"^\d{4}\s+", v) for v in fix_raw)
        fix_vals = {_re.sub(r"^\d{4}\s+", "", v) for v in fix_raw}
        for expected_fx in (
            "Mortgage/Rent",
            "Car Loan/Lease",
            "Other Loan(s)",
            "Hired Help",
            "Memberships",
            "Cable TV",
            "Web Access/Internet Svc",
            "Phone",
        ):
            assert expected_fx in fix_vals
        assert "Groceries" not in fix_vals

        # Add 2nd Credit Card + Interim Expense
        app.data["creditCards"].append(
            {
                "id": "cc_second_test",
                "name": "Zeta Cash Card",
                "last4": "7788",
                "closingDate": "2026-12-25",
                "cycleDays": 30,
                "carryoverBalance": 0.0,
                "creditLimit": 3000.0,
                "apr": 19.99,
                "updatedAt": 9999,
                "deviceId": app.data["settings"]["deviceId"],
            }
        )
        app.data["transactions"].append(
            {
                "id": "tx_second_cc_1",
                "date": "2026-12-14",
                "merchant": "Hardware Depot",
                "amount": 54.25,
                "type": "expense",
                "categoryId": "cat_shopping",
                "creditCardId": "cc_second_test",
                "bankId": "",
                "updatedAt": 9999,
                "deviceId": app.data["settings"]["deviceId"],
            }
        )
        app.data["transactions"].insert(
            0,
            {
                "id": "tx_interim_smoke",
                "date": "2026-12-15",
                "merchant": "Local Bakery",
                "amount": 12.75,
                "type": "expense",
                "categoryId": "cat_dining",
                "creditCardId": "cc_second_test",
                "bankId": "",
                "paymentMethod": "card",
                "paymentLabel": "Paid Credit/Debit Card",
                "verificationStatus": "interim",
                "receiptId": "rcpt_dummy",
                "updatedAt": 10000,
                "deviceId": app.data["settings"]["deviceId"],
            },
        )
        app.refresh_all()

        # Open View All Transactions popup: verify columns, sorting, filtering, filtered CSV & CLEAR ALL
        app.open_all_transactions_window()
        root.update_idletasks()
        assert isinstance(app.tx_acct_filter_drop, RoundedDropdown)
        assert tuple(app.tx_tree["columns"]) == ("date", "merchant", "account", "category", "amount", "receipt", "trip")
        app.tx_status_filter_var.set("Interim Only")
        app._apply_transactions_filter()
        assert list(app.tx_tree.get_children()) == ["tx_interim_smoke"]
        app._clear_transactions_filters()

        app._sort_tx_by("date")
        asc_dates = [app.tx_tree.item(i, "values")[0] for i in app.tx_tree.get_children()]
        assert asc_dates == sorted(asc_dates)
        assert "▲" in app.tx_tree.heading("date", "text")
        app._sort_tx_by("date")
        assert "▼" in app.tx_tree.heading("date", "text")

        app.tx_acct_filter_var.set('Zeta Cash Card "7788"')
        app._apply_transactions_filter()
        assert set(app.tx_tree.get_children()) == {"tx_second_cc_1", "tx_interim_smoke"}
        filt_csv = tmp_path / "filtered_zeta.csv"
        assert export_transactions_csv(app.data, filt_csv, transactions=app._last_filtered_txs) == 2
        app._clear_transactions_filters()

        # Open View Credit/Debit Transactions popup: verify 2nd card dropdown, All Cards, sorting & CLEAR ALL
        app.open_credit_cards_window()
        root.update_idletasks()
        assert "All Credit Cards" in app.card_selector_drop._values
        assert 'Zeta Cash Card "7788"' in app.card_selector_drop._values
        app._sort_card_by("category")
        assert "▲" in app.card_charges_tree.heading("category", "text")

        # End-to-end Credit Card CSV import inside GUI (verifies immediate table refresh & no NameError)
        chase_csv = tmp_path / "Chase6054_Activity.csv"
        chase_csv.write_text(
            "Transaction Date,Post Date,Description,Category,Type,Amount,Memo\n"
            "11/29/2026,11/30/2026,GOOGLE *GOOGLE*ONE,Shopping,Sale,-19.99,\n"
            "12/01/2026,12/02/2026,CLOUDFLARE,Bills & Utilities,Sale,-8.50,\n",
            encoding="utf-8",
        )
        app.selected_card_var.set('Zeta Cash Card "7788"')
        monkeypatch.setattr(app, "_ask_yesno", lambda *a, **k: True)
        monkeypatch.setattr(app, "_info", lambda *a, **k: None)
        app.import_bank_file(preset_path=chase_csv, target_kind="card")
        root.update_idletasks()
        shown_merchants = [app.card_charges_tree.item(i, "values")[1] for i in app.card_charges_tree.get_children()]
        assert "GOOGLE *GOOGLE*ONE" in shown_merchants
        assert "CLOUDFLARE" in shown_merchants

        # Open View Banking Transactions popup: verify Checking/Savings/CDs, sorting & Move to Debit/Brokerage/Bank/CC
        app.data["banks"].extend(
            [
                {"id": "bk_deb_mv", "accountType": "Debit", "name": "Travel Debit", "last4": "4455", "anchorBalance": 500.0, "updatedAt": 10001, "deviceId": app.data["settings"]["deviceId"]},
                {"id": "bk_brok_mv", "accountType": "Brokerage", "name": "Schwab Brokerage", "last4": "6677", "anchorBalance": 2000.0, "updatedAt": 10001, "deviceId": app.data["settings"]["deviceId"]},
            ]
        )
        app.refresh_all()
        app.open_banking_window()
        root.update_idletasks()
        assert isinstance(app.bank_selector_drop, RoundedDropdown)
        app._sort_bank_by("merchant")
        assert "▲" in app.bank_charges_tree.heading("merchant", "text")

        # Test Move to Debit -> Brokerage -> CC -> Bank on a selected CC entry
        app.card_charges_tree.selection_set("tx_second_cc_1")
        app.move_entries_to_destination(app.card_charges_tree, "card", "debit")
        mv_tx = next(t for t in app.data["transactions"] if t["id"] == "tx_second_cc_1")
        assert mv_tx["bankId"] == "bk_deb_mv" and mv_tx["creditCardId"] == ""

        app.bank_charges_tree.selection_set("tx_second_cc_1")
        monkeypatch.setattr(app, "_prompt_pick_account", lambda kind, items, parent=None: next((x for x in items if x["id"] == "bk_brok_mv"), items[0]))
        app.move_entries_to_destination(app.bank_charges_tree, "bank", "brokerage")
        assert mv_tx["bankId"] == "bk_brok_mv" and mv_tx["creditCardId"] == ""

        app.bank_charges_tree.selection_set("tx_second_cc_1")
        monkeypatch.setattr(app, "_prompt_pick_account", lambda kind, items, parent=None: next((x for x in items if x["id"] == "cc_second_test"), items[0]))
        app.move_entries_to_destination(app.bank_charges_tree, "bank", "cc")
        assert mv_tx["creditCardId"] == "cc_second_test" and mv_tx["bankId"] == ""

        # Open Interim Expenses popup
        app.open_interim_expenses_window()
        root.update_idletasks()
        assert "tx_interim_smoke" in app.interim_tree.get_children()

        # Smoke test CLEAR ALL on Cards, Banks & Transactions
        app.selected_card_var.set('Zeta Cash Card "7788"')
        app.clear_all_card_charges(confirm=False)
        assert len(app.card_charges_tree.get_children()) == 0
        app.clear_all_bank_charges(confirm=False)
        app.clear_all_transactions(confirm=False)
        assert len(app.tx_tree.get_children()) == 0

        # Smoke test remaining Main Menu popups (unified Payment Method + Log Transfers SWIFT/no-same-acct)
        app.open_enter_expense_dialog()
        pm_vals = list(app._expense_pm_drop._values)
        # New expense starts with blank PAYMENT METHOD and blank TYPE so user must choose both
        assert app._expense_pm_var.get() == ""
        assert app._expense_type_drop._var.get() == ""
        assert "Cash in Hand" in pm_vals
        assert "ACH" not in pm_vals
        assert any(v.startswith("Debit —") for v in pm_vals)
        assert any(v.startswith("Credit Card —") for v in pm_vals)
        assert any(v.startswith("Bank / Check —") for v in pm_vals)
        assert any(v.startswith("Brokerage Cash - ATM") for v in pm_vals)
        assert any(v == "IRA" or v.startswith("IRA ") for v in pm_vals)
        assert not hasattr(app, "_expense_entity_drop")
        # Verify Debit purchases funded by a Brokerage Cash account ALWAYS classify as 'Debit'
        # while Wire transfers from that same Brokerage Cash account classify as 'Brokerage'
        brok_bank_map = {"bk_brok_test": {"id": "bk_brok_test", "name": "Broker", "accountType": "Brokerage Cash", "last4": "1234"}}
        assert app._classify_tx_channel({"bankId": "bk_brok_test", "paymentMethod": "debit"}, brok_bank_map, {}) == "Debit"
        assert app._classify_tx_channel({"bankId": "bk_brok_test", "paymentMethod": "wire"}, brok_bank_map, {}) == "Brokerage"
        assert app._classify_tx_channel({"bankId": "bk_brok_test", "paymentMethod": "cash"}, brok_bank_map, {}) == "Cash in Hand"
        app.open_enter_expense_dialog(default_mode="fixed", default_cat_id="cat_housing")
        app.open_cash_in_hand_transactions_window()
        assert hasattr(app, "_cash_in_hand_tree")
        app.open_recurring_expenses_window()
        app.open_category_dialog()
        app.open_view_budgets_dialog()
        app.open_add_income_dialog()
        app.open_view_income_dialog()
        app.open_log_transfer_dialog()
        tr_from_vals = list(app._transfer_from_drop._values)
        tr_to_vals = list(app._transfer_to_drop._values)
        assert not any("cash in hand" in v.lower() or v.lower().startswith("debit") for v in tr_from_vals)
        assert app._transfer_from_drop._var.get() not in tr_to_vals
        assert "Other / External Recipient" in tr_to_vals
        app._transfer_method_var.set("SWIFT")
        app._transfer_sync_fields()
        app.open_view_transfers_dialog()
        app.open_devices_window()
        app.open_sync_window()
        app.open_personalize_window()
        root.update_idletasks()
        for child in root.winfo_children():
            if isinstance(child, tk.Toplevel):
                child.destroy()
        app._on_close()
    except tk.TclError:
        pass


def test_private_household_users_and_fixed_cost_categories(tmp_path: Path) -> None:
    from clearbudget_app.engine import (
        apply_category_fixed_payment,
        authenticate_user_profile,
        create_user_profile,
        delete_user_profile,
        get_profile_vault_path,
        load_profiles,
        load_vault,
    )

    p1 = create_user_profile(tmp_path, "Alex", "secret1234")
    p2 = create_user_profile(tmp_path, "Jordan", "roommate99")
    assert len(load_profiles(tmp_path)) == 2
    assert authenticate_user_profile(tmp_path, "Alex", "secret1234") is not None
    assert authenticate_user_profile(tmp_path, "Alex", "wrongpass") is None
    assert get_profile_vault_path(tmp_path, p1) != get_profile_vault_path(tmp_path, p2)

    data = load_vault(get_profile_vault_path(tmp_path, p1))
    data["categories"].append(
        {
            "id": "cat_car_loan",
            "name": "Honda Loan",
            "emoji": "",
            "color": "#0ba87c",
            "monthlyBudget": 500.0,
            "isFixedCost": True,
            "fixedKind": "loan",
            "remainingBalance": 12000.0,
            "interestRate": 6.0,
            "termMonths": 60,
            "remainingPayments": 26,
            "rollover": False,
            "kind": "expense",
            "updatedAt": 1000,
            "deviceId": data["settings"]["deviceId"],
        }
    )
    tx = apply_category_fixed_payment(data, "cat_car_loan")
    assert tx["amount"] == 500.0
    loan_cat = next(c for c in data["categories"] if c["id"] == "cat_car_loan")
    assert loan_cat["remainingPayments"] == 25
    assert loan_cat["remainingBalance"] == 11560.0

    assert delete_user_profile(tmp_path, p2["id"], delete_vault_file=True) is True
    assert len(load_profiles(tmp_path)) == 1


def test_home_wifi_lan_auto_sync_and_private_ip_guard() -> None:
    import http.client
    from clearbudget_app.lan_sync import HomeLanSyncServer, is_private_lan_ip

    assert is_private_lan_ip("192.168.1.42") is True
    assert is_private_lan_ip("10.0.0.5") is True
    assert is_private_lan_ip("172.16.4.9") is True
    assert is_private_lan_ip("127.0.0.1") is True
    assert is_private_lan_ip("8.8.8.8") is False
    assert is_private_lan_ip("1.1.1.1") is False

    state = {"data": create_empty_data("Home PC")}

    def on_merge(merged, _msg):
        state["data"] = merged

    srv = HomeLanSyncServer(lambda: state["data"], on_merge, port=0)
    try:
        srv.start()
        code, _url = srv.generate_pairing_code()

        # Pair a wireless tablet via loopback
        conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=5)
        conn.request(
            "POST",
            "/api/pair",
            body=json.dumps({"code": code, "deviceName": "Family iPad", "deviceType": "iPad"}),
            headers={"Content-Type": "application/json"},
        )
        resp = conn.getresponse()
        body = json.loads(resp.read().decode("utf-8"))
        assert resp.status == 200 and body["ok"] is True
        tok = body["token"]
        assert len(state["data"]["settings"]["pairedDevices"]) == 1

        # Push a quick transaction from the paired iPad
        conn.request(
            "POST",
            "/api/quick-tx",
            body=json.dumps({"date": "2026-12-15", "merchant": "Corner Cafe", "amount": 8.50}),
            headers={"Content-Type": "application/json", "X-CB-Token": tok},
        )
        resp2 = conn.getresponse()
        resp2.read()
        assert resp2.status == 200
        assert any(t["merchant"] == "Corner Cafe" for t in state["data"]["transactions"])
        conn.close()
    finally:
        srv.stop()


def test_dedicated_statement_folders_two_cards_import_and_monthly_safe_to_spend(tmp_path: Path) -> None:
    from clearbudget_app.engine import get_statement_folders

    folders = get_statement_folders(tmp_path)
    assert folders["bank"].exists() and folders["bank"].name == "Bank Statements"
    assert folders["card"].exists() and folders["card"].name == "Credit Card Statements"

    custom_cc_dir = tmp_path / "ChaseCC2026"
    custom_bk_dir = tmp_path / "Bank2026"
    custom_cc_dir.mkdir()
    custom_bk_dir.mkdir()
    custom_folders = get_statement_folders(
        tmp_path, {"bankStatementsDir": str(custom_bk_dir), "cardStatementsDir": str(custom_cc_dir)}
    )
    assert custom_folders["bank"] == custom_bk_dir
    assert custom_folders["card"] == custom_cc_dir
    # Missing custom folder falls back gracefully to default
    fallback_folders = get_statement_folders(
        tmp_path, {"bankStatementsDir": str(tmp_path / "DoesNotExist"), "cardStatementsDir": ""}
    )
    assert fallback_folders["bank"].name == "Bank Statements"
    assert fallback_folders["card"].name == "Credit Card Statements"

    data = create_empty_data("Home Desktop")
    dev_id = data["settings"]["deviceId"]
    # Add TWO distinct Credit Cards
    data["creditCards"].extend(
        [
            {"id": "cc_a", "name": "Amex Gold", "carryoverBalance": 0.0, "updatedAt": 1, "deviceId": dev_id},
            {"id": "cc_b", "name": "Chase Visa", "carryoverBalance": 0.0, "updatedAt": 1, "deviceId": dev_id},
        ]
    )

    csv_a = folders["card"] / "amex.csv"
    csv_a.write_text(
        "Date,Description,Amount\n"
        "2026-12-01,WHOLE FOODS MARKET,85.00\n"
        "2026-12-02,STARBUCKS COFFEE,6.50\n",
        encoding="utf-8",
    )
    csv_b = folders["card"] / "chase.csv"
    csv_b.write_text(
        "Date,Description,Amount\n"
        "2026-12-02,STARBUCKS COFFEE,6.50\n"
        "2026-12-03,TARGET STORE,42.00\n",
        encoding="utf-8",
    )

    rows_a = parse_bank_statement_file(
        csv_a, data["rules"], data["categories"], data["transactions"], is_credit_card=True, target_card_id="cc_a"
    )
    assert len(rows_a) == 2 and all(not r["isDuplicate"] for r in rows_a)
    for r in rows_a:
        data["transactions"].append(
            {
                "id": generate_id("tx"),
                "date": r["date"],
                "merchant": r["merchant"],
                "amount": r["amount"],
                "type": r["type"],
                "categoryId": r["categoryId"],
                "creditCardId": "cc_a",
                "bankId": "",
                "importHash": r["importHash"],
                "updatedAt": 10,
                "deviceId": dev_id,
            }
        )

    # Importing Card B's CSV with an overlapping Starbucks charge must NOT collide with Card A!
    rows_b = parse_bank_statement_file(
        csv_b, data["rules"], data["categories"], data["transactions"], is_credit_card=True, target_card_id="cc_b"
    )
    assert len(rows_b) == 2 and all(not r["isDuplicate"] for r in rows_b)
    for r in rows_b:
        data["transactions"].append(
            {
                "id": generate_id("tx"),
                "date": r["date"],
                "merchant": r["merchant"],
                "amount": r["amount"],
                "type": r["type"],
                "categoryId": r["categoryId"],
                "creditCardId": "cc_b",
                "bankId": "",
                "importHash": r["importHash"],
                "updatedAt": 20,
                "deviceId": dev_id,
            }
        )

    all_card_txs = [t for t in data["transactions"] if t.get("creditCardId") in {"cc_a", "cc_b"}]
    assert len(all_card_txs) == 4
    assert sum(1 for t in all_card_txs if t["creditCardId"] == "cc_a") == 2
    assert sum(1 for t in all_card_txs if t["creditCardId"] == "cc_b") == 2

    # Monthly Safe-to-Spend = Monthly Income - Monthly Spent - Unpaid Fixed Costs
    for cat in data["categories"]:
        if cat["id"] == "cat_housing":
            cat["isFixedCost"] = True
            cat["monthlyBudget"] = 1500.0
    data["transactions"].append(
        {
            "id": generate_id("tx"),
            "date": "2026-12-01",
            "merchant": "Monthly Paycheck",
            "amount": 4000.0,
            "type": "income",
            "categoryId": "cat_income_salary",
            "creditCardId": "",
            "bankId": "",
            "updatedAt": 30,
            "deviceId": dev_id,
        }
    )
    cf = compute_cash_flow_summary(data, "2026-12", "2026-12-15")
    assert cf["income"] == 4000.0
    assert cf["expenses"] == 140.0
    assert cf["unpaidFixedCosts"] == 1500.0
    assert cf["monthlySafeToSpend"] == 2360.0


def test_interim_expense_statement_correlation_for_card_check_and_cash(tmp_path: Path) -> None:
    data = create_empty_data("Home Desktop")
    dev_id = data["settings"]["deviceId"]
    data["creditCards"].append({"id": "cc_chase", "name": "Chase Visa", "carryoverBalance": 0.0, "updatedAt": 1, "deviceId": dev_id})
    data["banks"].append({"id": "bk_main", "name": "Main Checking", "updatedAt": 1, "deviceId": dev_id})

    # 1. Interim Card expense (entered on Dec 10, posts on statement Dec 12)
    # 2. Interim Check #1042 expense (entered on Dec 09, clears bank Dec 14)
    # 3. Interim Cash expense (must NEVER correlate with card or bank statements!)
    data["transactions"].extend(
        [
            {
                "id": "tx_int_card",
                "date": "2026-12-10",
                "merchant": "Trader Joes",
                "amount": 42.50,
                "type": "expense",
                "categoryId": "cat_groceries",
                "creditCardId": "cc_chase",
                "bankId": "",
                "paymentMethod": "card",
                "paymentLabel": "Paid Credit/Debit Card",
                "verificationStatus": "interim",
                "receiptId": "rcpt_tj_1",
                "updatedAt": 100,
                "deviceId": dev_id,
            },
            {
                "id": "tx_int_chk",
                "date": "2026-12-09",
                "merchant": "City Water Utility",
                "amount": 95.00,
                "type": "expense",
                "categoryId": "cat_utilities",
                "creditCardId": "",
                "bankId": "bk_main",
                "paymentMethod": "check",
                "paymentLabel": "Paid Check #1042",
                "checkNumber": "1042",
                "verificationStatus": "interim",
                "updatedAt": 101,
                "deviceId": dev_id,
            },
            {
                "id": "tx_int_cash",
                "date": "2026-12-10",
                "merchant": "Farmers Market",
                "amount": 42.50,
                "type": "expense",
                "categoryId": "cat_groceries",
                "creditCardId": "",
                "bankId": "",
                "paymentMethod": "cash",
                "paymentLabel": "Paid Cash",
                "verificationStatus": "interim",
                "updatedAt": 102,
                "deviceId": dev_id,
            },
        ]
    )

    cc_csv = tmp_path / "chase_dec.csv"
    cc_csv.write_text(
        "Date,Description,Amount\n"
        "2026-12-12,TRADER JOES #104,42.50\n"
        "2026-12-13,NETFLIX.COM,17.99\n",
        encoding="utf-8",
    )
    cc_rows = parse_bank_statement_file(
        cc_csv, data["rules"], data["categories"], data["transactions"], is_credit_card=True, target_card_id="cc_chase"
    )
    tj_row = next(r for r in cc_rows if "TRADER JOES" in r["merchant"])
    nf_row = next(r for r in cc_rows if "NETFLIX" in r["merchant"])
    assert tj_row["isDuplicate"] is False
    assert tj_row["correlatesInterimTxId"] == "tx_int_card"
    assert nf_row["correlatesInterimTxId"] is None

    bank_csv = tmp_path / "bank_dec.csv"
    bank_csv.write_text(
        "Date,Description,Amount\n"
        "2026-12-14,CHECK 1042 CLEARED,-95.00\n"
        "2026-12-11,ATM CASH WITHDRAWAL,-42.50\n",
        encoding="utf-8",
    )
    bk_rows = parse_bank_statement_file(
        bank_csv, data["rules"], data["categories"], data["transactions"], is_credit_card=False, target_bank_id="bk_main"
    )
    chk_row = next(r for r in bk_rows if "CHECK 1042" in r["merchant"])
    atm_row = next(r for r in bk_rows if "ATM" in r["merchant"])
    assert chk_row["correlatesInterimTxId"] == "tx_int_chk"
    assert atm_row["correlatesInterimTxId"] is None  # Cash interim must NOT correlate!


def test_account_balances_transfers_credit_card_cycles_and_upcoming_expenses() -> None:
    from clearbudget_app.engine import (
        compute_account_balances,
        compute_credit_card_cycle,
        format_account_label,
        format_card_label,
        get_upcoming_expenses,
    )

    data = create_empty_data("Home Desktop")
    dev_id = data["settings"]["deviceId"]
    data["banks"].extend(
        [
            {"id": "b_chk", "name": "Chase", "accountType": "Checking", "last4": "4821", "anchorBalance": 2000.0, "updatedAt": 1, "deviceId": dev_id},
            {"id": "b_sav", "name": "Ally", "accountType": "Savings", "last4": "9910", "anchorBalance": 5000.0, "updatedAt": 1, "deviceId": dev_id},
            {"id": "b_cd", "name": "Marcus", "accountType": "CD", "last4": "2210", "anchorBalance": 10000.0, "updatedAt": 1, "deviceId": dev_id},
        ]
    )
    data["creditCards"].append(
        {
            "id": "cc_1",
            "name": "Sapphire Visa",
            "last4": "1234",
            "closingDate": "2026-12-20",
            "cycleDays": 30,
            "carryoverBalance": 300.0,
            "updatedAt": 1,
            "deviceId": dev_id,
        }
    )
    assert format_account_label(data["banks"][0]) == 'Checking "4821" (Chase)'
    assert format_card_label(data["creditCards"][0]) == 'Sapphire Visa "1234"'

    # Checking deposit +$1000, expense -$200, transfer Checking -> Savings $500, transfer Checking -> CC $150
    data["transactions"].extend(
        [
            {"id": "t1", "date": "2026-12-05", "merchant": "Paycheck", "amount": 1000.0, "type": "income", "categoryId": "cat_income_salary", "bankId": "b_chk", "creditCardId": "", "updatedAt": 2, "deviceId": dev_id},
            {"id": "t2", "date": "2026-12-06", "merchant": "Electric Co", "amount": 200.0, "type": "expense", "categoryId": "cat_utilities", "bankId": "b_chk", "creditCardId": "", "updatedAt": 3, "deviceId": dev_id},
            {"id": "t3", "date": "2026-12-10", "merchant": "Grocery Store", "amount": 120.0, "type": "expense", "categoryId": "cat_groceries", "bankId": "", "creditCardId": "cc_1", "updatedAt": 4, "deviceId": dev_id},
        ]
    )
    data["transfers"].extend(
        [
            {"id": "tr1", "date": "2026-12-08", "fromAccountId": "b_chk", "toAccountId": "b_sav", "amount": 500.0, "purpose": "Emergency fund", "updatedAt": 5, "deviceId": dev_id},
            {"id": "tr2", "date": "2026-12-11", "fromAccountId": "b_chk", "toAccountId": "cc_1", "amount": 150.0, "purpose": "Pay card", "updatedAt": 6, "deviceId": dev_id},
        ]
    )

    bals = compute_account_balances(data)
    # Checking: 2000 + 1000 - 200 - 500 - 150 = 2150
    assert bals["checkingTotal"] == 2150.0
    # Savings: 5000 + 500 = 5500
    assert bals["savingsTotal"] == 5500.0
    assert bals["cdTotal"] == 10000.0

    c_start, c_end = compute_credit_card_cycle(data["creditCards"][0], ref_date="2026-12-16")
    assert c_start == "2026-11-21" and c_end == "2026-12-20"
    cc_sum = compute_credit_card_summary(data, ref_date="2026-12-16")
    assert cc_sum["totalCycleCharges"] == 120.0
    # Debt: 300 carryover + 120 charges - 150 transfer payment = 270
    assert cc_sum["totalDebt"] == 270.0

    # Upcoming expenses: Fixed Cost dueDay 25 + CC Closing Date Dec 20
    for cat in data["categories"]:
        if cat["id"] == "cat_housing":
            cat["isFixedCost"] = True
            cat["monthlyBudget"] = 1500.0
            cat["dueDay"] = 25
    up = get_upcoming_expenses(data, horizon_days=30, from_iso="2026-12-16")
    assert len(up) == 2
    assert up[0]["dueDate"] == "2026-12-20" and "Statement Closes" in up[0]["name"]
    assert up[1]["dueDate"] == "2026-12-25" and "Mortgage/Rent" in up[1]["name"]

    # Verify all 7 Fixed Expense frequencies (weekly, biweekly, semimonthly, monthly, quarterly, semiannual, annual)
    from clearbudget_app.engine import FIXED_FREQUENCIES, compute_fixed_costs_summary, to_monthly_equivalent

    assert len(FIXED_FREQUENCIES) == 7
    assert to_monthly_equivalent(600.0, "semiannual") == 100.0
    assert to_monthly_equivalent(300.0, "quarterly") == 100.0
    assert to_monthly_equivalent(1200.0, "annual") == 100.0
    assert to_monthly_equivalent(250.0, "semimonthly") == 500.0
    data["categories"].append(
        {
            "id": "cat_auto_ins",
            "name": "Auto Insurance",
            "monthlyBudget": 600.0,
            "frequency": "semiannual",
            "isFixedCost": True,
            "fixedKind": "bill",
            "nextDueDate": "2026-12-28",
            "kind": "expense",
            "updatedAt": 10,
            "deviceId": dev_id,
        }
    )
    fx = compute_fixed_costs_summary(data)
    # Housing $1500/mo + Auto Insurance $600 semi-annual ($100/mo) = $1600/mo
    assert fx["totalMonthlyFixed"] == 1600.0
    up2 = get_upcoming_expenses(data, horizon_days=30, from_iso="2026-12-16")
    assert any(i["name"] == "Auto Insurance" and i["dueDate"] == "2026-12-28" and "Semi-Annually" in i["kind"] for i in up2)


def test_debit_brokerage_correlation_and_fixed_vs_onetime_income(tmp_path: Path) -> None:
    from clearbudget_app.engine import (
        ACCOUNT_TYPES,
        compute_account_balances,
        compute_cash_flow_summary,
        compute_fixed_income_summary,
        get_upcoming_fixed_incomes,
    )

    assert "Debit" in ACCOUNT_TYPES
    assert "Brokerage Cash" in ACCOUNT_TYPES
    assert "Brokerage Stocks (Approx.)" in ACCOUNT_TYPES

    data = create_empty_data("Home Desktop")
    dev_id = data["settings"]["deviceId"]
    # Regular Bank Checking + Savings + Separate Brokerage Debit Account
    data["banks"] = [
        {"id": "bk_chk", "accountType": "Checking", "name": "Regular Bank", "last4": "1111", "anchorBalance": 2500.0, "updatedAt": 1, "deviceId": dev_id},
        {"id": "bk_sav", "accountType": "Savings", "name": "Regular Bank", "last4": "2222", "anchorBalance": 8000.0, "updatedAt": 1, "deviceId": dev_id},
        {"id": "bk_brok", "accountType": "Brokerage", "name": "Fidelity Debit", "last4": "9012", "anchorBalance": 3000.0, "updatedAt": 1, "deviceId": dev_id},
        {"id": "bk_deb", "accountType": "Debit", "name": "Travel Debit", "last4": "3344", "anchorBalance": 500.0, "updatedAt": 1, "deviceId": dev_id},
    ]
    data["creditCards"] = [
        {"id": "cc_chase", "name": "Chase Marriott", "last4": "6054", "carryoverBalance": 0.0, "updatedAt": 1, "deviceId": dev_id},
    ]
    # Interim Debit Card purchase from Brokerage Debit + Interim Credit Card purchase
    data["transactions"] = [
        {
            "id": "tx_brok_debit",
            "date": "2026-12-10",
            "merchant": "Trader Joes",
            "amount": 64.50,
            "type": "expense",
            "categoryId": "cat_groceries",
            "bankId": "bk_brok",
            "creditCardId": "",
            "paymentMethod": "debit",
            "verificationStatus": "interim",
            "updatedAt": 10,
            "deviceId": dev_id,
        },
        {
            "id": "tx_cc_only",
            "date": "2026-12-10",
            "merchant": "Trader Joes",
            "amount": 64.50,
            "type": "expense",
            "categoryId": "cat_groceries",
            "bankId": "",
            "creditCardId": "cc_chase",
            "paymentMethod": "credit",
            "verificationStatus": "interim",
            "updatedAt": 11,
            "deviceId": dev_id,
        },
    ]

    # Balances: Brokerage immediately reflects $64.50 debit outflow; Checking/Savings unaffected
    bal = compute_account_balances(data)
    assert bal["checkingTotal"] == 2500.0
    assert bal["savingsTotal"] == 8000.0
    assert bal["brokerageTotal"] == 2935.50
    assert bal["debitTotal"] == 500.0
    assert bal["debitAndBrokerageTotal"] == 3435.50

    # Brokerage statement MUST match tx_brok_debit and NEVER tx_cc_only
    brok_csv = tmp_path / "fidelity_brokerage.csv"
    brok_csv.write_text("Date,Description,Amount\n2026-12-11,TRADER JOES #12,-64.50\n", encoding="utf-8")
    b_rows = parse_bank_statement_file(
        brok_csv, data["rules"], data["categories"], data["transactions"], is_credit_card=False, target_bank_id="bk_brok"
    )
    assert len(b_rows) == 1
    assert b_rows[0]["correlatesInterimTxId"] == "tx_brok_debit"

    # Credit Card statement MUST match tx_cc_only and NEVER tx_brok_debit
    cc_csv = tmp_path / "chase_cc.csv"
    cc_csv.write_text("Date,Description,Amount\n2026-12-11,TRADER JOES #12,-64.50\n", encoding="utf-8")
    c_rows = parse_bank_statement_file(
        cc_csv, data["rules"], data["categories"], data["transactions"], is_credit_card=True, target_card_id="cc_chase"
    )
    assert len(c_rows) == 1
    assert c_rows[0]["correlatesInterimTxId"] == "tx_cc_only"

    # Fixed / Recurring Income vs One-Time / Variable Income + Anti-Double-Counting
    for cat in data["categories"]:
        if cat["id"] == "cat_housing":
            cat["isFixedCost"] = True
            cat["monthlyBudget"] = 1500.0
            cat["frequency"] = "monthly"
        if cat["id"] == "cat_groceries":
            cat["monthlyBudget"] = 400.0
    data["fixedIncomes"] = [
        {
            "id": "fi_ss",
            "name": "Social Security",
            "incomeKind": "Social Security / Pension",
            "amount": 2100.0,
            "frequency": "monthly",
            "dueDay": 3,
            "bankId": "bk_chk",
            "updatedAt": 12,
            "deviceId": dev_id,
        },
        {
            "id": "fi_rent",
            "name": "Tenant Rent",
            "incomeKind": "Rent Received",
            "amount": 1400.0,
            "frequency": "monthly",
            "dueDay": 20,
            "bankId": "bk_chk",
            "updatedAt": 13,
            "deviceId": dev_id,
        },
    ]
    # Add one-time income ($350 item sold) — counts ONLY this month, not next-month projection
    data["transactions"].append(
        {
            "id": "tx_onetime_sale",
            "date": "2026-12-05",
            "merchant": "Sold Old Bike",
            "amount": 350.0,
            "type": "income",
            "incomeKind": "Item Sold",
            "incomeSchedule": "one_time",
            "categoryId": "cat_income_other",
            "bankId": "bk_chk",
            "creditCardId": "",
            "updatedAt": 14,
            "deviceId": dev_id,
        }
    )

    fi1 = compute_fixed_income_summary(data, "2026-12")
    assert fi1["monthlyFixedIncome"] == 3500.0
    assert fi1["remainingFixedThisMonth"] == 3500.0
    assert fi1["oneTimeIncomeThisMonth"] == 350.0
    assert fi1["projectedMonthIncome"] == 3850.0
    assert fi1["projectedNextMonthNet"] == 2000.0  # $3500 fixed income - $1500 fixed rent (excludes $350 one-time)

    # Now Social Security ($2,100) actually posts on the bank statement: ZERO double-counting!
    data["transactions"].append(
        {
            "id": "tx_ss_posted",
            "date": "2026-12-03",
            "merchant": "SSA TREAS 310 SOCIAL SECURITY",
            "amount": 2100.0,
            "type": "income",
            "categoryId": "cat_income_other",
            "bankId": "bk_chk",
            "creditCardId": "",
            "updatedAt": 15,
            "deviceId": dev_id,
        }
    )
    fi2 = compute_fixed_income_summary(data, "2026-12")
    assert fi2["receivedFixedThisMonth"] == 2100.0
    assert fi2["remainingFixedThisMonth"] == 1400.0  # Only Tenant Rent still pending!
    assert fi2["oneTimeIncomeThisMonth"] == 350.0
    assert fi2["projectedMonthIncome"] == 3850.0  # Exact same total — zero double count!

    cf = compute_cash_flow_summary(data, "2026-12")
    assert cf["projectedIncome"] == 3850.0
    assert cf["remainingFixedIncome"] == 1400.0
    # Left to Spend = $3850 projected income - $129 spent - $1500 unpaid fixed = $2221
    assert cf["monthlySafeToSpend"] == 2221.0

    up_inc = get_upcoming_fixed_incomes(data, horizon_days=30, from_iso="2026-12-16")
    assert any(i["name"] == "Tenant Rent" and i["dueDate"] == "2026-12-20" and i["isIncome"] for i in up_inc)
    assert any(i["name"] == "Social Security" and i["dueDate"] == "2027-01-03" and i["isIncome"] for i in up_inc)

    # Verify Profit & Loss Budget Sheet (Monthly, YTD, Annual) + CSV Export
    from clearbudget_app.engine import compute_budget_pnl_sheet, export_budget_pnl_csv

    pnl_mo = compute_budget_pnl_sheet(data, period_mode="monthly", month_key="2026-12")
    assert pnl_mo["totalIncomeBudgeted"] == 3500.0
    assert pnl_mo["totalIncomeActual"] == 2450.0  # $2100 SS posted + $350 one-time bike sale
    assert pnl_mo["totalFixedExpenseBudgeted"] == 1500.0
    assert pnl_mo["totalExpenseActual"] == 129.0  # $64.50 debit + $64.50 credit
    # Both $64.50 Trader Joes charges are in cat_groceries -> grouped into ONE single Groceries row ($129.00)!
    groc_rows = [r for r in pnl_mo["regularExpenseRows"] if r["id"] == "cat_groceries"]
    assert len(groc_rows) == 1
    assert groc_rows[0]["actual"] == 129.0
    assert groc_rows[0]["txCount"] == 2
    assert groc_rows[0]["statusLevel"] == "under"
    assert [g["groupTitle"] for g in pnl_mo["regularExpenseGroups"]] == ["GENERAL", "TAXES", "INSURANCE", "HOME", "VEHICLE"]
    gen_names = [r["name"] for r in pnl_mo["regularExpenseGroups"][0]["rows"]]
    assert gen_names[:3] == ["Electrical", "Nat Gas", "Groceries"]
    assert pnl_mo["netActual"] == 2321.0
    assert pnl_mo["netBudgeted"] == round(3500.0 - pnl_mo["totalExpenseBudgeted"], 2)

    pnl_ann = compute_budget_pnl_sheet(data, period_mode="annual", month_key="2026-12")
    assert pnl_ann["totalIncomeBudgeted"] == 42000.0  # 12 * $3500
    assert pnl_ann["totalFixedExpenseBudgeted"] == 18000.0  # 12 * $1500

    pnl_csv = tmp_path / "budget_pnl.csv"
    written = export_budget_pnl_csv(data, pnl_csv, period_mode="monthly", month_key="2026-12")
    assert written >= 8
    txt = pnl_csv.read_text(encoding="utf-8-sig")
    assert "INCOME / REVENUES" in txt
    assert "TOTAL EXPENSES" in txt
    assert "NET PROFIT / (LOSS)" in txt

    # Verify V7 migration merges duplicate "Car Insurance" into "Vehicle(s) Insurance"
    from clearbudget_app.engine import ensure_regular_expense_categories

    legacy = create_empty_data("Legacy PC")
    legacy["settings"]["regularCategoriesSeededV7"] = False
    legacy["settings"]["regularCategoriesSeededV8"] = False
    legacy["categories"].append(
        {
            "id": "cat_dup_car_ins",
            "name": "Car Insurance",
            "emoji": "",
            "color": "#ef4444",
            "monthlyBudget": 135.0,
            "isFixedCost": False,
            "budgetGroup": "INSURANCE",
            "kind": "expense",
            "updatedAt": 500,
            "deviceId": legacy["settings"]["deviceId"],
        }
    )
    legacy["transactions"].append(
        {
            "id": "tx_car_ins_legacy",
            "date": "2026-12-10",
            "merchant": "GEICO",
            "amount": 135.0,
            "type": "expense",
            "categoryId": "cat_dup_car_ins",
            "updatedAt": 501,
            "deviceId": legacy["settings"]["deviceId"],
        }
    )
    assert ensure_regular_expense_categories(legacy) is True
    active_names = [c["name"] for c in legacy["categories"] if not c.get("deletedAt")]
    assert "Car Insurance" not in active_names
    assert "Vehicle(s) Insurance" in active_names
    veh_ins = next(c for c in legacy["categories"] if c["id"] == "cat_ins_vehicle")
    assert veh_ins["monthlyBudget"] == 135.0
    migrated_tx = next(t for t in legacy["transactions"] if t["id"] == "tx_car_ins_legacy")
    assert migrated_tx["categoryId"] == "cat_ins_vehicle"


def test_auto_monthly_regular_expense_stays_out_of_fixed_budget_section() -> None:
    from clearbudget_app.engine import (
        compute_budget_pnl_sheet,
        get_upcoming_expenses,
        materialize_recurring_expenses,
        next_recurring_expense_date,
    )

    data = create_empty_data("Home Desktop")
    dev_id = data["settings"]["deviceId"]
    # User enters Medicare ($185/mo) under Health Insurance (Regular Expense -> INSURANCE) with Repeat Monthly
    rec = {
        "id": "rec_medicare",
        "merchant": "Medicare",
        "amount": 185.0,
        "categoryId": "cat_ins_health",
        "paymentMethod": "ach",
        "paymentLabel": "Paid ACH",
        "bankId": "",
        "creditCardId": "",
        "checkNumber": "",
        "dayOfMonth": 3,
        "startDate": "2026-10-03",
        "active": True,
        "updatedAt": 1000,
        "deviceId": dev_id,
    }
    data["recurringExpenses"].append(rec)

    # Auto-adds Oct, Nov, Dec up through 2026-12-18 (idempotent on 2nd call)
    assert materialize_recurring_expenses(data, as_of_iso="2026-12-18") == 3
    assert materialize_recurring_expenses(data, as_of_iso="2026-12-18") == 0
    med_dates = sorted(t["date"] for t in data["transactions"] if t.get("recurringExpenseId") == "rec_medicare")
    assert med_dates == ["2026-10-03", "2026-11-03", "2026-12-03"]

    # Budget Sheet: Health Insurance MUST stay in Regular Expenses -> INSURANCE, NOT in Fixed/Recurring
    pnl = compute_budget_pnl_sheet(data, period_mode="monthly", month_key="2026-12")
    fixed_names = {r["name"] for r in pnl["fixedExpenseRows"]}
    assert "Health Insurance" not in fixed_names
    assert "Medicare" not in fixed_names
    ins_group = next(g for g in pnl["regularExpenseGroups"] if g["groupKey"] == "insurance")
    health_row = next(r for r in ins_group["rows"] if r["id"] == "cat_ins_health")
    assert health_row["actual"] == 185.0

    # Upcoming schedule shows next month (2027-01-03) cleanly
    assert next_recurring_expense_date(rec, data=data, from_iso="2026-12-18") == "2027-01-03"
    upcoming = get_upcoming_expenses(data, horizon_days=30, from_iso="2026-12-18")
    assert any(u["name"] == "Medicare" and u["dueDate"] == "2027-01-03" and u["amount"] == 185.0 for u in upcoming)

    # Deleting a single month's occurrence does NOT re-spawn it
    nov_tx = next(t for t in data["transactions"] if t["date"] == "2026-11-03")
    nov_tx["deletedAt"] = 2000
    assert materialize_recurring_expenses(data, as_of_iso="2026-12-18") == 0

    # If a January bank statement already imported Medicare ($185), zero duplicate is created!
    data["transactions"].append(
        {
            "id": "tx_jan_stmt_medicare",
            "date": "2027-01-03",
            "merchant": "CMS MEDICARE PREMIUM",
            "amount": 185.0,
            "type": "expense",
            "categoryId": "cat_ins_health",
            "verificationStatus": "verified",
            "updatedAt": 3000,
            "deviceId": dev_id,
        }
    )
    assert materialize_recurring_expenses(data, as_of_iso="2027-01-10") == 0

    # Editing amount to $192.50 applies automatically to February
    rec["amount"] = 192.50
    assert materialize_recurring_expenses(data, as_of_iso="2027-02-05") == 1
    feb_tx = next(t for t in data["transactions"] if t["date"] == "2027-02-03")
    assert feb_tx["amount"] == 192.50

    # Deleting the recurring schedule stops March while preserving history
    rec["deletedAt"] = 4000
    rec["active"] = False
    assert materialize_recurring_expenses(data, as_of_iso="2027-03-10") == 0
    assert not any(t["date"].startswith("2027-03") for t in data["transactions"])

    # Verify Fixed / Recurring Expense (e.g. Monthly Rent under Mortgage/Rent) auto-posts & does not duplicate Upcoming
    housing = next(c for c in data["categories"] if c["id"] == "cat_housing")
    housing["monthlyBudget"] = 1200.0
    housing["frequency"] = "monthly"
    housing["dueDay"] = 1
    data["recurringExpenses"].append(
        {
            "id": "rec_rent",
            "merchant": "Landlord",
            "amount": 1200.0,
            "categoryId": "cat_housing",
            "paymentMethod": "check",
            "paymentLabel": "Paid Check",
            "bankId": "",
            "creditCardId": "",
            "checkNumber": "",
            "frequency": "monthly",
            "dayOfMonth": 1,
            "startDate": "2026-12-01",
            "isFixedCategory": True,
            "active": True,
            "updatedAt": 5000,
            "deviceId": dev_id,
        }
    )
    assert materialize_recurring_expenses(data, as_of_iso="2027-01-05") == 2
    rent_dates = sorted(t["date"] for t in data["transactions"] if t.get("recurringExpenseId") == "rec_rent")
    assert rent_dates == ["2026-12-01", "2027-01-01"]
    # Upcoming expenses should list Mortgage/Rent ONCE (from Fixed Category, NOT duplicated by isFixedCategory rec)
    up_feb = get_upcoming_expenses(data, horizon_days=30, from_iso="2027-01-10")
    rent_upcoming = [u for u in up_feb if u["dueDate"] == "2027-02-01" and u["amount"] == 1200.0]
    assert len(rent_upcoming) == 1


def test_four_cash_categories_individual_brokerage_ira_stock_trades_and_budget_drilldown() -> None:
    from clearbudget_app.engine import (
        ACCOUNT_TYPES,
        compute_account_balances,
        compute_budget_pnl_sheet,
        ensure_regular_expense_categories,
        get_budget_row_transactions,
    )

    assert "Cash in Hand" in ACCOUNT_TYPES
    assert "Brokerage Cash" in ACCOUNT_TYPES
    assert "Brokerage Stocks (Approx.)" in ACCOUNT_TYPES
    assert "IRA" in ACCOUNT_TYPES

    data = create_empty_data("Home Desktop")
    dev_id = data["settings"]["deviceId"]
    # 4 Cash categories with multiple Bank & Brokerage accounts + IRA
    data["banks"] = [
        {"id": "bk_hand", "accountType": "Cash in Hand", "name": "Wallet Cash", "anchorBalance": 300.0, "updatedAt": 1, "deviceId": dev_id},
        {"id": "bk_chk1", "accountType": "Checking", "name": "Chase Checking", "last4": "1111", "anchorBalance": 2000.0, "updatedAt": 1, "deviceId": dev_id},
        {"id": "bk_chk2", "accountType": "Savings", "name": "Ally Savings", "last4": "2222", "anchorBalance": 5000.0, "updatedAt": 1, "deviceId": dev_id},
        {"id": "bk_brok1", "accountType": "Brokerage", "name": "Fidelity Taxable", "last4": "3333", "anchorBalance": 4000.0, "updatedAt": 1, "deviceId": dev_id},
        {"id": "bk_brok2", "accountType": "Brokerage", "name": "Schwab Taxable", "last4": "4444", "anchorBalance": 1500.0, "updatedAt": 1, "deviceId": dev_id},
        {"id": "bk_ira1", "accountType": "IRA", "name": "Fidelity IRA", "last4": "5555", "anchorBalance": 3000.0, "updatedAt": 1, "deviceId": dev_id},
    ]

    # Stock Purchase (Brokerage) on Fidelity Taxable (-$500), Stock Sale (Brokerage) on Schwab Taxable (+$250),
    # Stock Purchase (IRA) on Fidelity IRA (-$800), Stock Sale (IRA) on Fidelity IRA (+$300),
    # Cash in Hand grocery purchase (-$40) + Bank grocery purchase (-$60)
    data["transactions"] = [
        {"id": "tx_cash_groc", "date": "2026-12-05", "merchant": "Farmers Market", "amount": 40.0, "type": "expense", "categoryId": "cat_groceries", "bankId": "bk_hand", "creditCardId": "", "paymentMethod": "cash", "updatedAt": 10, "deviceId": dev_id},
        {"id": "tx_bank_groc", "date": "2026-12-08", "merchant": "Whole Foods", "amount": 60.0, "type": "expense", "categoryId": "cat_groceries", "bankId": "bk_chk1", "creditCardId": "", "paymentMethod": "debit", "updatedAt": 11, "deviceId": dev_id},
        {"id": "tx_brok_buy", "date": "2026-12-10", "merchant": "AAPL Buy", "amount": 500.0, "type": "expense", "categoryId": "cat_stock_purchases_brokerage", "bankId": "bk_brok1", "creditCardId": "", "paymentMethod": "brokerage", "updatedAt": 12, "deviceId": dev_id},
        {"id": "tx_brok_sell", "date": "2026-12-11", "merchant": "MSFT Sale", "amount": 250.0, "type": "income", "incomeKind": "Stock Sales (Brokerage)", "categoryId": "cat_income_stock_brokerage", "bankId": "bk_brok2", "creditCardId": "", "paymentMethod": "brokerage", "updatedAt": 13, "deviceId": dev_id},
        {"id": "tx_ira_buy", "date": "2026-12-12", "merchant": "VTI IRA Buy", "amount": 800.0, "type": "expense", "categoryId": "cat_stock_purchases_ira", "bankId": "bk_ira1", "creditCardId": "", "paymentMethod": "ira", "updatedAt": 14, "deviceId": dev_id},
        {"id": "tx_ira_sell", "date": "2026-12-13", "merchant": "BND IRA Sale", "amount": 300.0, "type": "income", "incomeKind": "Stock Sales (IRA)", "categoryId": "cat_income_stock_ira", "bankId": "bk_ira1", "creditCardId": "", "paymentMethod": "ira", "updatedAt": 15, "deviceId": dev_id},
    ]

    bal = compute_account_balances(data)
    by_id = {r["account"]["id"]: r["estimatedBalance"] for r in bal["rows"]}
    # Verify individual account balances update independently per category!
    assert bal["cashInHandTotal"] == 260.0        # 300 - 40
    assert by_id["bk_chk1"] == 1940.0             # 2000 - 60
    assert by_id["bk_chk2"] == 5000.0             # untouched
    assert bal["cashInBankTotal"] == 6940.0       # 1940 + 5000
    assert by_id["bk_brok1"] == 3500.0            # 4000 - 500 (Fidelity Taxable only!)
    assert by_id["bk_brok2"] == 1750.0            # 1500 + 250 (Schwab Taxable only!)
    assert bal["cashInBrokerageTotal"] == 5250.0  # 3500 + 1750
    assert by_id["bk_ira1"] == 2500.0             # 3000 - 800 + 300 (IRA only!)
    assert bal["cashInIraTotal"] == 2500.0

    # Verify Budget Sheet keeps Brokerage & IRA Stock Purchases AND Stock Sales completely separate
    # AND assigns Chart of Accounts numbers (1000/1010/1020..., 2000/2010..., 3100/3110...)
    pnl = compute_budget_pnl_sheet(data, period_mode="monthly", month_key="2026-12")
    assert pnl["incomeCategoryRows"][0]["accountCode"] == "1010"
    assert pnl["incomeCategoryRows"][1]["accountCode"] == "1020"
    assert pnl["fixedExpenseRows"][0]["accountCode"] == "2010"
    assert pnl["regularExpenseGroups"][0]["groupCode"] == "3100"
    assert pnl["regularExpenseGroups"][0]["rows"][0]["accountCode"] == "3110"
    assert pnl["regularExpenseGroups"][0]["rows"][1]["accountCode"] == "3120"
    grp_codes = {g["groupKey"]: g["groupCode"] for g in pnl["regularExpenseGroups"]}
    assert grp_codes == {"general": "3100", "taxes": "3300", "insurance": "3500", "home": "3700", "vehicle": "3900"}
    all_codes = [r["accountCode"] for g in pnl["regularExpenseGroups"] for r in g["rows"]]
    assert len(all_codes) == len(set(all_codes))  # Zero duplicate account codes across all groups!
    inc_map = {r["name"]: r["actual"] for r in pnl["incomeCategoryRows"]}
    assert inc_map["Stock Sales (Brokerage)"] == 250.0
    assert inc_map["Stock Sales (IRA)"] == 300.0
    reg_map = {r["id"]: r["actual"] for r in pnl["regularExpenseRows"]}
    assert reg_map["cat_stock_purchases_brokerage"] == 500.0
    assert reg_map["cat_stock_purchases_ira"] == 800.0
    assert reg_map["cat_groceries"] == 100.0

    # Verify Living-Only mode (exclude_stocks=True) excludes Stock Sales & Stock Purchases cleanly
    pnl_living = compute_budget_pnl_sheet(data, period_mode="monthly", month_key="2026-12", exclude_stocks=True)
    assert all("stock sale" not in r["name"].lower() for r in pnl_living["incomeCategoryRows"])
    assert all("stock purchase" not in r["name"].lower() for r in pnl_living["regularExpenseRows"])
    assert pnl_living["totalExpenseActual"] == 100.0  # Only Groceries ($100), no $500+$800 stock buys!

    # Verify Budget Sheet drill-down returns the exact entries adding up to Groceries ($100) and Stock Sales (IRA) ($300)
    groc_items = get_budget_row_transactions(data, "regular_expense", item_id="cat_groceries", period_mode="monthly", month_key="2026-12")
    assert {t["id"] for t in groc_items} == {"tx_cash_groc", "tx_bank_groc"}
    assert sum(t["amount"] for t in groc_items) == 100.0

    ira_sale_items = get_budget_row_transactions(data, "tx_income", item_name="Stock Sales (IRA)", period_mode="monthly", month_key="2026-12")
    assert [t["id"] for t in ira_sale_items] == ["tx_ira_sell"]

    # Verify external outgoing Wire / SWIFT transfers appear in Budget Sheet under Regular Expenses -> GENERAL
    data.setdefault("transfers", []).extend(
        [
            {"id": "tr_ext_wire", "date": "2026-12-25", "fromAccountId": "bk_brok1", "toAccountId": "", "transferMethod": "Wire", "recipientName": "External Friend", "purpose": "Financial Help", "amount": 1000.0, "updatedAt": 20, "deviceId": dev_id},
            {"id": "tr_internal", "date": "2026-12-25", "fromAccountId": "bk_chk1", "toAccountId": "bk_brok1", "transferMethod": "Internal Transfer", "amount": 500.0, "updatedAt": 21, "deviceId": dev_id},
        ]
    )
    pnl_ext = compute_budget_pnl_sheet(data, period_mode="monthly", month_key="2026-12")
    ext_map = {r["id"]: r["actual"] for r in pnl_ext["regularExpenseRows"]}
    assert ext_map["__ext_transfers__"] == 1000.0
    ext_drill = get_budget_row_transactions(data, "regular_expense", item_id="__ext_transfers__", period_mode="monthly", month_key="2026-12")
    assert len(ext_drill) == 1 and ext_drill[0]["amount"] == 1000.0

    # Verify a Debit account sharing last4 with a Brokerage Cash account rolls its charges into Brokerage Cash
    data["banks"].append(
        {"id": "bk_deb_brok1", "accountType": "Debit", "name": "Fidelity Debit", "last4": "3333", "anchorBalance": 0.0, "updatedAt": 1, "deviceId": dev_id}
    )
    data["transactions"].append(
        {"id": "tx_deb_linked", "date": "2026-12-18", "merchant": "Tax Payment", "amount": 200.0, "type": "expense", "categoryId": "cat_groceries", "bankId": "bk_deb_brok1", "creditCardId": "", "paymentMethod": "debit", "updatedAt": 22, "deviceId": dev_id}
    )
    bal_rolled = compute_account_balances(data)
    by_id_rolled = {r["account"]["id"]: r["estimatedBalance"] for r in bal_rolled["rows"]}
    assert "bk_deb_brok1" not in by_id_rolled
    assert by_id_rolled["bk_brok1"] == 2800.0  # 3500 - 1000 (ext wire) + 500 (internal in) - 200 (linked debit)

    # Verify offline multi-currency conversion (EUR charge on USD Brokerage Cash deducts EUR * fxEurToUsd in USD;
    # USD Checking account stays strictly in USD; Cash in Hand in EUR converts cleanly for dual Overview display)
    from clearbudget_app.engine import convert_currency, format_dual_eur_usd
    fx_data = create_empty_data("MultiCur")
    fx_data["settings"]["currencySymbol"] = "€"
    fx_data["settings"]["fxEurToUsd"] = 1.10
    fx_dev = fx_data["settings"]["deviceId"]
    fx_data["banks"] = [
        {"id": "fx_hand", "accountType": "Cash in Hand", "name": "Wallet", "currency": "EUR", "anchorBalance": 100.0, "updatedAt": 1, "deviceId": fx_dev},
        {"id": "fx_chk", "accountType": "Checking", "name": "US Bank", "currency": "USD", "anchorBalance": 2000.0, "updatedAt": 1, "deviceId": fx_dev},
        {"id": "fx_brok", "accountType": "Brokerage Cash", "name": "Broker", "last4": "7699", "currency": "USD", "anchorBalance": 5000.0, "updatedAt": 1, "deviceId": fx_dev},
    ]
    fx_data["transactions"] = [
        {"id": "fx_t1", "date": "2026-12-26", "merchant": "Supermarket", "amount": 50.0, "currency": "EUR", "fxEurToUsd": 1.10, "type": "expense", "categoryId": "cat_groceries", "bankId": "fx_brok", "creditCardId": "", "paymentMethod": "debit", "updatedAt": 2, "deviceId": fx_dev},
        {"id": "fx_t2", "date": "2026-12-26", "merchant": "US Bill", "amount": 100.0, "currency": "USD", "fxEurToUsd": 1.10, "type": "expense", "categoryId": "cat_other", "bankId": "fx_chk", "creditCardId": "", "paymentMethod": "check", "updatedAt": 3, "deviceId": fx_dev},
    ]
    fx_bal = compute_account_balances(fx_data)
    assert fx_bal["cashInBrokerageUsd"] == 4945.0  # 5000 USD - (50 EUR * 1.10 = 55 USD)
    assert fx_bal["checkingUsd"] == 1900.0         # 2000 USD - 100 USD (1:1 USD)
    assert fx_bal["cashInHandEur"] == 100.0
    assert fx_bal["cashInHandUsd"] == 110.0
    assert convert_currency(110.0, "USD", "EUR", 1.10) == 100.0
    assert "$" in format_dual_eur_usd(100.0, "EUR", 1.10) and "€" in format_dual_eur_usd(100.0, "EUR", 1.10)

    # Verify V8/V9 migration upgrades legacy cat_stock_purchases cleanly WITHOUT creating duplicates
    old_vault = create_empty_data("Legacy")
    old_vault["settings"]["regularCategoriesSeededV8"] = False
    old_vault["settings"]["regularCategoriesSeededV9"] = False
    old_vault["categories"] = [c for c in old_vault["categories"] if c["id"] not in ("cat_stock_purchases_brokerage", "cat_stock_purchases_ira")]
    old_vault["categories"].append(
        {"id": "cat_stock_purchases", "name": "Stock Purchases", "monthlyBudget": 200.0, "kind": "expense", "isFixedCost": False, "updatedAt": 1, "deviceId": "d"}
    )
    old_vault["transactions"].append(
        {"id": "tx_old_stk", "date": "2026-12-01", "merchant": "NVDA", "amount": 200.0, "type": "expense", "categoryId": "cat_stock_purchases", "updatedAt": 2, "deviceId": "d"}
    )
    assert ensure_regular_expense_categories(old_vault) is True
    active_id_list = [c["id"] for c in old_vault["categories"] if not c.get("deletedAt")]
    assert active_id_list.count("cat_stock_purchases_brokerage") == 1
    assert active_id_list.count("cat_stock_purchases_ira") == 1
    assert old_vault["transactions"][0]["categoryId"] == "cat_stock_purchases_brokerage"

    # Verify already-duplicated vault (from prior V8 run) self-heals on load and keeps highest budget
    old_vault["categories"].append(
        {"id": "cat_stock_purchases_brokerage", "name": "Stock Purchases (Brokerage)", "monthlyBudget": 350.0, "kind": "expense", "isFixedCost": False, "budgetGroup": "general", "updatedAt": 3, "deviceId": "d"}
    )
    assert ensure_regular_expense_categories(old_vault) is True
    healed_brok = [c for c in old_vault["categories"] if not c.get("deletedAt") and c["id"] == "cat_stock_purchases_brokerage"]
    assert len(healed_brok) == 1
    assert healed_brok[0]["monthlyBudget"] == 350.0


def test_brokerage_debit_csv_apostrophe_codes_and_currency(tmp_path: Path) -> None:
    """Brokerage Debit CSVs with leading apostrophes ('-$53.85), 'as of' dates, Category Code/Category, and USD symbol parse cleanly."""
    data = create_empty_data("Home Desktop")
    # Simulate custom 3750 Tools/Equipment category under 3700 HOME
    data["categories"].append(
        {
            "id": "cat_tools_custom",
            "name": "Tools/Equipment",
            "emoji": "🔧",
            "color": "#10b981",
            "monthlyBudget": 0.0,
            "kind": "expense",
            "isFixedCost": False,
            "budgetGroup": "home",
            "updatedAt": 1,
            "deviceId": data["settings"]["deviceId"],
        }
    )
    debit_csv = tmp_path / "sample_debit.csv"
    debit_csv.write_text(
        '"Date","Action","Symbol","Description","Category Code","Category","Amt"\n'
        '"11/18/2026 as of 11/16/2026","Visa Purchase","","SAMPLE GROCERY MART","3130","Grocery","\'-$44.37"\n'
        '"08/03/2026 as of 07/31/2026","Visa Purchase","","SAMPLE HARDWARE STORE","3750","Tools","\'-$204.66"\n'
        '"10/02/2026 as of 09/30/2026","Visa Credit","","SAMPLE SERVICE FEE REFUND","3200","Fees","\'$24.83"\n'
        '"11/20/2026 as of 11/18/2026","Visa Purchase","","SAMPLE CORNER SHOP","3240","Misc","-$5.68"\n'
        '"11/03/2026 as of 11/01/2026","Visa Purchase","","SAMPLE STORAGE UNIT","2010","Mortgage/Rent","-$100.00"\n'
        '"07/16/2026 as of 07/14/2026","Visa Purchase","","SAMPLE AUTO SHOP","3930","Veh Maint","-$71.54"\n',
        encoding="utf-8",
    )
    rows = parse_bank_statement_file(
        debit_csv, data["rules"], data["categories"], data["transactions"], is_credit_card=False
    )
    assert len(rows) == 6
    by_desc = {r["merchant"]: r for r in rows}

    assert by_desc["SAMPLE GROCERY MART"]["date"] == "2026-11-18"
    assert by_desc["SAMPLE GROCERY MART"]["amount"] == 44.37
    assert by_desc["SAMPLE GROCERY MART"]["type"] == "expense"
    assert by_desc["SAMPLE GROCERY MART"]["categoryId"] == "cat_groceries"
    assert by_desc["SAMPLE GROCERY MART"]["currency"] == "USD"
    assert by_desc["SAMPLE GROCERY MART"]["paymentMethod"] == "debit"

    assert by_desc["SAMPLE HARDWARE STORE"]["amount"] == 204.66
    assert by_desc["SAMPLE HARDWARE STORE"]["categoryId"] == "cat_tools_custom"

    assert by_desc["SAMPLE SERVICE FEE REFUND"]["amount"] == 24.83
    assert by_desc["SAMPLE SERVICE FEE REFUND"]["type"] == "expense_refund"
    assert by_desc["SAMPLE SERVICE FEE REFUND"]["categoryId"] == "cat_fees"

    assert by_desc["SAMPLE CORNER SHOP"]["categoryId"] == "cat_other"
    assert by_desc["SAMPLE STORAGE UNIT"]["categoryId"] == "cat_housing"
    assert by_desc["SAMPLE AUTO SHOP"]["categoryId"] == "cat_vehicle_maint"

    # Verify CC Return / Refund nets inside its expense category (e.g. 3940 Tires) & appears in drill-down!
    cc_ret_csv = tmp_path / "sample_cc_return.csv"
    cc_ret_csv.write_text(
        '"Date","Action","Description","Category Code","Category","Currency","Amount"\n'
        '"06/16/2026","Sale","SAMPLE TIRE SHOP","3940","Tires","USD","-364.14"\n'
        '"06/17/2026","Return","SAMPLE TIRE SHOP","3940","Tires","USD","363.36"\n'
        '"06/17/2026","Sale","SAMPLE TIRE SHOP","3940","Tires","USD","-751.22"\n',
        encoding="utf-8",
    )
    cc_rows = parse_bank_statement_file(cc_ret_csv, data["rules"], data["categories"], data["transactions"], is_credit_card=True)
    for i, r in enumerate(cc_rows):
        data["transactions"].append(
            {
                "id": f"ccr_{i}", "date": r["date"], "merchant": r["merchant"], "amount": r["amount"],
                "type": r["type"], "categoryId": r["categoryId"], "currency": "USD", "creditCardId": "cc_test",
                "updatedAt": i + 1, "deviceId": data["settings"]["deviceId"],
            }
        )
    from clearbudget_app.engine import compute_budget_pnl_sheet, get_budget_row_transactions

    pnl_ret = compute_budget_pnl_sheet(data, period_mode="annual", month_key="2026-12")
    tires_row = next(r for r in pnl_ret["regularExpenseRows"] if r["id"] == "cat_tires")
    assert tires_row["actual"] == 752.00  # 364.14 + 751.22 - 363.36
    drill = get_budget_row_transactions(data, "regular_expense", item_id="cat_tires", period_mode="annual", month_key="2026-12")
    assert len(drill) == 3
    assert any(t["type"] == "expense_refund" and t["amount"] == 363.36 for t in drill)

    # Also verify 1000-series Income Codes (1030 Interest/Dividends, 1050 Stock Sales Brokerage, 1070 Refunds)
    inc_csv = tmp_path / "sample_income.csv"
    inc_csv.write_text(
        '"Date","Action","Description","Category Code","Category","Currency","Amount"\n'
        '"10/05/2026","Cash Dividend","ACME ETF DIVIDEND","1030","Interest / Dividends","USD","50.00"\n'
        '"10/29/2026","Sell","ACME CORP STOCK","1050","Stock Sales (Brokerage)","USD","1500.00"\n'
        '"10/28/2026","Funds Received","TAX REFUND CHECK","1070","Refunds","USD","800.00"\n',
        encoding="utf-8",
    )
    irows = parse_bank_statement_file(inc_csv, data["rules"], data["categories"], data["transactions"])
    iby = {r["merchant"]: r for r in irows}
    assert iby["ACME ETF DIVIDEND"]["incomeKind"] == "Interest / Dividends"
    assert iby["ACME CORP STOCK"]["categoryId"] == "cat_income_stock_brokerage"
    assert iby["ACME CORP STOCK"]["incomeKind"] == "Stock Sales (Brokerage)"
    assert iby["TAX REFUND CHECK"]["incomeKind"] == "Refunds"


def test_net_worth_computation() -> None:
    """Net Worth sums liquid cash/bank/brokerage/IRA + stocks + USD/EUR other assets minus CC debt & other liabilities."""
    from clearbudget_app.engine import compute_net_worth

    data = create_empty_data("Home Desktop")
    dev_id = data["settings"]["deviceId"]
    data["settings"]["fxEurToUsd"] = 1.08
    data["settings"]["brokerageStocksApprox"] = 100000.0
    data["settings"]["iraStocksApprox"] = 50000.0
    data["settings"]["rothIraStocksApprox"] = 50.0
    data["banks"].extend(
        [
            {"id": "b_chk", "accountType": "Checking", "name": "Example Bank", "last4": "1111", "currency": "USD", "anchorBalance": 2000.0, "updatedAt": 1, "deviceId": dev_id},
            {"id": "b_brok", "accountType": "Brokerage", "name": "Example Brokerage", "last4": "2222", "currency": "USD", "anchorBalance": 5000.0, "updatedAt": 1, "deviceId": dev_id},
            {"id": "b_roth", "accountType": "Roth IRA", "name": "Roth IRA Cash", "last4": "", "currency": "USD", "anchorBalance": 100.0, "updatedAt": 1, "deviceId": dev_id},
        ]
    )
    data["creditCards"].append(
        {"id": "cc_1", "name": "Example Card", "last4": "1234", "carryoverBalance": 500.0, "closingDate": "2026-12-20", "cycleDays": 30, "updatedAt": 1, "deviceId": dev_id}
    )
    data["settings"]["otherAssets"] = [
        {"id": "nw_1", "name": "Vehicle A", "value": 7500.0, "currency": "USD", "note": "Sedan"},
        {"id": "nw_2", "name": "Vehicle B", "value": 18000.0, "currency": "EUR", "note": "SUV"},
    ]
    data["settings"]["otherLiabilities"] = [
        {"id": "nw_3", "name": "Small Loan", "value": 1000.0, "currency": "USD", "note": ""},
    ]
    nw = compute_net_worth(data)
    assert nw["liquidAssetsUsd"] == 7100.0
    assert nw["investmentAssetsUsd"] == 150050.0
    assert nw["otherAssetsUsd"] == 26940.0  # 7500 + 18000 * 1.08
    assert nw["totalAssetsUsd"] == 184090.0
    assert nw["ccDebtUsd"] == 500.0
    assert nw["otherLiabilitiesUsd"] == 1000.0
    assert nw["totalLiabilitiesUsd"] == 1500.0
    assert nw["netWorthUsd"] == 182590.0


def test_period_comparison_yoy_qoq_mom() -> None:
    """Mo/Mo, Qt/Qt, and Yr/Yr comparisons compute exact deltas vs previous 2 years and export to CSV."""
    from clearbudget_app.engine import compute_period_comparison, export_period_comparison_csv

    data = create_empty_data("Home Desktop")
    dev_id = data["settings"]["deviceId"]
    data["transactions"].extend(
        [
            # 2025 Q1 / Jan
            {"id": "t25_i", "date": "2025-01-15", "merchant": "Pension", "amount": 1300.0, "type": "income", "incomeKind": "Social Security / Pension", "categoryId": "cat_income_other", "currency": "USD", "updatedAt": 1, "deviceId": dev_id},
            {"id": "t25_g", "date": "2025-01-20", "merchant": "Grocery Store A", "amount": 200.0, "type": "expense", "categoryId": "cat_groceries", "currency": "USD", "updatedAt": 2, "deviceId": dev_id},
            # 2026 Q1 / Jan & Mar
            {"id": "t26_i", "date": "2026-01-15", "merchant": "Pension", "amount": 1400.0, "type": "income", "incomeKind": "Social Security / Pension", "categoryId": "cat_income_other", "currency": "USD", "updatedAt": 3, "deviceId": dev_id},
            {"id": "t26_g1", "date": "2026-01-20", "merchant": "Grocery Store A", "amount": 250.0, "type": "expense", "categoryId": "cat_groceries", "currency": "USD", "updatedAt": 4, "deviceId": dev_id},
            {"id": "t26_g2", "date": "2026-03-10", "merchant": "Grocery Store B", "amount": 150.0, "type": "expense", "categoryId": "cat_groceries", "currency": "USD", "updatedAt": 5, "deviceId": dev_id},
            # 2027 Q1 / Jan
            {"id": "t27_i", "date": "2027-01-15", "merchant": "Pension", "amount": 1500.0, "type": "income", "incomeKind": "Social Security / Pension", "categoryId": "cat_income_other", "currency": "USD", "updatedAt": 6, "deviceId": dev_id},
            {"id": "t27_g", "date": "2027-01-20", "merchant": "Grocery Store A", "amount": 200.0, "type": "expense", "categoryId": "cat_groceries", "currency": "USD", "updatedAt": 7, "deviceId": dev_id},
        ]
    )

    # Mo/Mo: Jan 2027 vs Jan 2026 vs Jan 2025
    mom = compute_period_comparison(data, mode="monthly", year=2027, month=1)
    assert mom["labels"] == ["Jan 2027", "Jan 2026", "Jan 2025"]
    assert mom["totals"]["income"]["cur"] == 1500.0
    assert mom["totals"]["income"]["prev1"] == 1400.0
    assert mom["totals"]["income"]["prev2"] == 1300.0
    assert mom["totals"]["expense"]["cur"] == 200.0
    assert mom["totals"]["expense"]["prev1"] == 250.0
    assert mom["totals"]["expense"]["delta"] == -50.0  # Spent $50 less!

    # Qt/Qt: Q1 2027 vs Q1 2026 vs Q1 2025
    qoq = compute_period_comparison(data, mode="quarterly", year=2027, quarter=1)
    assert qoq["labels"] == ["Q1 2027", "Q1 2026", "Q1 2025"]
    assert qoq["totals"]["expense"]["prev1"] == 400.0  # Jan 250 + Mar 150

    # Yr/Yr: 2027 vs 2026 vs 2025
    yoy = compute_period_comparison(data, mode="annual", year=2027)
    assert yoy["labels"] == ["2027", "2026", "2025"]
    assert yoy["totals"]["net"]["cur"] == 1300.0
    assert yoy["totals"]["net"]["prev1"] == 1000.0
    assert yoy["totals"]["net"]["prev2"] == 1100.0

    csv_text = export_period_comparison_csv(mom)
    assert "Jan 2027" in csv_text and "Jan 2026" in csv_text and "Jan 2025" in csv_text
    assert "3130" in csv_text and "Groceries" in csv_text


def test_csv_inspect_and_custom_column_map(tmp_path: Path) -> None:
    """Oddball CSV headers trigger needsMapping=True and parse cleanly via custom column_map."""
    from clearbudget_app.engine import inspect_csv_headers

    data = create_empty_data("Home Desktop")
    weird_csv = tmp_path / "weird_bank.csv"
    weird_csv.write_text(
        "ColA,ColB,OutVal,InVal,AcctNum,CurTag\n"
        "2026-11-10,Sample Market,45.50,,3130,EUR\n"
        "2026-11-12,Dividend Payout,,120.00,1030,USD\n",
        encoding="utf-8",
    )
    info = inspect_csv_headers(weird_csv)
    assert info["needsMapping"] is True
    assert len(info["headers"]) == 6
    assert len(info["sampleRows"]) == 2

    cmap = {"date": 0, "desc": 1, "amount": -1, "debit": 2, "credit": 3, "cat_code": 4, "currency": 5, "start_row": 1}
    rows = parse_bank_statement_file(
        weird_csv, data["rules"], data["categories"], data["transactions"], column_map=cmap
    )
    assert len(rows) == 2
    by_m = {r["merchant"]: r for r in rows}
    assert by_m["Sample Market"]["amount"] == 45.50
    assert by_m["Sample Market"]["type"] == "expense"
    assert by_m["Sample Market"]["categoryId"] == "cat_groceries"
    assert by_m["Sample Market"]["currency"] == "EUR"
    assert by_m["Dividend Payout"]["amount"] == 120.00
    assert by_m["Dividend Payout"]["type"] == "income"
    assert by_m["Dividend Payout"]["incomeKind"] == "Interest / Dividends"
    assert by_m["Dividend Payout"]["currency"] == "USD"


def test_heic_receipt_image_preprocessing(tmp_path: Path) -> None:
    """iPhone HEIC receipt photos decode 100% offline via pillow-heif into JPEG thumbnails + OCR PNGs."""
    from PIL import Image, ImageDraw
    import pillow_heif
    from clearbudget_app.engine import preprocess_receipt_image

    pillow_heif.register_heif_opener()
    img = Image.new("RGB", (600, 300), color="white")
    draw = ImageDraw.Draw(img)
    draw.text((30, 40), "SAMPLE CAFE", fill="black")
    draw.text((30, 110), "TOTAL  12.50", fill="black")
    heic_path = tmp_path / "iphone_receipt.heic"
    img.save(heic_path, format="HEIF")

    thumb_url, ocr_png = preprocess_receipt_image(heic_path)
    try:
        assert thumb_url.startswith("data:image/jpeg;base64,")
        assert ocr_png.exists() and ocr_png.stat().st_size > 100
    finally:
        ocr_png.unlink(missing_ok=True)


def test_bilingual_en_es_i18n(tmp_path: Path, monkeypatch) -> None:
    """EN / ES toggle persists locally and translates menus, KPIs, categories, and banners."""
    from clearbudget_app import i18n

    monkeypatch.setattr(i18n, "_lang_config_path", lambda: tmp_path / "language.json")
    i18n.set_language("en")
    assert i18n.get_language() == "en"
    assert i18n.tr("BUDGET SHEET") == "BUDGET SHEET"
    assert i18n.tr("3940  Tires") == "3940  Tires"

    i18n.set_language("es")
    assert i18n.get_language() == "es"
    assert i18n.tr("BUDGET SHEET") == "HOJA DE PRESUPUESTO"
    assert i18n.tr("ROTH IRA STOCKS") == "ACCIONES ROTH IRA"
    assert i18n.tr("3940  Tires") == "3940  Neumáticos / Ruedas"
    assert i18n.tr("Interim (5)") == "Provisional (5)"
    assert i18n.tr("NET WORTH: $100.00") == "PATRIMONIO NETO: $100.00"
    assert (tmp_path / "language.json").exists()

    i18n.set_language("en")
    assert i18n.get_language() == "en"
    assert i18n.tr("BUDGET SHEET") == "BUDGET SHEET"


















