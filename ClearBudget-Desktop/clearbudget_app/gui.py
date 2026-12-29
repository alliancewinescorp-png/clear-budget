"""
ClearBudget Desktop GUI — Pure Native Win32/Tk Interface (NoAnchors / SERA Main Menu Hub).

- Zero cloud servers. Zero cookies. Zero accounts. Zero tracking.
- SERA-style Main Window: live Overview Balance Snapshot (Checking, Savings, CDs, CC Debt),
  Upcoming Expenses & Due Dates, Interim Expenses count, and 10 crisp oval Main Menu action buttons.
- Every action opens its own clean, centered, focused SERA popup window.
"""

from __future__ import annotations

import base64
import datetime as dt
import io
import json
import os
import re
import sys
import tkinter as tk
from pathlib import Path
from tkinter import colorchooser, filedialog, ttk
from typing import Any, Callable

from PIL import Image, ImageTk

from . import __version__
from .i18n import get_language, set_language, tr, translate_widget_tree
from .engine import (
    ACCOUNT_TYPES,
    CURRENCIES,
    FIXED_FREQUENCIES,
    FIXED_FREQUENCY_CODE,
    FIXED_FREQUENCY_LABEL,
    FIXED_SUBTYPE_OPTIONS,
    apply_category_fixed_payment,
    _ensure_heif_registered,
    authenticate_user_profile,
    build_subscriptions_ics,
    compute_account_balances,
    compute_budget_pnl_sheet,
    compute_cash_flow_summary,
    compute_category_budgets,
    compute_credit_card_summary,
    compute_fixed_costs_summary,
    compute_net_worth,
    compute_period_comparison,
    compute_fixed_income_summary,
    convert_currency,
    count_unsynced_changes,
    create_empty_data,
    create_sample_household_data,
    create_sync_pack,
    create_user_profile,
    currency_code_from_symbol,
    decrypt_sync_pack,
    delete_user_profile,
    detect_installed_browsers,
    encrypt_sync_pack,
    export_budget_pnl_csv,
    export_period_comparison_csv,
    export_transactions_csv,
    format_account_label,
    format_card_label,
    format_dual_eur_usd,
    format_money,
    generate_id,
    get_account_currency,
    get_budget_row_transactions,
    get_category_account_codes,
    get_default_vault_dir,
    get_eur_to_usd_rate,
    get_profile_vault_path,
    get_statement_folders,
    get_tx_currency,
    get_upcoming_expenses,
    get_upcoming_fixed_incomes,
    inspect_csv_headers,
    launch_url_in_preferred_browser,
    load_profiles,
    load_vault,
    match_category_by_rules,
    materialize_recurring_expenses,
    merge_sync_pack,
    symbol_from_currency_code,
    next_recurring_expense_date,
    normalize_bank_url,
    now_ms,
    parse_bank_statement_file,
    round_money,
    save_vault,
    scan_receipt_offline,
    today_iso,
)
from .lan_sync import HomeLanSyncServer
from .theme import (
    DISPLAY_PRESETS,
    FONT_FAMILIES,
    FONT_WEIGHT_MODES,
    OvalButton,
    RoundedCard,
    RoundedDropdown,
    RoundedEntry,
    apply_windows_dwm_chrome,
    center_window_on_parent,
    configure_ttk_styles,
    control_border_for,
    default_display_prefs,
    get_windows_work_area,
    make_font,
    normalize_display_prefs,
    sera_float_box,
    sera_input_box,
    sera_message_box,
    snap_external_foreground_window,
)

BG = "#000000"
SURFACE = "#14181c"
SURFACE2 = "#1c2023"
BORDER = "#80ffff"
CTRL_BORDER = "#467e7f"
FG = "#e0e3e5"
MUTED = "#aaacae"
ACCENT = "#0ba87c"
WARN = "#ffe020"
DANGER = "#ca0e04"

OUTBOUND_NETWORK_MODULES = (
    "urllib",
    "requests",
    "webbrowser",
    "ftplib",
    "httpx",
    "aiohttp",
)


class ClearBudgetDesktopApp:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title(
            f"ClearBudget Desktop v{__version__} (Beta) — 100% Local · Zero Cloud · Zero Cookies"
        )
        self.root.geometry("460x675")
        self.root.minsize(430, 640)
        self.root.configure(bg=BG)

        self.vault_dir = get_default_vault_dir()
        self.active_profile: dict[str, Any] | None = None
        self.prefs = default_display_prefs()
        self._sync_theme_globals()
        self._configure_styles()
        apply_windows_dwm_chrome(self.root, self.prefs)

        profiles = load_profiles(self.vault_dir)
        if profiles:
            self.root.withdraw()
            chosen = self._show_login_dialog(allow_cancel=True)
            if chosen is None:
                self.root.destroy()
                return
            self.active_profile = chosen
            self.root.deiconify()

        self.vault_path = get_profile_vault_path(self.vault_dir, self.active_profile)
        self.data = load_vault(self.vault_path)
        self.statement_folders = get_statement_folders(self.vault_dir, self.data.get("settings"))
        self.prefs = normalize_display_prefs(self.data.get("settings", {}).get("display"))
        self._sync_theme_globals()

        self.month_var = tk.StringVar(value=today_iso()[:7])
        self._fx_rate_label_var = tk.StringVar(
            value=f"X-Rate: €1 = ${get_eur_to_usd_rate(self.data):.4f}  [Edit]"
        )
        self.status_var = tk.StringVar(
            value=f"Local vault: {self.vault_path.name} · 0 cookies · 0 cloud calls"
        )
        self._photo_refs: list[ImageTk.PhotoImage] = []
        self._open_refreshers: list[tuple[tk.Toplevel, Callable[[], None]]] = []
        self._singleton_windows: dict[str, tk.Toplevel] = {}
        self._pre_split_geometry: dict[int, str] = {}

        # Persistent sort & filter states across window openings
        self._tx_sort: tuple[str, bool] = ("date", True)
        self._bank_sort: tuple[str, bool] = ("date", True)
        self._card_sort: tuple[str, bool] = ("date", True)
        self._last_filtered_txs: list[dict[str, Any]] = []

        self.lan_sync = HomeLanSyncServer(
            get_data=lambda: self.data,
            apply_merged_data=self._on_lan_sync_update,
        )

        self._configure_styles()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.report_callback_exception = self._handle_tk_exception  # type: ignore[method-assign]
        self._build_ui_shell()
        self.refresh_all()

        if self.data["settings"].get("autoStartHomeSync", False):
            try:
                self.lan_sync.start()
                self._refresh_sync_badge()
            except Exception:
                pass

    # ------------------------------------------------------------------
    # Lifecycle, SERA Helpers & Dialog Builders
    # ------------------------------------------------------------------
    def _on_close(self) -> None:
        try:
            self.lan_sync.stop()
        except Exception:
            pass
        try:
            save_vault(self.data, self.vault_path)
        except Exception:
            pass
        try:
            self.root.quit()
        except Exception:
            pass
        try:
            self.root.destroy()
        except Exception:
            pass

    def _on_lan_sync_update(self, merged: dict[str, Any], message: str) -> None:
        def _apply() -> None:
            self.data = merged
            save_vault(self.data, self.vault_path)
            self.status_var.set(message)
            self.refresh_all()

        try:
            self.root.after(0, _apply)
        except Exception:
            pass

    def _sync_theme_globals(self) -> None:
        global BG, SURFACE, SURFACE2, BORDER, CTRL_BORDER, FG, MUTED, ACCENT, WARN, DANGER
        p = self.prefs
        BG = p["windowBg"]
        SURFACE = p["surfaceBg"]
        SURFACE2 = p["surface2Bg"]
        BORDER = p["windowBorder"]
        CTRL_BORDER = control_border_for(p)
        FG = p["textColor"]
        MUTED = p["mutedColor"]
        ACCENT = p["primaryBtnFill"]
        WARN = p["warnColor"]
        DANGER = p["dangerBtnFill"]
        self.root.configure(bg=BG)

    def _configure_styles(self) -> None:
        configure_ttk_styles(self.root, self.prefs)

    def _font(self, delta: int = 0, bold: bool = False) -> tuple[str, int, str] | tuple[str, int]:
        return make_font(self.prefs, delta, bold=bold)

    def _handle_tk_exception(self, exc: type[BaseException], val: BaseException, tb: Any) -> None:
        self._error("Unexpected Error", f"{exc.__name__}: {val}")

    def _info(self, title: str, msg: str, parent: tk.Misc | None = None) -> None:
        sera_message_box(parent or self.root, self.prefs, tr(title), tr(msg), kind="info", buttons="ok")

    def _error(self, title: str, msg: str, parent: tk.Misc | None = None) -> None:
        sera_message_box(parent or self.root, self.prefs, tr(title), tr(msg), kind="error", buttons="ok")

    def _ask_yesno(
        self, title: str, msg: str, warning: bool = False, parent: tk.Misc | None = None
    ) -> bool:
        return sera_message_box(
            parent or self.root,
            self.prefs,
            tr(title),
            tr(msg),
            kind="warning" if warning else "question",
            buttons="yesno",
        )

    def _ask_string(
        self, title: str, prompt: str, initial: str = "", show: str = "", parent: tk.Misc | None = None
    ) -> str | None:
        return sera_input_box(parent or self.root, self.prefs, tr(title), tr(prompt), initial=initial, show=show)

    def _ask_amount_and_currency(
        self,
        title: str,
        prompt: str,
        initial_amt: float = 0.0,
        initial_cur: str = "USD",
        parent: tk.Misc | None = None,
    ) -> tuple[float, str] | None:
        win, outer = self._create_themed_dialog(title, 440, 235, parent=parent)
        body = tk.Frame(outer, bg=SURFACE)
        body.pack(fill="both", expand=True, padx=16, pady=12)
        body.columnconfigure(1, weight=1)

        tk.Label(body, text=prompt, bg=SURFACE, fg=FG, font=self._font(-1), wraplength=390, justify="left").grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 10)
        )

        amt_v = tk.StringVar(value=f"{float(initial_amt):.2f}")
        cur_v = tk.StringVar(value="EUR (€)" if str(initial_cur).upper() == "EUR" else "USD ($)")

        tk.Label(body, text="Amount:", bg=SURFACE, fg=MUTED, font=self._font(-1, bold=True)).grid(
            row=1, column=0, sticky="w", pady=4, padx=(0, 10)
        )
        ent = self._entry(body, amt_v, width=22)
        ent.grid(row=1, column=1, sticky="ew", pady=4)

        tk.Label(body, text="Currency:", bg=SURFACE, fg=MUTED, font=self._font(-1, bold=True)).grid(
            row=2, column=0, sticky="w", pady=4, padx=(0, 10)
        )
        self._dropdown(body, cur_v, ["USD ($)", "EUR (€)"], width=22).grid(row=2, column=1, sticky="ew", pady=4)

        res: dict[str, tuple[float, str] | None] = {"val": None}

        def ok(_e: Any = None) -> None:
            raw = amt_v.get().replace("$", "").replace("€", "").replace("£", "").replace(",", "").strip()
            try:
                val = 0.0 if raw == "" else round_money(float(raw))
                if val < 0:
                    raise ValueError
            except ValueError:
                self._error("Invalid Amount", "Please enter 0, 0.00, or a positive number.", parent=win)
                return
            ccode = "EUR" if "EUR" in cur_v.get().upper() else "USD"
            res["val"] = (val, ccode)
            win.destroy()

        btns = tk.Frame(body, bg=SURFACE)
        btns.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(14, 0))
        self._btn(btns, "Cancel", win.destroy, small=True).pack(side="left")
        self._btn(btns, "OK", ok, primary=True, small=True).pack(side="right")
        ent.bind_entry("<Return>", ok)
        ent.focus_set()
        win.wait_window()
        return res["val"]

    def _ask_float(
        self, title: str, prompt: str, initial: float = 0.0, min_val: float = 0.0, parent: tk.Misc | None = None
    ) -> float | None:
        return sera_float_box(parent or self.root, self.prefs, title, prompt, initial=initial, min_value=min_val)

    def _btn(
        self,
        parent: tk.Misc,
        text: str,
        command: Any,
        primary: bool = False,
        danger: bool = False,
        small: bool = False,
        proof: bool = False,
        role: str | None = None,
        min_width: int | None = None,
    ) -> OvalButton:
        resolved = role or (
            "proof" if proof else ("primary" if primary else ("danger" if danger else "standard"))
        )
        return OvalButton(
            parent,
            text=text,
            command=command,
            prefs=self.prefs,
            role=resolved,
            small=small,
            min_width=min_width,
        )

    def _entry(
        self,
        parent: tk.Misc,
        var: tk.StringVar,
        width: int = 18,
        show: str = "",
        bold: bool = False,
    ) -> RoundedEntry:
        return RoundedEntry(parent, self.prefs, textvariable=var, width=width, show=show, bold=bold)

    def _dropdown(
        self,
        parent: tk.Misc,
        var: tk.StringVar,
        values: list[str] | tuple[str, ...] = (),
        width: int = 18,
        on_select: Any = None,
    ) -> RoundedDropdown:
        return RoundedDropdown(
            parent, self.prefs, textvariable=var, values=values, width=width, on_select=on_select
        )

    def _card(
        self,
        parent: tk.Misc,
        bg: str | None = None,
        border_color: str | None = None,
        parent_bg: str | None = None,
        radius: int | None = None,
    ) -> RoundedCard:
        return RoundedCard(
            parent,
            self.prefs,
            bg=bg or SURFACE,
            border_color=border_color or CTRL_BORDER,
            radius=radius,
            parent_bg=parent_bg,
        )

    def _sym(self) -> str:
        return str(self.data["settings"].get("currencySymbol", "$"))

    def persist(self, status_msg: str | None = None) -> None:
        save_vault(self.data, self.vault_path)
        if status_msg:
            self.status_var.set(status_msg)
        self.refresh_all()

    def _edit_fx_rate_dialog(self, parent: tk.Misc | None = None) -> None:
        cur_rate = get_eur_to_usd_rate(self.data)
        new_r = self._ask_float(
            "Edit Offline Exchange Rate (EUR → USD)",
            "Enter USD value of 1 Euro (e.g. 1.08 means €1.00 = $1.08).\n100% offline — zero internet calls:",
            initial=cur_rate,
            min_val=0.05,
            parent=parent,
        )
        if new_r is None:
            return
        self.data.setdefault("settings", {})["fxEurToUsd"] = round(float(new_r), 4)
        self.data["settings"]["updatedAt"] = now_ms()
        self.persist(f"Updated offline X-Rate: €1.00 = ${float(new_r):.4f}.")

    def _help_text_for_window(self, window_title: str) -> tuple[str, str]:
        t = (window_title or "").strip().lower()
        if "overview" in t:
            return (
                "Overview / Balances — Instructions",
                "• All 8 balance cards (Cash in Hand, Cash in Bank, Savings & CDs, CC Debt, Brokerage Cash, "
                "Brokerage Stocks, IRA Cash, IRA Stocks) are editable on the spot — click [Edit] or click the dollar/euro amount ($0.00 allowed).\n\n"
                "• Cash in Hand Editor offers 3 modes: 1) Correction (set exact amount), 2) Add (add cash), 3) Delete (subtract or Clear to 0.00).\n\n"
                "• Dual Currency ($ and €): Cash in Hand displays in your local currency with USD/EUR equivalent; Bank, Brokerage, IRA & CC display in USD ($) with EUR (€) below. "
                "Click 'X-Rate [Edit]' at the top-right of any window to adjust the offline EUR → USD rate anytime.\n\n"
                "• Debit cards sharing the same last 4 digits as a Brokerage Cash account automatically roll into Brokerage Cash.\n\n"
                "• Upcoming Deposits & Expenses lists scheduled Fixed Income, Fixed Expenses, Auto-Monthly Regular Expenses, and Credit Card closing dates for the next 35 days."
            )
        if "budget" in t and "entries" in t:
            return (
                "Budget Category Drill-Down — Instructions",
                "• Lists every individual transaction (or external Wire/SWIFT transfer) that sums into the selected Budget Sheet row.\n\n"
                "• Double-click any row (or click 'Edit Entry') to modify amount, currency, payment method, date, or payee.\n\n"
                "• Use '+ Add Entry', 'Recategorize', 'View Receipt', or 'Delete Entry' — the Budget Sheet recalculates immediately."
            )
        if "compare" in t or "prior year" in t:
            return (
                "Compare vs Prior 2 Years — Instructions",
                "• Switch between MO / MO (e.g. Jan 2027 vs Jan 2026 vs Jan 2025), QT / QT (Q1–Q4), and YR / YR.\n\n"
                "• Use the < and > buttons to step forward or backward through any month, quarter, or year.\n\n"
                "• Green deltas mean favorable changes (higher income or lower spending vs last year); red means unfavorable.\n\n"
                "• Click 'Download Comparison CSV' to save any multi-year comparison report."
            )
        if "budget" in t:
            return (
                "Budget Sheet (Profit & Loss) — Instructions",
                "• Switch between Monthly, Year-to-Date (YTD), and Annual views, and use ◀ / ▶ to browse months or preview 2027.\n\n"
                "• Edit Projected: Click any Income, Fixed Expense, or Regular Expense row and click 'Edit Projected' to set its monthly target (0.00 allowed) and currency (USD $ or EUR €).\n\n"
                "• Edit Actual: Click any row and click 'Edit Actual' to adjust or zero out its actual total directly.\n\n"
                "• View / Edit Entries: Inspect and edit every individual transaction adding up to that row.\n\n"
                "• + Add Cat / Del Cat: Add custom categories to any section or delete unused ones. Export to CSV anytime."
            )
        if "expense" in t and "all expenses" not in t and "fixed expense" not in t and "recurring" not in t:
            return (
                "Enter / Edit Expense — Instructions",
                "• Choose REGULAR EXPENSE (day-to-day) or FIXED / RECURRING EXPENSE (Rent, Mortgage, Loans, Phone, etc.) at top.\n\n"
                "• Both PAYMENT METHOD and TYPE start blank on new expenses so you explicitly choose the right account and category before saving.\n\n"
                "• Currency: Pick EUR (€) or USD ($) right beside AMOUNT. Cash in Hand & Debit default to EUR; Checking, Credit Cards, Wire, Brokerage, IRA & Fixed Costs default to USD.\n\n"
                "• Scan / Upload Receipt runs 100% offline Windows OCR on your computer (zero bytes uploaded). Check 'Repeat Monthly' for recurring regular bills like Health Insurance/Medicare without moving them into Fixed Expenses."
            )
        if "income" in t:
            return (
                "Enter / View Income — Instructions",
                "• Fixed / Recurring Income (e.g., SSA retirement, salary, tenant rent) automatically projects each month and appears in Upcoming Deposits.\n\n"
                "• One-Time / Variable Income logs individual deposits (refunds, stock sales, items sold, interest) directly into your selected account and Budget Sheet.\n\n"
                "• Brokerage Stock Sales and IRA Stock Sales automatically update their respective Brokerage Cash or IRA Cash accounts."
            )
        if "transfer" in t:
            return (
                "Log & View Transfers — Instructions",
                "• Choose Transfer Method: Internal Transfer, ACH, Wire, or SWIFT.\n\n"
                "• Select From Account and To Account (the To dropdown automatically excludes the From account so you cannot transfer to the same account).\n\n"
                "• For external Wire / SWIFT / ACH payments to a person or outside bank, choose 'Other / External Recipient' in To Account and enter Recipient Name, Mediating Entity, Recipient Acct #, and/or SWIFT / BIC #.\n\n"
                "• Internal transfers move cash between your own accounts without counting as expenses; external outgoing transfers automatically appear in All Expenses and Budget Sheet (Wire / SWIFT / External Transfers)."
            )
        if "cash in hand" in t:
            return (
                "View All Cash in Hand Transactions — Instructions",
                "• Shows every Cash in Hand expense and cash deposit along with your live Cash in Hand balance, Cash In, and Cash Out totals.\n\n"
                "• Filter by All Cash / Expenses Only / Income Only, search by merchant or category, or click any column header to sort.\n\n"
                "• Double-click a row (or click 'Edit Entry') to change its payment method, currency, category, or amount, or click 'Download CSV' to export."
            )
        if "credit card" in t:
            return (
                "View Credit Card Transactions — Instructions",
                "• Select 'All Credit Cards' or an individual card to view its billing cycle dates, carryover, cycle charges, and total debt.\n\n"
                "• Click 'Import Statement File' to load CSV/OFX/QFX statements from your bank portal — matching Interim expenses automatically verify ✓.\n\n"
                "• Use the bottom buttons to Recategorize, Move to Debit / CC / Bank / Brokerage / Cash in Hand, Delete Entry, or CLEAR ALL."
            )
        if "banking" in t or "debit" in t:
            return (
                "View Banking & Debit Accounts — Instructions",
                "• Displays Checking, Savings, Debit, Brokerage, and CD accounts (Cash in Hand is kept separate in View All Cash in Hand Transactions).\n\n"
                "• Click 'Import Statement File' to import CSV/OFX/QFX statements and auto-verify Interim expenses ✓.\n\n"
                "• Select any transaction and use the bottom buttons to Recategorize, Move to Debit / CC / Bank / Brokerage / Cash in Hand, Delete Entry, or CLEAR ALL."
            )
        if "all expenses" in t:
            return (
                "View All Expenses — Instructions",
                "• Displays every expense across Cash in Hand, Credit Card, Debit, Bank, Brokerage, and IRA together in one table.\n\n"
                "• Use 'List By', Type filter, Category filter, Search, or click any column header to sort.\n\n"
                "• Each row displays in its own currency (€ or $), while the top bar summarizes totals in USD ($) and EUR (€). Double-click any row to edit."
            )
        if "account" in t:
            return (
                "Accounts & Cards — Instructions",
                "• Manage all Checking, Savings, Debit, Brokerage Cash, Brokerage Stocks (Approx.), CD, IRA, 401K, Cash in Hand, and Credit Card accounts in one place.\n\n"
                "• Set each account's Account Currency (USD $ or EUR €), Last 4 Digits, and Starting Balance.\n\n"
                "• Every account updates its balance individually from linked transactions and transfers."
            )
        if "device" in t or "sync" in t:
            return (
                "Devices & Private Home Wi-Fi Sync — Instructions",
                "• ClearBudget is 100% local with zero cloud servers. Sync between your PC and Android phone strictly over your private Home Wi-Fi router (RFC-1918 local IPs only) using AES-256 encryption.\n\n"
                "• Pair devices with a one-time code under Add / Delete Device, then click Sync Devices anytime to merge changes."
            )
        if "personalize" in t or "setting" in t:
            return (
                "Settings & Personalize — Instructions",
                "• Accounts & Cards: Add/edit all bank, brokerage, IRA, cash, and credit card accounts and currencies.\n\n"
                "• Devices: Pair and sync over private Home Wi-Fi.\n\n"
                "• Personalize Display: Customize SERA dark/light theme presets, accent colors, fonts, and currency symbol.\n\n"
                "• Archive Year Backup: Save a complete offline year-end backup folder (JSON vault snapshot + Annual Budget Statement CSV + Year Transactions CSV) without changing your live vault."
            )
        return (
            "ClearBudget — Quick Instructions & Help",
            "• 100% Standalone Local App · Zero Cloud · Zero Cookies · Zero Tracking.\n\n"
            "• OVERVIEW / BALANCES: Live dual-currency ($ / €) snapshot of all 8 balance cards (all editable on the spot), monthly cash flow, and upcoming bills/deposits.\n\n"
            "• BUDGET SHEET: Monthly, YTD, and Annual Profit & Loss statement with Edit Projected (with USD/EUR), Edit Actual, View / Edit Entries drill-down, and CSV export.\n\n"
            "• ENTER EXPENSES / INCOME: Log Regular or Fixed expenses (with per-charge €/$ currency and offline receipt OCR) and Fixed or One-Time income.\n\n"
            "• LOG TRANSFERS: Record Internal, ACH, Wire, or SWIFT transfers (including external recipients with Acct # & SWIFT #).\n\n"
            "• X-Rate [Edit]: Click the X-Rate display in the top-right of ANY window to update your offline EUR → USD exchange rate anytime.\n\n"
            "• SETTINGS → ARCHIVE YEAR BACKUP: Save a complete year-end backup + CSV spreadsheets anytime."
        )

    def _open_context_help_dialog(self, context_title: str = "Main Menu", parent: tk.Misc | None = None) -> None:
        h_title, h_body = self._help_text_for_window(context_title)
        win, outer = self._create_themed_dialog(h_title, 620, 440, resizable=True, parent=parent, show_help=False)
        body = tk.Frame(outer, bg=SURFACE)
        body.pack(fill="both", expand=True, padx=16, pady=12)

        tk.Label(body, text=h_title, bg=SURFACE, fg=BORDER, font=self._font(2, bold=True), anchor="w").pack(
            fill="x", pady=(0, 8)
        )
        txt_wrap = tk.Frame(body, bg=BG)
        txt_wrap.pack(fill="both", expand=True, pady=(0, 10))
        txt = tk.Text(
            txt_wrap,
            bg=BG,
            fg=FG,
            font=self._font(-1),
            wrap="word",
            relief="flat",
            bd=0,
            padx=12,
            pady=10,
            highlightthickness=1,
            highlightbackground=CTRL_BORDER,
        )
        vsb = ttk.Scrollbar(txt_wrap, orient="vertical", command=txt.yview)
        txt.configure(yscrollcommand=vsb.set)
        txt.insert("1.0", h_body)
        txt.config(state="disabled")
        txt.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")

        foot = tk.Frame(body, bg=SURFACE)
        foot.pack(fill="x")
        self._btn(foot, "Zero-Network Privacy Proof", lambda: self.show_zero_network_proof(), small=True).pack(side="left")
        self._btn(foot, "Close", win.destroy, primary=True, small=True).pack(side="right")

    def _create_themed_dialog(
        self,
        title: str,
        width: int,
        height: int,
        resizable: bool = False,
        modal: bool = True,
        parent: tk.Misc | None = None,
        singleton_key: str | None = None,
        show_help: bool = True,
    ) -> tuple[tk.Toplevel, tk.Frame]:
        if singleton_key and singleton_key in self._singleton_windows:
            existing_win = self._singleton_windows[singleton_key]
            try:
                if existing_win.winfo_exists():
                    existing_win.deiconify()
                    existing_win.lift()
                    existing_win.focus_force()
                    return existing_win, getattr(existing_win, "_sera_body")
            except Exception:
                pass
            self._singleton_windows.pop(singleton_key, None)

        anchor = parent or self.root
        win = tk.Toplevel(self.root)
        win.title(tr(title))
        win.configure(bg=BG)
        win.resizable(resizable, resizable)
        win.transient(anchor if isinstance(anchor, (tk.Tk, tk.Toplevel)) else self.root)
        if modal:
            win.grab_set()
        center_window_on_parent(win, self.root, width, height)
        apply_windows_dwm_chrome(win, self.prefs)
        if get_language() == "es":
            win.after_idle(lambda w=win: translate_widget_tree(w))

        outer_card = RoundedCard(
            win,
            self.prefs,
            bg=SURFACE,
            border_color=BORDER,
            parent_bg=BG,
        )
        outer_card.pack(fill="both", expand=True, padx=6, pady=6)

        # Global live offline X-Rate + Help / Instructions bar at top-right of every ClearBudget window
        fx_bar = tk.Frame(outer_card.body, bg=SURFACE)
        fx_bar.pack(fill="x", padx=10, pady=(4, 0))
        if show_help:
            help_win_lbl = tk.Label(
                fx_bar,
                text="? Help / Instructions",
                bg=SURFACE,
                fg=ACCENT,
                font=self._font(-2, bold=True),
                cursor="hand2",
            )
            help_win_lbl.pack(side="right", padx=(12, 0))
            help_win_lbl.bind("<Button-1>", lambda _e, t=title, w=win: self._open_context_help_dialog(t, parent=w))
        fx_lbl = tk.Label(
            fx_bar,
            textvariable=self._fx_rate_label_var,
            bg=SURFACE,
            fg=BORDER,
            font=self._font(-2, bold=True),
            cursor="hand2",
        )
        fx_lbl.pack(side="right")
        fx_lbl.bind("<Button-1>", lambda _e, w=win: self._edit_fx_rate_dialog(parent=w))

        content_frame = tk.Frame(outer_card.body, bg=SURFACE)
        content_frame.pack(fill="both", expand=True)
        setattr(win, "_sera_body", content_frame)
        if singleton_key:
            self._singleton_windows[singleton_key] = win
        win.lift()
        win.focus_force()
        return win, content_frame

    def _register_window_refresher(self, win: tk.Toplevel, fn: Callable[[], None]) -> None:
        self._open_refreshers = [(w, f) for (w, f) in self._open_refreshers if w != win]
        self._open_refreshers.append((win, fn))

    def _apply_display_prefs(self, new_prefs: dict[str, Any]) -> None:
        self.prefs = normalize_display_prefs(new_prefs)
        self.data["settings"]["display"] = dict(self.prefs)
        self.data["settings"]["updatedAt"] = now_ms()
        self._sync_theme_globals()
        self._configure_styles()
        # Close any open view popups so they re-open with fresh theme colors
        for w, _ in list(self._open_refreshers):
            try:
                if w.winfo_exists():
                    w.destroy()
            except Exception:
                pass
        self._open_refreshers.clear()
        self._singleton_windows.clear()
        self._build_ui_shell()
        self.persist(f"Applied Display Theme: {self.prefs['presetName']} ({self.prefs['fontFamily']} {self.prefs['baseFontSize']}pt).")

    # ------------------------------------------------------------------
    # Private Household Users Login & Management
    # ------------------------------------------------------------------
    def _show_login_dialog(self, allow_cancel: bool = True) -> dict[str, Any] | None:
        profiles = load_profiles(self.vault_dir)
        if not profiles:
            return None

        win = tk.Toplevel(self.root)
        win.title("ClearBudget — Private User Sign In")
        win.configure(bg=BG)
        win.resizable(False, False)
        center_window_on_parent(win, self.root, 440, 310)
        apply_windows_dwm_chrome(win, self.prefs)

        outer = RoundedCard(win, self.prefs, bg=SURFACE, border_color=BORDER, parent_bg=BG)
        outer.pack(fill="both", expand=True, padx=8, pady=8)
        body = tk.Frame(outer.body, bg=SURFACE)
        body.pack(fill="both", expand=True, padx=14, pady=10)

        tk.Label(
            body, text="Private Household Sign In", bg=SURFACE, fg=FG, font=self._font(3, bold=True)
        ).pack(anchor="w")
        tk.Label(
            body,
            text="Each user has a separate local budget file protected by Username + Password.",
            bg=SURFACE,
            fg=MUTED,
            wraplength=380,
            justify="left",
            font=self._font(-1),
        ).pack(anchor="w", pady=(2, 12))

        names = [p["username"] for p in profiles]
        user_v = tk.StringVar(value=names[0])
        pass_v = tk.StringVar()
        err_v = tk.StringVar()

        tk.Label(body, text="Username:", bg=SURFACE, fg=MUTED, font=self._font(-1)).pack(anchor="w")
        self._dropdown(body, user_v, names, width=28).pack(fill="x", pady=(2, 8))

        tk.Label(body, text="Password:", bg=SURFACE, fg=MUTED, font=self._font(-1)).pack(anchor="w")
        e_pw = self._entry(body, pass_v, width=28, show="*")
        e_pw.pack(fill="x", pady=(2, 6))

        tk.Label(body, textvariable=err_v, bg=SURFACE, fg=DANGER, font=self._font(-1)).pack(anchor="w", pady=(0, 8))

        chosen: dict[str, Any] = {"profile": None}

        def do_login(_e: Any = None) -> None:
            prof = authenticate_user_profile(self.vault_dir, user_v.get(), pass_v.get())
            if prof is None:
                err_v.set("Incorrect password. Please try again.")
                return
            chosen["profile"] = prof
            win.destroy()

        def do_cancel() -> None:
            chosen["profile"] = None
            win.destroy()

        btns = tk.Frame(body, bg=SURFACE)
        btns.pack(fill="x", side="bottom")
        if allow_cancel:
            self._btn(btns, "Exit", do_cancel, small=True).pack(side="left")
        self._btn(btns, "Unlock My Budget", do_login, primary=True, small=True).pack(side="right")

        e_pw.bind_entry("<Return>", do_login)
        win.protocol("WM_DELETE_WINDOW", do_cancel)
        win.grab_set()
        e_pw.focus_set()
        self.root.wait_window(win)
        return chosen["profile"]

    def switch_user_account(self) -> None:
        profiles = load_profiles(self.vault_dir)
        if not profiles:
            self._info(
                "Single-User Mode",
                "No private user accounts have been added yet.\n\n"
                "Open 'SYNC DEVICES' → Private Household Users → '+ Add Private User' to set up separate password-protected budgets.",
            )
            return
        save_vault(self.data, self.vault_path)
        chosen = self._show_login_dialog(allow_cancel=True)
        if chosen is None:
            return
        self.active_profile = chosen
        self.vault_path = get_profile_vault_path(self.vault_dir, self.active_profile)
        self.data = load_vault(self.vault_path)
        self.prefs = normalize_display_prefs(self.data.get("settings", {}).get("display"))
        self._sync_theme_globals()
        self._configure_styles()
        self._build_ui_shell()
        self.refresh_all()
        self.status_var.set(f"Signed in as private user '{chosen['username']}'.")

    def open_add_user_dialog(self, parent: tk.Misc | None = None, on_done: Callable[[], None] | None = None) -> None:
        existing = load_profiles(self.vault_dir)
        win, outer = self._create_themed_dialog("Add Private Household User", 460, 340, parent=parent)
        body = tk.Frame(outer, bg=SURFACE)
        body.pack(fill="both", expand=True, padx=16, pady=12)

        tk.Label(
            body, text="Create a Private Budget Account", bg=SURFACE, fg=FG, font=self._font(2, bold=True)
        ).pack(anchor="w")
        tk.Label(
            body,
            text="Each person gets a completely separate local file protected by their Username + Password.",
            bg=SURFACE,
            fg=MUTED,
            wraplength=400,
            justify="left",
            font=self._font(-1),
        ).pack(anchor="w", pady=(2, 10))

        u_v = tk.StringVar()
        p1_v = tk.StringVar()
        p2_v = tk.StringVar()
        adopt_v = tk.BooleanVar(value=len(existing) == 0)

        tk.Label(body, text="Username:", bg=SURFACE, fg=MUTED, font=self._font(-1)).pack(anchor="w")
        e_u = self._entry(body, u_v, width=30)
        e_u.pack(fill="x", pady=(2, 6))

        tk.Label(body, text="Password (4+ characters):", bg=SURFACE, fg=MUTED, font=self._font(-1)).pack(anchor="w")
        self._entry(body, p1_v, width=30, show="*").pack(fill="x", pady=(2, 6))

        tk.Label(body, text="Confirm Password:", bg=SURFACE, fg=MUTED, font=self._font(-1)).pack(anchor="w")
        e_p2 = self._entry(body, p2_v, width=30, show="*")
        e_p2.pack(fill="x", pady=(2, 8))

        if len(existing) == 0:
            tk.Checkbutton(
                body,
                text="Move my current budget data into this private account",
                variable=adopt_v,
                bg=SURFACE,
                fg=FG,
                selectcolor=BG,
                activebackground=SURFACE,
                activeforeground=FG,
                font=self._font(-1),
            ).pack(anchor="w", pady=(0, 8))

        def do_create(_e: Any = None) -> None:
            if p1_v.get() != p2_v.get():
                self._error("Password Mismatch", "Passwords do not match.", parent=win)
                return
            try:
                save_vault(self.data, self.vault_path)
                prof = create_user_profile(
                    self.vault_dir, u_v.get(), p1_v.get(), adopt_existing_vault=bool(adopt_v.get())
                )
            except ValueError as exc:
                self._error("Cannot Add User", str(exc), parent=win)
                return
            win.destroy()
            if self.active_profile is None:
                self.active_profile = prof
                self.vault_path = get_profile_vault_path(self.vault_dir, prof)
                self.data = load_vault(self.vault_path)
                self._build_ui_shell()
            self.refresh_all()
            if callable(on_done):
                on_done()
            self._info(
                "Private User Created",
                f"Created private account '{prof['username']}'.\nClearBudget will ask for Username + Password next time it opens.",
                parent=parent,
            )

        btns = tk.Frame(body, bg=SURFACE)
        btns.pack(fill="x", side="bottom")
        self._btn(btns, "Cancel", win.destroy, small=True).pack(side="left")
        self._btn(btns, "Create Private User", do_create, primary=True, small=True).pack(side="right")
        e_p2.bind_entry("<Return>", do_create)
        e_u.focus_set()

    # ------------------------------------------------------------------
    # Main SERA Window Shell (Overview Balance Snapshot + Main Menu + Upcoming)
    # ------------------------------------------------------------------
    def _build_ui_shell(self) -> None:
        for child in self.root.winfo_children():
            child.destroy()

        self.shell_card = RoundedCard(
            self.root,
            self.prefs,
            bg=BG,
            border_color=BORDER,
            radius=min(24, int(self.prefs.get("cardCornerRadius", 14)) + 4),
            parent_bg=BG,
        )
        self.shell_card.pack(fill="both", expand=True, padx=6, pady=6)
        self.shell = self.shell_card.body

        self._build_header()
        self._build_main_hub()
        apply_windows_dwm_chrome(self.root, self.prefs)
        if get_language() == "es":
            translate_widget_tree(self.root)

    def _switch_language(self, lang: str) -> None:
        """Toggle UI language between English ('en') and Español ('es') live."""
        if get_language() == lang:
            return
        set_language(lang)
        # Close open non-modal singleton popups so they re-open cleanly in the new language
        for _k, w in list(self._singleton_windows.items()):
            try:
                if w.winfo_exists():
                    w.destroy()
            except Exception:
                pass
        self._singleton_windows.clear()
        self._open_refreshers.clear()
        self._build_ui_shell()
        self.refresh_all()

    def _build_header(self) -> None:
        """Minimal SERA top bar + centered Welcome title & thin divider (pure BG, no nested boxes)."""
        top_bar = tk.Frame(self.shell, bg=BG)
        top_bar.pack(fill="x", padx=16, pady=(6, 4))

        tk.Label(
            top_bar,
            text="C L E A R B U D G E T",
            bg=BG,
            fg=FG,
            font=self._font(0, bold=True),
        ).pack(side="left")

        right = tk.Frame(top_bar, bg=BG)
        right.pack(side="right")

        self.trip_badge = tk.Label(
            right, text="", bg=BG, fg=BORDER, font=self._font(-2, True)
        )
        self.sync_badge = tk.Label(
            right, text="● Local", bg=BG, fg=ACCENT, font=self._font(-2, True)
        )
        self.sync_badge.pack(side="left", padx=(0, 8))

        user_lbl = (
            self.active_profile["username"] if self.active_profile else "Users"
        )
        u_lbl = tk.Label(
            right, text=user_lbl, bg=BG, fg=MUTED, font=self._font(-1, bold=True), cursor="hand2"
        )
        u_lbl.pack(side="left", padx=(0, 10))
        u_lbl.bind("<Button-1>", lambda _e: self.switch_user_account())

        fx_main_lbl = tk.Label(
            right,
            textvariable=self._fx_rate_label_var,
            bg=BG,
            fg=BORDER,
            font=self._font(-2, bold=True),
            cursor="hand2",
        )
        fx_main_lbl.pack(side="left", padx=(0, 10))
        fx_main_lbl.bind("<Button-1>", lambda _e: self._edit_fx_rate_dialog(parent=self.root))

        # EN | ES Language Toggle Pill (matches ClearPDF & NoAnchors suite)
        cur_lang = get_language()
        lang_box = tk.Frame(right, bg=SURFACE2, padx=2, pady=1, highlightthickness=1, highlightbackground=CTRL_BORDER)
        lang_box.pack(side="left", padx=(0, 8))
        for code, lbl in (("en", "EN"), ("es", "ES")):
            active = cur_lang == code
            tk.Button(
                lang_box,
                text=lbl,
                bg=ACCENT if active else SURFACE2,
                fg=BG if active else MUTED,
                activebackground=ACCENT,
                activeforeground=BG,
                relief="flat",
                bd=0,
                padx=5,
                pady=0,
                font=self._font(-2, bold=True),
                cursor="hand2",
                command=lambda c=code: self._switch_language(c),
            ).pack(side="left")

        help_main_lbl = tk.Label(
            right, text="? Help", bg=BG, fg=ACCENT, font=self._font(-1, bold=True), cursor="hand2"
        )
        help_main_lbl.pack(side="left", padx=(0, 8))
        help_main_lbl.bind("<Button-1>", lambda _e: self._open_context_help_dialog("Main Menu", parent=self.root))

        help_lbl = tk.Label(
            right, text="? Privacy", bg=BG, fg=MUTED, font=self._font(-1, bold=True), cursor="hand2"
        )
        help_lbl.pack(side="left")
        help_lbl.bind("<Button-1>", lambda _e: self.show_zero_network_proof())

        # Centered SERA Welcome Heading & Subtitle
        tk.Label(
            self.shell,
            text="Welcome to ClearBudget",
            bg=BG,
            fg=FG,
            font=self._font(10, bold=True),
        ).pack(anchor="center", pady=(8, 2))

        tk.Label(
            self.shell,
            text=f"BUDGET  ·  TRACK  ·  SYNC  ·  v{__version__} Beta",
            bg=BG,
            fg=MUTED,
            font=self._font(-1),
        ).pack(anchor="center", pady=(0, 10))

        # Thin SERA horizontal divider line
        tk.Frame(self.shell, bg=CTRL_BORDER, height=1).pack(fill="x", padx=28, pady=(0, 12))

    def _build_main_hub(self) -> None:
        """Exact SERA MainMenu.jpg style: single clean vertical column of capsule pill buttons."""
        stack = tk.Frame(self.shell, bg=BG)
        stack.pack(fill="both", expand=True, padx=36, pady=(0, 10))

        # Build pill buttons on pure BG matching SERA's exact black-pill + subtle-border aesthetic
        pill_prefs = dict(self.prefs)
        pill_prefs["standardBtnFill"] = BG
        pill_prefs["buttonBorderColor"] = "#5c6670" if BG == "#000000" else self.prefs["buttonBorderColor"]
        pill_prefs["buttonCornerRadius"] = 20

        menu_specs: list[tuple[str, Any, str]] = [
            ("OVERVIEW / BALANCES", self.open_overview_window, "standard"),
            ("BUDGET SHEET", self.open_budget_sheet_window, "standard"),
            ("ENTER EXPENSES / INCOME", self.open_expenses_income_menu, "standard"),
            ("LOG TRANSFERS", self.open_log_transfer_dialog, "standard"),
            ("VIEW ALL EXPENSES (CASH/CC/DEBIT/BROK)", self.open_all_expenses_window, "standard"),
            ("VIEW ALL CASH IN HAND TRANSACTIONS", self.open_cash_in_hand_transactions_window, "standard"),
            ("VIEW ALL DEBIT / BANKING TRANSACTIONS", self.open_banking_window, "standard"),
            ("VIEW CC TRANSACTIONS", self.open_credit_cards_window, "standard"),
            ("SETTINGS", self.open_settings_menu, "standard"),
        ]
        for text, cmd, role in menu_specs:
            OvalButton(
                stack,
                text=text,
                command=cmd,
                prefs=pill_prefs,
                role=role,
                small=False,
                parent_bg=BG,
                min_width=320,
            ).pack(fill="x", pady=4)

        # Bottom EXIT pill button matching SERA's subtle charcoal EXIT capsule
        exit_prefs = dict(pill_prefs)
        exit_prefs["standardBtnFill"] = SURFACE
        exit_prefs["buttonBorderColor"] = SURFACE2
        OvalButton(
            stack,
            text="EXIT",
            command=self._on_close,
            prefs=exit_prefs,
            role="standard",
            small=False,
            parent_bg=BG,
            min_width=320,
        ).pack(fill="x", pady=(10, 4))

    def _open_choice_hub(
        self,
        title: str,
        subtitle: str,
        choices: list[tuple[str, Callable[[tk.Toplevel], None]]],
        singleton_key: str,
        parent: tk.Misc | None = None,
    ) -> tk.Toplevel:
        win, outer = self._create_themed_dialog(
            title, 420, 175 + len(choices) * 52, resizable=False, modal=False, singleton_key=singleton_key, parent=parent
        )
        if getattr(win, "_built", False):
            return win
        setattr(win, "_built", True)

        body = tk.Frame(outer, bg=BG)
        body.pack(fill="both", expand=True, padx=26, pady=16)

        tk.Label(body, text=title, bg=BG, fg=FG, font=self._font(4, bold=True)).pack(anchor="center", pady=(2, 2))
        tk.Label(body, text=subtitle, bg=BG, fg=MUTED, font=self._font(-1)).pack(anchor="center", pady=(0, 10))
        tk.Frame(body, bg=CTRL_BORDER, height=1).pack(fill="x", pady=(0, 12))

        pill_prefs = dict(self.prefs)
        pill_prefs["standardBtnFill"] = BG
        pill_prefs["buttonBorderColor"] = "#5c6670" if BG == "#000000" else self.prefs["buttonBorderColor"]
        pill_prefs["buttonCornerRadius"] = 20

        for lbl, action in choices:
            OvalButton(
                body,
                text=lbl,
                command=lambda fn=action: fn(win),
                prefs=pill_prefs,
                role="standard",
                small=False,
                parent_bg=BG,
                min_width=290,
            ).pack(fill="x", pady=5)

        exit_prefs = dict(pill_prefs)
        exit_prefs["standardBtnFill"] = SURFACE
        exit_prefs["buttonBorderColor"] = SURFACE2
        OvalButton(
            body,
            text="CLOSE",
            command=win.destroy,
            prefs=exit_prefs,
            role="standard",
            small=True,
            parent_bg=BG,
            min_width=140,
        ).pack(pady=(12, 0))
        return win

    def open_expenses_income_menu(self) -> None:
        def _go_exp(w: tk.Toplevel) -> None:
            w.destroy()
            self.open_enter_expense_dialog()

        def _go_inc(w: tk.Toplevel) -> None:
            w.destroy()
            self.open_add_income_dialog()

        self._open_choice_hub(
            "EXPENSES / INCOME",
            "Choose an entry window below",
            [
                ("EXPENSES", _go_exp),
                ("INCOME", _go_inc),
            ],
            singleton_key="menu_exp_inc",
        )

    def open_settings_menu(self) -> None:
        def _go_accts(w: tk.Toplevel) -> None:
            w.destroy()
            self.open_accounts_hub_window()

        def _go_dev(w: tk.Toplevel) -> None:
            w.destroy()
            self.open_devices_menu()

        def _go_pers(w: tk.Toplevel) -> None:
            w.destroy()
            self.open_personalize_window()

        def _go_archive(w: tk.Toplevel) -> None:
            w.destroy()
            self.archive_year_backup(parent=self.root)

        self._open_choice_hub(
            "SETTINGS",
            "Manage accounts, devices, display & year-end archives",
            [
                ("ACCOUNTS & CARDS", _go_accts),
                ("DEVICES", _go_dev),
                ("PERSONALIZE DISPLAY", _go_pers),
                ("ARCHIVE YEAR BACKUP", _go_archive),
            ],
            singleton_key="menu_settings",
        )

    def archive_year_backup(self, parent: tk.Misc | None = None) -> None:
        """
        Saves a complete offline year-end archive (restore-ready JSON vault snapshot,
        Annual Budget Statement CSV, and full-year Transactions CSV) without altering
        the live vault.
        """
        default_yr = today_iso()[:4]
        yr_raw = self._ask_string(
            "Archive Year Backup",
            "Enter the 4-digit year to archive (e.g. 2026).\n"
            "Saves a full vault backup + Annual Budget Statement CSV + Year Transactions CSV\n"
            "without changing your live vault:",
            initial=default_yr,
            parent=parent,
        )
        if not yr_raw or not yr_raw.strip():
            return
        yr = yr_raw.strip()
        if not (len(yr) == 4 and yr.isdigit()):
            self._error("Invalid Year", "Please enter a valid 4-digit year (e.g. 2026).", parent=parent)
            return

        default_arch_root = self.vault_dir / "Archives"
        default_arch_root.mkdir(parents=True, exist_ok=True)
        chosen_dir = filedialog.askdirectory(
            parent=parent or self.root,
            initialdir=str(default_arch_root),
            title=f"Choose Folder for ClearBudget {yr} Archive",
        )
        if not chosen_dir:
            return

        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M")
        arch_dir = Path(chosen_dir) / f"ClearBudget-{yr}-Archive-{stamp}"
        arch_dir.mkdir(parents=True, exist_ok=True)

        vault_copy = arch_dir / f"ClearBudget-{yr}-Vault-Backup.json"
        save_vault(self.data, vault_copy)

        budget_csv = arch_dir / f"ClearBudget-{yr}-Budget-Statement.csv"
        export_budget_pnl_csv(self.data, budget_csv, period_mode="annual", month_key=f"{yr}-12", symbol="$")

        yr_txs = [
            t
            for t in self.data.get("transactions", [])
            if not t.get("deletedAt") and str(t.get("date", "")).startswith(f"{yr}-")
        ]
        tx_csv = arch_dir / f"ClearBudget-{yr}-Transactions.csv"
        tx_cnt = export_transactions_csv(self.data, tx_csv, transactions=yr_txs)

        self._info(
            f"{yr} Archive Saved",
            f"Your {yr} year-end archive was saved locally (0 cloud calls):\n\n"
            f"Folder: {arch_dir}\n\n"
            f"• {vault_copy.name} (full restore-ready vault backup)\n"
            f"• {budget_csv.name} (Annual Budget Statement)\n"
            f"• {tx_csv.name} ({tx_cnt} transactions from {yr})\n\n"
            "Your live vault is untouched and ready for the new year.",
            parent=parent,
        )

    def open_devices_menu(self) -> None:
        def _go_add_del(w: tk.Toplevel) -> None:
            w.destroy()
            self.open_devices_window()

        def _go_sync(w: tk.Toplevel) -> None:
            w.destroy()
            self.open_sync_window()

        self._open_choice_hub(
            "DEVICES",
            "Pair, manage & sync your home devices",
            [
                ("ADD / DELETE DEVICE", _go_add_del),
                ("SYNC DEVICES", _go_sync),
            ],
            singleton_key="menu_devices",
        )

    def open_accounts_hub_window(self) -> None:
        """One-stop Accounts & Cards setup hub for Checking, Savings, Debit, Brokerage, CD, IRA, 401K & Credit Cards."""
        win, outer = self._create_themed_dialog(
            "Accounts & Cards — All Banks, Brokerage, Retirement & Credit Cards",
            1060,
            600,
            resizable=True,
            modal=False,
            singleton_key="accounts_hub",
        )
        if getattr(win, "_built", False):
            self.refresh_all()
            return
        setattr(win, "_built", True)

        body = tk.Frame(outer, bg=SURFACE)
        body.pack(fill="both", expand=True, padx=12, pady=10)

        hdr = tk.Frame(body, bg=SURFACE)
        hdr.pack(fill="x", pady=(0, 8))
        tk.Label(
            hdr,
            text="All Accounts & Cards Setup",
            bg=SURFACE,
            fg=BORDER,
            font=self._font(1, bold=True),
        ).pack(side="left")
        self._btn(
            hdr, "+ Add Credit Card", lambda: self.open_credit_card_dialog(parent=win), primary=True, small=True
        ).pack(side="right")
        self._btn(
            hdr,
            "+ Add Cash / Bank / Debit / Brokerage / IRA",
            lambda: self.open_bank_dialog(parent=win),
            primary=True,
            small=True,
        ).pack(side="right", padx=(0, 8))

        cols = ("type", "name", "starting", "estimated", "meta", "contact")
        box = tk.Frame(body, bg=SURFACE)
        box.pack(fill="both", expand=True, pady=(0, 8))
        tree = ttk.Treeview(box, columns=cols, show="headings", selectmode="browse")
        self.accounts_hub_tree = tree
        for cid, lbl, w in [
            ("type", "Account Type", 115),
            ("name", "Institution / Account (XXXX)", 230),
            ("starting", "Starting / Carryover", 135),
            ("estimated", "Est. Balance / Debt", 140),
            ("meta", "As-Of / Cycle / Limit", 190),
            ("contact", "Website / Phone", 190),
        ]:
            tree.heading(cid, text=lbl)
            tree.column(cid, width=w, anchor="e" if cid in ("starting", "estimated") else "w")
        vsb = ttk.Scrollbar(box, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=vsb.set)
        tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")

        summary_lbl = tk.Label(body, text="", bg=SURFACE2, fg=FG, font=self._font(-1, bold=True), anchor="w", padx=10, pady=6)
        summary_lbl.pack(fill="x", pady=(0, 8))

        def refresh_hub() -> None:
            tree.delete(*tree.get_children())
            sym = self._sym()
            acct_bal = compute_account_balances(self.data)
            cc_sum = compute_credit_card_summary(self.data)

            for r in acct_bal["rows"]:
                b = r["account"]
                as_of = f"As of {b['anchorDate']}" if b.get("anchorDate") else "All dates"
                contact = " · ".join([x for x in (b.get("website", ""), b.get("phone", "")) if x]) or "—"
                tree.insert(
                    "",
                    "end",
                    iid=f"bank::{b['id']}",
                    values=(
                        r["accountType"],
                        r["label"],
                        format_money(r["anchorBalance"], sym),
                        format_money(r["estimatedBalance"], sym),
                        as_of,
                        contact,
                    ),
                )

            for r in cc_sum["rows"]:
                c = r["card"]
                lim_txt = f"Lim {format_money(r['creditLimit'], sym)} · " if r["creditLimit"] > 0 else ""
                meta = f"{lim_txt}Closes {r['cycleEnd']}"
                contact = " · ".join([x for x in (c.get("website", ""), c.get("phone", "")) if x]) or "—"
                tree.insert(
                    "",
                    "end",
                    iid=f"card::{c['id']}",
                    values=(
                        "Credit Card",
                        r["label"],
                        format_money(r["carryoverBalance"], sym),
                        f"-{format_money(r['currentBalance'], sym)}" if r["currentBalance"] > 0 else format_money(0.0, sym),
                        meta,
                        contact,
                    ),
                )

            cash_hand = acct_bal.get("cashInHandTotal", 0.0)
            bank_tot = acct_bal.get("cashInBankTotal", 0.0)
            brok_tot = acct_bal.get("cashInBrokerageTotal", 0.0)
            ira_tot = acct_bal.get("cashInIraTotal", 0.0)
            roth_tot = acct_bal.get("rothIraTotal", 0.0)
            summary_lbl.config(
                text=(
                    f"Cash in Hand: {format_money(cash_hand, sym)}   ·   "
                    f"Bank: {format_money(bank_tot, sym)}   ·   "
                    f"Brokerage: {format_money(brok_tot, sym)}   ·   "
                    f"IRA: {format_money(ira_tot, sym)}   ·   "
                    f"Roth IRA: {format_money(roth_tot, sym)}   ·   "
                    f"CC Debt: {format_money(cc_sum['totalDebt'], sym)}"
                )
            )

        def edit_selected() -> None:
            sel = tree.selection()
            if not sel:
                self._info("Select an Account", "Click an account or credit card row first.", parent=win)
                return
            iid = sel[0]
            if iid.startswith("bank::"):
                bid = iid.split("::", 1)[1]
                bk = next((b for b in self.data.get("banks", []) if b["id"] == bid), None)
                if bk:
                    self.open_bank_dialog(existing=bk, parent=win)
            elif iid.startswith("card::"):
                cid = iid.split("::", 1)[1]
                cc = next((c for c in self.data.get("creditCards", []) if c["id"] == cid), None)
                if cc:
                    self.open_credit_card_dialog(existing=cc, parent=win)

        def delete_selected() -> None:
            sel = tree.selection()
            if not sel:
                self._info("Select an Account", "Click an account or credit card row first.", parent=win)
                return
            iid = sel[0]
            now = now_ms()
            if iid.startswith("bank::"):
                bid = iid.split("::", 1)[1]
                bk = next((b for b in self.data.get("banks", []) if b["id"] == bid), None)
                if bk and self._ask_yesno("Delete Account", f"Remove '{format_account_label(bk)}'?", warning=True, parent=win):
                    bk["deletedAt"] = now
                    bk["updatedAt"] = now
                    self.persist(f"Removed account '{format_account_label(bk)}'.")
            elif iid.startswith("card::"):
                cid = iid.split("::", 1)[1]
                cc = next((c for c in self.data.get("creditCards", []) if c["id"] == cid), None)
                if cc and self._ask_yesno("Delete Credit Card", f"Remove '{format_card_label(cc)}'?", warning=True, parent=win):
                    cc["deletedAt"] = now
                    cc["updatedAt"] = now
                    self.persist(f"Removed credit card '{format_card_label(cc)}'.")

        tree.bind("<Double-1>", lambda _e: edit_selected())
        foot = tk.Frame(body, bg=SURFACE)
        foot.pack(fill="x")
        self._btn(foot, "Edit Selected", edit_selected, small=True).pack(side="left", padx=(0, 6))
        self._btn(foot, "Delete Selected", delete_selected, danger=True, small=True).pack(side="left")
        self._btn(foot, "Close", win.destroy, small=True).pack(side="right")

        self._register_window_refresher(win, refresh_hub)
        refresh_hub()

    # ------------------------------------------------------------------
    # Refresh Main Window + Any Open Focused Popups
    # ------------------------------------------------------------------
    def _refresh_sync_badge(self) -> None:
        if self.lan_sync.is_running:
            self.sync_badge.config(text="● Home Sync On", fg=ACCENT)
        else:
            unsynced = count_unsynced_changes(self.data)
            self.sync_badge.config(
                text=f"Local · {unsynced} changes" if unsynced > 0 else "Local Only",
                fg=WARN if unsynced > 0 else MUTED,
            )

    def refresh_all(self) -> None:
        self.month_var.set(today_iso()[:7])
        if hasattr(self, "_fx_rate_label_var"):
            self._fx_rate_label_var.set(tr(f"X-Rate: €1 = ${get_eur_to_usd_rate(self.data):.4f}  [Edit]"))
        trip = str(self.data["settings"].get("activeTripTag", "")).strip()
        if trip:
            self.trip_badge.config(text=f"Trip: #{trip}")
            if not self.trip_badge.winfo_ismapped():
                self.trip_badge.pack(side="right", padx=(6, 0))
        else:
            self.trip_badge.pack_forget()

        self._refresh_sync_badge()

        # Refresh any currently open view popups
        alive: list[tuple[tk.Toplevel, Callable[[], None]]] = []
        for win, fn in self._open_refreshers:
            try:
                if win.winfo_exists():
                    fn()
                    if get_language() == "es":
                        translate_widget_tree(win)
                    alive.append((win, fn))
            except Exception:
                pass
        self._open_refreshers = alive

    # ------------------------------------------------------------------
    # ACTION 0: OVERVIEW / BALANCES POPUP (Balances + Cash Flow + Upcoming Due)
    # ------------------------------------------------------------------
    def open_overview_window(self) -> None:
        win, outer = self._create_themed_dialog(
            "Overview — Balances, Cash-Flow Projections & Upcoming Schedule",
            1240,
            730,
            resizable=True,
            modal=False,
            singleton_key="overview_win",
        )
        if getattr(win, "_built", False):
            self.refresh_all()
            return
        setattr(win, "_built", True)

        body = tk.Frame(outer, bg=SURFACE)
        body.pack(fill="both", expand=True, padx=12, pady=10)

        def _apply_cash_in_hand_change(mode: str, raw_amt: float) -> float:
            """Applies 'correction' (=amt), 'add' (+amt), or 'delete' (-amt, or reset to 0) to Cash in Hand."""
            acct_bal = compute_account_balances(self.data)
            cur_val = round_money(float(acct_bal.get("cashInHandTotal", 0.0)))
            amt = round_money(max(0.0, float(raw_amt)))
            if mode == "add":
                target_val = round_money(cur_val + amt)
                action_word = f"Added {format_money(amt, self._sym())} to Cash in Hand"
            elif mode == "delete":
                target_val = round_money(max(0.0, cur_val - amt)) if amt > 0 else 0.0
                action_word = (
                    f"Removed {format_money(amt, self._sym())} from Cash in Hand"
                    if amt > 0
                    else "Cleared Cash in Hand to 0.00"
                )
            else:
                target_val = amt
                action_word = f"Corrected Cash in Hand to {format_money(target_val, self._sym())}"

            now = now_ms()
            dev_id = self.data["settings"]["deviceId"]
            hand_acct = next(
                (
                    b
                    for b in self.data.get("banks", [])
                    if not b.get("deletedAt") and str(b.get("accountType") or "") == "Cash in Hand"
                ),
                None,
            )
            if hand_acct is None:
                self.data.setdefault("banks", []).append(
                    {
                        "id": generate_id("bank"),
                        "accountType": "Cash in Hand",
                        "name": "Cash in Hand",
                        "last4": "",
                        "anchorBalance": round_money(target_val - cur_val),
                        "anchorDate": "",
                        "address": "",
                        "phone": "",
                        "email": "",
                        "website": "",
                        "lastImportedAt": "",
                        "updatedAt": now,
                        "deviceId": dev_id,
                    }
                )
            else:
                cur_anchor = float(hand_acct.get("anchorBalance", 0.0))
                hand_acct["anchorBalance"] = round_money(cur_anchor + (target_val - cur_val))
                hand_acct["updatedAt"] = now
                hand_acct["deviceId"] = dev_id
            self.persist(f"{action_word} (Now: {format_money(target_val, self._sym())}).")
            return target_val

        self._apply_cash_in_hand_change = _apply_cash_in_hand_change

        def edit_cash_in_hand() -> None:
            sym = self._sym()
            sym_clean = sym.strip() or "$"
            acct_bal = compute_account_balances(self.data)
            cur_val = round_money(float(acct_bal.get("cashInHandTotal", 0.0)))

            dlg, d_outer = self._create_themed_dialog("Cash in Hand Editor", 520, 325, parent=win)
            d_body = tk.Frame(d_outer, bg=SURFACE)
            d_body.pack(fill="both", expand=True, padx=16, pady=12)

            tk.Label(
                d_body,
                text=f"Current Cash in Hand: {format_money(cur_val, sym)}",
                bg=SURFACE,
                fg=ACCENT,
                font=self._font(2, bold=True),
            ).pack(anchor="w", pady=(0, 8))

            mode_var = tk.StringVar(value="correction")
            amt_var = tk.StringVar(value=f"{max(0.0, cur_val):.2f}")
            mode_row = tk.Frame(d_body, bg=SURFACE)
            mode_row.pack(fill="x", pady=(0, 8))

            hint_lbl = tk.Label(d_body, text="", bg=SURFACE, fg=MUTED, font=self._font(-2), anchor="w", wraplength=470, justify="left")
            hint_lbl.pack(fill="x", pady=(0, 8))

            inp_row = tk.Frame(d_body, bg=SURFACE)
            inp_row.pack(fill="x", pady=(0, 6))
            amt_lbl = tk.Label(inp_row, text=f"Amount ({sym_clean}):", bg=SURFACE, fg=FG, font=self._font(0, bold=True))
            amt_lbl.pack(side="left", padx=(0, 10))
            e_amt = self._entry(inp_row, amt_var, width=22)
            e_amt.pack(side="left", fill="x", expand=True)

            preview_lbl = tk.Label(d_body, text="", bg=SURFACE2, fg=BORDER, font=self._font(-1, bold=True), anchor="w", padx=8, pady=5)
            preview_lbl.pack(fill="x", pady=(4, 10))

            btn_corr: OvalButton
            btn_add: OvalButton
            btn_del: OvalButton

            def _parse_amt() -> float | None:
                cleaned = amt_var.get().replace("$", "").replace("€", "").replace("£", "").replace(",", "").strip()
                if cleaned == "":
                    return 0.0
                try:
                    v = float(cleaned)
                    return round_money(v) if v >= 0 else None
                except ValueError:
                    return None

            def update_preview(*_a: Any) -> None:
                v = _parse_amt()
                m = mode_var.get()
                if v is None:
                    preview_lbl.config(text="Enter a valid non-negative number (0 or 0.00 allowed).", fg=DANGER)
                    return
                if m == "add":
                    nxt = round_money(cur_val + v)
                    preview_lbl.config(text=f"New Cash in Hand: {format_money(cur_val, sym)} + {format_money(v, sym)} = {format_money(nxt, sym)}", fg=ACCENT)
                elif m == "delete":
                    nxt = round_money(max(0.0, cur_val - v)) if v > 0 else 0.0
                    lbl_txt = (
                        f"New Cash in Hand: {format_money(cur_val, sym)} − {format_money(v, sym)} = {format_money(nxt, sym)}"
                        if v > 0
                        else f"New Cash in Hand: {format_money(0.0, sym)} (Reset / Clear to 0.00)"
                    )
                    preview_lbl.config(text=lbl_txt, fg=WARN)
                else:
                    preview_lbl.config(text=f"New Cash in Hand (Correction): {format_money(v, sym)}", fg=BORDER)

            def set_mode(m: str) -> None:
                mode_var.set(m)
                btn_corr.set_role("tab_active" if m == "correction" else "tab")
                btn_add.set_role("tab_active" if m == "add" else "tab")
                btn_del.set_role("danger" if m == "delete" else "tab")
                if m == "correction":
                    amt_lbl.config(text=f"Exact Cash ({sym_clean}):")
                    hint_lbl.config(text="1) Correction — Replace Cash in Hand with the exact amount you currently have (0.00 allowed).")
                    amt_var.set(f"{max(0.0, cur_val):.2f}")
                elif m == "add":
                    amt_lbl.config(text=f"Add Cash ({sym_clean}):")
                    hint_lbl.config(text="2) Add — Add this amount on top of your current Cash in Hand.")
                    amt_var.set("")
                else:
                    amt_lbl.config(text=f"Delete Cash ({sym_clean}):")
                    hint_lbl.config(text="3) Delete — Subtract this amount from Cash in Hand (leave 0 or blank to clear Cash in Hand to $0.00).")
                    amt_var.set("")
                update_preview()
                e_amt.focus_set()

            btn_corr = self._btn(mode_row, "1) Correction", lambda: set_mode("correction"), role="tab_active", small=True)
            btn_add = self._btn(mode_row, "2) Add", lambda: set_mode("add"), role="tab", small=True)
            btn_del = self._btn(mode_row, "3) Delete", lambda: set_mode("delete"), role="tab", small=True)
            btn_corr.pack(side="left", padx=(0, 6))
            btn_add.pack(side="left", padx=(0, 6))
            btn_del.pack(side="left")

            amt_var.trace_add("write", update_preview)

            def do_save(_e: Any = None) -> None:
                v = _parse_amt()
                if v is None:
                    self._error("Invalid Amount", "Please enter a valid amount (0 or 0.00 allowed).", parent=dlg)
                    return
                dlg.destroy()
                _apply_cash_in_hand_change(mode_var.get(), v)

            def do_clear_zero() -> None:
                dlg.destroy()
                _apply_cash_in_hand_change("delete", 0.0)

            btns = tk.Frame(d_body, bg=SURFACE)
            btns.pack(fill="x", side="bottom")
            self._btn(btns, "Cancel", dlg.destroy, small=True).pack(side="left")
            self._btn(btns, f"Clear to {format_money(0.0, sym)}", do_clear_zero, danger=True, small=True).pack(side="left", padx=(8, 0))
            self._btn(btns, "Apply", do_save, primary=True, small=True).pack(side="right")
            e_amt.bind_entry("<Return>", do_save)
            set_mode("correction")

        def _edit_account_group_balance(
            title: str,
            match_types: tuple[str, ...],
            default_type: str,
            default_name: str,
        ) -> None:
            acct_bal = compute_account_balances(self.data)
            matched_rows = [r for r in acct_bal["rows"] if r["accountType"] in match_types]
            target_acct: dict[str, Any] | None = None
            cur_est = 0.0
            if len(matched_rows) == 1:
                target_acct = matched_rows[0]["account"]
                cur_est = float(matched_rows[0]["estimatedBalance"])
            elif len(matched_rows) > 1:
                picked = self._prompt_pick_account("bank", [r["account"] for r in matched_rows], parent=win)
                if not picked:
                    return
                target_acct = picked
                m_row = next((r for r in matched_rows if r["account"]["id"] == picked["id"]), None)
                cur_est = float(m_row["estimatedBalance"]) if m_row else float(picked.get("anchorBalance", 0.0))

            lbl = format_account_label(target_acct) if target_acct else default_name
            new_val = self._ask_float(
                f"Edit {title}",
                f"Enter current balance for '{lbl}' ({self._sym().strip()}, 0.00 allowed):",
                initial=max(0.0, cur_est),
                min_val=0.0,
                parent=win,
            )
            if new_val is None:
                return
            target_val = round_money(new_val)
            now = now_ms()
            dev_id = self.data["settings"]["deviceId"]
            if target_acct is None:
                self.data.setdefault("banks", []).append(
                    {
                        "id": generate_id("bank"),
                        "accountType": default_type,
                        "name": default_name,
                        "last4": "",
                        "anchorBalance": target_val,
                        "anchorDate": "",
                        "address": "",
                        "phone": "",
                        "email": "",
                        "website": "",
                        "lastImportedAt": "",
                        "updatedAt": now,
                        "deviceId": dev_id,
                    }
                )
            else:
                cur_anchor = float(target_acct.get("anchorBalance", 0.0))
                target_acct["anchorBalance"] = round_money(cur_anchor + (target_val - cur_est))
                target_acct["updatedAt"] = now
                target_acct["deviceId"] = dev_id
            self.persist(f"Updated {title} ({lbl}) to {format_money(target_val, self._sym())}.")

        def edit_checking_balance() -> None:
            _edit_account_group_balance("Cash in Bank (Checking)", ("Checking",), "Checking", "Bank Checking")

        def edit_savings_cds_balance() -> None:
            _edit_account_group_balance("Savings & CDs", ("Savings", "CD"), "Savings", "Savings Account")

        def edit_brokerage_cash() -> None:
            _edit_account_group_balance("Brokerage Cash", ("Brokerage", "Brokerage Cash"), "Brokerage Cash", "Brokerage Cash")

        def edit_ira_cash() -> None:
            _edit_account_group_balance("IRA Cash", ("IRA",), "IRA", "IRA Cash")

        def edit_cc_debt_balance() -> None:
            cards = sorted(
                [c for c in self.data.get("creditCards", []) if not c.get("deletedAt")],
                key=lambda c: format_card_label(c).lower(),
            )
            if not cards:
                self.open_credit_card_dialog(parent=win)
                return
            card = self._prompt_pick_account("card", cards, parent=win)
            if not card:
                return
            cc_sum = compute_credit_card_summary(self.data)
            crow = next((r for r in cc_sum["rows"] if r["card"]["id"] == card["id"]), None)
            cur_debt = float(crow["currentBalance"]) if crow else float(card.get("carryoverBalance", 0.0))
            new_val = self._ask_float(
                "Edit Credit Card Balance",
                f"Enter current balance / debt for '{format_card_label(card)}' ({self._sym().strip()}, 0.00 allowed):",
                initial=max(0.0, cur_debt),
                min_val=0.0,
                parent=win,
            )
            if new_val is None:
                return
            target_val = round_money(new_val)
            cur_carry = float(card.get("carryoverBalance", 0.0))
            card["carryoverBalance"] = round_money(max(0.0, cur_carry + (target_val - cur_debt)))
            card["updatedAt"] = now_ms()
            self.persist(f"Updated {format_card_label(card)} balance to {format_money(target_val, self._sym())}.")

        def edit_brokerage_stocks() -> None:
            acct_bal = compute_account_balances(self.data)
            stk_rows = acct_bal.get("brokerageStocksRows", [])
            if stk_rows:
                _edit_account_group_balance(
                    "Brokerage Stocks (Approx.)",
                    ("Brokerage Stocks (Approx.)",),
                    "Brokerage Stocks (Approx.)",
                    "Brokerage Stocks",
                )
                return
            cur_val = float(self.data.get("settings", {}).get("brokerageStocksApprox", 0.0))
            new_val = self._ask_float(
                "Edit Brokerage Stocks (Approx.)",
                f"Approximate total Brokerage Stocks value ({self._sym().strip()}, 0.00 allowed):",
                initial=max(0.0, cur_val),
                min_val=0.0,
                parent=win,
            )
            if new_val is None:
                return
            self.data.setdefault("settings", {})["brokerageStocksApprox"] = round_money(new_val)
            self.data["settings"]["updatedAt"] = now_ms()
            self.persist(f"Updated Brokerage Stocks (Approx.) to {format_money(new_val, self._sym())}.")

        def edit_ira_stocks() -> None:
            cur_val = float(self.data.get("settings", {}).get("iraStocksApprox", 0.0))
            new_val = self._ask_float(
                "Edit IRA Stocks (Approx.)",
                f"Approximate total IRA Stocks value ($, 0.00 allowed):",
                initial=max(0.0, cur_val),
                min_val=0.0,
                parent=win,
            )
            if new_val is None:
                return
            self.data.setdefault("settings", {})["iraStocksApprox"] = round_money(new_val)
            self.data["settings"]["updatedAt"] = now_ms()
            self.persist(f"Updated IRA Stocks (Approx.) to {format_money(new_val, '$')}.")

        def edit_roth_ira_cash() -> None:
            _edit_account_group_balance(
                "Roth IRA Cash",
                ("Roth IRA",),
                default_name="Roth IRA Cash",
                default_type="Roth IRA",
            )

        def edit_roth_ira_stocks() -> None:
            cur_val = float(self.data.get("settings", {}).get("rothIraStocksApprox", 0.0))
            new_val = self._ask_float(
                "Edit Roth IRA Stocks (Approx.)",
                "Approximate total Roth IRA Stocks value ($, 0.00 allowed):",
                initial=max(0.0, cur_val),
                min_val=0.0,
                parent=win,
            )
            if new_val is None:
                return
            self.data.setdefault("settings", {})["rothIraStocksApprox"] = round_money(new_val)
            self.data["settings"]["updatedAt"] = now_ms()
            self.persist(f"Updated Roth IRA Stocks (Approx.) to {format_money(new_val, '$')}.")

        # Row 0 (4 Banking/Credit cards): CASH IN HAND | CASH IN BANK | SAVINGS & CDs | CC DEBT
        # Row 1 (6 Investment cards): BROKERAGE CASH | BROKERAGE STOCKS | IRA CASH | IRA STOCKS | ROTH IRA CASH | ROTH IRA STOCKS
        kpi_row0 = tk.Frame(body, bg=SURFACE)
        kpi_row0.pack(fill="x", pady=(0, 6))
        for i in range(4):
            kpi_row0.columnconfigure(i, weight=1, uniform="ov_kpi0")

        kpi_row1 = tk.Frame(body, bg=SURFACE)
        kpi_row1.pack(fill="x", pady=(0, 8))
        for i in range(6):
            kpi_row1.columnconfigure(i, weight=1, uniform="ov_kpi1")

        kpi_labels: dict[str, tuple[tk.Label, tk.Label]] = {}
        row0_specs: list[tuple[int, str, str, str, str, Any]] = [
            (0, "cash_hand", "CASH IN HAND", ACCENT, ACCENT, edit_cash_in_hand),
            (1, "cash", "CASH IN BANK (CHECKING)", ACCENT, ACCENT, edit_checking_balance),
            (2, "cds", "SAVINGS & CDs", CTRL_BORDER, FG, edit_savings_cds_balance),
            (3, "cc_debt", "CC DEBT (CYCLE / TOTAL)", CTRL_BORDER, WARN, edit_cc_debt_balance),
        ]
        row1_specs: list[tuple[int, str, str, str, str, Any]] = [
            (0, "brokerage", "BROKERAGE CASH", CTRL_BORDER, BORDER, edit_brokerage_cash),
            (1, "brokerage_stocks", "BROKERAGE STOCKS", CTRL_BORDER, BORDER, edit_brokerage_stocks),
            (2, "ira", "IRA CASH", CTRL_BORDER, BORDER, edit_ira_cash),
            (3, "ira_stocks", "IRA STOCKS", CTRL_BORDER, BORDER, edit_ira_stocks),
            (4, "roth_ira", "ROTH IRA CASH", CTRL_BORDER, BORDER, edit_roth_ira_cash),
            (5, "roth_ira_stocks", "ROTH IRA STOCKS", CTRL_BORDER, BORDER, edit_roth_ira_stocks),
        ]

        def _build_kpi_card(
            parent_grid: tk.Frame, c_idx: int, key: str, title: str, b_col: str, val_col: str, edit_fn: Any, compact: bool = False
        ) -> None:
            card_wrap = self._card(parent_grid, bg=BG, border_color=b_col, parent_bg=SURFACE)
            card_wrap.grid(row=0, column=c_idx, sticky="nsew", padx=(0 if c_idx == 0 else 6, 0))
            card = card_wrap.body
            hdr_r = tk.Frame(card, bg=BG)
            hdr_r.pack(fill="x", padx=5, pady=(2, 1))
            tk.Label(hdr_r, text=title, bg=BG, fg=MUTED, font=self._font(-3 if compact else -2, bold=True)).pack(side="left")
            if callable(edit_fn):
                e_lbl = tk.Label(
                    hdr_r, text="[Edit]", bg=BG, fg=BORDER, font=self._font(-3 if compact else -2, bold=True), cursor="hand2"
                )
                e_lbl.pack(side="right")
                e_lbl.bind("<Button-1>", lambda _e, fn=edit_fn: fn())
            val_lbl = tk.Label(card, text="$0.00", bg=BG, fg=val_col, font=self._font(2 if compact else 5, bold=True), cursor="hand2")
            val_lbl.pack(anchor="w", padx=5)
            if callable(edit_fn):
                val_lbl.bind("<Button-1>", lambda _e, fn=edit_fn: fn())
            sub_lbl = tk.Label(
                card, text="", bg=BG, fg=MUTED, font=self._font(-3 if compact else -2), anchor="w", justify="left", wraplength=175 if compact else 255
            )
            sub_lbl.pack(anchor="w", padx=5, pady=(1, 2))
            kpi_labels[key] = (val_lbl, sub_lbl)

        for c_idx, key, title, b_col, val_col, edit_fn in row0_specs:
            _build_kpi_card(kpi_row0, c_idx, key, title, b_col, val_col, edit_fn, compact=False)
        for c_idx, key, title, b_col, val_col, edit_fn in row1_specs:
            _build_kpi_card(kpi_row1, c_idx, key, title, b_col, val_col, edit_fn, compact=True)

        self.kpi_labels = kpi_labels
        self._edit_cash_in_hand = edit_cash_in_hand
        self._edit_checking_balance = edit_checking_balance
        self._edit_savings_cds_balance = edit_savings_cds_balance
        self._edit_cc_debt_balance = edit_cc_debt_balance
        self._edit_brokerage_cash = edit_brokerage_cash
        self._edit_brokerage_stocks = edit_brokerage_stocks
        self._edit_ira_cash = edit_ira_cash
        self._edit_ira_stocks = edit_ira_stocks
        self._edit_roth_ira_cash = edit_roth_ira_cash
        self._edit_roth_ira_stocks = edit_roth_ira_stocks

        # Net Worth Banner (Liquid + Investments + Other Assets - CC Debt - Other Liabilities)
        def open_other_assets_liabilities_dialog() -> None:
            dlg, d_out = self._create_themed_dialog("Net Worth — Other Assets & Liabilities", 800, 520, modal=True)
            db = tk.Frame(d_out, bg=SURFACE)
            db.pack(fill="both", expand=True, padx=14, pady=12)

            tk.Label(
                db,
                text="Add non-bank Assets (vehicles, real estate, valuables) or Other Debts (loans, mortgages) included in Net Worth.",
                bg=SURFACE,
                fg=MUTED,
                font=self._font(-1),
                anchor="w",
            ).pack(fill="x", pady=(0, 8))

            cols = ("kind", "name", "value", "note")
            nw_tree = ttk.Treeview(db, columns=cols, show="headings", height=11)
            nw_tree.heading("kind", text="Type")
            nw_tree.heading("name", text="Description")
            nw_tree.heading("value", text="Value ($ / €)")
            nw_tree.heading("note", text="Notes")
            nw_tree.column("kind", width=95, anchor="w")
            nw_tree.column("name", width=240, anchor="w")
            nw_tree.column("value", width=185, anchor="e")
            nw_tree.column("note", width=170, anchor="w")
            nw_tree.pack(fill="both", expand=True, pady=(0, 8))

            nw_tot_lbl = tk.Label(db, text="", bg=SURFACE, fg=ACCENT, font=self._font(0, bold=True), anchor="w")
            nw_tot_lbl.pack(fill="x", pady=(0, 8))

            def refresh_nw_tree() -> None:
                nw_tree.delete(*nw_tree.get_children())
                fx_now = get_eur_to_usd_rate(self.data)
                s = self.data["settings"]
                a_list = [a for a in (s.get("otherAssets") or []) if not a.get("deletedAt")]
                l_list = [l for l in (s.get("otherLiabilities") or []) if not l.get("deletedAt")]
                for a in a_list:
                    cur = str(a.get("currency") or "USD")
                    val = float(a.get("value", 0.0) or 0.0)
                    nw_tree.insert("", "end", iid=f"asset::{a['id']}", values=("Asset (+)", a.get("name", ""), format_dual_eur_usd(val, cur, fx_now), a.get("note", "")))
                for l in l_list:
                    cur = str(l.get("currency") or "USD")
                    val = float(l.get("value", 0.0) or 0.0)
                    nw_tree.insert("", "end", iid=f"liab::{l['id']}", values=("Debt (−)", l.get("name", ""), f"-{format_dual_eur_usd(val, cur, fx_now)}", l.get("note", "")))
                nw_now = compute_net_worth(self.data)
                nw_tot_lbl.config(
                    text=(
                        f"Other Assets: {format_dual_eur_usd(nw_now['otherAssetsUsd'], 'USD', fx_now)}   ·   "
                        f"Other Debts: {format_dual_eur_usd(nw_now['otherLiabilitiesUsd'], 'USD', fx_now)}   ·   "
                        f"Total Net Worth: {format_dual_eur_usd(nw_now['netWorthUsd'], 'USD', fx_now)}"
                    )
                )

            def add_or_edit_item(default_kind: str = "asset", edit_iid: str = "") -> None:
                s = self.data["settings"]
                s.setdefault("otherAssets", [])
                s.setdefault("otherLiabilities", [])
                existing_obj: dict[str, Any] | None = None
                kind_key = default_kind
                if edit_iid:
                    kind_key, oid = edit_iid.split("::", 1)
                    src_list = s["otherAssets"] if kind_key == "asset" else s["otherLiabilities"]
                    existing_obj = next((x for x in src_list if x.get("id") == oid), None)

                ed, e_out = self._create_themed_dialog(
                    "Edit Item" if existing_obj else ("Add Other Asset" if kind_key == "asset" else "Add Other Liability / Debt"),
                    480,
                    310,
                    modal=True,
                )
                eb = tk.Frame(e_out, bg=SURFACE)
                eb.pack(fill="both", expand=True, padx=14, pady=12)

                tk.Label(eb, text="TYPE:", bg=SURFACE, fg=FG, font=self._font(-1, bold=True)).grid(row=0, column=0, sticky="w", pady=4)
                k_var = tk.StringVar(value="Asset (+)" if kind_key == "asset" else "Liability / Debt (−)")
                self._dropdown(eb, k_var, ["Asset (+)", "Liability / Debt (−)"], width=26).grid(
                    row=0, column=1, sticky="ew", padx=(8, 0), pady=4
                )

                tk.Label(eb, text="NAME:", bg=SURFACE, fg=FG, font=self._font(-1, bold=True)).grid(row=1, column=0, sticky="w", pady=4)
                n_var = tk.StringVar(value=str(existing_obj.get("name", "")) if existing_obj else "")
                self._entry(eb, n_var, width=30).grid(row=1, column=1, sticky="ew", padx=(8, 0), pady=4)

                tk.Label(eb, text="VALUE:", bg=SURFACE, fg=FG, font=self._font(-1, bold=True)).grid(row=2, column=0, sticky="w", pady=4)
                v_row = tk.Frame(eb, bg=SURFACE)
                v_row.grid(row=2, column=1, sticky="ew", padx=(8, 0), pady=4)
                v_var = tk.StringVar(value=f"{float(existing_obj.get('value', 0.0)):.2f}" if existing_obj else "")
                self._entry(v_row, v_var, width=16).pack(side="left", fill="x", expand=True)
                c_var = tk.StringVar(value="EUR (€)" if (existing_obj and existing_obj.get("currency") == "EUR") else "USD ($)")
                self._dropdown(v_row, c_var, ["USD ($)", "EUR (€)"], width=10).pack(side="left", padx=(6, 0))

                tk.Label(eb, text="NOTE:", bg=SURFACE, fg=FG, font=self._font(-1, bold=True)).grid(row=3, column=0, sticky="w", pady=4)
                nt_var = tk.StringVar(value=str(existing_obj.get("note", "")) if existing_obj else "")
                self._entry(eb, nt_var, width=30).grid(row=3, column=1, sticky="ew", padx=(8, 0), pady=4)
                eb.columnconfigure(1, weight=1)

                def save_item() -> None:
                    nm = n_var.get().strip()
                    if not nm:
                        self._error("Missing Name", "Please enter a name (e.g. Roth IRA or Vehicle).", parent=ed)
                        return
                    try:
                        val = round_money(max(0.0, float(v_var.get().strip().replace(",", "").replace("$", "").replace("€", "") or "0")))
                    except ValueError:
                        self._error("Invalid Value", "Please enter a valid number.", parent=ed)
                        return
                    cur = "EUR" if "EUR" in c_var.get() else "USD"
                    new_kind = "asset" if "Asset" in k_var.get() else "liab"
                    note = nt_var.get().strip()
                    now = now_ms()
                    if existing_obj is not None:
                        if new_kind != kind_key:
                            old_list = s["otherAssets"] if kind_key == "asset" else s["otherLiabilities"]
                            new_list = s["otherAssets"] if new_kind == "asset" else s["otherLiabilities"]
                            if existing_obj in old_list:
                                old_list.remove(existing_obj)
                            new_list.append(existing_obj)
                        existing_obj["name"] = nm
                        existing_obj["value"] = val
                        existing_obj["currency"] = cur
                        existing_obj["note"] = note
                        existing_obj["updatedAt"] = now
                    else:
                        target_list = s["otherAssets"] if new_kind == "asset" else s["otherLiabilities"]
                        target_list.append(
                            {"id": generate_id("nw"), "name": nm, "value": val, "currency": cur, "note": note, "updatedAt": now}
                        )
                    self.persist(f"Saved Net Worth item: {nm}")
                    ed.destroy()
                    refresh_nw_tree()

                bf = tk.Frame(eb, bg=SURFACE)
                bf.grid(row=4, column=0, columnspan=2, sticky="e", pady=(14, 0))
                self._btn(bf, "Save", save_item, primary=True, small=True).pack(side="left", padx=(0, 6))
                self._btn(bf, "Cancel", ed.destroy, small=True).pack(side="left")

            def edit_selected() -> None:
                sel = nw_tree.selection()
                if not sel:
                    self._info("Select Item", "Select an item to edit.", parent=dlg)
                    return
                add_or_edit_item(edit_iid=sel[0])

            def delete_selected() -> None:
                sel = nw_tree.selection()
                if not sel:
                    self._info("Select Item", "Select an item to delete.", parent=dlg)
                    return
                kind_key, oid = sel[0].split("::", 1)
                s = self.data["settings"]
                src_list = s.get("otherAssets" if kind_key == "asset" else "otherLiabilities") or []
                obj = next((x for x in src_list if x.get("id") == oid), None)
                if obj and self._ask_yesno("Delete Item", f"Delete '{obj.get('name', '')}' from Net Worth?", parent=dlg):
                    obj["deletedAt"] = now_ms()
                    self.persist(f"Deleted Net Worth item: {obj.get('name', '')}")
                    refresh_nw_tree()

            nw_tree.bind("<Double-1>", lambda _e: edit_selected())
            brow = tk.Frame(db, bg=SURFACE)
            brow.pack(fill="x")
            self._btn(brow, "+ Add Asset", lambda: add_or_edit_item("asset"), primary=True, small=True).pack(side="left", padx=(0, 6))
            self._btn(brow, "+ Add Debt", lambda: add_or_edit_item("liab"), small=True).pack(side="left", padx=(0, 6))
            self._btn(brow, "Edit", edit_selected, small=True).pack(side="left", padx=(0, 6))
            self._btn(brow, "Delete", delete_selected, danger=True, small=True).pack(side="left")
            self._btn(brow, "Close", dlg.destroy, small=True).pack(side="right")
            refresh_nw_tree()

        nw_wrap = self._card(body, bg=BG, border_color=ACCENT, parent_bg=SURFACE)
        nw_wrap.pack(fill="x", pady=(0, 8))
        nw_strip = nw_wrap.body
        nw_left = tk.Frame(nw_strip, bg=BG)
        nw_left.pack(side="left", fill="x", expand=True, padx=6, pady=2)
        nw_main_lbl = tk.Label(nw_left, text="NET WORTH: $0.00 (€0.00)", bg=BG, fg=ACCENT, font=self._font(1, bold=True), anchor="w")
        nw_main_lbl.pack(fill="x")
        nw_sub_lbl = tk.Label(nw_left, text="", bg=BG, fg=MUTED, font=self._font(-2), anchor="w")
        nw_sub_lbl.pack(fill="x", pady=(1, 0))
        self._btn(nw_strip, "Other Assets / Debts...", open_other_assets_liabilities_dialog, small=True).pack(side="right", padx=(6, 4))

        # Cash-Flow, Projections & Interim Strip
        strip_wrap = self._card(body, bg=BG, border_color=CTRL_BORDER, parent_bg=SURFACE)
        strip_wrap.pack(fill="x", pady=(0, 10))
        strip = strip_wrap.body
        strip_left = tk.Frame(strip, bg=BG)
        strip_left.pack(side="left", fill="x", expand=True, padx=6, pady=2)
        cashflow_lbl = tk.Label(strip_left, text="", bg=BG, fg=FG, font=self._font(-2, bold=True), anchor="w")
        cashflow_lbl.pack(fill="x")
        proj_lbl = tk.Label(strip_left, text="", bg=BG, fg=MUTED, font=self._font(-1), anchor="w")
        proj_lbl.pack(fill="x", pady=(2, 0))
        interim_btn = self._btn(strip, "View Interim Expenses (0)", self.open_interim_expenses_window, small=True)
        interim_btn.pack(side="right", padx=(6, 4))

        # Upcoming Deposits & Expenses
        up_wrap = self._card(body, bg=BG, border_color=CTRL_BORDER, parent_bg=SURFACE)
        up_wrap.pack(fill="both", expand=True, pady=(0, 8))
        uc = up_wrap.body
        uh = tk.Frame(uc, bg=BG)
        uh.pack(fill="x", padx=6, pady=(2, 6))
        tk.Label(
            uh, text="Upcoming Deposits & Expenses (Next 35 Days)", bg=BG, fg=BORDER, font=self._font(1, bold=True)
        ).pack(side="left")
        self._btn(uh, "Fixed Expenses...", self.open_view_budgets_dialog, small=True).pack(side="right")
        self._btn(uh, "Fixed Income...", self.open_view_income_dialog, small=True).pack(side="right", padx=(0, 6))

        ucols = ("due", "name", "kind", "amount")
        u_box = tk.Frame(uc, bg=BG)
        u_box.pack(fill="both", expand=True, padx=6, pady=(0, 6))
        tree = ttk.Treeview(u_box, columns=ucols, show="headings", selectmode="browse")
        self.upcoming_tree = tree
        for cid, lbl, w in [
            ("due", "Date", 140),
            ("name", "Upcoming Deposit / Expense / CC Closing", 385),
            ("kind", "Type", 165),
            ("amount", "Amount ($ / €)", 195),
        ]:
            tree.heading(cid, text=lbl)
            tree.column(cid, width=w, anchor="e" if cid == "amount" else "w")
        vsb = ttk.Scrollbar(u_box, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=vsb.set)
        tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")

        up_footer = tk.Label(uc, text="", bg=BG, fg=MUTED, font=self._font(-1), anchor="w")
        up_footer.pack(fill="x", padx=6, pady=(0, 2))

        def edit_fx_rate() -> None:
            cur_rate = get_eur_to_usd_rate(self.data)
            new_r = self._ask_float(
                "Edit Offline Exchange Rate (EUR → USD)",
                "Enter USD value of 1 Euro (e.g. 1.08 means €1.00 = $1.08).\n100% offline — no internet calls:",
                initial=cur_rate,
                min_val=0.05,
                parent=win,
            )
            if new_r is None:
                return
            self.data.setdefault("settings", {})["fxEurToUsd"] = round(float(new_r), 4)
            self.data["settings"]["updatedAt"] = now_ms()
            self.persist(f"Updated offline FX rate: €1.00 = ${float(new_r):.4f}.")

        foot = tk.Frame(body, bg=SURFACE)
        foot.pack(fill="x")
        sample_btn = self._btn(foot, "Load Sample Household", self.load_sample_data, small=True)
        self._btn(foot, "All Transactions...", self.open_all_transactions_window, small=True).pack(side="left", padx=(0, 8))
        fx_btn = self._btn(foot, f"FX: €1 = ${get_eur_to_usd_rate(self.data):.2f} [Edit]", edit_fx_rate, small=True)
        fx_btn.pack(side="left", padx=(0, 8))
        self._btn(foot, "Close", win.destroy, small=True).pack(side="right")

        def refresh_overview() -> None:
            mk = today_iso()[:7]
            sym = self._sym()
            vault_cur = currency_code_from_symbol(sym)
            fx = get_eur_to_usd_rate(self.data)
            fx_btn.set_text(f"FX: €1 = ${fx:.2f} [Edit]")
            summary = compute_cash_flow_summary(self.data, mk)
            acct_bal = compute_account_balances(self.data)
            cc_sum = compute_credit_card_summary(self.data)
            fc_sum = compute_fixed_costs_summary(self.data)
            active_txs = [t for t in self.data["transactions"] if not t.get("deletedAt")]

            if not active_txs and not self.data.get("banks") and not self.data.get("creditCards"):
                if not sample_btn.winfo_ismapped():
                    sample_btn.pack(side="left")
            else:
                sample_btn.pack_forget()

            def _dual_card_sub(rows_list: list[dict[str, Any]], empty_msg: str, extra_prefix: str = "") -> str:
                lines: list[str] = []
                if extra_prefix:
                    lines.append(extra_prefix)
                if rows_list:
                    for r in rows_list[:3]:
                        rcur = r.get("currency", "USD")
                        lines.append(f"{r['label']}: {format_dual_eur_usd(r['estimatedBalance'], rcur, fx)}")
                    if len(rows_list) > 3:
                        lines.append(f"+{len(rows_list) - 3} more acct(s)")
                elif not extra_prefix:
                    lines.append(empty_msg)
                return "\n".join(lines)

            # 1. Cash in Hand (vault currency primary — € in EUR vaults, $ in USD vaults — plus the other currency)
            hand_rows = acct_bal.get("cashInHandRows", [])
            hand_eur = acct_bal.get("cashInHandEur", 0.0)
            hand_usd = acct_bal.get("cashInHandUsd", 0.0)
            hand_v, hand_sub = kpi_labels["cash_hand"]
            if vault_cur == "EUR":
                hand_v.config(text=format_money(hand_eur, "€"), fg=DANGER if hand_eur < 0 else ACCENT)
                hand_sec = f"USD: {format_money(hand_usd, '$')}"
            else:
                hand_v.config(text=format_money(hand_usd, "$"), fg=DANGER if hand_usd < 0 else ACCENT)
                hand_sec = f"EUR: {format_money(hand_eur, '€')}"
            hand_sub.config(
                text=_dual_card_sub(
                    hand_rows,
                    f"{hand_sec} · Click [Edit] to set",
                    extra_prefix=hand_sec,
                )
            )

            # 2. Cash in Bank (Checking ONLY — USD primary + EUR equivalent)
            chk_rows = [r for r in acct_bal["rows"] if r["accountType"] == "Checking"]
            chk_usd = acct_bal.get("checkingUsd", acct_bal.get("checkingTotal", 0.0))
            chk_eur = acct_bal.get("checkingEur", convert_currency(chk_usd, "USD", "EUR", fx))
            cash_v, cash_sub = kpi_labels["cash"]
            cash_v.config(text=format_money(chk_usd, "$"), fg=DANGER if chk_usd < 0 else ACCENT)
            cash_sub.config(
                text=_dual_card_sub(
                    chk_rows,
                    f"EUR: {format_money(chk_eur, '€')} · No Checking acct yet",
                    extra_prefix=f"EUR: {format_money(chk_eur, '€')}",
                )
            )

            # 3. Savings & CDs (USD primary + EUR equivalent)
            sav_cd_rows = [r for r in acct_bal["rows"] if r["accountType"] in ("Savings", "CD")]
            sav_cd_usd = round_money(acct_bal.get("savingsUsd", 0.0) + acct_bal.get("cdUsd", 0.0))
            sav_cd_eur = round_money(acct_bal.get("savingsEur", 0.0) + acct_bal.get("cdEur", 0.0))
            cd_v, cd_sub = kpi_labels["cds"]
            cd_v.config(text=format_money(sav_cd_usd, "$"))
            cd_sub.config(
                text=_dual_card_sub(
                    sav_cd_rows,
                    f"EUR: {format_money(sav_cd_eur, '€')} · No Savings/CDs yet",
                    extra_prefix=f"EUR: {format_money(sav_cd_eur, '€')}",
                )
            )

            # 4. Brokerage Cash (USD primary + EUR equivalent — available for Brokerage Debit)
            brok_rows = acct_bal.get("brokerageCashRows", [])
            brok_v, brok_sub = kpi_labels["brokerage"]
            brok_usd = acct_bal.get("cashInBrokerageUsd", acct_bal["brokerageTotal"])
            brok_eur = acct_bal.get("cashInBrokerageEur", convert_currency(brok_usd, "USD", "EUR", fx))
            brok_v.config(text=format_money(brok_usd, "$"), fg=DANGER if brok_usd < 0 else BORDER)
            brok_sub.config(
                text=_dual_card_sub(
                    brok_rows,
                    f"EUR: {format_money(brok_eur, '€')} · No Brokerage acct yet",
                    extra_prefix=f"EUR: {format_money(brok_eur, '€')}",
                )
            )

            # 5. Brokerage Stocks (Approx. — USD primary + EUR equivalent)
            brok_stk_rows = acct_bal.get("brokerageStocksRows", [])
            bstk_usd = (
                round_money(sum(r["estimatedUsd"] for r in brok_stk_rows))
                if brok_stk_rows
                else round_money(float(self.data.get("settings", {}).get("brokerageStocksApprox", 0.0)))
            )
            bstk_eur = convert_currency(bstk_usd, "USD", "EUR", fx)
            bstk_v, bstk_sub = kpi_labels["brokerage_stocks"]
            bstk_v.config(text=format_money(bstk_usd, "$"))
            bstk_sub.config(
                text=_dual_card_sub(
                    brok_stk_rows,
                    f"EUR: {format_money(bstk_eur, '€')} · Click [Edit] to update",
                    extra_prefix=f"EUR: {format_money(bstk_eur, '€')}",
                )
            )

            # 6. IRA Cash (USD primary + EUR equivalent)
            ira_rows = acct_bal.get("iraCashRows", [])
            ira_v, ira_sub = kpi_labels["ira"]
            ira_usd = acct_bal.get("iraUsd", acct_bal["iraTotal"])
            ira_eur = acct_bal.get("iraEur", convert_currency(ira_usd, "USD", "EUR", fx))
            ira_v.config(text=format_money(ira_usd, "$"), fg=DANGER if ira_usd < 0 else BORDER)
            ira_sub.config(
                text=_dual_card_sub(
                    ira_rows,
                    f"EUR: {format_money(ira_eur, '€')} · No IRA acct yet",
                    extra_prefix=f"EUR: {format_money(ira_eur, '€')}",
                )
            )

            # 7. IRA Stocks (Approx. — USD primary + EUR equivalent)
            istk_usd = round_money(float(self.data.get("settings", {}).get("iraStocksApprox", 0.0)))
            istk_eur = convert_currency(istk_usd, "USD", "EUR", fx)
            istk_v, istk_sub = kpi_labels["ira_stocks"]
            istk_v.config(text=format_money(istk_usd, "$"))
            istk_sub.config(text=f"EUR: {format_money(istk_eur, '€')}\nApprox. value · [Edit]")

            # 7b. Roth IRA Cash (USD primary + EUR equivalent)
            roth_rows = acct_bal.get("rothIraCashRows", [])
            roth_v, roth_sub = kpi_labels["roth_ira"]
            roth_usd = acct_bal.get("rothIraUsd", acct_bal.get("rothIraTotal", 0.0))
            roth_eur = acct_bal.get("rothIraEur", convert_currency(roth_usd, "USD", "EUR", fx))
            roth_v.config(text=format_money(roth_usd, "$"), fg=DANGER if roth_usd < 0 else BORDER)
            roth_sub.config(
                text=_dual_card_sub(
                    roth_rows,
                    f"EUR: {format_money(roth_eur, '€')} · Click [Edit]",
                    extra_prefix=f"EUR: {format_money(roth_eur, '€')}",
                )
            )

            # 7c. Roth IRA Stocks (Approx. — USD primary + EUR equivalent)
            rstk_usd = round_money(float(self.data.get("settings", {}).get("rothIraStocksApprox", 0.0)))
            rstk_eur = convert_currency(rstk_usd, "USD", "EUR", fx)
            rstk_v, rstk_sub = kpi_labels["roth_ira_stocks"]
            rstk_v.config(text=format_money(rstk_usd, "$"))
            rstk_sub.config(text=f"EUR: {format_money(rstk_eur, '€')}\nApprox. value · [Edit]")

            # 8. CC Debt (USD primary + EUR equivalent)
            cc_debt_usd = cc_sum["totalDebt"]
            cc_debt_eur = convert_currency(cc_debt_usd, "USD", "EUR", fx)
            cc_v, cc_sub = kpi_labels["cc_debt"]
            cc_v.config(text=format_money(cc_debt_usd, "$"), fg=WARN if cc_debt_usd > 0 else ACCENT)
            if cc_sum["rows"]:
                next_close = min(r["cycleEnd"] for r in cc_sum["rows"])
                cc_sub.config(
                    text=(
                        f"EUR: {format_money(cc_debt_eur, '€')}\n"
                        f"Cycle: {format_dual_eur_usd(cc_sum['totalCycleCharges'], 'USD', fx)} · Close: {next_close}"
                    )
                )
            else:
                cc_sub.config(text=f"EUR: {format_money(cc_debt_eur, '€')}\nNo Credit Cards added yet")

            nw = compute_net_worth(self.data)
            nw_main_lbl.config(
                text=f"NET WORTH: {format_dual_eur_usd(nw['netWorthUsd'], 'USD', fx)}",
                fg=ACCENT if nw["netWorthUsd"] >= 0 else DANGER,
            )
            oa_part = f" + Other Assets {format_dual_eur_usd(nw['otherAssetsUsd'], 'USD', fx)}" if nw["otherAssetsUsd"] > 0 else ""
            ol_part = f" + Other Debts {format_dual_eur_usd(nw['otherLiabilitiesUsd'], 'USD', fx)}" if nw["otherLiabilitiesUsd"] > 0 else ""
            nw_sub_lbl.config(
                text=(
                    f"Total Assets: {format_dual_eur_usd(nw['totalAssetsUsd'], 'USD', fx)} "
                    f"(Cash & Bank {format_dual_eur_usd(nw['liquidAssetsUsd'], 'USD', fx)} "
                    f"+ Stocks {format_dual_eur_usd(nw['investmentAssetsUsd'], 'USD', fx)}{oa_part})   −   "
                    f"Liabilities: {format_dual_eur_usd(nw['totalLiabilitiesUsd'], 'USD', fx)} "
                    f"(CC Debt {format_dual_eur_usd(nw['ccDebtUsd'], 'USD', fx)}{ol_part})"
                )
            )

            interims = [t for t in active_txs if t.get("verificationStatus") == "interim"]
            m_safe = summary["monthlySafeToSpend"]
            rem_fi = summary.get("remainingFixedIncome", 0.0)
            fi_part = f" + Pending Fixed Inc: {format_dual_eur_usd(rem_fi, 'USD', fx)}" if rem_fi > 0 else ""
            cashflow_lbl.config(
                text=(
                    f"LEFT TO SPEND THIS MONTH: {format_dual_eur_usd(m_safe, 'USD', fx)}   ·   "
                    f"Received: {format_dual_eur_usd(summary['income'], 'USD', fx)}{fi_part}   −   "
                    f"Spent: {format_dual_eur_usd(summary['expenses'], 'USD', fx)}   −   "
                    f"Unpaid Fixed: {format_dual_eur_usd(summary['unpaidFixedCosts'], 'USD', fx)}"
                ),
                fg=DANGER if m_safe < 0 else FG,
            )
            fi_mo = summary.get("fixedIncomeMonthly", 0.0)
            fc_mo = fc_sum["totalMonthlyFixed"]
            net_mo = summary.get("projectedNextMonthNet", round_money(fi_mo - fc_mo))
            one_time = summary.get("oneTimeIncome", 0.0)
            ot_part = f"   ·   One-Time Income: {format_dual_eur_usd(one_time, 'USD', fx)}" if one_time > 0 else ""
            sgn_net = "+" if net_mo >= 0 else "-"
            proj_lbl.config(
                text=(
                    f"Monthly Projection: Fixed Income {format_dual_eur_usd(fi_mo, 'USD', fx)}/mo  −  "
                    f"Fixed Expenses {format_dual_eur_usd(fc_mo, 'USD', fx)}/mo  =  "
                    f"Projected Net {sgn_net}{format_dual_eur_usd(abs(net_mo), 'USD', fx)}/mo{ot_part}"
                ),
                fg=ACCENT if net_mo >= 0 else WARN,
            )
            interim_btn.set_text(f"Interim ({len(interims)})")

            tree.delete(*tree.get_children())
            up_incomes = get_upcoming_fixed_incomes(self.data, horizon_days=35)
            up_expenses = get_upcoming_expenses(self.data, horizon_days=35)
            combined = sorted(
                up_incomes + up_expenses,
                key=lambda x: (x["dueDate"], 0 if x.get("isIncome") else 1, str(x["name"]).lower()),
            )
            tot_in_usd = 0.0
            tot_out_usd = 0.0
            for idx, item in enumerate(combined):
                days = int(item["daysUntil"])
                when = f"{item['dueDate']} (Today)" if days == 0 else f"{item['dueDate']} (+{days}d)"
                is_inc = bool(item.get("isIncome"))
                item_cur = str(item.get("currency") or "USD").strip().upper()
                dual_amt = format_dual_eur_usd(item["amount"], item_cur, fx)
                amt_txt = f"+{dual_amt}" if is_inc else f"-{dual_amt}"
                tree.insert("", "end", iid=f"up_{idx}", values=(when, item["name"], item["kind"], amt_txt))
                amt_usd = convert_currency(float(item["amount"]), item_cur, "USD", fx)
                if is_inc:
                    tot_in_usd = round_money(tot_in_usd + amt_usd)
                else:
                    tot_out_usd = round_money(tot_out_usd + amt_usd)
            up_footer.config(
                text=(
                    f"{len(combined)} upcoming item(s) in next 35 days  ·  "
                    f"Expected Fixed Deposits: +{format_dual_eur_usd(tot_in_usd, 'USD', fx)}  ·  "
                    f"Upcoming Expenses / CC Closing: -{format_dual_eur_usd(tot_out_usd, 'USD', fx)}"
                    if combined else "No due dates scheduled yet — add Fixed Income, Fixed Expenses, or CC Closing Dates."
                )
            )

        self._register_window_refresher(win, refresh_overview)
        refresh_overview()

    # ------------------------------------------------------------------
    # ACTION 1: BUDGET SHEET (Profit & Loss Style — Income Top, Itemized Expenses Below)
    # ------------------------------------------------------------------
    def open_budget_sheet_window(self) -> None:
        win, outer = self._create_themed_dialog(
            "Budget Sheet — Profit & Loss (Income / Revenues & Itemized Expenses)",
            1080,
            700,
            resizable=True,
            modal=False,
            singleton_key="budget_sheet_win",
        )
        if getattr(win, "_built", False):
            self.refresh_all()
            return
        setattr(win, "_built", True)

        body = tk.Frame(outer, bg=SURFACE)
        body.pack(fill="both", expand=True, padx=12, pady=10)

        state: dict[str, Any] = {
            "mode": "monthly",
            "month_key": today_iso()[:7],
        }
        show_zero_var = tk.BooleanVar(value=True)

        # Top Control Bar
        ctrl_card = self._card(body, bg=BG, border_color=CTRL_BORDER, parent_bg=SURFACE)
        ctrl_card.pack(fill="x", pady=(0, 8))
        ctrl = ctrl_card.body

        btn_mo: OvalButton
        btn_ytd: OvalButton
        btn_ann: OvalButton

        period_lbl = tk.Label(ctrl, text="", bg=BG, fg=BORDER, font=self._font(1, bold=True))

        def shift_month(delta: int) -> None:
            y, m = map(int, state["month_key"].split("-"))
            m += delta
            while m < 1:
                m += 12
                y -= 1
            while m > 12:
                m -= 12
                y += 1
            state["month_key"] = f"{y:04d}-{m:02d}"
            refresh_sheet()

        def set_mode(mode: str) -> None:
            state["mode"] = mode
            btn_mo.set_role("tab_active" if mode == "monthly" else "tab")
            btn_ytd.set_role("tab_active" if mode == "ytd" else "tab")
            btn_ann.set_role("tab_active" if mode == "annual" else "tab")
            refresh_sheet()

        btn_mo = self._btn(ctrl, "MONTHLY", lambda: set_mode("monthly"), role="tab_active", small=True)
        btn_ytd = self._btn(ctrl, "YTD", lambda: set_mode("ytd"), role="tab", small=True)
        btn_ann = self._btn(ctrl, "ANNUAL (12-MO)", lambda: set_mode("annual"), role="tab", small=True)
        btn_mo.pack(side="left", padx=(4, 4))
        btn_ytd.pack(side="left", padx=(0, 4))
        btn_ann.pack(side="left", padx=(0, 12))

        self._btn(ctrl, "◀", lambda: shift_month(-1), small=True).pack(side="left", padx=(0, 6))
        period_lbl.pack(side="left", padx=(0, 6))
        self._btn(ctrl, "▶", lambda: shift_month(1), small=True).pack(side="left", padx=(0, 12))

        excl_stocks_var = tk.BooleanVar(value=False)

        tk.Checkbutton(
            ctrl,
            text="Living Only (Excl. Stocks)",
            variable=excl_stocks_var,
            command=lambda: refresh_sheet(),
            bg=BG,
            fg=ACCENT,
            selectcolor=BG,
            activebackground=BG,
            activeforeground=FG,
            font=self._font(-1, bold=True),
        ).pack(side="left", padx=(0, 8))

        tk.Checkbutton(
            ctrl,
            text="Show $0",
            variable=show_zero_var,
            command=lambda: refresh_sheet(),
            bg=BG,
            fg=MUTED,
            selectcolor=BG,
            activebackground=BG,
            activeforeground=FG,
            font=self._font(-1),
        ).pack(side="left")

        def do_export_pnl() -> None:
            default_name = f"ClearBudget_PnL_{state['mode']}_{state['month_key']}.csv"
            out = filedialog.asksaveasfilename(
                parent=win,
                title="Export Budget Profit & Loss Sheet (CSV)",
                defaultextension=".csv",
                initialfile=default_name,
                filetypes=[("CSV Spreadsheet", "*.csv")],
            )
            if not out:
                return
            cnt = export_budget_pnl_csv(
                self.data,
                Path(out),
                period_mode=state["mode"],
                month_key=state["month_key"],
                include_zero_rows=bool(show_zero_var.get()),
            )
            self._info("Budget P&L Exported", f"Saved {cnt} P&L rows to:\n{out}", parent=win)

        self._btn(ctrl, "Export P&L (CSV)", do_export_pnl, small=True).pack(side="right", padx=(6, 4))

        # 3 Classic Budget P&L Summary Cards: Total Income, Total Expenses (vs Budget), Net Profit / (Loss)
        kpi_row = tk.Frame(body, bg=SURFACE)
        kpi_row.pack(fill="x", pady=(0, 8))
        for i in range(3):
            kpi_row.columnconfigure(i, weight=1, uniform="pnl_kpi")

        pnl_kpis: dict[str, tuple[tk.Label, tk.Label]] = {}
        for idx, (k, title, b_col, v_col) in enumerate([
            ("inc", "TOTAL INCOME / REVENUES", ACCENT, ACCENT),
            ("exp", "TOTAL EXPENSES (VS BUDGET)", CTRL_BORDER, WARN),
            ("net", "NET PROFIT / (LOSS)", BORDER, FG),
        ]):
            cw = self._card(kpi_row, bg=BG, border_color=b_col, parent_bg=SURFACE)
            cw.grid(row=0, column=idx, sticky="nsew", padx=(0 if idx == 0 else 8, 0))
            tk.Label(cw.body, text=title, bg=BG, fg=MUTED, font=self._font(-2, bold=True)).pack(anchor="w", padx=6, pady=(2, 1))
            vl = tk.Label(cw.body, text="$0.00", bg=BG, fg=v_col, font=self._font(6, bold=True))
            vl.pack(anchor="w", padx=6)
            sl = tk.Label(cw.body, text="", bg=BG, fg=MUTED, font=self._font(-2), anchor="w")
            sl.pack(anchor="w", padx=6, pady=(1, 2))
            pnl_kpis[k] = (vl, sl)

        # Budget Statement Table matching exact spreadsheet layout:
        # Category | Item | Projected | Actual | Over/Under
        sheet_wrap = self._card(body, bg=BG, border_color=CTRL_BORDER, parent_bg=SURFACE)
        sheet_wrap.pack(fill="both", expand=True, pady=(0, 8))
        s_box = tk.Frame(sheet_wrap.body, bg=BG)
        s_box.pack(fill="both", expand=True, padx=4, pady=4)

        cols = ("category", "item", "projected", "actual", "over_under")
        tree = ttk.Treeview(s_box, columns=cols, show="headings", selectmode="browse")
        self.budget_sheet_tree = tree
        for cid, lbl, w in [
            ("category", "Code / Group", 150),
            ("item", "Category / Item (Double-click to inspect/edit)", 385),
            ("projected", "Projected", 140),
            ("actual", "Actual", 140),
            ("over_under", "Over/Under", 155),
        ]:
            tree.heading(cid, text=lbl)
            tree.column(cid, width=w, anchor="e" if cid in ("projected", "actual", "over_under") else "w")

        tree.tag_configure("sec_hdr", foreground=BORDER, font=self._font(0, bold=True))
        tree.tag_configure("grp_hdr", foreground=FG, font=self._font(0, bold=True))
        tree.tag_configure("inc_tot", foreground=ACCENT, font=self._font(0, bold=True))
        tree.tag_configure("cat_sub", foreground=FG, font=self._font(-1, bold=True))
        tree.tag_configure("exp_tot", foreground=WARN, font=self._font(0, bold=True))
        tree.tag_configure("under_bud", foreground=ACCENT)
        tree.tag_configure("near_bud", foreground=WARN)
        tree.tag_configure("over_bud", foreground=DANGER, font=self._font(-1, bold=True))
        tree.tag_configure("net_pos", foreground=ACCENT, font=self._font(1, bold=True))
        tree.tag_configure("net_neg", foreground=DANGER, font=self._font(1, bold=True))

        vsb = ttk.Scrollbar(s_box, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=vsb.set)
        tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")

        row_meta: dict[str, dict[str, Any]] = {}

        def _fmt_signed(val: float, sym: str) -> str:
            if abs(val) < 0.005:
                return format_money(0.0, sym)
            return f"+{format_money(val, sym)}" if val > 0 else f"-{format_money(abs(val), sym)}"

        def refresh_sheet() -> None:
            prev_sel = tree.selection()
            tree.delete(*tree.get_children())
            row_meta.clear()
            sym = "$"
            fx = get_eur_to_usd_rate(self.data)
            excl_stk = bool(excl_stocks_var.get())
            pnl = compute_budget_pnl_sheet(
                self.data, period_mode=state["mode"], month_key=state["month_key"], exclude_stocks=excl_stk
            )
            living_tag = "  ·  Living Only" if excl_stk else ""
            period_lbl.config(text=f"USD $  ·  {pnl['periodLabel']}{living_tag}")
            show_z = bool(show_zero_var.get())

            # Update 3 Budget Statement KPI cards (USD primary + EUR equivalent)
            iv, isub = pnl_kpis["inc"]
            iv.config(text=format_dual_eur_usd(pnl["totalIncomeActual"], "USD", fx))
            isub.config(
                text=f"Projected: {format_money(pnl['totalIncomeBudgeted'], sym)}  ·  Over/Under: {_fmt_signed(pnl['totalIncomeVariance'], sym)}"
            )

            ev, esub = pnl_kpis["exp"]
            ev.config(
                text=format_dual_eur_usd(pnl["totalExpenseActual"], "USD", fx),
                fg=DANGER if pnl["totalExpenseVariance"] < 0 else WARN,
            )
            exp_pct = int(round((pnl["totalExpenseActual"] / pnl["totalExpenseBudgeted"]) * 100)) if pnl["totalExpenseBudgeted"] > 0 else 0
            esub.config(
                text=f"Projected: {format_money(pnl['totalExpenseBudgeted'], sym)} ({exp_pct}% used)  ·  Over/Under: {_fmt_signed(pnl['totalExpenseVariance'], sym)}"
            )

            nv, nsub = pnl_kpis["net"]
            net_act = pnl["netActual"]
            net_sgn = "+" if net_act >= 0 else "-"
            net_eur = convert_currency(abs(net_act), "USD", "EUR", fx)
            nv.config(
                text=f"{net_sgn}{format_money(abs(net_act), '$')} ({net_sgn}{format_money(net_eur, '€')})",
                fg=ACCENT if net_act >= 0 else DANGER,
            )
            nsub.config(
                text=f"Projected Net: {_fmt_signed(pnl['netBudgeted'], sym)}  ·  Savings Rate: {pnl['savingsRateActualPct']:.1f}%"
            )

            def _unique_iid(base: str) -> str:
                if not tree.exists(base):
                    return base
                n = 2
                while tree.exists(f"{base}__dup{n}"):
                    n += 1
                return f"{base}__dup{n}"

            # SECTION 1: 1000 INCOME / REVENUES
            tree.insert("", "end", iid="hdr_inc", values=("1000", "INCOME / REVENUES", "", "", ""), tags=("sec_hdr",))
            for idx, r in enumerate(pnl["incomeCategoryRows"]):
                iid = _unique_iid(f"inc::{idx}::{r['id']}")
                row_meta[iid] = r
                tag = ("under_bud",) if r["statusLevel"] == "under" else (("near_bud",) if r["statusLevel"] == "near" else ())
                code = r.get("accountCode", "")
                disp_item = f"{code}  {r['name']}" if code else r["name"]
                tree.insert(
                    "",
                    "end",
                    iid=iid,
                    values=(
                        "",
                        disp_item,
                        format_money(r["budgeted"], sym),
                        format_money(r["actual"], sym),
                        _fmt_signed(r["variance"], sym),
                    ),
                    tags=tag,
                )
            tree.insert(
                "",
                "end",
                iid="tot_inc",
                values=(
                    "",
                    "TOTAL INCOME / REVENUES",
                    format_money(pnl["totalIncomeBudgeted"], sym),
                    format_money(pnl["totalIncomeActual"], sym),
                    _fmt_signed(pnl["totalIncomeVariance"], sym),
                ),
                tags=("inc_tot",),
            )
            tree.insert("", "end", iid="sp_1", values=("", "", "", "", ""))

            # SECTION 2: 2000 FIXED / RECURRING MONTHLY EXPENSES
            tree.insert("", "end", iid="hdr_exp", values=("2000", "FIXED / RECURRING MONTHLY EXPENSES", "", "", ""), tags=("sec_hdr",))
            for r in pnl["fixedExpenseRows"]:
                if not show_z and r["budgeted"] == 0 and r["actual"] == 0:
                    continue
                iid = _unique_iid(f"fexp::{r['id']}")
                row_meta[iid] = r
                st_lvl = r["statusLevel"]
                tags = ("over_bud",) if st_lvl == "over" else (("near_bud",) if st_lvl == "near" else (("under_bud",) if st_lvl == "under" else ()))
                cnt_txt = f" ({r['txCount']})" if r.get("txCount", 0) > 1 else ""
                code = r.get("accountCode", "")
                disp_item = f"{code}  {r['name']}{cnt_txt}" if code else f"{r['name']}{cnt_txt}"
                tree.insert(
                    "",
                    "end",
                    iid=iid,
                    values=(
                        "",
                        disp_item,
                        format_money(r["budgeted"], sym),
                        format_money(r["actual"], sym),
                        _fmt_signed(r["variance"], sym),
                    ),
                    tags=tags,
                )
            tree.insert(
                "",
                "end",
                iid="sub_fx",
                values=(
                    "",
                    "Subtotal — Fixed/Recurring Expenses",
                    format_money(pnl["totalFixedExpenseBudgeted"], sym),
                    format_money(pnl["totalFixedExpenseActual"], sym),
                    _fmt_signed(pnl["totalFixedExpenseVariance"], sym),
                ),
                tags=("cat_sub",),
            )
            tree.insert("", "end", iid="sp_2", values=("", "", "", "", ""))

            # SECTION 3: 3000 REGULAR EXPENSES (3100 GENERAL, 3200 TAXES, 3300 INSURANCE, 3400 HOME, 3500 VEHICLE)
            tree.insert("", "end", iid="hdr_reg", values=("3000", "REGULAR EXPENSES", "", "", ""), tags=("sec_hdr",))
            for grp in pnl["regularExpenseGroups"]:
                g_key = grp["groupKey"]
                vis_rows = [r for r in grp["rows"] if show_z or r["budgeted"] != 0 or r["actual"] != 0]
                if not vis_rows and not show_z:
                    continue
                g_code = grp.get("groupCode", "")
                g_disp = f"{g_code}  {grp['groupTitle']}" if g_code else grp["groupTitle"]
                tree.insert("", "end", iid=f"grp::{g_key}", values=(g_disp, "", "", "", ""), tags=("grp_hdr",))
                for idx, r in enumerate(vis_rows):
                    iid = _unique_iid(f"rexp::{g_key}::{r['id'] or idx}")
                    row_meta[iid] = r
                    st_lvl = r["statusLevel"]
                    tags = ("over_bud",) if st_lvl == "over" else (("near_bud",) if st_lvl == "near" else (("under_bud",) if st_lvl == "under" else ()))
                    cnt_txt = f" ({r['txCount']})" if r.get("txCount", 0) > 1 else ""
                    code = r.get("accountCode", "")
                    disp_item = f"{code}  {r['name']}{cnt_txt}" if code else f"{r['name']}{cnt_txt}"
                    tree.insert(
                        "",
                        "end",
                        iid=iid,
                        values=(
                            "",
                            disp_item,
                            format_money(r["budgeted"], sym),
                            format_money(r["actual"], sym),
                            _fmt_signed(r["variance"], sym),
                        ),
                        tags=tags,
                    )
                tree.insert(
                    "",
                    "end",
                    iid=f"sub::{g_key}",
                    values=(
                        "",
                        grp["subtotalLabel"],
                        format_money(grp["totalBudgeted"], sym),
                        format_money(grp["totalActual"], sym),
                        _fmt_signed(grp["totalVariance"], sym),
                    ),
                    tags=("cat_sub",),
                )
                tree.insert("", "end", iid=f"sp_grp_{g_key}", values=("", "", "", "", ""))

            # TOTAL EXPENSES + NET PROFIT / (LOSS)
            tree.insert(
                "",
                "end",
                iid="tot_exp",
                values=(
                    "",
                    "TOTAL EXPENSES",
                    format_money(pnl["totalExpenseBudgeted"], sym),
                    format_money(pnl["totalExpenseActual"], sym),
                    _fmt_signed(pnl["totalExpenseVariance"], sym),
                ),
                tags=("exp_tot",),
            )
            net_tag = "net_pos" if pnl["netActual"] >= 0 else "net_neg"
            tree.insert(
                "",
                "end",
                iid="net_bottom",
                values=(
                    "",
                    f"NET PROFIT / (LOSS)  (Savings Rate: {pnl['savingsRateActualPct']:.1f}%)",
                    _fmt_signed(pnl["netBudgeted"], sym),
                    _fmt_signed(pnl["netActual"], sym),
                    _fmt_signed(pnl["netVariance"], sym),
                ),
                tags=(net_tag,),
            )
            if prev_sel and tree.exists(prev_sel[0]):
                tree.selection_set(prev_sel[0])
                tree.see(prev_sel[0])

        def edit_selected_pnl_row(_e: Any = None) -> None:
            sel = tree.selection()
            if not sel:
                self._info("Select an Item", "Click any Income or Expense item row first to set or edit its Projected budget.", parent=win)
                return
            meta = row_meta.get(sel[0])
            if not meta:
                self._info("Select an Item", "Section headers and totals cannot be edited directly — click an individual category or income row.", parent=win)
                return
            rk = meta.get("rowKind")
            item_id = meta.get("id", "")
            item_name = str(meta.get("name") or "Item")
            sym_clean = self._sym().strip()

            if rk in ("fixed_expense", "regular_expense"):
                if item_id == "__ext_transfers__":
                    self.open_budget_category_entries_window(
                        meta, period_mode=state["mode"], month_key=state["month_key"], parent=win
                    )
                    return
                cat = next((c for c in self.data.get("categories", []) if c["id"] == item_id), None)
                if not cat:
                    self._info("Cannot Edit Row", f"No editable category found for '{item_name}'.", parent=win)
                    return
                picked = self._ask_amount_and_currency(
                    "Edit Projected Monthly Budget",
                    f"Projected monthly budget for '{cat['name']}' (0 or 0.00 allowed):",
                    initial_amt=float(cat.get("monthlyBudget", 0.0)),
                    initial_cur=str(cat.get("currency") or "USD"),
                    parent=win,
                )
                if picked is None:
                    return
                new_val, new_cur = picked
                cat["monthlyBudget"] = round_money(new_val)
                cat["currency"] = new_cur
                cat["updatedAt"] = now_ms()
                csym = symbol_from_currency_code(new_cur)
                self.persist(f"Set Projected for '{cat['name']}' to {format_money(new_val, csym)} ({new_cur}).")
                return

            # Income row (Pay, Social Security / Pension, Interests, Rents, Stock Sales, etc.)
            cur_proj_mo = float(meta.get("budgeted", 0.0))
            if state["mode"] == "ytd":
                cur_proj_mo = round_money(cur_proj_mo / max(1, int(state["month_key"].split("-")[1])))
            elif state["mode"] == "annual":
                cur_proj_mo = round_money(cur_proj_mo / 12.0)
            new_val = self._ask_float(
                "Edit Projected Monthly Income",
                f"Projected monthly income for '{item_name}' ({sym_clean}, 0 or 0.00 allowed):",
                initial=max(0.0, cur_proj_mo),
                min_val=0.0,
                parent=win,
            )
            if new_val is None:
                return
            now = now_ms()
            dev_id = self.data["settings"]["deviceId"]
            fi = next((x for x in self.data.get("fixedIncomes", []) if not x.get("deletedAt") and x["id"] == item_id), None)
            if fi is None:
                # Try matching by incomeKind label
                fi = next(
                    (
                        x
                        for x in self.data.get("fixedIncomes", [])
                        if not x.get("deletedAt") and str(x.get("incomeKind", "")).strip().lower() == item_name.lower()
                    ),
                    None,
                )
            if fi is not None:
                fi["amount"] = round_money(new_val)
                fi["frequency"] = fi.get("frequency") or "monthly"
                fi["updatedAt"] = now
                fi["deviceId"] = dev_id
            elif new_val > 0:
                self.data.setdefault("fixedIncomes", []).append(
                    {
                        "id": generate_id("finc"),
                        "name": item_name,
                        "incomeKind": item_name,
                        "amount": round_money(new_val),
                        "frequency": "monthly",
                        "dueDay": 1,
                        "nextDueDate": "",
                        "bankId": "",
                        "paymentMethod": "ach",
                        "paymentLabel": "ACH",
                        "receiptId": None,
                        "note": f"Projected {item_name}",
                        "updatedAt": now,
                        "deviceId": dev_id,
                    }
                )
            self.persist(f"Set Projected for '{item_name}' to {format_money(new_val, self._sym())}.")

        def edit_selected_actual_row() -> None:
            sel = tree.selection()
            if not sel:
                self._info("Select an Item", "Click any Income or Expense item row first to edit its Actual amount.", parent=win)
                return
            meta = row_meta.get(sel[0])
            if not meta:
                self._info("Select an Item", "Section headers and totals cannot be edited directly — click an individual category or income row.", parent=win)
                return
            rk = str(meta.get("rowKind") or "regular_expense")
            item_id = str(meta.get("id") or "")
            item_name = str(meta.get("name") or "Item")
            if item_id == "__ext_transfers__":
                self.open_budget_category_entries_window(
                    meta, period_mode=state["mode"], month_key=state["month_key"], parent=win
                )
                return
            is_inc = rk not in ("fixed_expense", "regular_expense")
            mk = state["month_key"]
            pmode = state["mode"]
            cur_txs = get_budget_row_transactions(
                self.data, rk, item_id=item_id, item_name=item_name, period_mode=pmode, month_key=mk
            )
            cur_actual = round_money(sum(float(t.get("amount", 0.0)) for t in cur_txs))

            new_val = self._ask_float(
                "Edit Actual Amount",
                f"Actual amount for '{item_name}' ({pmode.upper()} · {mk}) [{self._sym().strip()}, 0 or 0.00 allowed]:",
                initial=cur_actual,
                min_val=0.0,
                parent=win,
            )
            if new_val is None:
                return
            target_amt = round_money(new_val)
            now = now_ms()
            dev_id = self.data["settings"]["deviceId"]

            if target_amt == 0.0:
                if cur_txs:
                    if len(cur_txs) > 1 and not self._ask_yesno(
                        "Set Actual to 0.00",
                        f"Remove {len(cur_txs)} entries ({format_money(cur_actual, self._sym())}) in '{item_name}' for {mk} so Actual becomes {format_money(0.0, self._sym())}?",
                        warning=True,
                        parent=win,
                    ):
                        return
                    for tx in cur_txs:
                        tx["deletedAt"] = now
                        tx["updatedAt"] = now
                self.persist(f"Set Actual for '{item_name}' ({mk}) to {format_money(0.0, self._sym())}.")
                return

            if len(cur_txs) == 1:
                cur_txs[0]["amount"] = target_amt
                cur_txs[0]["updatedAt"] = now
                self.persist(f"Updated Actual for '{item_name}' ({mk}) to {format_money(target_amt, self._sym())}.")
                return

            if len(cur_txs) > 1:
                if target_amt > cur_actual:
                    delta = round_money(target_amt - cur_actual)
                    d_iso = today_iso() if today_iso().startswith(mk) else f"{mk}-01"
                    new_tx = {
                        "id": generate_id("tx"),
                        "date": d_iso,
                        "merchant": f"{item_name} (Adjustment)",
                        "amount": delta,
                        "type": "income" if is_inc else "expense",
                        "categoryId": (
                            ("cat_income_salary" if item_name == "Pay" else "cat_income_other")
                            if is_inc
                            else (item_id or "cat_other")
                        ),
                        "incomeKind": item_name if is_inc else "",
                        "creditCardId": "",
                        "bankId": "",
                        "paymentMethod": "cash",
                        "paymentLabel": "Budget Sheet Entry",
                        "verificationStatus": "verified",
                        "paidByMemberId": "member_primary",
                        "splitMode": "personal",
                        "note": "Manual Actual adjustment from Budget Sheet",
                        "updatedAt": now,
                        "deviceId": dev_id,
                    }
                    self.data["transactions"].insert(0, new_tx)
                    self.persist(f"Updated Actual for '{item_name}' ({mk}) to {format_money(target_amt, self._sym())}.")
                    return
                if not self._ask_yesno(
                    "Replace Entries with New Actual",
                    f"'{item_name}' has {len(cur_txs)} entries totaling {format_money(cur_actual, self._sym())}.\n\n"
                    f"Replace them with a single entry of {format_money(target_amt, self._sym())}? "
                    "(Or click No and use 'View / Edit Entries' to edit individual items.)",
                    warning=True,
                    parent=win,
                ):
                    return
                for tx in cur_txs:
                    tx["deletedAt"] = now
                    tx["updatedAt"] = now

            d_iso = today_iso() if today_iso().startswith(mk) else f"{mk}-01"
            self.data["transactions"].insert(
                0,
                {
                    "id": generate_id("tx"),
                    "date": d_iso,
                    "merchant": item_name,
                    "amount": target_amt,
                    "type": "income" if is_inc else "expense",
                    "categoryId": (
                        (
                            "cat_income_salary"
                            if item_name == "Pay"
                            else (
                                "cat_income_stock_brokerage"
                                if item_name == "Stock Sales (Brokerage)"
                                else ("cat_income_stock_ira" if item_name == "Stock Sales (IRA)" else "cat_income_other")
                            )
                        )
                        if is_inc
                        else (item_id or "cat_other")
                    ),
                    "incomeKind": item_name if is_inc else "",
                    "creditCardId": "",
                    "bankId": "",
                    "paymentMethod": "cash",
                    "paymentLabel": "Budget Sheet Entry",
                    "verificationStatus": "verified",
                    "paidByMemberId": "member_primary",
                    "splitMode": "personal",
                    "note": "Entered from Budget Sheet (Edit Actual)",
                    "updatedAt": now,
                    "deviceId": dev_id,
                },
            )
            self.persist(f"Set Actual for '{item_name}' ({mk}) to {format_money(target_amt, self._sym())}.")

        def add_budget_category() -> None:
            group_choices = [
                ("FIXED / RECURRING", "fixed"),
                ("GENERAL", "general"),
                ("TAXES", "taxes"),
                ("INSURANCE", "insurance"),
                ("HOME", "home"),
                ("VEHICLE", "vehicle"),
            ]
            lbl_to_key = {lbl: key for lbl, key in group_choices}
            key_to_lbl = {key: lbl for lbl, key in group_choices}

            # Smart default group based on whichever section/row is currently selected
            init_grp_lbl = "GENERAL"
            sel = tree.selection()
            if sel:
                sid = sel[0]
                if sid in ("hdr_exp", "sub_fx") or sid.startswith("fexp::"):
                    init_grp_lbl = "FIXED / RECURRING"
                elif sid.startswith("grp::") or sid.startswith("sub::"):
                    gk = sid.split("::", 1)[1]
                    init_grp_lbl = key_to_lbl.get(gk, "GENERAL")
                elif sid.startswith("rexp::"):
                    parts = sid.split("::")
                    if len(parts) >= 2:
                        init_grp_lbl = key_to_lbl.get(parts[1], "GENERAL")

            dlg, d_outer = self._create_themed_dialog("Add Budget Category", 500, 290, parent=win)
            d_body = tk.Frame(d_outer, bg=SURFACE)
            d_body.pack(fill="both", expand=True, padx=16, pady=12)
            d_body.columnconfigure(1, weight=1)

            grp_v = tk.StringVar(value=init_grp_lbl)
            name_v = tk.StringVar(value="")
            bud_v = tk.StringVar(value="0.00")

            tk.Label(d_body, text="Section / Group:", bg=SURFACE, fg=MUTED, font=self._font(-1)).grid(
                row=0, column=0, sticky="w", pady=6, padx=(0, 10)
            )
            self._dropdown(d_body, grp_v, [lbl for lbl, _ in group_choices], width=28).grid(
                row=0, column=1, sticky="ew", pady=6
            )

            tk.Label(d_body, text="Category Name:", bg=SURFACE, fg=MUTED, font=self._font(-1)).grid(
                row=1, column=0, sticky="w", pady=6, padx=(0, 10)
            )
            e_cname = self._entry(d_body, name_v, width=28)
            e_cname.grid(row=1, column=1, sticky="ew", pady=6)

            tk.Label(
                d_body, text=f"Projected Monthly ({self._sym().strip()}):", bg=SURFACE, fg=MUTED, font=self._font(-1)
            ).grid(row=2, column=0, sticky="w", pady=6, padx=(0, 10))
            e_cbud = self._entry(d_body, bud_v, width=28)
            e_cbud.grid(row=2, column=1, sticky="ew", pady=6)

            def save_new_cat(_e: Any = None) -> None:
                cname = name_v.get().strip()
                if not cname:
                    self._error("Missing Name", "Please enter a category name.", parent=dlg)
                    return
                try:
                    proj = round_money(
                        float(bud_v.get().replace("$", "").replace("€", "").replace("£", "").replace(",", "").strip() or 0.0)
                    )
                    if proj < 0:
                        raise ValueError
                except ValueError:
                    self._error("Invalid Amount", "Projected Monthly budget must be 0 or greater.", parent=dlg)
                    return

                gkey = lbl_to_key.get(grp_v.get().strip(), "general")
                is_fx = gkey == "fixed"
                now = now_ms()
                self.data.setdefault("categories", []).append(
                    {
                        "id": generate_id("cat"),
                        "name": cname,
                        "emoji": "",
                        "color": ACCENT,
                        "monthlyBudget": proj,
                        "rollover": False,
                        "kind": "expense",
                        "isFixedCost": is_fx,
                        "budgetGroup": gkey,
                        "fixedKind": "bill" if is_fx else "",
                        "frequency": "monthly",
                        "updatedAt": now,
                        "deviceId": self.data["settings"]["deviceId"],
                    }
                )
                dlg.destroy()
                self.persist(f"Added '{cname}' under {grp_v.get().strip()}.")

            e_cname.bind_entry("<Return>", save_new_cat)
            e_cbud.bind_entry("<Return>", save_new_cat)
            d_btns = tk.Frame(d_body, bg=SURFACE)
            d_btns.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(14, 0))
            self._btn(d_btns, "Cancel", dlg.destroy, small=True).pack(side="left")
            self._btn(d_btns, "Add Category", save_new_cat, primary=True, small=True).pack(side="right")
            e_cname.focus_set()

        def delete_budget_category() -> None:
            sel = tree.selection()
            if not sel:
                self._info("Select a Category", "Click a category row in the Budget Statement first.", parent=win)
                return
            meta = row_meta.get(sel[0])
            if not meta:
                self._info("Select a Category", "Section headers and totals cannot be deleted — click a category row.", parent=win)
                return
            rk = meta.get("rowKind")
            item_id = meta.get("id", "")
            if rk in ("fixed_expense", "regular_expense") and item_id:
                cat = next((c for c in self.data.get("categories", []) if c["id"] == item_id), None)
                if not cat:
                    return
                if not self._ask_yesno(
                    "Delete Category",
                    f"Delete '{cat['name']}' from your Budget Statement and expense dropdown?",
                    warning=True,
                    parent=win,
                ):
                    return
                now = now_ms()
                cat["deletedAt"] = now
                cat["updatedAt"] = now
                for rec in self.data.get("recurringExpenses", []):
                    if not rec.get("deletedAt") and rec.get("isFixedCategory") and rec.get("categoryId") == cat["id"]:
                        rec["deletedAt"] = now
                        rec["active"] = False
                        rec["updatedAt"] = now
                self.persist(f"Deleted category '{cat['name']}'.")
            elif rk == "fixed_income" and item_id:
                fi = next((x for x in self.data.get("fixedIncomes", []) if x["id"] == item_id), None)
                if not fi:
                    return
                if not self._ask_yesno(
                    "Delete Fixed Income",
                    f"Remove recurring income '{fi['name']}'?",
                    warning=True,
                    parent=win,
                ):
                    return
                now = now_ms()
                fi["deletedAt"] = now
                fi["updatedAt"] = now
                self.persist(f"Deleted fixed income '{fi['name']}'.")
            else:
                self._info("Select a Category", "Click a Fixed or Regular expense category row to delete it.", parent=win)

        tree.bind("<Double-1>", edit_selected_pnl_row)

        def add_expense_from_budget() -> None:
            sel = tree.selection()
            def_mode = "regular"
            def_cid: str | None = None
            if sel:
                meta = row_meta.get(sel[0])
                if meta:
                    if meta.get("rowKind") == "fixed_expense":
                        def_mode = "fixed"
                        def_cid = meta.get("id") or None
                    elif meta.get("rowKind") == "regular_expense":
                        def_mode = "regular"
                        def_cid = meta.get("id") or None
                elif sel[0] in ("hdr_exp", "sub_fx"):
                    def_mode = "fixed"
            self.open_enter_expense_dialog(default_mode=def_mode, default_cat_id=def_cid, parent=win)

        def view_selected_category_entries() -> None:
            sel = tree.selection()
            if not sel:
                self._info(
                    "Select a Category",
                    "Click any Income or Expense category row in the Budget Sheet first to view & edit its individual entries.",
                    parent=win,
                )
                return
            meta = row_meta.get(sel[0])
            if not meta:
                self._info(
                    "Select a Category",
                    "Click an individual Income or Expense category row (not a header or total).",
                    parent=win,
                )
                return
            self.open_budget_category_entries_window(
                meta=dict(meta),
                period_mode=state["mode"],
                month_key=state["month_key"],
                parent=win,
            )

        foot = tk.Frame(body, bg=SURFACE)
        foot.pack(fill="x")
        self._btn(foot, "Edit Projected", edit_selected_pnl_row, primary=True, small=True).pack(side="left", padx=(0, 6))
        self._btn(foot, "Edit Actual", edit_selected_actual_row, primary=True, small=True).pack(side="left", padx=(0, 6))
        self._btn(foot, "View / Edit Entries", view_selected_category_entries, small=True).pack(side="left", padx=(0, 8))
        self._btn(foot, "+ Add Cat", add_budget_category, small=True).pack(side="left", padx=(0, 5))
        self._btn(foot, "Del Cat", delete_budget_category, danger=True, small=True).pack(side="left", padx=(0, 8))
        self._btn(foot, "+ Income", lambda: self.open_add_income_dialog(parent=win), small=True).pack(side="left", padx=(0, 5))
        self._btn(foot, "+ Expense", add_expense_from_budget, small=True).pack(side="left", padx=(0, 5))
        self._btn(foot, "Compare vs Prior Yrs", lambda: self.open_period_comparison_window(parent=win), small=True).pack(side="left", padx=(0, 5))
        self._btn(foot, "Close", win.destroy, small=True).pack(side="right")

        self._budget_edit_projected = edit_selected_pnl_row
        self._budget_edit_actual = edit_selected_actual_row

        self._register_window_refresher(win, refresh_sheet)
        refresh_sheet()

    def open_period_comparison_window(self, parent: tk.Misc | None = None) -> None:
        win, outer = self._create_themed_dialog(
            "Compare vs Prior 2 Years — Mo/Mo · Qt/Qt · Yr/Yr",
            1160,
            740,
            resizable=True,
            modal=False,
            singleton_key="period_compare_win",
        )
        if getattr(win, "_built", False):
            return
        setattr(win, "_built", True)

        body = tk.Frame(outer, bg=SURFACE)
        body.pack(fill="both", expand=True, padx=12, pady=10)

        today = today_iso()
        c_state: dict[str, Any] = {
            "mode": "monthly",
            "year": int(today[:4]),
            "month": int(today[5:7]),
            "quarter": ((int(today[5:7]) - 1) // 3) + 1,
        }
        show_zero_var = tk.BooleanVar(value=False)
        cmp_excl_stocks_var = tk.BooleanVar(value=False)

        ctrl_wrap = self._card(body, bg=BG, border_color=CTRL_BORDER, parent_bg=SURFACE)
        ctrl_wrap.pack(fill="x", pady=(0, 8))
        ctrl = ctrl_wrap.body

        mode_btns: dict[str, OvalButton] = {}

        def set_mode(m: str) -> None:
            c_state["mode"] = m
            for mk_name, b in mode_btns.items():
                b.set_primary(mk_name == m)
            refresh_cmp()

        for m_key, m_lbl in [("monthly", "MO / MO"), ("quarterly", "QT / QT"), ("annual", "YR / YR")]:
            b = self._btn(ctrl, m_lbl, lambda k=m_key: set_mode(k), primary=(m_key == "monthly"), small=True)
            b.pack(side="left", padx=(0, 6))
            mode_btns[m_key] = b

        def step_period(delta: int) -> None:
            m = c_state["mode"]
            if m == "monthly":
                nm = c_state["month"] + delta
                ny = c_state["year"]
                while nm < 1:
                    nm += 12
                    ny -= 1
                while nm > 12:
                    nm -= 12
                    ny += 1
                c_state["month"] = nm
                c_state["year"] = ny
                c_state["quarter"] = ((nm - 1) // 3) + 1
            elif m == "quarterly":
                nq = c_state["quarter"] + delta
                ny = c_state["year"]
                while nq < 1:
                    nq += 4
                    ny -= 1
                while nq > 4:
                    nq -= 4
                    ny += 1
                c_state["quarter"] = nq
                c_state["year"] = ny
            else:
                c_state["year"] += delta
            refresh_cmp()

        self._btn(ctrl, "◀", lambda: step_period(-1), small=True).pack(side="left", padx=(8, 4))
        period_lbl = tk.Label(ctrl, text="", bg=BG, fg=BORDER, font=self._font(1, bold=True))
        period_lbl.pack(side="left", padx=6)
        self._btn(ctrl, "▶", lambda: step_period(1), small=True).pack(side="left", padx=(4, 10))

        tk.Checkbutton(
            ctrl,
            text="Show $0 rows",
            variable=show_zero_var,
            command=lambda: refresh_cmp(),
            bg=BG,
            fg=MUTED,
            selectcolor=BG,
            activebackground=BG,
            activeforeground=FG,
            font=self._font(-1),
        ).pack(side="right", padx=(0, 6))
        tk.Checkbutton(
            ctrl,
            text="Living Only (Excl. Stocks)",
            variable=cmp_excl_stocks_var,
            command=lambda: refresh_cmp(),
            bg=BG,
            fg=ACCENT,
            selectcolor=BG,
            activebackground=BG,
            activeforeground=FG,
            font=self._font(-1, bold=True),
        ).pack(side="right", padx=(6, 6))

        # 3 Summary KPI cards
        kpi_row = tk.Frame(body, bg=SURFACE)
        kpi_row.pack(fill="x", pady=(0, 8))
        for i in range(3):
            kpi_row.columnconfigure(i, weight=1, uniform="cmp_kpi")

        cmp_kpis: dict[str, tuple[tk.Label, tk.Label]] = {}
        for col_i, (k_key, k_title, b_col, v_col) in enumerate(
            [
                ("inc", "TOTAL INCOME", ACCENT, ACCENT),
                ("exp", "TOTAL EXPENSES", CTRL_BORDER, WARN),
                ("net", "NET PROFIT / (LOSS)", BORDER, BORDER),
            ]
        ):
            cw = self._card(kpi_row, bg=BG, border_color=b_col, parent_bg=SURFACE)
            cw.grid(row=0, column=col_i, sticky="nsew", padx=(0 if col_i == 0 else 8, 0))
            cb = cw.body
            tk.Label(cb, text=k_title, bg=BG, fg=MUTED, font=self._font(-2, bold=True)).pack(anchor="w", padx=6, pady=(2, 1))
            vl = tk.Label(cb, text="$0.00", bg=BG, fg=v_col, font=self._font(4, bold=True))
            vl.pack(anchor="w", padx=6)
            sl = tk.Label(cb, text="", bg=BG, fg=MUTED, font=self._font(-2))
            sl.pack(anchor="w", padx=6, pady=(1, 2))
            cmp_kpis[k_key] = (vl, sl)

        # 6-column Comparison Treeview
        tbl_wrap = self._card(body, bg=BG, border_color=CTRL_BORDER, parent_bg=SURFACE)
        tbl_wrap.pack(fill="both", expand=True, pady=(0, 8))
        tbl = tbl_wrap.body

        cols = ("group", "item", "cur", "prev1", "prev2", "delta")
        tree = ttk.Treeview(tbl, columns=cols, show="headings", height=18)
        vsb = ttk.Scrollbar(tbl, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=vsb.set)
        tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")

        for cid, lbl, w in [
            ("group", "Code / Group", 125),
            ("item", "Category / Item", 335),
            ("cur", "Current", 135),
            ("prev1", "Prior Yr (-1)", 135),
            ("prev2", "2 Yrs Ago (-2)", 135),
            ("delta", "Δ vs Prior Yr", 175),
        ]:
            tree.heading(cid, text=lbl)
            tree.column(cid, width=w, anchor="e" if cid in ("cur", "prev1", "prev2", "delta") else "w")

        tree.tag_configure("sec_hdr", foreground=BORDER, font=self._font(0, bold=True))
        tree.tag_configure("cat_sub", foreground=FG, font=self._font(0, bold=True))
        tree.tag_configure("tot_row", foreground=ACCENT, font=self._font(1, bold=True))
        tree.tag_configure("good", foreground=ACCENT)
        tree.tag_configure("bad", foreground=DANGER)
        tree.tag_configure("muted", foreground=MUTED)

        last_comp: dict[str, Any] = {}

        def _fmt_delta(delta: float, pct: float | None) -> str:
            sgn = "+" if delta > 0 else ("-" if delta < 0 else "")
            base = f"{sgn}{format_money(abs(delta), '$')}"
            if pct is not None:
                return f"{base} ({pct:+.1f}%)"
            return base

        def refresh_cmp() -> None:
            comp = compute_period_comparison(
                self.data,
                mode=c_state["mode"],
                year=c_state["year"],
                month=c_state["month"],
                quarter=c_state["quarter"],
                exclude_stocks=bool(cmp_excl_stocks_var.get()),
            )
            last_comp.clear()
            last_comp.update(comp)

            l0, l1, l2 = comp["labels"]
            fx = comp["eurToUsd"]
            period_lbl.config(text=comp["title"])
            tree.heading("cur", text=l0)
            tree.heading("prev1", text=l1)
            tree.heading("prev2", text=l2)
            tree.heading("delta", text=f"Δ ({l0} vs {l1})")

            ti = comp["totals"]["income"]
            te = comp["totals"]["expense"]
            tn = comp["totals"]["net"]

            iv, isub = cmp_kpis["inc"]
            iv.config(text=format_dual_eur_usd(ti["cur"], "USD", fx))
            isub.config(text=f"{l1}: {format_money(ti['prev1'], '$')}  ·  {l2}: {format_money(ti['prev2'], '$')}  ·  Δ {_fmt_delta(ti['delta'], ti['deltaPct'])}")

            ev, esub = cmp_kpis["exp"]
            ev.config(text=format_dual_eur_usd(te["cur"], "USD", fx))
            esub.config(text=f"{l1}: {format_money(te['prev1'], '$')}  ·  {l2}: {format_money(te['prev2'], '$')}  ·  Δ {_fmt_delta(te['delta'], te['deltaPct'])}")

            nv, nsub = cmp_kpis["net"]
            nsgn = "+" if tn["cur"] >= 0 else "-"
            neur = convert_currency(abs(tn["cur"]), "USD", "EUR", fx)
            nv.config(text=f"{nsgn}{format_money(abs(tn['cur']), '$')} ({nsgn}{format_money(neur, '€')})", fg=ACCENT if tn["cur"] >= 0 else DANGER)
            nsub.config(text=f"{l1}: {format_money(tn['prev1'], '$')}  ·  {l2}: {format_money(tn['prev2'], '$')}  ·  Δ {_fmt_delta(tn['delta'], tn['deltaPct'])}")

            tree.delete(*tree.get_children())
            show_z = bool(show_zero_var.get())

            def _row_tag(delta: float, is_income_row: bool) -> tuple[str, ...]:
                if abs(delta) < 0.005:
                    return ()
                fav = (delta > 0) if is_income_row else (delta < 0)
                return ("good",) if fav else ("bad",)

            # 1000 INCOME
            tree.insert("", "end", values=("1000", "INCOME / REVENUES", "", "", "", ""), tags=("sec_hdr",))
            for r in comp["incomeRows"]:
                if not show_z and r["cur"] == 0 and r["prev1"] == 0 and r["prev2"] == 0:
                    continue
                lbl = f"{r['code']}  {r['name']}" if r["code"] else r["name"]
                tree.insert(
                    "",
                    "end",
                    values=("", lbl, format_money(r["cur"], "$"), format_money(r["prev1"], "$"), format_money(r["prev2"], "$"), _fmt_delta(r["delta"], r["deltaPct"])),
                    tags=_row_tag(r["delta"], True),
                )
            tree.insert(
                "",
                "end",
                values=("", "TOTAL INCOME", format_money(ti["cur"], "$"), format_money(ti["prev1"], "$"), format_money(ti["prev2"], "$"), _fmt_delta(ti["delta"], ti["deltaPct"])),
                tags=("tot_row",),
            )
            tree.insert("", "end", values=("", "", "", "", "", ""))

            # 2000 FIXED EXPENSES
            tree.insert("", "end", values=("2000", "FIXED / RECURRING EXPENSES", "", "", "", ""), tags=("sec_hdr",))
            for r in comp["fixedRows"]:
                if not show_z and r["cur"] == 0 and r["prev1"] == 0 and r["prev2"] == 0:
                    continue
                lbl = f"{r['code']}  {r['name']}" if r["code"] else r["name"]
                tree.insert(
                    "",
                    "end",
                    values=("", lbl, format_money(r["cur"], "$"), format_money(r["prev1"], "$"), format_money(r["prev2"], "$"), _fmt_delta(r["delta"], r["deltaPct"])),
                    tags=_row_tag(r["delta"], False),
                )
            tf = comp["totals"]["fixedExpense"]
            tree.insert(
                "",
                "end",
                values=("", "Subtotal — Fixed Expenses", format_money(tf["cur"], "$"), format_money(tf["prev1"], "$"), format_money(tf["prev2"], "$"), _fmt_delta(tf["delta"], tf["deltaPct"])),
                tags=("cat_sub",),
            )
            tree.insert("", "end", values=("", "", "", "", "", ""))

            # 3000 REGULAR EXPENSE GROUPS
            for g in comp["regularGroups"]:
                g_rows = [r for r in g["rows"] if show_z or r["cur"] != 0 or r["prev1"] != 0 or r["prev2"] != 0]
                if not show_z and not g_rows:
                    continue
                tree.insert("", "end", values=(g["groupCode"], g["groupTitle"], "", "", "", ""), tags=("sec_hdr",))
                for r in g_rows:
                    lbl = f"{r['code']}  {r['name']}" if r["code"] else r["name"]
                    tree.insert(
                        "",
                        "end",
                        values=("", lbl, format_money(r["cur"], "$"), format_money(r["prev1"], "$"), format_money(r["prev2"], "$"), _fmt_delta(r["delta"], r["deltaPct"])),
                        tags=_row_tag(r["delta"], False),
                    )
                tree.insert(
                    "",
                    "end",
                    values=("", g["subtotalLabel"], format_money(g["cur"], "$"), format_money(g["prev1"], "$"), format_money(g["prev2"], "$"), _fmt_delta(g["delta"], g["deltaPct"])),
                    tags=("cat_sub",),
                )
                tree.insert("", "end", values=("", "", "", "", "", ""))

            tree.insert(
                "",
                "end",
                values=("", "TOTAL EXPENSES", format_money(te["cur"], "$"), format_money(te["prev1"], "$"), format_money(te["prev2"], "$"), _fmt_delta(te["delta"], te["deltaPct"])),
                tags=("cat_sub",),
            )
            tree.insert(
                "",
                "end",
                values=("", "NET PROFIT / (LOSS)", format_money(tn["cur"], "$"), format_money(tn["prev1"], "$"), format_money(tn["prev2"], "$"), _fmt_delta(tn["delta"], tn["deltaPct"])),
                tags=("tot_row",),
            )

        def download_cmp_csv() -> None:
            if not last_comp:
                return
            slug = f"ClearBudget_Compare_{last_comp['mode']}_{last_comp['year']}.csv"
            fpath = filedialog.asksaveasfilename(
                parent=win,
                title="Save Multi-Year Comparison CSV",
                defaultextension=".csv",
                initialfile=slug,
                filetypes=[("CSV Files", "*.csv"), ("All Files", "*.*")],
            )
            if not fpath:
                return
            Path(fpath).write_text(export_period_comparison_csv(last_comp), encoding="utf-8-sig")
            self._info("Comparison Saved", f"Saved comparison report to:\n{fpath}", parent=win)

        c_foot = tk.Frame(body, bg=SURFACE)
        c_foot.pack(fill="x")
        self._btn(c_foot, "Download Comparison CSV", download_cmp_csv, primary=True, small=True).pack(side="left")
        self._btn(c_foot, "Close", win.destroy, small=True).pack(side="right")

        self._register_window_refresher(win, refresh_cmp)
        refresh_cmp()

    def open_budget_category_entries_window(
        self,
        meta: dict[str, Any],
        period_mode: str = "monthly",
        month_key: str | None = None,
        parent: tk.Misc | None = None,
    ) -> None:
        """Drill-down window showing every transaction that sums into a Budget Sheet row, with inline editing."""
        mk = month_key or today_iso()[:7]
        rk = str(meta.get("rowKind") or "regular_expense")
        item_id = str(meta.get("id") or "")
        item_name = str(meta.get("name") or "Category")
        is_income = rk not in ("fixed_expense", "regular_expense")

        win, outer = self._create_themed_dialog(
            f"Budget Entries — {item_name} ({period_mode.upper()} · {mk})",
            980,
            540,
            resizable=True,
            modal=False,
            parent=parent,
        )
        body = tk.Frame(outer, bg=SURFACE)
        body.pack(fill="both", expand=True, padx=12, pady=10)

        summary_lbl = tk.Label(
            body, text="", bg=SURFACE2, fg=BORDER, font=self._font(0, bold=True), anchor="w", padx=10, pady=6
        )
        summary_lbl.pack(fill="x", pady=(0, 6))

        cols = ("date", "merchant", "type", "account", "status", "amount", "receipt")
        t_box = tk.Frame(body, bg=SURFACE)
        t_box.pack(fill="both", expand=True, pady=(0, 8))
        tree = ttk.Treeview(t_box, columns=cols, show="headings", selectmode="browse")
        self.budget_drill_tree = tree
        for cid, lbl, w in [
            ("date", "Date", 100),
            ("merchant", "Paid To / Source", 240),
            ("type", "Method / Type", 120),
            ("account", "Entity / Card", 190),
            ("status", "Status", 85),
            ("amount", "Amount", 110),
            ("receipt", "Receipt", 70),
        ]:
            tree.heading(cid, text=lbl)
            tree.column(cid, width=w, anchor="e" if cid == "amount" else "w")
        vsb = ttk.Scrollbar(t_box, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=vsb.set)
        tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")

        def refresh_drill() -> None:
            tree.delete(*tree.get_children())
            sym = self._sym()
            bank_by_id = {b["id"]: b for b in self.data.get("banks", [])}
            card_by_id = {c["id"]: c for c in self.data.get("creditCards", [])}
            rows = get_budget_row_transactions(
                self.data, rk, item_id=item_id, item_name=item_name, period_mode=period_mode, month_key=mk
            )
            fx = get_eur_to_usd_rate(self.data)
            tot_usd = round_money(
                sum(
                    (-1.0 if (not is_income and t.get("type") == "expense_refund") else 1.0)
                    * convert_currency(
                        float(t.get("amount", 0.0)),
                        get_tx_currency(t, self.data),
                        "USD",
                        float(t.get("fxEurToUsd") or fx),
                    )
                    for t in rows
                )
            )
            summary_lbl.config(
                text=(
                    f"{item_name}   ·   Period: {period_mode.upper()} ({mk})   ·   "
                    f"Entries: {len(rows)}   ·   Total: {format_dual_eur_usd(tot_usd, 'USD', fx)}   ·   "
                    "Double-click any entry to Edit"
                )
            )
            for tx in rows:
                t_kind = self._classify_tx_channel(tx, bank_by_id, card_by_id)
                if tx.get("creditCardId") and tx["creditCardId"] in card_by_id:
                    acct = format_card_label(card_by_id[tx["creditCardId"]])
                elif tx.get("bankId") and tx["bankId"] in bank_by_id:
                    acct = format_account_label(bank_by_id[tx["bankId"]])
                else:
                    acct = str(tx.get("paymentLabel") or t_kind)
                is_ref = tx.get("type") == "expense_refund"
                st = "Refund / Credit ✓" if is_ref else ("Interim" if tx.get("verificationStatus") == "interim" else "Verified ✓")
                tx_sym = symbol_from_currency_code(get_tx_currency(tx, self.data))
                amt_txt = (
                    f"+{format_money(tx.get('amount', 0.0), tx_sym)}"
                    if (is_income or is_ref)
                    else f"-{format_money(tx.get('amount', 0.0), tx_sym)}"
                )
                tree.insert(
                    "",
                    "end",
                    iid=tx["id"],
                    values=(
                        tx.get("date", ""),
                        tx.get("merchant", ""),
                        t_kind,
                        acct,
                        st,
                        amt_txt,
                        "Yes" if tx.get("receiptId") else "—",
                    ),
                )

        def edit_entry(_e: Any = None) -> None:
            sel = tree.selection()
            if not sel:
                self._info("Select an Entry", "Click a transaction row first to edit it.", parent=win)
                return
            tx = next((t for t in self.data["transactions"] if t["id"] == sel[0] and not t.get("deletedAt")), None)
            if tx:
                if tx.get("type") == "income":
                    self.open_add_income_dialog(existing=tx, parent=win)
                else:
                    self.open_enter_expense_dialog(existing=tx, parent=win)
                return
            tr = next((t for t in self.data.get("transfers", []) if t["id"] == sel[0] and not t.get("deletedAt")), None)
            if tr:
                self.open_log_transfer_dialog(existing=tr, parent=win)

        def add_entry() -> None:
            if item_id == "__ext_transfers__":
                self.open_log_transfer_dialog(parent=win)
            elif is_income:
                self.open_add_income_dialog(parent=win)
            else:
                self.open_enter_expense_dialog(
                    default_mode="fixed" if rk == "fixed_expense" else "regular",
                    default_cat_id=item_id or None,
                    parent=win,
                )

        def del_entry() -> None:
            sel = tree.selection()
            if not sel:
                return
            tx = next((t for t in self.data["transactions"] if t["id"] == sel[0] and not t.get("deletedAt")), None)
            if tx:
                if not self._ask_yesno("Delete Entry", f"Delete '{tx['merchant']}' ({format_money(tx['amount'], self._sym())})?", warning=True, parent=win):
                    return
                now = now_ms()
                tx["deletedAt"] = now
                tx["updatedAt"] = now
                self.persist(f"Deleted entry '{tx['merchant']}'.")
                return
            tr = next((t for t in self.data.get("transfers", []) if t["id"] == sel[0] and not t.get("deletedAt")), None)
            if tr:
                lbl = str(tr.get("recipientName") or tr.get("purpose") or "External Transfer")
                if not self._ask_yesno("Delete Transfer", f"Delete '{lbl}' ({format_money(tr['amount'], self._sym())})?", warning=True, parent=win):
                    return
                now = now_ms()
                tr["deletedAt"] = now
                tr["updatedAt"] = now
                self.persist(f"Deleted transfer '{lbl}'.")

        tree.bind("<Double-1>", edit_entry)

        foot = tk.Frame(body, bg=SURFACE)
        foot.pack(fill="x")
        self._btn(foot, "Edit Entry", edit_entry, primary=True, small=True).pack(side="left", padx=(0, 6))
        self._btn(foot, "+ Add Entry", add_entry, small=True).pack(side="left", padx=(0, 6))
        if not is_income:
            self._btn(foot, "Recategorize", lambda: self._recategorize_from_tree(tree, parent=win), small=True).pack(
                side="left", padx=(0, 6)
            )
        self._btn(
            foot,
            "View Receipt",
            lambda: (tree.selection() and self._open_receipt_viewer_for_tx_id(tree.selection()[0], parent=win)),
            small=True,
        ).pack(side="left")
        self._btn(foot, "Close", win.destroy, small=True).pack(side="right", padx=(6, 0))
        self._btn(foot, "Delete Entry", del_entry, danger=True, small=True).pack(side="right")

        self._register_window_refresher(win, refresh_drill)
        refresh_drill()

    def _classify_tx_channel(
        self,
        tx: dict[str, Any],
        bank_by_id: dict[str, dict[str, Any]],
        card_by_id: dict[str, dict[str, Any]],
    ) -> str:
        """
        Returns clean channel type: 'Cash in Hand', 'Credit Card', 'Debit', 'Bank', 'Brokerage', or 'IRA'.
        Respects explicit paymentMethod first so Debit Card purchases funded by a Brokerage Cash account
        always classify consistently as 'Debit' (while Wire / SWIFT / Brokerage purchases classify as 'Brokerage').
        """
        pm = str(tx.get("paymentMethod") or "").strip().lower()
        if tx.get("creditCardId") or pm == "credit":
            return "Credit Card"
        if pm == "cash":
            return "Cash in Hand"
        if pm == "debit":
            return "Debit"
        if pm == "check":
            return "Bank"
        if pm == "ira":
            return "IRA"
        if pm == "brokerage":
            return "Brokerage"
        bid = str(tx.get("bankId") or "")
        if bid and bid in bank_by_id:
            at = str(bank_by_id[bid].get("accountType") or "Checking").strip()
            if at == "Cash in Hand":
                return "Cash in Hand"
            if at == "Debit":
                return "Debit"
            if at in ("Brokerage", "Brokerage Cash", "Brokerage Stocks (Approx.)"):
                return "Brokerage"
            if at in ("IRA", "401K"):
                return "IRA"
            return "Bank"
        return "Bank"

    def open_all_expenses_window(self) -> None:
        """
        Combined window displaying ALL expenses across Cash in Hand, Credit Card, Debit,
        Bank, Brokerage, and IRA simultaneously, listable/sortable by Date, Type, or Category.
        """
        win, outer = self._create_themed_dialog(
            "All Expenses — Cash / CC / Debit / Bank / Brokerage / IRA",
            1180,
            680,
            resizable=True,
            modal=False,
            singleton_key="view_all_expenses",
        )
        if getattr(win, "_built", False):
            self.refresh_all()
            return
        setattr(win, "_built", True)

        body = tk.Frame(outer, bg=SURFACE)
        body.pack(fill="both", expand=True, padx=10, pady=8)

        ctrl_card = self._card(body, bg=BG, border_color=CTRL_BORDER, parent_bg=SURFACE)
        ctrl_card.pack(fill="x", pady=(0, 8))

        list_by_var = tk.StringVar(value="Date (Newest)")
        type_f_var = tk.StringVar(value="All Types")
        cat_f_var = tk.StringVar(value="All Categories")
        search_var = tk.StringVar(value="")
        sort_state: dict[str, Any] = {"col": "date", "desc": True}

        r1 = tk.Frame(ctrl_card.body, bg=BG)
        r1.pack(fill="x", padx=6, pady=(2, 4))

        def on_list_by_change(val: str) -> None:
            if val == "Date (Newest)":
                sort_state["col"], sort_state["desc"] = "date", True
            elif val == "Date (Oldest)":
                sort_state["col"], sort_state["desc"] = "date", False
            elif val == "Type (Cash/CC/Debit/Brok)":
                sort_state["col"], sort_state["desc"] = "channel", False
            elif val == "Category (A–Z)":
                sort_state["col"], sort_state["desc"] = "category", False
            elif val == "Amount (High–Low)":
                sort_state["col"], sort_state["desc"] = "amount", True
            refresh_all_exp()

        tk.Label(r1, text="List By:", bg=BG, fg=MUTED, font=self._font(-1, bold=True)).pack(side="left", padx=(0, 4))
        self._dropdown(
            r1,
            list_by_var,
            ["Date (Newest)", "Date (Oldest)", "Type (Cash/CC/Debit/Brok)", "Category (A–Z)", "Amount (High–Low)"],
            width=23,
            on_select=on_list_by_change,
        ).pack(side="left", padx=(0, 10))

        tk.Label(r1, text="Type:", bg=BG, fg=MUTED, font=self._font(-1)).pack(side="left", padx=(0, 4))
        self.all_exp_type_drop = self._dropdown(
            r1,
            type_f_var,
            ["All Types", "Cash in Hand", "Credit Card", "Debit", "Bank", "Brokerage", "IRA"],
            width=14,
            on_select=lambda _v: refresh_all_exp(),
        )
        self.all_exp_type_drop.pack(side="left", padx=(0, 10))

        tk.Label(r1, text="Category:", bg=BG, fg=MUTED, font=self._font(-1)).pack(side="left", padx=(0, 4))
        self.all_exp_cat_drop = self._dropdown(
            r1, cat_f_var, ["All Categories"], width=20, on_select=lambda _v: refresh_all_exp()
        )
        self.all_exp_cat_drop.pack(side="left", padx=(0, 10))

        tk.Label(r1, text="Search:", bg=BG, fg=MUTED, font=self._font(-1)).pack(side="left", padx=(0, 4))
        e_q = self._entry(r1, search_var, width=16)
        e_q.pack(side="left", padx=(0, 6))
        e_q.bind_entry("<Return>", lambda _e: refresh_all_exp())

        def clear_all_exp_filters() -> None:
            type_f_var.set("All Types")
            cat_f_var.set("All Categories")
            search_var.set("")
            list_by_var.set("Date (Newest)")
            sort_state["col"], sort_state["desc"] = "date", True
            refresh_all_exp()

        self._btn(r1, "Filter", lambda: refresh_all_exp(), primary=True, small=True).pack(side="left", padx=(0, 5))
        self._btn(r1, "Clear", clear_all_exp_filters, small=True).pack(side="left")

        summary_lbl = tk.Label(
            body, text="", bg=SURFACE2, fg=BORDER, font=self._font(-1, bold=True), anchor="w", padx=10, pady=5
        )
        summary_lbl.pack(fill="x", pady=(0, 6))

        cols = ("date", "merchant", "channel", "account", "category", "amount", "receipt")
        col_labels = {
            "date": "Date",
            "merchant": "Business / Paid To",
            "channel": "Type",
            "account": "Entity / Card Used",
            "category": "Category",
            "amount": "Amount",
            "receipt": "Receipt",
        }
        t_box = tk.Frame(body, bg=SURFACE)
        t_box.pack(fill="both", expand=True, pady=(0, 6))
        tree = ttk.Treeview(t_box, columns=cols, show="headings", selectmode="browse")
        self.all_expenses_tree = tree

        def sort_exp_by(c: str) -> None:
            if sort_state["col"] == c:
                sort_state["desc"] = not sort_state["desc"]
            else:
                sort_state["col"] = c
                sort_state["desc"] = c in ("date", "amount")
            refresh_all_exp()

        self._sort_all_exp_by = sort_exp_by

        for cid, w in [
            ("date", 100),
            ("merchant", 250),
            ("channel", 115),
            ("account", 200),
            ("category", 185),
            ("amount", 110),
            ("receipt", 65),
        ]:
            tree.heading(cid, text=col_labels[cid], command=lambda c=cid: sort_exp_by(c))
            tree.column(cid, width=w, anchor="e" if cid == "amount" else "w")
        vsb = ttk.Scrollbar(t_box, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=vsb.set)
        tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")

        displayed_txs: list[dict[str, Any]] = []

        def refresh_all_exp() -> None:
            sym = self._sym()
            acodes = get_category_account_codes(self.data)
            exp_cats_sorted = sorted(
                [c for c in self.data.get("categories", []) if not c.get("deletedAt") and c.get("kind", "expense") == "expense"],
                key=lambda c: (int(acodes.get(c["id"], "9999")), str(c.get("name", "")).lower()),
            )
            cat_vals = ["All Categories"] + [
                f"{acodes[c['id']]}  {c['name']}" if c["id"] in acodes else c["name"]
                for c in exp_cats_sorted
            ]
            self.all_exp_cat_drop.set_values(cat_vals)
            if cat_f_var.get() not in cat_vals:
                cat_f_var.set("All Categories")

            cat_map = {
                c["id"]: (f"{acodes[c['id']]}  {c['name']}" if c["id"] in acodes else c["name"])
                for c in self.data.get("categories", [])
            }
            bank_by_id = {b["id"]: b for b in self.data.get("banks", [])}
            card_by_id = {c["id"]: c for c in self.data.get("creditCards", [])}

            tf = type_f_var.get().strip()
            cf = cat_f_var.get().strip()
            q = search_var.get().strip().lower()

            enriched: list[dict[str, Any]] = []
            by_chan: dict[str, float] = {
                "Cash in Hand": 0.0,
                "Credit Card": 0.0,
                "Debit": 0.0,
                "Bank": 0.0,
                "Brokerage": 0.0,
                "IRA": 0.0,
            }
            for tx in self.data.get("transactions", []):
                if tx.get("deletedAt") or tx.get("type") not in ("expense", "expense_refund"):
                    continue
                chan = self._classify_tx_channel(tx, bank_by_id, card_by_id)
                cname = cat_map.get(tx.get("categoryId", ""), "Misc")
                if tx.get("creditCardId") and tx["creditCardId"] in card_by_id:
                    acct = format_card_label(card_by_id[tx["creditCardId"]])
                elif tx.get("bankId") and tx["bankId"] in bank_by_id:
                    acct = format_account_label(bank_by_id[tx["bankId"]])
                else:
                    acct = str(tx.get("paymentLabel") or chan)
                if tf != "All Types" and chan != tf:
                    continue
                cf_clean = re.sub(r"^\d{4}\s+", "", cf).strip()
                cname_clean = re.sub(r"^\d{4}\s+", "", cname).strip()
                if cf != "All Categories" and cname_clean.lower() != cf_clean.lower():
                    continue
                if q and q not in f"{tx.get('merchant', '')} {acct} {cname} {chan} {tx.get('date', '')}".lower():
                    continue
                fx = get_eur_to_usd_rate(self.data)
                tx_cur = get_tx_currency(tx, self.data)
                tx_sym = symbol_from_currency_code(tx_cur)
                is_ref = tx.get("type") == "expense_refund"
                amt = round_money(float(tx.get("amount", 0.0)))
                amt_usd = convert_currency(amt, tx_cur, "USD", float(tx.get("fxEurToUsd") or fx))
                signed_usd = -amt_usd if is_ref else amt_usd
                by_chan[chan] = round_money(by_chan.get(chan, 0.0) + signed_usd)
                if is_ref:
                    merch_disp = f"{tx.get('merchant', '')} [Refund]"
                elif tx.get("verificationStatus") == "interim":
                    merch_disp = f"{tx.get('merchant', '')} [Interim]"
                else:
                    merch_disp = tx.get("merchant", "")
                enriched.append(
                    {
                        "tx": tx,
                        "date": str(tx.get("date", "")),
                        "merchant": str(tx.get("merchant", "")).lower(),
                        "merch_disp": merch_disp,
                        "channel": chan.lower(),
                        "chan_disp": chan,
                        "account": acct.lower(),
                        "acct_disp": acct,
                        "category": cname.lower(),
                        "cat_disp": cname,
                        "amount": amt,
                        "is_refund": is_ref,
                        "amt_sym": tx_sym,
                        "amt_usd": signed_usd,
                        "receipt": "yes" if tx.get("receiptId") else "no",
                        "rcpt_disp": "Yes" if tx.get("receiptId") else "—",
                    }
                )

            # Include external outgoing transfers (Wire / SWIFT / External ACH) under their source account channel
            fx_all = get_eur_to_usd_rate(self.data)
            for tr in self.data.get("transfers", []):
                if tr.get("deletedAt") or str(tr.get("toAccountId") or "").strip():
                    continue
                from_id = str(tr.get("fromAccountId") or "")
                method = str(tr.get("transferMethod") or "Transfer").strip()
                synth_for_chan = {"bankId": from_id, "paymentMethod": method.lower()}
                chan = self._classify_tx_channel(synth_for_chan, bank_by_id, card_by_id)
                acct = format_account_label(bank_by_id[from_id]) if from_id in bank_by_id else chan
                recip = str(tr.get("recipientName") or tr.get("purpose") or "External Transfer").strip()
                purp = str(tr.get("purpose") or "").strip()
                cname = f"{method} Transfer"
                if tf != "All Types" and chan != tf:
                    continue
                cf_clean = re.sub(r"^\d{4}\s+", "", cf).strip()
                cname_clean = re.sub(r"^\d{4}\s+", "", cname).strip()
                if cf != "All Categories" and cname_clean.lower() != cf_clean.lower():
                    continue
                if q and q not in f"{recip} {purp} {acct} {cname} {chan} {tr.get('date', '')}".lower():
                    continue
                tr_cur = str(tr.get("currency") or "USD").strip().upper()
                tr_sym = symbol_from_currency_code(tr_cur)
                amt = round_money(float(tr.get("amount", 0.0)))
                amt_usd = convert_currency(amt, tr_cur, "USD", float(tr.get("fxEurToUsd") or fx_all))
                by_chan[chan] = round_money(by_chan.get(chan, 0.0) + amt_usd)
                merch_disp = f"{recip} ({purp})" if purp and purp.lower() != recip.lower() else recip
                synth_tx = {
                    "id": tr["id"],
                    "_transferId": tr["id"],
                    "date": tr.get("date", ""),
                    "type": "expense",
                    "merchant": merch_disp,
                    "categoryId": "",
                    "bankId": from_id,
                    "paymentMethod": method.lower(),
                    "notes": f"{method} ({acct})",
                    "amount": amt,
                    "currency": tr_cur,
                    "updatedAt": tr.get("updatedAt", 0),
                }
                enriched.append(
                    {
                        "tx": synth_tx,
                        "date": str(tr.get("date", "")),
                        "merchant": merch_disp.lower(),
                        "merch_disp": merch_disp,
                        "channel": chan.lower(),
                        "chan_disp": chan,
                        "account": acct.lower(),
                        "acct_disp": acct,
                        "category": cname.lower(),
                        "cat_disp": cname,
                        "amount": amt,
                        "amt_sym": tr_sym,
                        "amt_usd": amt_usd,
                        "receipt": "no",
                        "rcpt_disp": "—",
                    }
                )

            scol = sort_state["col"]
            sdesc = bool(sort_state["desc"])
            if scol == "amount":
                enriched.sort(key=lambda r: (r["amt_usd"], r["date"]), reverse=sdesc)
            elif scol == "date":
                enriched.sort(key=lambda r: (r["date"], int(r["tx"].get("updatedAt", 0))), reverse=sdesc)
            else:
                enriched.sort(key=lambda r: (r[scol], r["date"]), reverse=sdesc)

            self._update_sort_headings(tree, col_labels, scol, sdesc)
            tree.delete(*tree.get_children())
            displayed_txs.clear()
            for r in enriched:
                displayed_txs.append(r["tx"])
                tree.insert(
                    "",
                    "end",
                    iid=r["tx"]["id"],
                    values=(
                        r["date"],
                        r["merch_disp"],
                        r["chan_disp"],
                        r["acct_disp"],
                        r["cat_disp"],
                        f"+{format_money(r['amount'], r['amt_sym'])}" if r.get("is_refund") else f"-{format_money(r['amount'], r['amt_sym'])}",
                        r["rcpt_disp"],
                    ),
                )

            tot_all_usd = round_money(sum(r["amt_usd"] for r in enriched))
            summary_lbl.config(
                text=(
                    f"Entries: {len(enriched)}   ·   Total: {format_dual_eur_usd(tot_all_usd, 'USD', fx_all)}   |   "
                    f"Cash: {format_money(by_chan['Cash in Hand'], '$')}  ·  "
                    f"CC: {format_money(by_chan['Credit Card'], '$')}  ·  "
                    f"Debit: {format_money(by_chan['Debit'], '$')}  ·  "
                    f"Bank: {format_money(by_chan['Bank'], '$')}  ·  "
                    f"Brok: {format_money(by_chan['Brokerage'], '$')}  ·  "
                    f"IRA: {format_money(by_chan['IRA'], '$')}"
                )
            )

        def edit_sel(_e: Any = None) -> None:
            sel = tree.selection()
            if not sel:
                self._info("Select an Expense", "Click an expense row first to edit it.", parent=win)
                return
            tr = next((t for t in self.data.get("transfers", []) if t["id"] == sel[0] and not t.get("deletedAt")), None)
            if tr:
                self.open_log_transfer_dialog(existing=tr, parent=win)
                return
            tx = next((t for t in self.data["transactions"] if t["id"] == sel[0]), None)
            if tx:
                self.open_enter_expense_dialog(existing=tx, parent=win)

        def del_sel() -> None:
            sel = tree.selection()
            if not sel:
                return
            tr = next((t for t in self.data.get("transfers", []) if t["id"] == sel[0] and not t.get("deletedAt")), None)
            if tr:
                recip = str(tr.get("recipientName") or tr.get("purpose") or "External Transfer")
                if not self._ask_yesno("Delete Transfer", f"Delete '{recip}' ({format_money(tr['amount'], self._sym())})?", warning=True, parent=win):
                    return
                now = now_ms()
                tr["deletedAt"] = now
                tr["updatedAt"] = now
                self.persist(f"Deleted transfer '{recip}'.")
                return
            tx = next((t for t in self.data["transactions"] if t["id"] == sel[0]), None)
            if not tx:
                return
            if not self._ask_yesno("Delete Expense", f"Delete '{tx['merchant']}' ({format_money(tx['amount'], self._sym())})?", warning=True, parent=win):
                return
            now = now_ms()
            tx["deletedAt"] = now
            tx["updatedAt"] = now
            self.persist(f"Deleted expense '{tx['merchant']}'.")

        def export_shown_csv() -> None:
            if not displayed_txs:
                self._info("Nothing to Export", "No expenses match the current view.", parent=win)
                return
            out = filedialog.asksaveasfilename(
                parent=win,
                title=f"Export {len(displayed_txs)} Expenses to CSV",
                defaultextension=".csv",
                initialfile=f"clearbudget-all-expenses-{today_iso()}.csv",
                filetypes=[("CSV Spreadsheet", "*.csv")],
            )
            if not out:
                return
            cnt = export_transactions_csv(self.data, Path(out), transactions=displayed_txs)
            self._info("Export Complete", f"Saved {cnt} expenses to:\n{out}", parent=win)

        tree.bind("<Double-1>", edit_sel)

        foot = tk.Frame(body, bg=SURFACE)
        foot.pack(fill="x")
        self._btn(foot, "+ Add Expense", lambda: self.open_enter_expense_dialog(parent=win), primary=True, small=True).pack(
            side="left", padx=(0, 6)
        )
        self._btn(foot, "Edit Entry", edit_sel, small=True).pack(side="left", padx=(0, 6))
        self._btn(foot, "Recategorize", lambda: self._recategorize_from_tree(tree, parent=win), small=True).pack(
            side="left", padx=(0, 6)
        )
        self._btn(
            foot,
            "View Receipt",
            lambda: (tree.selection() and self._open_receipt_viewer_for_tx_id(tree.selection()[0], parent=win)),
            small=True,
        ).pack(side="left", padx=(0, 6))
        self._btn(foot, "Download CSV", export_shown_csv, small=True).pack(side="left")
        self._btn(foot, "Close", win.destroy, small=True).pack(side="right", padx=(6, 0))
        self._btn(foot, "Delete Entry", del_sel, danger=True, small=True).pack(side="right")

        self._register_window_refresher(win, refresh_all_exp)
        refresh_all_exp()

    def open_cash_in_hand_transactions_window(self) -> None:
        """
        Dedicated window listing all Cash in Hand transactions (both cash expenses and cash income),
        with live Cash in Hand balance summary, search/filter, inline edit/delete, receipt view, and CSV export.
        """
        win, outer = self._create_themed_dialog(
            "View All Cash in Hand Transactions",
            1060,
            640,
            resizable=True,
            modal=False,
            singleton_key="view_cash_in_hand_txs",
        )
        if getattr(win, "_built", False):
            self.refresh_all()
            return
        setattr(win, "_built", True)

        body = tk.Frame(outer, bg=SURFACE)
        body.pack(fill="both", expand=True, padx=10, pady=8)

        ctrl_card = self._card(body, bg=BG, border_color=CTRL_BORDER, parent_bg=SURFACE)
        ctrl_card.pack(fill="x", pady=(0, 8))

        filter_var = tk.StringVar(value="All Cash")
        search_var = tk.StringVar(value="")
        sort_state: dict[str, Any] = {"col": "date", "desc": True}

        r1 = tk.Frame(ctrl_card.body, bg=BG)
        r1.pack(fill="x", padx=6, pady=4)
        tk.Label(r1, text="Show:", bg=BG, fg=MUTED, font=self._font(-1, bold=True)).pack(side="left", padx=(0, 4))
        self._dropdown(
            r1,
            filter_var,
            ["All Cash", "Expenses Only", "Income Only"],
            width=15,
            on_select=lambda _v: refresh_cash_txs(),
        ).pack(side="left", padx=(0, 12))
        tk.Label(r1, text="Search:", bg=BG, fg=MUTED, font=self._font(-1, bold=True)).pack(side="left", padx=(0, 4))
        e_search = self._entry(r1, search_var, width=26)
        e_search.pack(side="left", fill="x", expand=True, padx=(0, 8))
        e_search.bind_entry("<KeyRelease>", lambda _e: refresh_cash_txs())

        sum_lbl = tk.Label(
            body,
            text="",
            bg=SURFACE2,
            fg=ACCENT,
            font=self._font(-1, bold=True),
            anchor="w",
            padx=10,
            pady=6,
        )
        sum_lbl.pack(fill="x", pady=(0, 8))

        cols = ("date", "kind", "merchant", "category", "notes", "amount")
        col_labels = {
            "date": "Date",
            "kind": "Type",
            "merchant": "Paid To / From",
            "category": "Category",
            "notes": "Notes / Receipt",
            "amount": "Amount",
        }
        tree_wrap = tk.Frame(body, bg=SURFACE)
        tree_wrap.pack(fill="both", expand=True, pady=(0, 8))
        tree = ttk.Treeview(tree_wrap, columns=cols, show="headings", selectmode="browse")
        widths = {"date": 100, "kind": 90, "merchant": 240, "category": 180, "notes": 250, "amount": 115}
        for c in cols:
            tree.heading(c, text=col_labels[c], command=lambda col=c: on_sort(col))
            tree.column(c, width=widths[c], anchor="e" if c == "amount" else "w")
        sb = ttk.Scrollbar(tree_wrap, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=sb.set)
        tree.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        tree.tag_configure("inc_row", foreground=ACCENT)
        tree.tag_configure("exp_row", foreground=FG)

        displayed_txs: list[dict[str, Any]] = []

        def on_sort(col: str) -> None:
            if sort_state["col"] == col:
                sort_state["desc"] = not sort_state["desc"]
            else:
                sort_state["col"] = col
                sort_state["desc"] = col in ("date", "amount")
            refresh_cash_txs()

        def refresh_cash_txs() -> None:
            sym = self._sym()
            acodes_cash = get_category_account_codes(self.data)
            cat_map = {
                c["id"]: (f"{acodes_cash[c['id']]}  {c['name']}" if c["id"] in acodes_cash else c["name"])
                for c in self.data.get("categories", [])
                if not c.get("deletedAt")
            }
            bank_map = {
                b["id"]: format_account_label(b)
                for b in self.data.get("banks", [])
                if not b.get("deletedAt")
            }
            cash_bank_ids = {
                b["id"]
                for b in self.data.get("banks", [])
                if not b.get("deletedAt") and str(b.get("accountType", "")).strip() == "Cash in Hand"
            }
            bal_info = compute_account_balances(self.data)
            cash_bal = float(bal_info.get("cashInHandTotal", 0.0))

            flt = filter_var.get().strip()
            q = search_var.get().strip().lower()
            rows: list[tuple[dict[str, Any], str, str, str, float]] = []
            tot_in = 0.0
            tot_out = 0.0
            for t in self.data.get("transactions", []):
                if t.get("deletedAt"):
                    continue
                pm = str(t.get("paymentMethod") or "").strip().lower()
                bid = str(t.get("bankId") or "")
                is_cash = (pm == "cash") or (bid in cash_bank_ids and pm not in ("credit", "debit", "check", "ach", "wire"))
                if not is_cash:
                    continue
                ttype = str(t.get("type") or "expense").lower()
                if flt == "Expenses Only" and ttype != "expense":
                    continue
                if flt == "Income Only" and ttype != "income":
                    continue
                amt = float(t.get("amount", 0.0))
                if ttype == "income":
                    tot_in += amt
                else:
                    tot_out += amt
                cat_nm = (
                    str(t.get("incomeKind") or cat_map.get(t.get("categoryId", ""), "Income"))
                    if ttype == "income"
                    else cat_map.get(t.get("categoryId", ""), "Misc")
                )
                kind_lbl = "Income" if ttype == "income" else "Expense"
                note_txt = str(t.get("notes") or t.get("paymentLabel") or "")
                if t.get("receiptId"):
                    note_txt = f"📎 {note_txt}" if note_txt else "📎 Receipt"
                if q:
                    hay = f"{t.get('date', '')} {t.get('merchant', '')} {cat_nm} {note_txt} {kind_lbl}".lower()
                    if q not in hay:
                        continue
                rows.append((t, kind_lbl, cat_nm, note_txt, amt))

            scol = sort_state["col"]
            sdesc = bool(sort_state["desc"])
            if scol == "date":
                rows.sort(key=lambda r: (r[0].get("date", ""), r[0].get("updatedAt", 0)), reverse=sdesc)
            elif scol == "kind":
                rows.sort(key=lambda r: r[1].lower(), reverse=sdesc)
            elif scol == "merchant":
                rows.sort(key=lambda r: str(r[0].get("merchant", "")).lower(), reverse=sdesc)
            elif scol == "category":
                rows.sort(key=lambda r: r[2].lower(), reverse=sdesc)
            elif scol == "notes":
                rows.sort(key=lambda r: r[3].lower(), reverse=sdesc)
            elif scol == "amount":
                rows.sort(key=lambda r: r[4], reverse=sdesc)

            for item in tree.get_children():
                tree.delete(item)
            displayed_txs.clear()
            for t, kind_lbl, cat_nm, note_txt, amt in rows:
                displayed_txs.append(t)
                t_sym = symbol_from_currency_code(get_tx_currency(t, self.data))
                sign_amt = f"+{format_money(amt, t_sym)}" if kind_lbl == "Income" else f"-{format_money(amt, t_sym)}"
                tree.insert(
                    "",
                    "end",
                    iid=t["id"],
                    values=(t.get("date", ""), kind_lbl, t.get("merchant", ""), cat_nm, note_txt, sign_amt),
                    tags=("inc_row" if kind_lbl == "Income" else "exp_row",),
                )

            self._update_sort_headings(tree, col_labels, scol, sdesc)
            sum_lbl.config(
                text=(
                    f"Cash in Hand Balance: {format_money(cash_bal, sym)}   ·   "
                    f"Entries Shown: {len(rows)}   ·   "
                    f"Cash In: +{format_money(tot_in, sym)}   ·   "
                    f"Cash Out: -{format_money(tot_out, sym)}"
                )
            )

        def edit_sel(_e: Any = None) -> None:
            sel = tree.selection()
            if not sel:
                self._info("Select a Transaction", "Click a Cash transaction first to edit it.", parent=win)
                return
            tr = next((t for t in self.data.get("transfers", []) if t["id"] == sel[0] and not t.get("deletedAt")), None)
            if tr:
                self.open_log_transfer_dialog(existing=tr, parent=win)
                return
            tx = next((t for t in self.data.get("transactions", []) if t["id"] == sel[0] and not t.get("deletedAt")), None)
            if not tx:
                return
            if str(tx.get("type", "expense")).lower() == "income":
                self.open_add_income_dialog(existing=tx, parent=win)
            else:
                self.open_enter_expense_dialog(existing=tx, parent=win)

        def del_sel() -> None:
            sel = tree.selection()
            if not sel:
                self._info("Select a Transaction", "Click a Cash transaction first to delete it.", parent=win)
                return
            tr = next((t for t in self.data.get("transfers", []) if t["id"] == sel[0] and not t.get("deletedAt")), None)
            if tr:
                recip = str(tr.get("recipientName") or tr.get("purpose") or "External Transfer")
                if not self._ask_yesno(
                    "Delete Transfer",
                    f"Delete '{recip}' ({format_money(tr['amount'], self._sym())})?",
                    warning=True,
                    parent=win,
                ):
                    return
                now = now_ms()
                tr["deletedAt"] = now
                tr["updatedAt"] = now
                self.persist(f"Deleted transfer '{recip}'.")
                return
            tx = next((t for t in self.data.get("transactions", []) if t["id"] == sel[0] and not t.get("deletedAt")), None)
            if not tx:
                return
            if not self._ask_yesno(
                "Delete Cash Transaction",
                f"Delete '{tx['merchant']}' ({format_money(tx['amount'], self._sym())})?",
                warning=True,
                parent=win,
            ):
                return
            now = now_ms()
            tx["deletedAt"] = now
            tx["updatedAt"] = now
            self.persist(f"Deleted Cash in Hand transaction '{tx['merchant']}'.")

        def export_shown_csv() -> None:
            if not displayed_txs:
                self._info("Nothing to Export", "No Cash in Hand transactions match the current view.", parent=win)
                return
            out = filedialog.asksaveasfilename(
                parent=win,
                title=f"Export {len(displayed_txs)} Cash in Hand Transactions to CSV",
                defaultextension=".csv",
                initialfile=f"clearbudget-cash-in-hand-{today_iso()}.csv",
                filetypes=[("CSV Spreadsheet", "*.csv")],
            )
            if not out:
                return
            cnt = export_transactions_csv(self.data, Path(out), transactions=displayed_txs)
            self._info("Export Complete", f"Saved {cnt} Cash in Hand transactions to:\n{out}", parent=win)

        def add_cash_expense() -> None:
            self.open_enter_expense_dialog(parent=win)
            if hasattr(self, "_expense_pm_var"):
                self._expense_pm_var.set("Cash in Hand")
            if hasattr(self, "_expense_sync_method"):
                self._expense_sync_method("Cash in Hand")

        tree.bind("<Double-1>", edit_sel)

        foot = tk.Frame(body, bg=SURFACE)
        foot.pack(fill="x")
        self._btn(foot, "+ Add Cash Expense", add_cash_expense, primary=True, small=True).pack(side="left", padx=(0, 6))
        self._btn(foot, "Edit Entry", edit_sel, small=True).pack(side="left", padx=(0, 6))
        self._btn(foot, "Recategorize", lambda: self._recategorize_from_tree(tree, parent=win), small=True).pack(
            side="left", padx=(0, 6)
        )
        self._btn(
            foot,
            "View Receipt",
            lambda: (tree.selection() and self._open_receipt_viewer_for_tx_id(tree.selection()[0], parent=win)),
            small=True,
        ).pack(side="left", padx=(0, 6))
        self._btn(foot, "Download CSV", export_shown_csv, small=True).pack(side="left")
        self._btn(foot, "Close", win.destroy, small=True).pack(side="right", padx=(6, 0))
        self._btn(foot, "Delete Entry", del_sel, danger=True, small=True).pack(side="right")

        self._cash_in_hand_tree = tree
        self._register_window_refresher(win, refresh_cash_txs)
        refresh_cash_txs()

    # ------------------------------------------------------------------
    # Shared Sorting, Instrument Formatting & Receipt Viewer Helpers
    # ------------------------------------------------------------------
    def _update_sort_headings(
        self, tree: ttk.Treeview, labels: dict[str, str], active_col: str, descending: bool
    ) -> None:
        arrow = " ▼" if descending else " ▲"
        for cid, base_lbl in labels.items():
            tree.heading(cid, text=f"{base_lbl}{arrow}" if cid == active_col else base_lbl)

    def _toggle_sort_state(self, current: tuple[str, bool], col: str) -> tuple[str, bool]:
        cur_col, cur_desc = current
        if cur_col == col:
            return (col, not cur_desc)
        return (col, col in ("date", "amount"))

    def _format_payment_instrument(
        self, tx: dict[str, Any], card_map: dict[str, str], bank_map: dict[str, str]
    ) -> str:
        pm = str(tx.get("paymentMethod", "")).lower()
        chk = str(tx.get("checkNumber", "")).strip()
        if pm == "cash":
            return "Paid Cash"
        if pm == "debit":
            bname = bank_map.get(tx.get("bankId") or "", "")
            return f"Debit ({bname})" if bname else "Debit Card"
        if pm == "check":
            bname = bank_map.get(tx.get("bankId") or "", "")
            chk_part = f"Check #{chk}" if chk else "Check"
            return f"{chk_part} ({bname})" if bname else chk_part
        if pm == "ach":
            bname = bank_map.get(tx.get("bankId") or "", "")
            return f"ACH ({bname})" if bname else "ACH"
        if pm == "wire":
            bname = bank_map.get(tx.get("bankId") or "", "")
            return f"Wire ({bname})" if bname else "Wire"
        if pm == "credit":
            cname = card_map.get(tx.get("creditCardId") or "", "")
            return f"Credit ({cname})" if cname else "Credit Card"
        if pm == "card":
            cname = card_map.get(tx.get("creditCardId") or "", "") or bank_map.get(tx.get("bankId") or "", "")
            return f"Card ({cname})" if cname else "Credit Card"
        if tx.get("creditCardId"):
            return card_map.get(tx["creditCardId"], "Credit Card")
        if tx.get("bankId"):
            return bank_map.get(tx["bankId"], "Bank")
        return "Checking / Cash"

    def _open_receipt_viewer_for_tx_id(self, tx_id: str, parent: tk.Misc | None = None) -> None:
        tx = next((t for t in self.data["transactions"] if t["id"] == tx_id), None)
        if not tx or not tx.get("receiptId"):
            self._info("No Receipt Photo", "The selected entry does not have an attached receipt photo.", parent=parent)
            return
        rcpt = next((r for r in self.data.get("receipts", []) if r["id"] == tx["receiptId"]), None)
        if not rcpt:
            self._info("Missing Receipt", "Receipt photo was not found in this local vault.", parent=parent)
            return

        win, outer = self._create_themed_dialog(
            f"Local Receipt Photo — {tx['merchant']}", 580, 660, resizable=True, parent=parent
        )
        data_url = rcpt.get("dataUrl", "")
        if "," in data_url:
            raw = base64.b64decode(data_url.split(",", 1)[1])
            img = Image.open(io.BytesIO(raw))
            img.thumbnail((520, 400), Image.Resampling.LANCZOS)
            photo = ImageTk.PhotoImage(img)
            self._photo_refs.append(photo)
            tk.Label(outer, image=photo, bg=BG).pack(padx=10, pady=10)

        tk.Label(outer, text="Text Read From Receipt Photo:", bg=SURFACE, fg=MUTED, font=self._font(-1)).pack(
            anchor="w", padx=10
        )
        txt = tk.Text(outer, height=9, bg=BG, fg=FG, relief="flat", font=self._font(-1))
        txt.insert("1.0", rcpt.get("ocrText", "(No text stored)"))
        txt.config(state="disabled")
        txt.pack(fill="both", expand=True, padx=10, pady=(4, 8))

        def delete_receipt_photo() -> None:
            if not self._ask_yesno(
                "Delete Receipt Photo",
                f"Remove the attached receipt photo from '{tx['merchant']}'?",
                warning=True,
                parent=win,
            ):
                return
            now = now_ms()
            rcpt["deletedAt"] = now
            rcpt["updatedAt"] = now
            tx["receiptId"] = None
            tx["updatedAt"] = now
            win.destroy()
            self.persist(f"Deleted receipt photo from '{tx['merchant']}'.")

        v_foot = tk.Frame(outer, bg=SURFACE)
        v_foot.pack(fill="x", padx=10, pady=(0, 10))
        self._btn(v_foot, "Delete Receipt Photo", delete_receipt_photo, danger=True, small=True).pack(side="left")
        self._btn(v_foot, "Close", win.destroy, small=True).pack(side="right")

    # ------------------------------------------------------------------
    # ACTION 2A: EXPENSES (Date, To, Type, Amount, Payment Method, Scan/Upload Receipt)
    # ------------------------------------------------------------------
    def open_enter_expense_dialog(
        self,
        existing: dict[str, Any] | None = None,
        existing_recurring: dict[str, Any] | None = None,
        default_repeat_monthly: bool = False,
        default_mode: str = "regular",
        default_cat_id: str | None = None,
        parent: tk.Misc | None = None,
    ) -> None:
        sym_clean = self._sym().strip() or "$"
        is_edit_rec = existing_recurring is not None
        dlg_title = (
            "Edit Auto-Monthly Regular Expense"
            if is_edit_rec
            else ("Edit Expense" if existing else "Enter Expense")
        )
        win, outer = self._create_themed_dialog(dlg_title, 740, 735, parent=parent)
        body = tk.Frame(outer, bg=SURFACE)
        body.pack(fill="both", expand=True, padx=16, pady=12)

        src_obj = existing_recurring if is_edit_rec else existing

        # Determine initial mode: Regular Expense (default) vs Fixed / Recurring Expense
        init_is_fixed = (not is_edit_rec) and (default_mode == "fixed")
        if not is_edit_rec and existing and existing.get("categoryId"):
            ex_cat = next(
                (c for c in self.data.get("categories", []) if c["id"] == existing["categoryId"] and not c.get("deletedAt")),
                None,
            )
            if ex_cat and ex_cat.get("isFixedCost"):
                init_is_fixed = True

        # Find any active linked recurring regular expense rule when editing a transaction
        linked_rec: dict[str, Any] | None = existing_recurring
        if linked_rec is None and existing and existing.get("recurringExpenseId"):
            linked_rec = next(
                (
                    r
                    for r in self.data.get("recurringExpenses", [])
                    if r["id"] == existing["recurringExpenseId"] and not r.get("deletedAt")
                ),
                None,
            )

        exp_mode_var = tk.StringVar(value="fixed" if init_is_fixed else "regular")
        mode_row = tk.Frame(body, bg=SURFACE)
        mode_row.pack(fill="x", pady=(0, 4))
        mode_hint_lbl = tk.Label(
            body, text="", bg=SURFACE, fg=MUTED, font=self._font(-2), anchor="w", justify="left", wraplength=650
        )
        mode_hint_lbl.pack(fill="x", pady=(0, 6))

        active_banks = sorted(
            [b for b in self.data.get("banks", []) if not b.get("deletedAt")],
            key=lambda b: format_account_label(b).lower(),
        )
        active_cards = sorted(
            [c for c in self.data.get("creditCards", []) if not c.get("deletedAt")],
            key=lambda c: format_card_label(c).lower(),
        )
        bank_obj_by_id = {b["id"]: b for b in active_banks}
        card_obj_by_id = {c["id"]: c for c in active_cards}

        cash_hand_banks = [b for b in active_banks if str(b.get("accountType", "")).strip() == "Cash in Hand"]
        cash_hand_id = cash_hand_banks[0]["id"] if cash_hand_banks else ""
        brok_cash_banks = [
            b for b in active_banks if str(b.get("accountType", "")).strip() in ("Brokerage Cash", "Brokerage")
        ]
        brok_last4s = {re.sub(r"\D", "", str(b.get("last4") or ""))[-4:] for b in brok_cash_banks if b.get("last4")}
        # Avoid duplicate Debit entries when a Debit card shares the same last4 as a Brokerage Cash account
        standalone_debit_banks = [
            b
            for b in active_banks
            if str(b.get("accountType", "")).strip() == "Debit"
            and (
                not b.get("last4")
                or re.sub(r"\D", "", str(b.get("last4") or ""))[-4:] not in brok_last4s
            )
        ]
        debit_banks = brok_cash_banks + standalone_debit_banks
        checking_savings_banks = [
            b for b in active_banks if str(b.get("accountType", "")).strip() in ("Checking", "Savings", "CD")
        ]
        # Place Brokerage Cash check-writing accounts above Checking/Savings accounts; both allow Check #
        bank_check_banks = brok_cash_banks + checking_savings_banks
        ira_banks = [b for b in active_banks if str(b.get("accountType", "")).strip() == "IRA"]

        def _fmt_brok_atm_label(b: dict[str, Any]) -> str:
            l4 = re.sub(r"\D", "", str(b.get("last4") or ""))[-4:]
            nm = str(b.get("name") or "").strip()
            if l4 and nm:
                return f"Brokerage Cash - ATM - {l4} ({nm})"
            if l4:
                return f"Brokerage Cash - ATM - {l4}"
            return f"Brokerage Cash - ATM — {format_account_label(b)}"

        def _fmt_ira_label(b: dict[str, Any]) -> str:
            l4 = re.sub(r"\D", "", str(b.get("last4") or ""))[-4:]
            nm = str(b.get("name") or "").strip()
            low_nm = nm.lower()
            if not l4 and low_nm in ("", "ira", "ira cash"):
                return "IRA"
            if l4 and low_nm in ("", "ira", "ira cash"):
                return f'IRA "{l4}"'
            if l4:
                return f'IRA "{l4}" ({nm})'
            return f"IRA ({nm})"

        # Build unified PAYMENT METHOD choices directly from user's accounts & cards
        # (replaces the old separate "Entity / Card Used" dropdown; ACH lives in Log Transfers)
        pm_choices: list[str] = []
        pm_entry_meta: dict[str, dict[str, str]] = {}

        def _add_pm(label: str, mode: str, bank_id: str = "", card_id: str = "") -> None:
            key = label
            n = 2
            while key in pm_entry_meta:
                key = f"{label} ({n})"
                n += 1
            pm_choices.append(key)
            pm_entry_meta[key] = {"mode": mode, "bankId": bank_id, "cardId": card_id, "label": key}

        # 1) Cash in Hand (wallet cash only — never a brokerage/debit account)
        _add_pm("Cash in Hand", "cash", bank_id=cash_hand_id)

        # 2) Debit (Brokerage Cash debit + standalone Debit cards, deduplicated)
        if debit_banks:
            for b in debit_banks:
                _add_pm(f"Debit — {format_account_label(b)}", "debit", bank_id=b["id"])
        else:
            _add_pm("Debit Card", "debit")

        # 3) Credit Cards
        if active_cards:
            for c in active_cards:
                _add_pm(f"Credit Card — {format_card_label(c)}", "credit", card_id=c["id"])
        else:
            _add_pm("Credit Card", "credit")

        # 4) Bank / Check (Brokerage Cash check-writing first, then Checking/Savings — all allow Check #)
        if bank_check_banks:
            for b in bank_check_banks:
                _add_pm(f"Bank / Check — {format_account_label(b)}", "check", bank_id=b["id"])
        else:
            _add_pm("Bank / Check", "check")

        # 5) Wire
        wire_banks = checking_savings_banks + brok_cash_banks
        if wire_banks:
            for b in wire_banks:
                _add_pm(f"Wire — {format_account_label(b)}", "wire", bank_id=b["id"])
        else:
            _add_pm("Wire", "wire")

        # 6) Brokerage Cash - ATM (withdrawn via Debit Card at an ATM)
        if brok_cash_banks:
            for b in brok_cash_banks:
                _add_pm(_fmt_brok_atm_label(b), "brokerage", bank_id=b["id"])
        else:
            _add_pm("Brokerage Cash - ATM", "brokerage")

        # 7) IRA (displayed cleanly as "IRA" instead of "IRA Cash — IRA Cash")
        if ira_banks:
            for b in ira_banks:
                _add_pm(_fmt_ira_label(b), "ira", bank_id=b["id"])
        else:
            _add_pm("IRA", "ira")

        def _find_pm_choice(code: str, bank_id: str = "", card_id: str = "") -> str:
            c_low = (code or "").strip().lower()
            if c_low == "card":
                c_low = "debit" if (bank_id and not card_id) else "credit"
            if c_low == "cash":
                return "Cash in Hand"
            if card_id:
                for lbl, m in pm_entry_meta.items():
                    if m["cardId"] == card_id:
                        return lbl
            if bank_id:
                for lbl, m in pm_entry_meta.items():
                    if m["mode"] == c_low and m["bankId"] == bank_id:
                        return lbl
                for lbl, m in pm_entry_meta.items():
                    if m["bankId"] == bank_id:
                        return lbl
            for lbl, m in pm_entry_meta.items():
                if m["mode"] == c_low:
                    return lbl
            return pm_choices[0]

        if src_obj is None:
            init_pm_label = ""
        else:
            init_code = str(src_obj.get("paymentMethod", "credit")).lower()
            init_bid = str(src_obj.get("bankId", "") or "")
            init_cid = str(src_obj.get("creditCardId", "") or "")
            if init_bid and init_bid in bank_obj_by_id:
                b_atype = str(bank_obj_by_id[init_bid].get("accountType", "")).strip()
                if init_code not in ("brokerage", "ira", "cash", "check", "wire", "debit"):
                    if b_atype in ("Brokerage", "Brokerage Cash"):
                        init_code = "brokerage"
                    elif b_atype == "IRA":
                        init_code = "ira"
                    elif b_atype == "Cash in Hand":
                        init_code = "cash"
            init_pm_label = _find_pm_choice(init_code, bank_id=init_bid, card_id=init_cid)

        init_date_val = (
            str(existing_recurring.get("startDate", today_iso()))
            if is_edit_rec and existing_recurring is not None
            else (str(existing.get("date", today_iso())) if existing else today_iso())
        )
        date_var = tk.StringVar(value=init_date_val)
        paid_to_var = tk.StringVar(value=str(src_obj.get("merchant", "")) if src_obj else "")
        amt_var = tk.StringVar(value=f"{float(src_obj.get('amount', 0.0)):.2f}" if src_obj else "")
        pm_var = tk.StringVar(value=init_pm_label)
        check_num_var = tk.StringVar(value=str(src_obj.get("checkNumber", "")) if src_obj else "")

        init_repeat = bool(
            (is_edit_rec and existing_recurring and existing_recurring.get("active", True))
            or (linked_rec is not None and linked_rec.get("active", True))
            or (not existing and not is_edit_rec and default_repeat_monthly)
        )
        try:
            default_dom = dt.date.fromisoformat(init_date_val).day
        except ValueError:
            default_dom = dt.date.today().day
        init_dom = int(linked_rec.get("dayOfMonth", default_dom)) if linked_rec else default_dom
        repeat_monthly_var = tk.BooleanVar(value=init_repeat)
        repeat_day_var = tk.StringVar(value=str(init_dom))

        cat_id_by_label: dict[str, str] = {}
        cat_label_by_id: dict[str, str] = {}
        cat_obj_by_label: dict[str, dict[str, Any]] = {}
        cat_var = tk.StringVar(value="")
        last_auto_fixed: dict[str, str] = {"name": "", "amt": ""}
        EMPTY_FIXED_PLACEHOLDER = "(No Fixed Categories Yet — click + Add)"

        receipt_holder: dict[str, Any] = {
            "dataUrl": None,
            "ocrText": "",
            "photoRef": None,
            "existingReceiptId": existing.get("receiptId") if existing else None,
        }
        scan_status_var = tk.StringVar(
            value="Receipt already attached." if receipt_holder["existingReceiptId"] else "Optional — scan or upload receipt offline."
        )

        # Unified PAYMENT METHOD at top (no separate "Entity / Card Used" dropdown),
        # optional ACH From/To + Other transfer fields right below when ACH is chosen,
        # then DATE (or FREQUENCY + DUE DAY for Fixed), TO, TYPE (+ Add/Edit/Del), AMOUNT, RECEIPT, REPEAT
        form = tk.Frame(body, bg=SURFACE)
        form.pack(fill="x", pady=(2, 4))
        form.columnconfigure(1, weight=1)

        sync_method_ref: dict[str, Any] = {"fn": None}

        tk.Label(form, text="PAYMENT METHOD:", bg=SURFACE, fg=FG, font=self._font(0, bold=True)).grid(
            row=0, column=0, sticky="w", pady=5, padx=(0, 12)
        )
        pm_host = tk.Frame(form, bg=SURFACE)
        pm_host.grid(row=0, column=1, sticky="ew", pady=5)
        pm_drop = self._dropdown(
            pm_host,
            pm_var,
            pm_choices,
            width=30,
            on_select=lambda v: callable(sync_method_ref.get("fn")) and sync_method_ref["fn"](v),
        )
        pm_drop.pack(side="left", fill="x", expand=True)
        chk_lbl = tk.Label(pm_host, text="Check #:", bg=SURFACE, fg=MUTED, font=self._font(-1))
        chk_ent = self._entry(pm_host, check_num_var, width=10)

        date_lbl = tk.Label(form, text="DATE:", bg=SURFACE, fg=FG, font=self._font(0, bold=True))
        e_date = self._entry(form, date_var, width=28)

        fx_freq_var = tk.StringVar(value="Monthly")
        fx_due_var = tk.StringVar(value="")
        fx_log_now_var = tk.BooleanVar(value=True)
        fx_freq_lbl = tk.Label(form, text="FREQUENCY:", bg=SURFACE, fg=FG, font=self._font(0, bold=True))
        fx_freq_drop = self._dropdown(form, fx_freq_var, [lbl for _, lbl in FIXED_FREQUENCIES], width=28)
        fx_due_lbl = tk.Label(form, text="DUE DAY / DATE:", bg=SURFACE, fg=FG, font=self._font(0, bold=True))
        e_fx_due = self._entry(form, fx_due_var, width=28)

        to_lbl = tk.Label(form, text="TO:", bg=SURFACE, fg=FG, font=self._font(0, bold=True))
        to_lbl.grid(row=4, column=0, sticky="w", pady=5, padx=(0, 12))
        e_paid = self._entry(form, paid_to_var, width=28)
        e_paid.grid(row=4, column=1, sticky="ew", pady=5)

        type_lbl = tk.Label(form, text="TYPE:", bg=SURFACE, fg=FG, font=self._font(0, bold=True))
        type_lbl.grid(row=5, column=0, sticky="w", pady=5, padx=(0, 12))
        type_ctrl = tk.Frame(form, bg=SURFACE)
        type_ctrl.grid(row=5, column=1, sticky="ew", pady=5)

        def is_cash_advance_type(lbl: str | None = None) -> bool:
            s = (lbl if lbl is not None else cat_var.get()).strip().lower()
            return ("cash advance" in s) or ("withdrawal" in s)

        sub_type_var = tk.StringVar(value=str(existing.get("fixedSubType", "")) if existing else "")
        sub_type_lbl = tk.Label(form, text="SUB-TYPE:", bg=SURFACE, fg=FG, font=self._font(0, bold=True))
        sub_type_drop = self._dropdown(form, sub_type_var, [], width=30)

        def refresh_subtype_row() -> None:
            sub_type_lbl.grid_forget()
            sub_type_drop.grid_forget()
            if exp_mode_var.get() != "fixed":
                return
            cobj = cat_obj_by_label.get(cat_var.get().strip())
            key = (str(cobj.get("name", "")) if cobj else re.sub(r"^\d{4}\s+", "", cat_var.get())).strip().lower()
            opts = FIXED_SUBTYPE_OPTIONS.get(key)
            if not opts:
                return
            lbl_txt = "MEMBERSHIP TYPE:" if key == "memberships" else "HIRED HELP TYPE:"
            sub_type_lbl.config(text=lbl_txt)
            sub_type_drop.set_values(list(opts))
            if sub_type_var.get() not in opts:
                pref_sub = str(cobj.get("fixedSubType", "")) if cobj else ""
                sub_type_var.set(pref_sub if pref_sub in opts else opts[0])
            sub_type_lbl.grid(row=6, column=0, sticky="w", pady=5, padx=(0, 12))
            sub_type_drop.grid(row=6, column=1, sticky="ew", pady=5)

        def _populate_fixed_fields_from_cat(cobj: dict[str, Any] | None) -> None:
            if not cobj:
                return
            cur_to = paid_to_var.get().strip()
            pref_payee = str(cobj.get("defaultPayee") or cobj.get("name") or "")
            if not cur_to or cur_to == last_auto_fixed["name"]:
                paid_to_var.set(pref_payee)
                last_auto_fixed["name"] = pref_payee
            cur_amt = amt_var.get().strip()
            bud = float(cobj.get("monthlyBudget", 0.0))
            if bud > 0 and (not cur_amt or cur_amt == last_auto_fixed["amt"]):
                amt_txt = f"{bud:.2f}"
                amt_var.set(amt_txt)
                last_auto_fixed["amt"] = amt_txt
            elif bud == 0 and cur_amt == last_auto_fixed["amt"] and last_auto_fixed["amt"]:
                amt_var.set("")
                last_auto_fixed["amt"] = ""
            fcode = str(cobj.get("frequency") or "monthly")
            fx_freq_var.set(FIXED_FREQUENCY_LABEL.get(fcode, "Monthly"))
            due_txt = str(cobj.get("nextDueDate") or (cobj.get("dueDay") if int(cobj.get("dueDay") or 0) > 0 else ""))
            fx_due_var.set(due_txt)
            if not existing:
                pm_c = str(cobj.get("defaultPaymentMethod") or "").lower()
                if pm_c or cobj.get("defaultBankId") or cobj.get("defaultCreditCardId"):
                    pm_var.set(
                        _find_pm_choice(
                            pm_c or "credit",
                            bank_id=str(cobj.get("defaultBankId") or ""),
                            card_id=str(cobj.get("defaultCreditCardId") or ""),
                        )
                    )

        def on_type_selected(chosen: str) -> None:
            if exp_mode_var.get() == "fixed":
                _populate_fixed_fields_from_cat(cat_obj_by_label.get(chosen))
            else:
                low_ch = chosen.strip().lower()
                if "stock purchase" in low_ch and "ira" in low_ch:
                    pm_var.set(_find_pm_choice("ira"))
                elif "stock purchase" in low_ch:
                    pm_var.set(_find_pm_choice("brokerage"))
            refresh_subtype_row()
            if callable(sync_method_ref.get("fn")):
                sync_method_ref["fn"]()

        type_drop = self._dropdown(type_ctrl, cat_var, [], width=22, on_select=on_type_selected)
        type_drop.pack(side="left", fill="x", expand=True, padx=(0, 6))

        def refresh_type_dropdown(select_name: str | None = None, select_id: str | None = None) -> None:
            is_fx = exp_mode_var.get() == "fixed"
            acodes = get_category_account_codes(self.data)
            filtered = sorted(
                [
                    c
                    for c in self.data.get("categories", [])
                    if not c.get("deletedAt")
                    and c.get("kind", "expense") == "expense"
                    and bool(c.get("isFixedCost", False)) == is_fx
                ],
                key=lambda c: (int(acodes.get(c["id"], "9999")), str(c.get("name", "")).lower()),
            )
            cat_id_by_label.clear()
            cat_label_by_id.clear()
            cat_obj_by_label.clear()
            for c in filtered:
                nm = str(c.get("name", "")).strip()
                if not nm:
                    continue
                code = acodes.get(c["id"], "")
                disp = f"{code}  {nm}" if code else nm
                cat_id_by_label[disp] = c["id"]
                cat_label_by_id[c["id"]] = disp
                cat_obj_by_label[disp] = c
            labels = list(cat_id_by_label.keys())
            if not labels:
                labels = [EMPTY_FIXED_PLACEHOLDER] if is_fx else ["Misc"]
            type_drop.set_values(labels)
            target_lbl = ""
            if select_id and select_id in cat_label_by_id:
                target_lbl = cat_label_by_id[select_id]
            elif select_name and select_name in labels:
                target_lbl = select_name
            elif select_name:
                match_disp = next(
                    (lbl for lbl, co in cat_obj_by_label.items() if str(co.get("name", "")).strip() == select_name),
                    "",
                )
                target_lbl = match_disp
            elif cat_var.get() in labels:
                target_lbl = cat_var.get()
            else:
                target_lbl = ""
            cat_var.set(target_lbl)

        def add_type_item() -> None:
            is_fx = exp_mode_var.get() == "fixed"
            if is_fx:
                before_ids = {c["id"] for c in self.data.get("categories", [])}

                def _after_add() -> None:
                    new_c = next(
                        (c for c in self.data.get("categories", []) if c["id"] not in before_ids and not c.get("deletedAt")),
                        None,
                    )
                    refresh_type_dropdown(select_id=new_c["id"] if new_c else None)
                    if new_c:
                        on_type_selected(str(new_c.get("name", "")))

                self.open_category_dialog(default_fixed=True, parent=win, on_saved=_after_add)
                return

            new_name = self._ask_string("Add Regular Expense Type", "New regular expense category name:", parent=win)
            if not new_name or not new_name.strip():
                return
            cname = new_name.strip()
            now = now_ms()
            cid = generate_id("cat")
            self.data.setdefault("categories", []).append(
                {
                    "id": cid,
                    "name": cname,
                    "emoji": "",
                    "color": ACCENT,
                    "monthlyBudget": 0.0,
                    "rollover": False,
                    "kind": "expense",
                    "isFixedCost": False,
                    "updatedAt": now,
                    "deviceId": self.data["settings"]["deviceId"],
                }
            )
            self.persist(f"Added regular expense type '{cname}'.")
            refresh_type_dropdown(select_id=cid)

        def edit_type_item() -> None:
            cur_lbl = cat_var.get().strip()
            cobj = cat_obj_by_label.get(cur_lbl)
            if not cobj:
                self._info("Nothing to Edit", "Click '+ Add' first to create a category.", parent=win)
                return
            if exp_mode_var.get() == "fixed":
                self.open_category_dialog(
                    existing=cobj,
                    parent=win,
                    on_saved=lambda: refresh_type_dropdown(select_id=cobj["id"]),
                )
                return
            new_name = self._ask_string(
                "Edit Regular Expense Type", "Rename regular expense category:", initial=str(cobj.get("name", "")), parent=win
            )
            if not new_name or not new_name.strip():
                return
            cobj["name"] = new_name.strip()
            cobj["updatedAt"] = now_ms()
            self.persist(f"Renamed expense type to '{cobj['name']}'.")
            refresh_type_dropdown(select_id=cobj["id"])

        def del_type_item() -> None:
            cur_lbl = cat_var.get().strip()
            cobj = cat_obj_by_label.get(cur_lbl)
            if not cobj:
                return
            kind_txt = "Fixed Cost" if exp_mode_var.get() == "fixed" else "Regular Expense"
            if not self._ask_yesno(
                f"Delete {kind_txt} Type", f"Delete '{cobj['name']}' from the dropdown?", warning=True, parent=win
            ):
                return
            now = now_ms()
            cobj["deletedAt"] = now
            cobj["updatedAt"] = now
            self.persist(f"Deleted expense type '{cobj['name']}'.")
            refresh_type_dropdown()

        self._btn(type_ctrl, "+ Add", add_type_item, primary=True, small=True).pack(side="left", padx=(0, 4))
        self._btn(type_ctrl, "Edit", edit_type_item, small=True).pack(side="left", padx=(0, 4))
        self._btn(type_ctrl, "Del", del_type_item, danger=True, small=True).pack(side="left")

        btn_reg_mode: OvalButton
        btn_fix_mode: OvalButton

        save_btn_ref: dict[str, Any] = {"btn": None}

        def set_expense_mode(mode: str, init_cat_id: str | None = None) -> None:
            exp_mode_var.set(mode)
            btn_reg_mode.set_role("tab_active" if mode == "regular" else "tab")
            btn_fix_mode.set_role("tab_active" if mode == "fixed" else "tab")
            date_lbl.grid_forget()
            e_date.grid_forget()
            fx_freq_lbl.grid_forget()
            fx_freq_drop.grid_forget()
            fx_due_lbl.grid_forget()
            e_fx_due.grid_forget()
            if mode == "fixed":
                type_lbl.config(text="FIXED TYPE:")
                fx_freq_lbl.grid(row=2, column=0, sticky="w", pady=5, padx=(0, 12))
                fx_freq_drop.grid(row=2, column=1, sticky="ew", pady=5)
                fx_due_lbl.grid(row=3, column=0, sticky="w", pady=5, padx=(0, 12))
                e_fx_due.grid(row=3, column=1, sticky="ew", pady=5)
                mode_hint_lbl.config(
                    text=(
                        "Fixed / Recurring Expense (Rent, Mortgage, Loans, Phone, Internet, Memberships) — "
                        "sets your recurring schedule & Projected Budget automatically (no manual re-entry each month)."
                    )
                )
            else:
                type_lbl.config(text="TYPE:")
                date_lbl.grid(row=2, column=0, sticky="w", pady=5, padx=(0, 12))
                e_date.grid(row=2, column=1, sticky="ew", pady=5)
                mode_hint_lbl.config(
                    text="Regular Day-to-Day Expense — pick Payment Method at top, then Date, To, Category & Amount."
                )
            refresh_type_dropdown(select_id=init_cat_id)
            if mode == "fixed":
                _populate_fixed_fields_from_cat(cat_obj_by_label.get(cat_var.get().strip()))
            refresh_subtype_row()
            if save_btn_ref.get("btn") is not None and not is_edit_rec:
                save_btn_ref["btn"].set_text("Save Fixed Expense" if mode == "fixed" else "Save Expense")
            if callable(sync_method_ref.get("fn")):
                sync_method_ref["fn"]()

        btn_reg_mode = self._btn(
            mode_row, "REGULAR EXPENSE", lambda: set_expense_mode("regular"), role="tab_active", small=True
        )
        btn_fix_mode = self._btn(
            mode_row, "FIXED / RECURRING EXPENSE", lambda: set_expense_mode("fixed"), role="tab", small=True
        )
        btn_reg_mode.pack(side="left", padx=(0, 8))
        if not is_edit_rec:
            btn_fix_mode.pack(side="left")
        init_sel_cid = (src_obj.get("categoryId") if src_obj else None) or default_cat_id
        set_expense_mode("fixed" if init_is_fixed else "regular", init_cat_id=init_sel_cid)
        self._expense_mode_setter = set_expense_mode
        self._expense_type_drop = type_drop
        self._expense_subtype_drop = sub_type_drop

        init_charge_cur = get_tx_currency(src_obj, self.data) if src_obj else currency_code_from_symbol(sym_clean)
        charge_cur_var = tk.StringVar(value="EUR (€)" if init_charge_cur == "EUR" else "USD ($)")
        charge_cur_manual = {"set": bool(src_obj and src_obj.get("currency"))}

        tk.Label(form, text="AMOUNT:", bg=SURFACE, fg=FG, font=self._font(0, bold=True)).grid(
            row=7, column=0, sticky="w", pady=5, padx=(0, 12)
        )
        amt_row = tk.Frame(form, bg=SURFACE)
        amt_row.grid(row=7, column=1, sticky="ew", pady=5)
        e_amt = self._entry(amt_row, amt_var, width=20)
        e_amt.pack(side="left", fill="x", expand=True, padx=(0, 8))
        charge_cur_drop = self._dropdown(
            amt_row,
            charge_cur_var,
            ["EUR (€)", "USD ($)"],
            width=10,
            on_select=lambda _v: charge_cur_manual.__setitem__("set", True),
        )
        charge_cur_drop.pack(side="left")

        def sync_method_fields(_chosen: str | None = None) -> None:
            meta = pm_entry_meta.get(pm_var.get().strip(), {"mode": "credit", "bankId": "", "cardId": ""})
            mode = meta["mode"]
            chk_lbl.pack_forget()
            chk_ent.pack_forget()
            pm_drop.pack_configure(padx=(0, 0))
            to_lbl.config(text="TO:")

            if mode == "check":
                pm_drop.pack_configure(padx=(0, 10))
                chk_lbl.pack(side="left", padx=(0, 6))
                chk_ent.pack(side="left")

            # Only Cash in Hand and Debit charges default to EUR (in EUR vaults); everything else defaults to USD
            if not charge_cur_manual["set"]:
                cat_low = cat_var.get().strip().lower()
                is_usd_cat = exp_mode_var.get() == "fixed" or any(
                    k in cat_low for k in ("health insurance", "medicare", "medicaid", "mortgage", "rent")
                )
                if not is_usd_cat and mode in ("cash", "debit"):
                    vcur = currency_code_from_symbol(sym_clean)
                    charge_cur_var.set("EUR (€)" if vcur == "EUR" else "USD ($)")
                elif pm_var.get().strip() or is_usd_cat:
                    bid_m = meta.get("bankId", "")
                    b_obj = bank_obj_by_id.get(bid_m) if bid_m else None
                    acur = get_account_currency(b_obj, self.data) if b_obj else "USD"
                    charge_cur_var.set("EUR (€)" if acur == "EUR" else "USD ($)")

        sync_method_ref["fn"] = sync_method_fields
        self._expense_pm_var = pm_var
        self._expense_pm_drop = pm_drop
        self._expense_currency_var = charge_cur_var
        self._expense_sync_method = sync_method_fields
        sync_method_fields()

        tk.Label(form, text="RECEIPT:", bg=SURFACE, fg=FG, font=self._font(0, bold=True)).grid(
            row=8, column=0, sticky="w", pady=5, padx=(0, 12)
        )
        rcpt_ctrl = tk.Frame(form, bg=SURFACE)
        rcpt_ctrl.grid(row=8, column=1, sticky="ew", pady=5)

        rcpt_preview_card = self._card(body, bg=BG, border_color=CTRL_BORDER, parent_bg=SURFACE)
        rp_inner = tk.Frame(rcpt_preview_card.body, bg=BG)
        rp_inner.pack(fill="both", expand=True, padx=4, pady=2)
        rcpt_thumb_lbl = tk.Label(rp_inner, bg=SURFACE2, fg=MUTED, text="", width=14)
        rcpt_thumb_lbl.pack(side="left", padx=(0, 8), pady=2)
        rcpt_ocr_txt = tk.Text(
            rp_inner, height=4, bg=SURFACE2, fg=FG, relief="flat", bd=0, highlightthickness=0, wrap="word", font=self._font(-1)
        )
        rcpt_ocr_txt.pack(side="left", fill="both", expand=True, pady=2)

        def _set_scan_text(txt: str) -> None:
            rcpt_ocr_txt.config(state="normal")
            rcpt_ocr_txt.delete("1.0", tk.END)
            rcpt_ocr_txt.insert("1.0", txt)
            rcpt_ocr_txt.config(state="disabled")

        def open_camera_app() -> None:
            try:
                if hasattr(os, "startfile"):
                    os.startfile("microsoft.windows.camera:")  # type: ignore[attr-defined]
                    scan_status_var.set("Camera opened — snap receipt, then click SCAN / UPLOAD RECEIPT.")
            except Exception as exc:
                self._error("Cannot Open Camera", str(exc), parent=win)

        def do_scan_receipt() -> None:
            saved_dir = str(self.data.get("settings", {}).get("lastReceiptFolder", "") or "").strip()
            init_dir = Path(saved_dir) if (saved_dir and Path(saved_dir).exists()) else Path("C:\\")
            fpath = filedialog.askopenfilename(
                parent=win,
                initialdir=str(init_dir) if init_dir.exists() else str(Path.home()),
                title="Scan / Upload Receipt Photo (100% Local Offline OCR)",
                filetypes=[("Receipt Image Files", "*.jpg *.jpeg *.png *.heic *.heif *.bmp *.webp *.tif *.tiff"), ("All Files", "*.*")],
            )
            if not fpath:
                return
            self.data.setdefault("settings", {})["lastReceiptFolder"] = str(Path(fpath).parent)
            save_vault(self.data, self.vault_path)
            scan_status_var.set(f"Scanning {Path(fpath).name} locally...")
            if not rcpt_preview_card.winfo_ismapped():
                rcpt_preview_card.pack(fill="x", pady=(2, 8), before=btn_row)
            _set_scan_text("Reading receipt text offline on your computer...")
            win.update_idletasks()
            try:
                _ensure_heif_registered()
                with Image.open(fpath) as raw_im:
                    thumb = raw_im.copy().convert("RGB")
                    thumb.thumbnail((105, 90), Image.Resampling.LANCZOS)
                    photo = ImageTk.PhotoImage(thumb)
                    receipt_holder["photoRef"] = photo
                    rcpt_thumb_lbl.config(image=photo, text="", width=0)

                res = scan_receipt_offline(Path(fpath))
                receipt_holder["dataUrl"] = res["thumbnailDataUrl"]
                receipt_holder["ocrText"] = res["rawText"]
                raw_found = (res.get("rawText") or "").strip()
                _set_scan_text(
                    raw_found if raw_found else "(Photo attached — text too faint to read automatically; confirm fields above.)"
                )
                if res["merchant"] and not paid_to_var.get().strip():
                    paid_to_var.set(res["merchant"])
                    cid = match_category_by_rules(
                        res["merchant"], self.data["rules"], self.data["categories"], "expense"
                    )
                    if cid in cat_label_by_id:
                        cat_var.set(cat_label_by_id[cid])
                if res["total"] is not None and not amt_var.get().strip():
                    amt_var.set(f"{res['total']:.2f}")
                if res["date"]:
                    date_var.set(res["date"])
                scan_status_var.set(f"✓ Attached ({Path(fpath).name})")
                if not del_rcpt_btn.winfo_ismapped():
                    del_rcpt_btn.pack(side="left", padx=(0, 8), after=cam_btn)
            except Exception as exc:
                _set_scan_text(f"Scan error: {exc}")
                scan_status_var.set(f"Could not scan automatically: {exc}")
                if not del_rcpt_btn.winfo_ismapped():
                    del_rcpt_btn.pack(side="left", padx=(0, 8), after=cam_btn)

        def do_delete_receipt() -> None:
            receipt_holder["dataUrl"] = None
            receipt_holder["ocrText"] = ""
            receipt_holder["photoRef"] = None
            receipt_holder["existingReceiptId"] = None
            rcpt_thumb_lbl.config(image="", text="", width=14)
            _set_scan_text("")
            if rcpt_preview_card.winfo_ismapped():
                rcpt_preview_card.pack_forget()
            if del_rcpt_btn.winfo_ismapped():
                del_rcpt_btn.pack_forget()
            scan_status_var.set("Receipt deleted — click SCAN / UPLOAD RECEIPT to attach another.")

        self._btn(rcpt_ctrl, "SCAN / UPLOAD RECEIPT", do_scan_receipt, primary=True, small=True).pack(
            side="left", padx=(0, 6)
        )
        cam_btn = self._btn(rcpt_ctrl, "Open Camera", open_camera_app, small=True)
        cam_btn.pack(side="left", padx=(0, 6))
        del_rcpt_btn = self._btn(rcpt_ctrl, "Delete Receipt", do_delete_receipt, danger=True, small=True)
        if receipt_holder["existingReceiptId"]:
            del_rcpt_btn.pack(side="left", padx=(0, 8))
        tk.Label(
            rcpt_ctrl, textvariable=scan_status_var, bg=SURFACE, fg=ACCENT, font=self._font(-2), anchor="w"
        ).pack(side="left", fill="x", expand=True)

        # Row 9 (Regular Expense mode): Auto-Monthly Repeat without moving to Fixed/Recurring Expenses
        # Row 9 (Fixed/Recurring mode): Optional "Also log payment for this month" toggle + payment date
        repeat_lbl = tk.Label(form, text="REPEAT:", bg=SURFACE, fg=FG, font=self._font(0, bold=True))
        repeat_ctrl = tk.Frame(form, bg=SURFACE)
        repeat_day_lbl = tk.Label(repeat_ctrl, text="Day (1–31):", bg=SURFACE, fg=MUTED, font=self._font(-1))
        repeat_day_ent = self._entry(repeat_ctrl, repeat_day_var, width=5)
        repeat_day_state = {"manual": bool(linked_rec is not None)}
        repeat_day_ent.bind_entry("<KeyRelease>", lambda _e: repeat_day_state.__setitem__("manual", True))

        fx_log_lbl = tk.Label(form, text="THIS MONTH:", bg=SURFACE, fg=FG, font=self._font(0, bold=True))
        fx_log_ctrl = tk.Frame(form, bg=SURFACE)
        fx_pay_date_lbl = tk.Label(fx_log_ctrl, text="Date:", bg=SURFACE, fg=MUTED, font=self._font(-1))
        fx_pay_date_ent = self._entry(fx_log_ctrl, date_var, width=12)

        def sync_repeat_row() -> None:
            repeat_lbl.grid_forget()
            repeat_ctrl.grid_forget()
            repeat_day_lbl.pack_forget()
            repeat_day_ent.pack_forget()
            fx_log_lbl.grid_forget()
            fx_log_ctrl.grid_forget()
            fx_pay_date_lbl.pack_forget()
            fx_pay_date_ent.pack_forget()
            if exp_mode_var.get() == "fixed":
                if existing is None:
                    fx_log_lbl.grid(row=9, column=0, sticky="w", pady=5, padx=(0, 12))
                    fx_log_ctrl.grid(row=9, column=1, sticky="ew", pady=5)
                    if fx_log_now_var.get():
                        fx_pay_date_lbl.pack(side="left", padx=(8, 4))
                        fx_pay_date_ent.pack(side="left")
                return
            repeat_lbl.grid(row=9, column=0, sticky="w", pady=5, padx=(0, 12))
            repeat_ctrl.grid(row=9, column=1, sticky="ew", pady=5)
            if repeat_monthly_var.get():
                if not repeat_day_state["manual"] or not repeat_day_var.get().strip():
                    try:
                        repeat_day_var.set(str(dt.date.fromisoformat(date_var.get().strip()).day))
                    except ValueError:
                        repeat_day_var.set(str(dt.date.today().day))
                repeat_day_lbl.pack(side="left", padx=(8, 4))
                repeat_day_ent.pack(side="left")

        tk.Checkbutton(
            repeat_ctrl,
            text="Repeat Monthly (auto-adds under Regular Expenses; NOT in Fixed/Recurring)",
            variable=repeat_monthly_var,
            command=sync_repeat_row,
            bg=SURFACE,
            fg=FG,
            selectcolor=BG,
            activebackground=SURFACE,
            activeforeground=FG,
            font=self._font(-2),
        ).pack(side="left")

        tk.Checkbutton(
            fx_log_ctrl,
            text="Also log payment for this month",
            variable=fx_log_now_var,
            command=sync_repeat_row,
            bg=SURFACE,
            fg=FG,
            selectcolor=BG,
            activebackground=SURFACE,
            activeforeground=FG,
            font=self._font(-2),
        ).pack(side="left")

        _orig_sync_method = sync_method_ref["fn"]

        def _sync_method_and_repeat(_chosen: str | None = None) -> None:
            if callable(_orig_sync_method):
                _orig_sync_method(_chosen)
            sync_repeat_row()

        sync_method_ref["fn"] = _sync_method_and_repeat
        self._expense_repeat_var = repeat_monthly_var
        self._expense_repeat_day_var = repeat_day_var

        tk.Label(
            body,
            text=(
                "Saved to Interim Expenses with payment method & receipt. When your Bank, Brokerage, or Credit Card "
                "statement is downloaded, matching entries verify automatically ✓."
            ),
            bg=SURFACE,
            fg=MUTED,
            wraplength=610,
            justify="left",
            font=self._font(-2),
        ).pack(anchor="w", pady=(6, 4))

        def save_expense(_e: Any = None) -> None:
            d_str = date_var.get().strip() or today_iso()
            try:
                dt.date.fromisoformat(d_str)
            except ValueError:
                self._error("Invalid Date", "Please enter DATE in YYYY-MM-DD format.", parent=win)
                return
            chosen_pm = pm_var.get().strip()
            if not chosen_pm or chosen_pm not in pm_entry_meta:
                self._error(
                    "Missing Payment Method",
                    "Please choose a PAYMENT METHOD before saving this expense.",
                    parent=win,
                )
                return
            meta = pm_entry_meta[chosen_pm]
            mode = meta["mode"]
            bank_id = meta.get("bankId", "")
            card_id = meta.get("cardId", "")
            chk_num = ""

            payee = paid_to_var.get().strip()
            if not payee:
                self._error("Missing Payee", "Please enter who this expense was paid TO.", parent=win)
                return
            chosen_cat_lbl = cat_var.get().strip()
            if not chosen_cat_lbl or chosen_cat_lbl not in cat_id_by_label:
                if exp_mode_var.get() == "fixed":
                    self._error(
                        "Select a Fixed Cost Category",
                        "Please choose a FIXED TYPE before saving (or click '+ Add' to create one).",
                        parent=win,
                    )
                else:
                    self._error(
                        "Missing Expense Type",
                        "Please choose a TYPE (category) before saving this expense.",
                        parent=win,
                    )
                return
            if mode == "cash":
                pm_label = "Paid Cash in Hand"
            elif mode == "debit":
                pm_label = f"Paid {chosen_pm}"
            elif mode == "check":
                chk_num = check_num_var.get().strip()
                pm_label = f"Paid {chosen_pm} (Check #{chk_num})" if chk_num else f"Paid {chosen_pm}"
            elif mode == "wire":
                pm_label = f"Paid {chosen_pm}"
            elif mode == "brokerage":
                pm_label = f"Paid {chosen_pm}"
            elif mode == "ira":
                pm_label = f"Paid {chosen_pm}"
            else:
                pm_label = f"Paid {chosen_pm}"

            try:
                amt = round_money(
                    float(amt_var.get().replace("$", "").replace("€", "").replace("£", "").replace(",", "").strip())
                )
                if amt <= 0:
                    raise ValueError
            except ValueError:
                self._error("Invalid Amount", "Please enter a valid AMOUNT greater than 0.", parent=win)
                return

            now = now_ms()
            dev_id = self.data["settings"]["deviceId"]
            cat_id = cat_id_by_label[chosen_cat_lbl]

            receipt_id = receipt_holder["existingReceiptId"]
            if receipt_holder["dataUrl"]:
                receipt_id = generate_id("rcpt")
                self.data.setdefault("receipts", []).insert(
                    0,
                    {
                        "id": receipt_id,
                        "dataUrl": receipt_holder["dataUrl"],
                        "ocrText": receipt_holder["ocrText"],
                        "createdAt": now,
                        "updatedAt": now,
                        "deviceId": dev_id,
                    },
                )

            chosen_sub = (
                sub_type_var.get().strip()
                if (exp_mode_var.get() == "fixed" and chosen_cat_lbl.lower() in FIXED_SUBTYPE_OPTIONS)
                else ""
            )
            full_note = f"{pm_label} · {chosen_cat_lbl} ({chosen_sub})" if chosen_sub else pm_label

            is_reg_repeat = (exp_mode_var.get() == "regular") and bool(repeat_monthly_var.get())
            rec_dom = dt.date.fromisoformat(d_str).day
            if is_reg_repeat:
                raw_dom = repeat_day_var.get().strip()
                if raw_dom:
                    try:
                        rec_dom = int(raw_dom)
                        if rec_dom < 1 or rec_dom > 31:
                            raise ValueError
                    except ValueError:
                        self._error("Invalid Day of Month", "Enter a repeat day between 1 and 31.", parent=win)
                        return

            chosen_cur_code = "EUR" if "EUR" in charge_cur_var.get().upper() else "USD"
            payload = {
                "date": d_str,
                "merchant": payee,
                "amount": amt,
                "currency": chosen_cur_code,
                "fxEurToUsd": get_eur_to_usd_rate(self.data),
                "type": "expense",
                "categoryId": cat_id,
                "fixedSubType": chosen_sub,
                "creditCardId": card_id,
                "bankId": bank_id,
                "paymentMethod": mode,
                "paymentLabel": pm_label,
                "checkNumber": chk_num,
                "receiptId": receipt_id,
                "updatedAt": now,
                "deviceId": dev_id,
            }

            if is_edit_rec and existing_recurring is not None:
                existing_recurring.update(
                    {
                        "merchant": payee,
                        "amount": amt,
                        "categoryId": cat_id,
                        "creditCardId": card_id,
                        "bankId": bank_id,
                        "paymentMethod": mode,
                        "paymentLabel": pm_label,
                        "checkNumber": chk_num,
                        "dayOfMonth": rec_dom,
                        "startDate": d_str,
                        "active": bool(repeat_monthly_var.get()),
                        "updatedAt": now,
                        "deviceId": dev_id,
                    }
                )
                extra_added = materialize_recurring_expenses(self.data)
                st_word = f"repeats monthly on day {rec_dom}" if existing_recurring["active"] else "paused"
                msg = f"Updated Auto-Monthly Regular Expense: {payee} ({format_money(amt, self._sym())} · {st_word})."
                if extra_added:
                    msg += f" (+{extra_added} due)"
            elif exp_mode_var.get() == "fixed" and existing is None:
                # Save Fixed / Recurring Expense schedule directly onto the Fixed Cost category + auto-recurring rule
                fx_freq_code = FIXED_FREQUENCY_CODE.get(fx_freq_var.get().strip(), "monthly")
                fx_freq_lbl = FIXED_FREQUENCY_LABEL.get(fx_freq_code, "Monthly")
                fx_due_day = 0
                fx_next_due = ""
                raw_fx_due = fx_due_var.get().strip()
                if raw_fx_due:
                    if "-" in raw_fx_due:
                        try:
                            pd_due = dt.date.fromisoformat(raw_fx_due)
                            fx_next_due = pd_due.isoformat()
                            fx_due_day = pd_due.day
                        except ValueError:
                            self._error(
                                "Invalid Due Date",
                                "Enter DUE DAY as 1–31 or a full date (YYYY-MM-DD).",
                                parent=win,
                            )
                            return
                    else:
                        try:
                            fx_due_day = int(raw_fx_due)
                            if fx_due_day < 1 or fx_due_day > 31:
                                raise ValueError
                        except ValueError:
                            self._error(
                                "Invalid Due Day",
                                "Enter DUE DAY as 1–31 or a full date (YYYY-MM-DD).",
                                parent=win,
                            )
                            return
                else:
                    fx_due_day = dt.date.fromisoformat(d_str).day

                cat_obj = cat_obj_by_label.get(chosen_cat_lbl)
                if cat_obj is not None:
                    cat_obj["monthlyBudget"] = amt
                    cat_obj["currency"] = chosen_cur_code
                    cat_obj["frequency"] = fx_freq_code
                    cat_obj["dueDay"] = fx_due_day
                    cat_obj["nextDueDate"] = fx_next_due
                    cat_obj["defaultPayee"] = payee
                    cat_obj["defaultPaymentMethod"] = mode
                    cat_obj["defaultBankId"] = bank_id
                    cat_obj["defaultCreditCardId"] = card_id
                    if chosen_sub:
                        cat_obj["fixedSubType"] = chosen_sub
                    cat_obj["updatedAt"] = now
                    cat_obj["deviceId"] = dev_id

                # Upsert linked auto-recurring rule so future periods post automatically
                fx_rec = next(
                    (
                        r
                        for r in self.data.get("recurringExpenses", [])
                        if not r.get("deletedAt") and r.get("isFixedCategory") and r.get("categoryId") == cat_id
                    ),
                    None,
                )
                fx_start_iso = fx_next_due or d_str
                fx_rec_payload = {
                    "merchant": payee,
                    "amount": amt,
                    "categoryId": cat_id,
                    "fixedSubType": chosen_sub,
                    "creditCardId": card_id,
                    "bankId": bank_id,
                    "paymentMethod": mode,
                    "paymentLabel": pm_label,
                    "checkNumber": chk_num,
                    "frequency": fx_freq_code,
                    "dayOfMonth": fx_due_day,
                    "startDate": fx_start_iso,
                    "isFixedCategory": True,
                    "active": True,
                    "updatedAt": now,
                    "deviceId": dev_id,
                }
                if fx_rec is not None:
                    fx_rec.update(fx_rec_payload)
                    fx_rec_id = fx_rec["id"]
                else:
                    fx_rec_id = generate_id("rec")
                    fx_rec_payload["id"] = fx_rec_id
                    self.data.setdefault("recurringExpenses", []).append(fx_rec_payload)

                if fx_log_now_var.get():
                    period_key = d_str[:7] if fx_freq_code == "monthly" else d_str
                    payload.update(
                        {
                            "id": generate_id("tx"),
                            "verificationStatus": "interim",
                            "paidByMemberId": "member_primary",
                            "splitMode": "personal",
                            "note": f"{full_note} · Fixed ({fx_freq_lbl})",
                            "tripTag": str(self.data["settings"].get("activeTripTag", "")).strip(),
                            "recurringExpenseId": fx_rec_id,
                            "recurringMonth": period_key,
                        }
                    )
                    self.data["transactions"].insert(0, payload)
                    msg = (
                        f"Saved Fixed Expense '{chosen_cat_lbl}' ({payee} · {format_money(amt, self._sym())} "
                        f"{fx_freq_lbl}, due day {fx_due_day}) & logged this month's payment."
                    )
                else:
                    msg = (
                        f"Saved Fixed Expense '{chosen_cat_lbl}' ({payee} · {format_money(amt, self._sym())} "
                        f"{fx_freq_lbl}, due day {fx_due_day}) — Budget Sheet & Upcoming schedule updated."
                    )
            else:
                rec_id_link = str(existing.get("recurringExpenseId") or "") if existing else ""
                if is_reg_repeat:
                    rec_payload = {
                        "merchant": payee,
                        "amount": amt,
                        "categoryId": cat_id,
                        "creditCardId": card_id,
                        "bankId": bank_id,
                        "paymentMethod": mode,
                        "paymentLabel": pm_label,
                        "checkNumber": chk_num,
                        "dayOfMonth": rec_dom,
                        "startDate": d_str,
                        "active": True,
                        "updatedAt": now,
                        "deviceId": dev_id,
                    }
                    if linked_rec is not None:
                        linked_rec.update(rec_payload)
                        rec_id_link = linked_rec["id"]
                    else:
                        rec_id_link = generate_id("rec")
                        rec_payload["id"] = rec_id_link
                        self.data.setdefault("recurringExpenses", []).append(rec_payload)
                    payload["recurringExpenseId"] = rec_id_link
                    payload["recurringMonth"] = d_str[:7]
                elif linked_rec is not None:
                    # User unchecked Repeat Monthly while editing a recurring transaction -> stop future auto-adds
                    linked_rec["deletedAt"] = now
                    linked_rec["active"] = False
                    linked_rec["updatedAt"] = now
                    linked_rec["deviceId"] = dev_id

                if existing is not None:
                    existing.update(payload)
                    msg = f"Updated expense: {payee} ({format_money(amt, self._sym())})."
                else:
                    payload.update(
                        {
                            "id": generate_id("tx"),
                            "verificationStatus": "interim",
                            "paidByMemberId": "member_primary",
                            "splitMode": "personal",
                            "note": f"{full_note} · Auto-Monthly" if is_reg_repeat else full_note,
                            "tripTag": str(self.data["settings"].get("activeTripTag", "")).strip(),
                        }
                    )
                    self.data["transactions"].insert(0, payload)
                    msg = f"Entered Interim Expense: {payee} ({format_money(amt, self._sym())} · {pm_label})."

                if is_reg_repeat:
                    backfilled = materialize_recurring_expenses(self.data)
                    msg = (
                        f"Saved Auto-Monthly Regular Expense: {payee} ({format_money(amt, self._sym())}, "
                        f"repeats monthly on day {rec_dom}; stays in Regular Expenses)."
                    )
                    if backfilled:
                        msg += f" (+{backfilled} additional month(s) posted)"

            win.destroy()
            self.persist(msg)

        def jump_interim() -> None:
            win.destroy()
            self.open_interim_expenses_window()

        def jump_recurring_list() -> None:
            win.destroy()
            self.open_recurring_expenses_window()

        def jump_fixed_list() -> None:
            win.destroy()
            self.open_view_budgets_dialog()

        btn_row = tk.Frame(body, bg=SURFACE)
        btn_row.pack(fill="x", side="bottom", pady=(10, 0))
        self._btn(btn_row, "Cancel", win.destroy, small=True).pack(side="left")
        if existing is None and not is_edit_rec:
            self._btn(btn_row, "Interim List...", jump_interim, small=True).pack(side="left", padx=(8, 0))
            self._btn(btn_row, "Recurring List...", jump_recurring_list, small=True).pack(side="left", padx=(6, 0))
            self._btn(btn_row, "Fixed List...", jump_fixed_list, small=True).pack(side="left", padx=(6, 0))
        save_btn = self._btn(
            btn_row,
            "Save Schedule" if is_edit_rec else ("Save Fixed Expense" if exp_mode_var.get() == "fixed" else "Save Expense"),
            save_expense,
            primary=True,
            small=True,
        )
        save_btn.pack(side="right")
        save_btn_ref["btn"] = save_btn

        e_date.bind_entry("<Return>", save_expense)
        e_fx_due.bind_entry("<Return>", save_expense)
        e_paid.bind_entry("<Return>", save_expense)
        e_amt.bind_entry("<Return>", save_expense)
        _sync_method_and_repeat()
        e_paid.focus_set()

    # ------------------------------------------------------------------
    # INTERIM EXPENSES POPUP (Pending Statement Verification)
    # ------------------------------------------------------------------
    def open_interim_expenses_window(self) -> None:
        win, outer = self._create_themed_dialog(
            "Interim Expenses — Pending Statement Verification",
            940,
            520,
            resizable=True,
            modal=False,
            singleton_key="interim_expenses",
        )
        if getattr(win, "_built", False):
            self.refresh_all()
            return
        setattr(win, "_built", True)

        body = tk.Frame(outer, bg=SURFACE)
        body.pack(fill="both", expand=True, padx=12, pady=10)

        hdr = tk.Frame(body, bg=SURFACE)
        hdr.pack(fill="x", pady=(0, 6))
        title_lbl = tk.Label(
            hdr, text="Interim Expenses (Pending Statement Verification)", bg=SURFACE, fg=BORDER, font=self._font(1, bold=True)
        )
        title_lbl.pack(side="left")
        self._btn(hdr, "+ Enter Expense", lambda: self.open_enter_expense_dialog(parent=win), primary=True, small=True).pack(
            side="right"
        )

        icols = ("date", "merchant", "instrument", "category", "amount", "receipt")
        t_box = tk.Frame(body, bg=SURFACE)
        t_box.pack(fill="both", expand=True, pady=(0, 8))
        tree = ttk.Treeview(t_box, columns=icols, show="headings", selectmode="browse")
        for cid, lbl, w in [
            ("date", "Date", 100),
            ("merchant", "Paid To", 230),
            ("instrument", "Paid Via / Account", 190),
            ("category", "Category", 150),
            ("amount", "Amount", 105),
            ("receipt", "Receipt", 75),
        ]:
            tree.heading(cid, text=lbl)
            tree.column(cid, width=w, anchor="e" if cid == "amount" else "w")
        vsb = ttk.Scrollbar(t_box, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=vsb.set)
        tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")
        self.interim_tree = tree

        def refresh_interim() -> None:
            tree.delete(*tree.get_children())
            sym = self._sym()
            cat_map = {c["id"]: c["name"] for c in self.data["categories"]}
            card_map = {c["id"]: format_card_label(c) for c in self.data.get("creditCards", [])}
            bank_map = {b["id"]: format_account_label(b) for b in self.data.get("banks", [])}
            interims = [
                t for t in self.data["transactions"]
                if not t.get("deletedAt") and t.get("verificationStatus") == "interim"
            ]
            interims.sort(key=lambda t: (t.get("date", ""), t.get("updatedAt", 0)), reverse=True)
            title_lbl.config(text=f"Interim Expenses — Pending Statement Verification ({len(interims)})")
            for tx in interims:
                inst = self._format_payment_instrument(tx, card_map, bank_map)
                tree.insert(
                    "",
                    "end",
                    iid=tx["id"],
                    values=(
                        tx.get("date", ""),
                        tx.get("merchant", ""),
                        inst,
                        cat_map.get(tx.get("categoryId", ""), "General"),
                        f"-{format_money(tx.get('amount', 0.0), sym)}",
                        "Yes" if tx.get("receiptId") else "—",
                    ),
                )

        def edit_sel() -> None:
            sel = tree.selection()
            if not sel:
                self._info("Select an Expense", "Click an Interim Expense row first.", parent=win)
                return
            tx = next((t for t in self.data["transactions"] if t["id"] == sel[0]), None)
            if tx:
                self.open_enter_expense_dialog(existing=tx, parent=win)

        def view_rcpt() -> None:
            sel = tree.selection()
            if not sel:
                self._info("Select an Expense", "Click an Interim Expense row first.", parent=win)
                return
            self._open_receipt_viewer_for_tx_id(sel[0], parent=win)

        def verify_sel() -> None:
            sel = tree.selection()
            if not sel:
                return
            now = now_ms()
            for t in self.data["transactions"]:
                if t["id"] == sel[0]:
                    t["verificationStatus"] = "verified"
                    t["verifiedAt"] = today_iso()
                    t["updatedAt"] = now
                    t["deviceId"] = self.data["settings"]["deviceId"]
                    self.persist(f"Marked '{t['merchant']}' Verified ✓.")
                    return

        def del_sel() -> None:
            sel = tree.selection()
            if not sel:
                return
            now = now_ms()
            for t in self.data["transactions"]:
                if t["id"] == sel[0]:
                    t["deletedAt"] = now
                    t["updatedAt"] = now
                    t["deviceId"] = self.data["settings"]["deviceId"]
                    break
            self.persist("Deleted interim expense.")

        tree.bind("<Double-1>", lambda _e: edit_sel())

        foot = tk.Frame(body, bg=SURFACE)
        foot.pack(fill="x")
        self._btn(foot, "Edit", edit_sel, small=True).pack(side="left", padx=(0, 6))
        self._btn(foot, "View Receipt", view_rcpt, small=True).pack(side="left", padx=(0, 6))
        self._btn(foot, "Mark Verified ✓", verify_sel, small=True).pack(side="left")
        self._btn(foot, "Close", win.destroy, small=True).pack(side="right", padx=(6, 0))
        self._btn(foot, "Delete", del_sel, danger=True, small=True).pack(side="right")

        self._register_window_refresher(win, refresh_interim)
        refresh_interim()

    # ------------------------------------------------------------------
    # AUTO-MONTHLY REGULAR EXPENSES POPUP (Repeats Monthly Under Regular Expenses)
    # ------------------------------------------------------------------
    def open_recurring_expenses_window(self) -> None:
        win, outer = self._create_themed_dialog(
            "Auto-Monthly Regular Expenses",
            980,
            520,
            resizable=True,
            modal=False,
            singleton_key="recurring_regular_expenses",
        )
        if getattr(win, "_built", False):
            self.refresh_all()
            return
        setattr(win, "_built", True)

        body = tk.Frame(outer, bg=SURFACE)
        body.pack(fill="both", expand=True, padx=12, pady=10)

        hdr = tk.Frame(body, bg=SURFACE)
        hdr.pack(fill="x", pady=(0, 4))
        title_lbl = tk.Label(
            hdr, text="Auto-Monthly Regular Expenses", bg=SURFACE, fg=BORDER, font=self._font(1, bold=True)
        )
        title_lbl.pack(side="left")
        self._btn(
            hdr,
            "+ Add Auto-Monthly Expense",
            lambda: self.open_enter_expense_dialog(default_repeat_monthly=True, parent=win),
            primary=True,
            small=True,
        ).pack(side="right")

        tk.Label(
            body,
            text=(
                "These expenses are added automatically each month until edited, paused, or deleted — "
                "and stay inside their Regular Expense category (e.g., Health Insurance / Medicare) on the Budget Sheet."
            ),
            bg=SURFACE,
            fg=MUTED,
            font=self._font(-2),
            anchor="w",
        ).pack(fill="x", pady=(0, 6))

        rcols = ("day", "merchant", "category", "instrument", "amount", "next_date", "status")
        t_box = tk.Frame(body, bg=SURFACE)
        t_box.pack(fill="both", expand=True, pady=(0, 8))
        tree = ttk.Treeview(t_box, columns=rcols, show="headings", selectmode="browse")
        for cid, lbl, w in [
            ("day", "Day", 60),
            ("merchant", "Paid To", 210),
            ("category", "Regular Category", 180),
            ("instrument", "Paid Via / Account", 175),
            ("amount", "Monthly Amt", 105),
            ("next_date", "Next Auto-Add", 110),
            ("status", "Status", 85),
        ]:
            tree.heading(cid, text=lbl)
            tree.column(cid, width=w, anchor="e" if cid == "amount" else ("center" if cid in ("day", "status") else "w"))
        vsb = ttk.Scrollbar(t_box, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=vsb.set)
        tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")
        self.recurring_reg_tree = tree

        def refresh_recurring() -> None:
            tree.delete(*tree.get_children())
            sym = self._sym()
            acodes = get_category_account_codes(self.data)
            cat_map = {
                c["id"]: (f"{acodes[c['id']]}  {c['name']}" if c["id"] in acodes else c["name"])
                for c in self.data.get("categories", [])
            }
            card_map = {c["id"]: format_card_label(c) for c in self.data.get("creditCards", [])}
            bank_map = {b["id"]: format_account_label(b) for b in self.data.get("banks", [])}
            recs = [
                r
                for r in self.data.get("recurringExpenses", [])
                if not r.get("deletedAt") and not r.get("isFixedCategory")
            ]
            recs.sort(key=lambda r: (not bool(r.get("active", True)), int(r.get("dayOfMonth") or 1), str(r.get("merchant", "")).lower()))
            active_tot = round_money(sum(float(r.get("amount", 0.0)) for r in recs if r.get("active", True)))
            title_lbl.config(
                text=f"Auto-Monthly Regular Expenses ({len(recs)})  ·  Active Monthly Total: {format_money(active_tot, sym)}"
            )
            for rec in recs:
                inst = self._format_payment_instrument(rec, card_map, bank_map)
                nxt = next_recurring_expense_date(rec, data=self.data)
                st = "Active" if rec.get("active", True) else "Paused"
                tree.insert(
                    "",
                    "end",
                    iid=rec["id"],
                    values=(
                        f"Day {int(rec.get('dayOfMonth') or 1)}",
                        rec.get("merchant", ""),
                        cat_map.get(rec.get("categoryId", ""), "Misc"),
                        inst,
                        format_money(rec.get("amount", 0.0), sym),
                        nxt,
                        st,
                    ),
                )

        def edit_sel() -> None:
            sel = tree.selection()
            if not sel:
                self._info("Select an Expense", "Click an auto-monthly expense row first.", parent=win)
                return
            rec = next((r for r in self.data.get("recurringExpenses", []) if r["id"] == sel[0]), None)
            if rec:
                self.open_enter_expense_dialog(existing_recurring=rec, parent=win)

        def toggle_pause() -> None:
            sel = tree.selection()
            if not sel:
                self._info("Select an Expense", "Click an auto-monthly expense row first.", parent=win)
                return
            rec = next((r for r in self.data.get("recurringExpenses", []) if r["id"] == sel[0]), None)
            if not rec:
                return
            rec["active"] = not bool(rec.get("active", True))
            rec["updatedAt"] = now_ms()
            rec["deviceId"] = self.data["settings"]["deviceId"]
            if rec["active"]:
                materialize_recurring_expenses(self.data)
            state_txt = "Resumed" if rec["active"] else "Paused"
            self.persist(f"{state_txt} auto-monthly expense '{rec['merchant']}'.")

        def del_sel() -> None:
            sel = tree.selection()
            if not sel:
                self._info("Select an Expense", "Click an auto-monthly expense row first.", parent=win)
                return
            rec = next((r for r in self.data.get("recurringExpenses", []) if r["id"] == sel[0]), None)
            if not rec:
                return
            if not self._ask_yesno(
                "Delete Auto-Monthly Expense",
                f"Stop and delete '{rec['merchant']}' ({format_money(rec.get('amount', 0.0), self._sym())}/mo)?\n\n"
                "Future monthly entries will stop immediately. Already-posted past entries remain in your history.",
                warning=True,
                parent=win,
            ):
                return
            now = now_ms()
            rec["deletedAt"] = now
            rec["active"] = False
            rec["updatedAt"] = now
            rec["deviceId"] = self.data["settings"]["deviceId"]
            self.persist(f"Deleted auto-monthly expense '{rec['merchant']}'.")

        tree.bind("<Double-1>", lambda _e: edit_sel())

        foot = tk.Frame(body, bg=SURFACE)
        foot.pack(fill="x")
        self._btn(foot, "Edit", edit_sel, small=True).pack(side="left", padx=(0, 6))
        self._btn(foot, "Pause / Resume", toggle_pause, small=True).pack(side="left")
        self._btn(foot, "Close", win.destroy, small=True).pack(side="right", padx=(6, 0))
        self._btn(foot, "Delete", del_sel, danger=True, small=True).pack(side="right")

        self._register_window_refresher(win, refresh_recurring)
        refresh_recurring()

    # ------------------------------------------------------------------
    # ACTION 2: ENTER/EDIT FIXED EXPENSES & BUDGETS (Rent, Mortgage, Loans + Due Day)
    # ------------------------------------------------------------------
    def open_category_dialog(
        self,
        existing: dict[str, Any] | None = None,
        on_saved: Any = None,
        default_fixed: bool = True,
        parent: tk.Misc | None = None,
    ) -> None:
        win, outer = self._create_themed_dialog(
            "Edit Fixed Expense / Budget" if existing else "Enter Fixed Expense / Budget",
            590,
            585,
            parent=parent,
        )
        body = tk.Frame(outer, bg=SURFACE)
        body.pack(fill="both", expand=True, padx=16, pady=12)
        body.columnconfigure(1, weight=1)

        name_v = tk.StringVar(value=existing.get("name", "") if existing else "")
        init_freq_code = str(existing.get("frequency", "monthly")) if existing else "monthly"
        freq_v = tk.StringVar(value=FIXED_FREQUENCY_LABEL.get(init_freq_code, "Monthly"))
        amt_v = tk.StringVar(value=str(existing.get("monthlyBudget", 150.0)) if existing else "")
        init_cat_cur = str(existing.get("currency") or "USD").strip().upper() if existing else "USD"
        cat_cur_v = tk.StringVar(value="EUR (€)" if init_cat_cur == "EUR" else "USD ($)")
        init_due_txt = ""
        if existing:
            if existing.get("nextDueDate"):
                init_due_txt = str(existing.get("nextDueDate"))
            elif existing.get("dueDay"):
                init_due_txt = str(existing.get("dueDay"))
        due_v = tk.StringVar(value=init_due_txt)
        fixed_v = tk.BooleanVar(
            value=bool(existing.get("isFixedCost", False)) if existing is not None else default_fixed
        )
        roll_v = tk.BooleanVar(value=bool(existing.get("rollover", False)) if existing else False)

        init_fkind = str(existing.get("fixedKind", "bill")) if existing else "bill"
        kind_label_map = {
            "bill": "Fixed Bill (Rent, Mortgage, Insurance, Utilities)",
            "loan": "Loan (Car Loan, Personal Loan — tracks balance & APR)",
            "lease": "Lease (Car Lease — tracks term & remaining payments)",
        }
        kind_rev_map = {v: k for k, v in kind_label_map.items()}
        fkind_v = tk.StringVar(value=kind_label_map.get(init_fkind, kind_label_map["bill"]))
        term_v = tk.StringVar(value=str(existing.get("termMonths", 60)) if existing else "60")
        rem_v = tk.StringVar(value=str(existing.get("remainingPayments", 60)) if existing else "60")
        bal_v = tk.StringVar(value=str(existing.get("remainingBalance", 0.0)) if existing else "0.00")
        apr_v = tk.StringVar(value=str(existing.get("interestRate", 0.0)) if existing else "0.00")

        tk.Label(body, text="Expense / Category Name:", bg=SURFACE, fg=MUTED, font=self._font(-1)).grid(
            row=0, column=0, sticky="w", pady=5, padx=(0, 10)
        )
        e_name = self._entry(body, name_v, width=28)
        e_name.grid(row=0, column=1, sticky="ew", pady=5)

        tk.Label(body, text="Payment Frequency:", bg=SURFACE, fg=MUTED, font=self._font(-1)).grid(
            row=1, column=0, sticky="w", pady=5, padx=(0, 10)
        )
        self._dropdown(
            body, freq_v, [lbl for _, lbl in FIXED_FREQUENCIES], width=28
        ).grid(row=1, column=1, sticky="ew", pady=5)

        tk.Label(body, text="Amount per Payment:", bg=SURFACE, fg=MUTED, font=self._font(-1)).grid(
            row=2, column=0, sticky="w", pady=5, padx=(0, 10)
        )
        amt_cur_row = tk.Frame(body, bg=SURFACE)
        amt_cur_row.grid(row=2, column=1, sticky="ew", pady=5)
        e_amt = self._entry(amt_cur_row, amt_v, width=18)
        e_amt.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self._dropdown(amt_cur_row, cat_cur_v, ["USD ($)", "EUR (€)"], width=10).pack(side="left")

        tk.Label(body, text="Due Day (1–31) or Date (YYYY-MM-DD):", bg=SURFACE, fg=MUTED, font=self._font(-1)).grid(
            row=3, column=0, sticky="w", pady=5, padx=(0, 10)
        )
        e_due = self._entry(body, due_v, width=28)
        e_due.grid(row=3, column=1, sticky="ew", pady=5)

        fixed_frame = tk.Frame(body, bg=SURFACE)
        fixed_frame.columnconfigure(1, weight=1)

        tk.Label(fixed_frame, text="Fixed Expense Type:", bg=SURFACE, fg=MUTED, font=self._font(-1)).grid(
            row=0, column=0, sticky="w", pady=4, padx=(0, 10)
        )
        self._dropdown(
            fixed_frame,
            fkind_v,
            list(kind_label_map.values()),
            width=30,
            on_select=lambda _v: sync_fixed_fields(),
        ).grid(row=0, column=1, sticky="ew", pady=4)

        term_lbl = tk.Label(fixed_frame, text="Loan / Lease Term (months):", bg=SURFACE, fg=MUTED, font=self._font(-1))
        term_ent = self._entry(fixed_frame, term_v, width=24)
        rem_lbl = tk.Label(fixed_frame, text="Remaining Payments:", bg=SURFACE, fg=MUTED, font=self._font(-1))
        rem_ent = self._entry(fixed_frame, rem_v, width=24)
        bal_lbl = tk.Label(fixed_frame, text=f"Remaining Loan Balance ({self._sym().strip()}):", bg=SURFACE, fg=MUTED, font=self._font(-1))
        bal_ent = self._entry(fixed_frame, bal_v, width=24)
        apr_lbl = tk.Label(fixed_frame, text="Interest Rate / APR %:", bg=SURFACE, fg=MUTED, font=self._font(-1))
        apr_ent = self._entry(fixed_frame, apr_v, width=24)

        def sync_fixed_fields() -> None:
            if fixed_v.get():
                fixed_frame.grid(row=6, column=0, columnspan=2, sticky="ew", pady=(4, 4))
                fk = kind_rev_map.get(fkind_v.get(), "bill")
                if fk in ("loan", "lease"):
                    term_lbl.grid(row=1, column=0, sticky="w", pady=4, padx=(0, 10))
                    term_ent.grid(row=1, column=1, sticky="ew", pady=4)
                    rem_lbl.grid(row=2, column=0, sticky="w", pady=4, padx=(0, 10))
                    rem_ent.grid(row=2, column=1, sticky="ew", pady=4)
                else:
                    term_lbl.grid_forget()
                    term_ent.grid_forget()
                    rem_lbl.grid_forget()
                    rem_ent.grid_forget()
                if fk == "loan":
                    bal_lbl.grid(row=3, column=0, sticky="w", pady=4, padx=(0, 10))
                    bal_ent.grid(row=3, column=1, sticky="ew", pady=4)
                    apr_lbl.grid(row=4, column=0, sticky="w", pady=4, padx=(0, 10))
                    apr_ent.grid(row=4, column=1, sticky="ew", pady=4)
                else:
                    bal_lbl.grid_forget()
                    bal_ent.grid_forget()
                    apr_lbl.grid_forget()
                    apr_ent.grid_forget()
            else:
                fixed_frame.grid_forget()

        tk.Checkbutton(
            body,
            text="Fixed Expense (Rent, Mortgage, Car Loan/Lease, Insurance, etc.)",
            variable=fixed_v,
            command=sync_fixed_fields,
            bg=SURFACE,
            fg=FG,
            selectcolor=BG,
            activebackground=SURFACE,
            activeforeground=FG,
            font=self._font(-1),
        ).grid(row=4, column=0, columnspan=2, sticky="w", pady=(6, 2))

        tk.Checkbutton(
            body,
            text="Roll over unused monthly budget into next month",
            variable=roll_v,
            bg=SURFACE,
            fg=FG,
            selectcolor=BG,
            activebackground=SURFACE,
            activeforeground=FG,
            font=self._font(-1),
        ).grid(row=5, column=0, columnspan=2, sticky="w", pady=(2, 4))

        sync_fixed_fields()

        def save_cat(_e: Any = None) -> None:
            cname = name_v.get().strip()
            if not cname:
                self._error("Missing Name", "Please enter an expense or category name.", parent=win)
                return
            try:
                cap = round_money(max(0.0, float(amt_v.get().replace("$", "").replace("€", "").replace("£", "").replace(",", "").strip())))
            except ValueError:
                self._error("Invalid Amount", "Please enter a valid payment amount.", parent=win)
                return
            due_day = 0
            next_due_date = ""
            raw_due = due_v.get().strip()
            if raw_due:
                if "-" in raw_due:
                    try:
                        parsed_d = dt.date.fromisoformat(raw_due)
                        next_due_date = parsed_d.isoformat()
                        due_day = parsed_d.day
                    except ValueError:
                        self._error("Invalid Due Date", "Enter a day (1–31) or full date (YYYY-MM-DD).", parent=win)
                        return
                else:
                    try:
                        due_day = int(raw_due)
                        if due_day < 1 or due_day > 31:
                            raise ValueError
                    except ValueError:
                        self._error("Invalid Due Day", "Enter a day (1–31) or full date (YYYY-MM-DD).", parent=win)
                        return

            freq_code = FIXED_FREQUENCY_CODE.get(freq_v.get().strip(), "monthly")
            is_fixed = bool(fixed_v.get())
            fk = kind_rev_map.get(fkind_v.get(), "bill") if is_fixed else "bill"
            term = rem = 0
            bal = apr = 0.0
            if is_fixed and fk in ("loan", "lease"):
                try:
                    term = max(1, int(term_v.get().strip()))
                    rem = max(0, int(rem_v.get().strip()))
                    if fk == "loan":
                        bal = round_money(max(0.0, float(bal_v.get() or 0.0)))
                        apr = round(max(0.0, float(apr_v.get() or 0.0)), 3)
                except ValueError:
                    self._error("Invalid Loan/Lease Details", "Check term, remaining payments, balance, and APR.", parent=win)
                    return

            now = now_ms()
            dev_id = self.data["settings"]["deviceId"]
            chosen_cat_cur = "EUR" if "EUR" in cat_cur_v.get().upper() else "USD"
            fields_update = {
                "name": cname,
                "frequency": freq_code,
                "monthlyBudget": cap,
                "currency": chosen_cat_cur,
                "dueDay": due_day,
                "nextDueDate": next_due_date,
                "rollover": bool(roll_v.get()),
                "isFixedCost": is_fixed,
                "fixedKind": fk,
                "termMonths": term,
                "remainingPayments": rem,
                "remainingBalance": bal,
                "interestRate": apr,
                "updatedAt": now,
                "deviceId": dev_id,
            }
            if existing is not None:
                existing.update(fields_update)
            else:
                fields_update.update({"id": generate_id("cat"), "emoji": "", "color": ACCENT, "kind": "expense"})
                self.data["categories"].append(fields_update)

            win.destroy()
            tag = f" ({freq_v.get()})" if is_fixed else ""
            csym = symbol_from_currency_code(chosen_cat_cur)
            self.persist(f"Saved '{cname}{tag}' ({format_money(cap, csym)}).")
            if callable(on_saved):
                on_saved()

        def open_view_from_here() -> None:
            win.destroy()
            self.open_view_budgets_dialog()

        btns = tk.Frame(body, bg=SURFACE)
        btns.grid(row=7, column=0, columnspan=2, sticky="ew", pady=(14, 0))
        self._btn(btns, "Cancel", win.destroy, small=True).pack(side="left")
        if existing is None:
            self._btn(btns, "View All Fixed Expenses & Budgets...", open_view_from_here, small=True).pack(
                side="left", padx=(8, 0)
            )
        self._btn(btns, "Save", save_cat, primary=True, small=True).pack(side="right")
        e_name.bind_entry("<Return>", save_cat)
        e_amt.bind_entry("<Return>", save_cat)
        e_due.bind_entry("<Return>", save_cat)
        e_name.focus_set()

    def open_view_budgets_dialog(self) -> None:
        win, outer = self._create_themed_dialog(
            "Fixed Expenses & Monthly Budgets (A–Z)", 980, 560, resizable=True, modal=False, singleton_key="view_budgets"
        )
        if getattr(win, "_built", False):
            self.refresh_all()
            return
        setattr(win, "_built", True)

        body = tk.Frame(outer, bg=SURFACE)
        body.pack(fill="both", expand=True, padx=12, pady=10)

        lh = tk.Frame(body, bg=SURFACE)
        lh.pack(fill="x", pady=(0, 6))
        tk.Label(
            lh, text="Fixed Expenses & Monthly Budgets (A–Z)", bg=SURFACE, fg=FG, font=self._font(1, bold=True)
        ).pack(side="left")

        summary_lbl = tk.Label(
            body, text="", bg=SURFACE2, fg=BORDER, font=self._font(-1, bold=True), anchor="w", padx=10, pady=5
        )
        summary_lbl.pack(fill="x", pady=(0, 6))

        bcols = ("category", "due", "budget", "details", "spent", "remaining", "pct")
        tree_box = tk.Frame(body, bg=SURFACE)
        tree_box.pack(fill="both", expand=True, pady=(0, 8))
        tree = ttk.Treeview(tree_box, columns=bcols, show="headings", selectmode="browse")
        for cid, label, w in [
            ("category", "Expense / Category", 230),
            ("due", "Due Day", 70),
            ("budget", "Monthly Amt", 110),
            ("details", "Fixed / Loan / Lease Details", 235),
            ("spent", "Spent", 95),
            ("remaining", "Remaining", 95),
            ("pct", "Used %", 65),
        ]:
            tree.heading(cid, text=label)
            tree.column(cid, width=w, anchor="w" if cid in ("category", "details") else "e")

        vsb = ttk.Scrollbar(tree_box, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=vsb.set)
        tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")

        def refresh_popup_table() -> None:
            mk = today_iso()[:7]
            sym = self._sym()
            tree.delete(*tree.get_children())
            rows = compute_category_budgets(self.data, mk)
            fixed_sum = compute_fixed_costs_summary(self.data)
            total_budget = round_money(sum(r["effectiveBudget"] for r in rows))
            total_spent = round_money(sum(r["spent"] for r in rows))
            summary_lbl.config(
                text=(
                    f"Fixed Monthly Costs: {format_money(fixed_sum['totalMonthlyFixed'], sym)}/mo   |   "
                    f"Loan Balances: {format_money(fixed_sum['totalRemainingLoanBalance'], sym)}   |   "
                    f"Total Monthly Budget: {format_money(total_budget, sym)}   |   "
                    f"Spent ({mk}): {format_money(total_spent, sym)}"
                )
            )
            acodes_bud = get_category_account_codes(self.data)
            for row in rows:
                cat = row["category"]
                cat_sym = symbol_from_currency_code(str(cat.get("currency") or "USD"))
                is_fixed = bool(cat.get("isFixedCost", False))
                c_code = acodes_bud.get(cat["id"], "")
                base_nm = f"{c_code}  {cat['name']}" if c_code else cat["name"]
                disp_name = f"{base_nm} (Fixed Cost)" if is_fixed else base_nm
                freq_lbl = FIXED_FREQUENCY_LABEL.get(str(cat.get("frequency") or "monthly"), "Monthly")
                due_d = int(cat.get("dueDay") or 0)
                due_txt = str(cat.get("nextDueDate") or (f"Day {due_d}" if due_d > 0 else "—"))
                fkind = str(cat.get("fixedKind", "bill"))
                if is_fixed and fkind == "loan":
                    details = (
                        f"Loan ({freq_lbl}) · Bal {format_money(cat.get('remainingBalance', 0), cat_sym)} · "
                        f"{float(cat.get('interestRate', 0)):.2f}% · "
                        f"{int(cat.get('remainingPayments', 0))}/{int(cat.get('termMonths', 0))} left"
                    )
                elif is_fixed and fkind == "lease":
                    details = f"Lease ({freq_lbl}) · {int(cat.get('remainingPayments', 0))}/{int(cat.get('termMonths', 0))} left"
                elif is_fixed:
                    details = f"Fixed · {freq_lbl}"
                else:
                    details = f"Budget · {freq_lbl}"
                pct = f"{row['percentUsed']}%" if row["effectiveBudget"] > 0 else "—"
                tree.insert(
                    "",
                    "end",
                    iid=cat["id"],
                    values=(
                        disp_name,
                        due_txt,
                        format_money(cat["monthlyBudget"], cat_sym),
                        details,
                        format_money(row["spent"], cat_sym),
                        format_money(row["remaining"], cat_sym),
                        pct,
                    ),
                )

        def _edit_sel() -> None:
            sel = tree.selection()
            if not sel:
                self._info("Select an Item", "Click an item in the list first.", parent=win)
                return
            cat = next((c for c in self.data["categories"] if c["id"] == sel[0]), None)
            if cat:
                self.open_category_dialog(existing=cat, parent=win)

        def _log_pay() -> None:
            sel = tree.selection()
            if not sel:
                self._info("Select an Item", "Click a Fixed Cost or Loan/Lease item first.", parent=win)
                return
            try:
                tx = apply_category_fixed_payment(self.data, sel[0])
                self.persist(f"Logged monthly payment for '{tx['merchant']}' ({format_money(tx['amount'], self._sym())}).")
            except ValueError as exc:
                self._error("Cannot Log Payment", str(exc), parent=win)

        def _del_sel() -> None:
            sel = tree.selection()
            if not sel:
                return
            cat = next((c for c in self.data["categories"] if c["id"] == sel[0]), None)
            if not cat:
                return
            if not self._ask_yesno("Delete Item", f"Delete '{cat['name']}'?", warning=True, parent=win):
                return
            now = now_ms()
            cat["deletedAt"] = now
            cat["updatedAt"] = now
            cat["deviceId"] = self.data["settings"]["deviceId"]
            for rec in self.data.get("recurringExpenses", []):
                if not rec.get("deletedAt") and rec.get("isFixedCategory") and rec.get("categoryId") == cat["id"]:
                    rec["deletedAt"] = now
                    rec["active"] = False
                    rec["updatedAt"] = now
            self.persist(f"Deleted '{cat['name']}'.")

        tree.bind("<Double-1>", lambda _e: _edit_sel())
        self._btn(lh, "+ Add New", lambda: self.open_category_dialog(default_fixed=True, parent=win), primary=True, small=True).pack(
            side="right", padx=(6, 0)
        )
        self._btn(lh, "Delete", _del_sel, danger=True, small=True).pack(side="right", padx=(6, 0))
        self._btn(lh, "Log Payment", _log_pay, small=True).pack(side="right", padx=(6, 0))
        self._btn(lh, "Edit", _edit_sel, small=True).pack(side="right")

        foot = tk.Frame(body, bg=SURFACE)
        foot.pack(fill="x")
        self._btn(foot, "Close", win.destroy, small=True).pack(side="right")

        self._register_window_refresher(win, refresh_popup_table)
        refresh_popup_table()

    # ------------------------------------------------------------------
    # ACTION 2B: INCOME (Date, From, Type, Amount, Method, Scan/Upload Invoice + Fixed/One-Time)
    # ------------------------------------------------------------------
    def open_add_income_dialog(
        self,
        existing: dict[str, Any] | None = None,
        existing_fixed: dict[str, Any] | None = None,
        default_fixed: bool = False,
        parent: tk.Misc | None = None,
    ) -> None:
        is_edit_fixed = existing_fixed is not None
        is_edit_tx = existing is not None
        sym_clean = self._sym().strip() or "$"
        win, outer = self._create_themed_dialog(
            "Edit Fixed / Recurring Income"
            if is_edit_fixed
            else ("Edit Income" if is_edit_tx else "Enter Income"),
            660,
            615,
            parent=parent,
        )
        body = tk.Frame(outer, bg=SURFACE)
        body.pack(fill="both", expand=True, padx=16, pady=12)

        init_sched = "fixed" if (is_edit_fixed or (not is_edit_tx and default_fixed)) else "one_time"
        sched_var = tk.StringVar(value=init_sched)

        sched_row = tk.Frame(body, bg=SURFACE)
        sched_row.pack(fill="x", pady=(0, 4))
        hint_lbl = tk.Label(body, text="", bg=SURFACE, fg=MUTED, font=self._font(-2), anchor="w", justify="left", wraplength=610)
        hint_lbl.pack(fill="x", pady=(0, 6))

        form = tk.Frame(body, bg=SURFACE)
        form.pack(fill="x")
        form.columnconfigure(1, weight=1)

        src_obj = existing_fixed if is_edit_fixed else existing
        kind_choices = [
            "1010  Pay / Salary",
            "1020  Social Security / Pension",
            "1030  Interest / Dividends",
            "1040  Rent Received",
            "1050  Stock Sales (Brokerage)",
            "1060  Stock Sales (IRA)",
            "1070  Refunds",
            "1080  Item Sold",
            "1090  Other Income",
        ]
        raw_init_kind = str(src_obj.get("incomeKind", "Pay / Salary")) if src_obj else "Pay / Salary"
        if raw_init_kind == "Stock Sales":
            raw_init_kind = "Stock Sales (Brokerage)"
        init_kind = next(
            (kc for kc in kind_choices if re.sub(r"^\d{4}\s+", "", kc).lower() == raw_init_kind.strip().lower()),
            kind_choices[0],
        )
        kind_v = tk.StringVar(value=init_kind)

        src_v = tk.StringVar(
            value=str(existing_fixed.get("name", ""))
            if existing_fixed
            else (str(existing.get("merchant", "")) if existing else "")
        )
        amt_v = tk.StringVar(value=f"{float(src_obj.get('amount', 0.0)):.2f}" if src_obj else "")
        date_v = tk.StringVar(value=str(existing.get("date", today_iso())) if existing else today_iso())

        init_freq_code = str(existing_fixed.get("frequency", "monthly")) if existing_fixed else "monthly"
        freq_v = tk.StringVar(value=FIXED_FREQUENCY_LABEL.get(init_freq_code, "Monthly"))
        init_due_txt = ""
        if existing_fixed:
            if existing_fixed.get("nextDueDate"):
                init_due_txt = str(existing_fixed.get("nextDueDate"))
            elif existing_fixed.get("dueDay"):
                init_due_txt = str(existing_fixed.get("dueDay"))
        due_v = tk.StringVar(value=init_due_txt)

        pm_choices = ["Cash in Hand", "Debit Card", "Credit Card", "Bank / Check", "ACH", "Wire", "Brokerage Cash", "IRA Cash"]
        pm_to_code = {
            "Cash in Hand": "cash",
            "Cash": "cash",
            "Debit Card": "debit",
            "Credit Card": "credit",
            "Bank / Check": "check",
            "Check": "check",
            "ACH": "ach",
            "Wire": "wire",
            "Brokerage Cash": "brokerage",
            "IRA Cash": "ira",
        }
        code_to_pm = {
            "cash": "Cash in Hand",
            "debit": "Debit Card",
            "credit": "Credit Card",
            "check": "Bank / Check",
            "ach": "ACH",
            "wire": "Wire",
            "brokerage": "Brokerage Cash",
            "ira": "IRA Cash",
        }
        init_pm_code = str(src_obj.get("paymentMethod", "ach")).lower() if src_obj else "ach"
        method_v = tk.StringVar(value=code_to_pm.get(init_pm_code, "ACH"))

        banks = sorted(
            [b for b in self.data.get("banks", []) if not b.get("deletedAt")],
            key=lambda b: format_account_label(b).lower(),
        )
        bank_id_by_lbl = {format_account_label(b): b["id"] for b in banks}
        bank_labels = ["Cash in Hand (Wallet)"] + list(bank_id_by_lbl.keys())
        brok_inc_labels = [format_account_label(b) for b in banks if str(b.get("accountType", "")).strip() in ("Brokerage", "Brokerage Cash")]
        ira_inc_labels = [format_account_label(b) for b in banks if str(b.get("accountType", "")).strip() == "IRA"]
        cash_inc_labels = [format_account_label(b) for b in banks if str(b.get("accountType", "")).strip() == "Cash in Hand"]
        init_bank_lbl = bank_labels[0]
        if src_obj and src_obj.get("bankId"):
            for lbl, bid in bank_id_by_lbl.items():
                if bid == src_obj["bankId"]:
                    init_bank_lbl = lbl
                    break
        bank_v = tk.StringVar(value=init_bank_lbl)

        invoice_holder: dict[str, Any] = {
            "dataUrl": None,
            "ocrText": "",
            "photoRef": None,
            "existingReceiptId": src_obj.get("receiptId") if src_obj else None,
        }
        inv_status_var = tk.StringVar(
            value="Invoice already attached." if invoice_holder["existingReceiptId"] else "Optional — scan or upload invoice offline."
        )

        def _on_inc_kind_change(chosen_k: str) -> None:
            lk = chosen_k.strip().lower()
            if "stock sales (ira)" in lk:
                method_v.set("IRA Cash")
                if ira_inc_labels:
                    bank_v.set(ira_inc_labels[0])
            elif "stock sales (brokerage)" in lk:
                method_v.set("Brokerage Cash")
                if brok_inc_labels:
                    bank_v.set(brok_inc_labels[0])

        def _on_inc_method_change(chosen_m: str) -> None:
            mc = pm_to_code.get(chosen_m.strip(), "ach")
            if mc == "brokerage" and brok_inc_labels:
                bank_v.set(brok_inc_labels[0])
            elif mc == "ira" and ira_inc_labels:
                bank_v.set(ira_inc_labels[0])
            elif mc == "cash":
                bank_v.set(cash_inc_labels[0] if cash_inc_labels else bank_labels[0])

        # Payment Method at top, Deposit Account / Entity right below it
        tk.Label(form, text="PAYMENT METHOD:", bg=SURFACE, fg=FG, font=self._font(0, bold=True)).grid(
            row=0, column=0, sticky="w", pady=5, padx=(0, 12)
        )
        self._dropdown(form, method_v, pm_choices, width=28, on_select=_on_inc_method_change).grid(
            row=0, column=1, sticky="ew", pady=5
        )

        tk.Label(form, text="ENTITY / DEPOSIT ACCT:", bg=SURFACE, fg=FG, font=self._font(0, bold=True)).grid(
            row=1, column=0, sticky="w", pady=5, padx=(0, 12)
        )
        self._dropdown(form, bank_v, bank_labels, width=28).grid(row=1, column=1, sticky="ew", pady=5)

        date_lbl = tk.Label(form, text="DATE:", bg=SURFACE, fg=FG, font=self._font(0, bold=True))
        e_date = self._entry(form, date_v, width=28)

        freq_lbl = tk.Label(form, text="FREQUENCY:", bg=SURFACE, fg=FG, font=self._font(0, bold=True))
        freq_drop = self._dropdown(form, freq_v, [lbl for _, lbl in FIXED_FREQUENCIES], width=28)
        due_lbl = tk.Label(form, text="DEPOSIT DAY / DATE:", bg=SURFACE, fg=FG, font=self._font(0, bold=True))
        e_due = self._entry(form, due_v, width=28)

        tk.Label(form, text="FROM:", bg=SURFACE, fg=FG, font=self._font(0, bold=True)).grid(
            row=4, column=0, sticky="w", pady=5, padx=(0, 12)
        )
        e_src = self._entry(form, src_v, width=28)
        e_src.grid(row=4, column=1, sticky="ew", pady=5)

        tk.Label(form, text="TYPE:", bg=SURFACE, fg=FG, font=self._font(0, bold=True)).grid(
            row=5, column=0, sticky="w", pady=5, padx=(0, 12)
        )
        self._dropdown(form, kind_v, kind_choices, width=28, on_select=_on_inc_kind_change).grid(
            row=5, column=1, sticky="ew", pady=5
        )

        amt_lbl = tk.Label(form, text=f"AMOUNT ({sym_clean}):", bg=SURFACE, fg=FG, font=self._font(0, bold=True))
        amt_lbl.grid(row=6, column=0, sticky="w", pady=5, padx=(0, 12))
        e_amt = self._entry(form, amt_v, width=28)
        e_amt.grid(row=6, column=1, sticky="ew", pady=5)

        tk.Label(form, text="INVOICE:", bg=SURFACE, fg=FG, font=self._font(0, bold=True)).grid(
            row=7, column=0, sticky="w", pady=5, padx=(0, 12)
        )
        inv_ctrl = tk.Frame(form, bg=SURFACE)
        inv_ctrl.grid(row=7, column=1, sticky="ew", pady=5)

        inv_preview_card = self._card(body, bg=BG, border_color=CTRL_BORDER, parent_bg=SURFACE)
        ip_inner = tk.Frame(inv_preview_card.body, bg=BG)
        ip_inner.pack(fill="both", expand=True, padx=4, pady=2)
        inv_thumb_lbl = tk.Label(ip_inner, bg=SURFACE2, fg=MUTED, text="", width=14)
        inv_thumb_lbl.pack(side="left", padx=(0, 8), pady=2)
        inv_ocr_txt = tk.Text(
            ip_inner, height=3, bg=SURFACE2, fg=FG, relief="flat", bd=0, highlightthickness=0, wrap="word", font=self._font(-1)
        )
        inv_ocr_txt.pack(side="left", fill="both", expand=True, pady=2)

        def _set_inv_text(txt: str) -> None:
            inv_ocr_txt.config(state="normal")
            inv_ocr_txt.delete("1.0", tk.END)
            inv_ocr_txt.insert("1.0", txt)
            inv_ocr_txt.config(state="disabled")

        def open_camera_inv() -> None:
            try:
                if hasattr(os, "startfile"):
                    os.startfile("microsoft.windows.camera:")  # type: ignore[attr-defined]
                    inv_status_var.set("Camera opened — snap invoice, then click SCAN / UPLOAD INVOICE.")
            except Exception as exc:
                self._error("Cannot Open Camera", str(exc), parent=win)

        def do_scan_invoice() -> None:
            saved_dir = str(self.data.get("settings", {}).get("lastInvoiceFolder", "") or "").strip()
            init_dir = Path(saved_dir) if (saved_dir and Path(saved_dir).exists()) else Path("C:\\")
            fpath = filedialog.askopenfilename(
                parent=win,
                initialdir=str(init_dir) if init_dir.exists() else str(Path.home()),
                title="Scan / Upload Invoice (100% Local Offline OCR)",
                filetypes=[("Invoice Image Files", "*.jpg *.jpeg *.png *.heic *.heif *.bmp *.webp *.tif *.tiff"), ("All Files", "*.*")],
            )
            if not fpath:
                return
            self.data.setdefault("settings", {})["lastInvoiceFolder"] = str(Path(fpath).parent)
            save_vault(self.data, self.vault_path)
            inv_status_var.set(f"Scanning {Path(fpath).name} locally...")
            if not inv_preview_card.winfo_ismapped():
                inv_preview_card.pack(fill="x", pady=(4, 6), before=btns)
            _set_inv_text("Reading invoice text offline on your computer...")
            win.update_idletasks()
            try:
                _ensure_heif_registered()
                with Image.open(fpath) as raw_im:
                    thumb = raw_im.copy().convert("RGB")
                    thumb.thumbnail((105, 85), Image.Resampling.LANCZOS)
                    photo = ImageTk.PhotoImage(thumb)
                    invoice_holder["photoRef"] = photo
                    inv_thumb_lbl.config(image=photo, text="", width=0)

                res = scan_receipt_offline(Path(fpath))
                invoice_holder["dataUrl"] = res["thumbnailDataUrl"]
                invoice_holder["ocrText"] = res["rawText"]
                raw_found = (res.get("rawText") or "").strip()
                _set_inv_text(
                    raw_found if raw_found else "(Invoice attached — text too faint to read automatically; confirm fields above.)"
                )
                if res["merchant"] and not src_v.get().strip():
                    src_v.set(res["merchant"])
                if res["total"] is not None and not amt_v.get().strip():
                    amt_v.set(f"{res['total']:.2f}")
                if res["date"] and sched_var.get() == "one_time":
                    date_v.set(res["date"])
                inv_status_var.set(f"✓ Attached ({Path(fpath).name})")
                if not del_inv_btn.winfo_ismapped():
                    del_inv_btn.pack(side="left", padx=(0, 8), after=cam_inv_btn)
            except Exception as exc:
                _set_inv_text(f"Scan error: {exc}")
                inv_status_var.set(f"Could not scan automatically: {exc}")
                if not del_inv_btn.winfo_ismapped():
                    del_inv_btn.pack(side="left", padx=(0, 8), after=cam_inv_btn)

        def do_delete_invoice() -> None:
            invoice_holder["dataUrl"] = None
            invoice_holder["ocrText"] = ""
            invoice_holder["photoRef"] = None
            invoice_holder["existingReceiptId"] = None
            inv_thumb_lbl.config(image="", text="", width=14)
            _set_inv_text("")
            if inv_preview_card.winfo_ismapped():
                inv_preview_card.pack_forget()
            if del_inv_btn.winfo_ismapped():
                del_inv_btn.pack_forget()
            inv_status_var.set("Invoice deleted — click SCAN / UPLOAD INVOICE to attach another.")

        self._btn(inv_ctrl, "SCAN / UPLOAD INVOICE", do_scan_invoice, primary=True, small=True).pack(
            side="left", padx=(0, 6)
        )
        cam_inv_btn = self._btn(inv_ctrl, "Open Camera", open_camera_inv, small=True)
        cam_inv_btn.pack(side="left", padx=(0, 6))
        del_inv_btn = self._btn(inv_ctrl, "Delete Invoice", do_delete_invoice, danger=True, small=True)
        if invoice_holder["existingReceiptId"]:
            del_inv_btn.pack(side="left", padx=(0, 8))
        tk.Label(
            inv_ctrl, textvariable=inv_status_var, bg=SURFACE, fg=ACCENT, font=self._font(-2), anchor="w"
        ).pack(side="left", fill="x", expand=True)

        btn_fixed: OvalButton
        btn_onetime: OvalButton

        def set_schedule(mode: str) -> None:
            sched_var.set(mode)
            btn_fixed.set_role("tab_active" if mode == "fixed" else "tab")
            btn_onetime.set_role("tab_active" if mode == "one_time" else "tab")
            date_lbl.grid_forget()
            e_date.grid_forget()
            freq_lbl.grid_forget()
            freq_drop.grid_forget()
            due_lbl.grid_forget()
            e_due.grid_forget()
            if mode == "fixed":
                amt_lbl.config(text=f"AMOUNT / PMT ({sym_clean}):")
                freq_lbl.grid(row=2, column=0, sticky="w", pady=5, padx=(0, 12))
                freq_drop.grid(row=2, column=1, sticky="ew", pady=5)
                due_lbl.grid(row=3, column=0, sticky="w", pady=5, padx=(0, 12))
                e_due.grid(row=3, column=1, sticky="ew", pady=5)
                hint_lbl.config(
                    text="Enter ONCE — repeats automatically every cycle & factors into Monthly Cash-Flow & Projections without double-counting."
                )
            else:
                amt_lbl.config(text=f"AMOUNT ({sym_clean}):")
                date_lbl.grid(row=2, column=0, sticky="w", pady=5, padx=(0, 12))
                e_date.grid(row=2, column=1, sticky="ew", pady=5)
                hint_lbl.config(
                    text="One-Time / Variable income — counts ONLY for this date/month & account without projecting into future months."
                )

        btn_onetime = self._btn(
            sched_row, "ONE-TIME / VARIABLE", lambda: set_schedule("one_time"), role="tab_active", small=True
        )
        btn_fixed = self._btn(sched_row, "FIXED / RECURRING", lambda: set_schedule("fixed"), role="tab", small=True)
        if not is_edit_fixed:
            btn_onetime.pack(side="left", padx=(0, 8))
        if not is_edit_tx:
            btn_fixed.pack(side="left")
        set_schedule(init_sched)

        def save_income(_e: Any = None) -> None:
            try:
                amt = round_money(
                    float(amt_v.get().replace("$", "").replace("€", "").replace("£", "").replace(",", "").strip())
                )
                if amt <= 0:
                    raise ValueError
            except ValueError:
                self._error("Invalid Amount", "Please enter an income amount greater than 0.", parent=win)
                return

            ikind = re.sub(r"^\d{4}\s+", "", kind_v.get().strip()).strip() or "Pay / Salary"
            src = src_v.get().strip() or ikind
            bank_id = bank_id_by_lbl.get(bank_v.get().strip(), "")
            chosen_m = method_v.get().strip()
            pm_code = pm_to_code.get(chosen_m, "ach")
            now = now_ms()
            dev_id = self.data["settings"]["deviceId"]

            receipt_id = invoice_holder["existingReceiptId"]
            if invoice_holder["dataUrl"]:
                receipt_id = generate_id("rcpt")
                self.data.setdefault("receipts", []).insert(
                    0,
                    {
                        "id": receipt_id,
                        "dataUrl": invoice_holder["dataUrl"],
                        "ocrText": invoice_holder["ocrText"],
                        "createdAt": now,
                        "updatedAt": now,
                        "deviceId": dev_id,
                    },
                )

            if sched_var.get() == "fixed":
                freq_code = FIXED_FREQUENCY_CODE.get(freq_v.get().strip(), "monthly")
                due_raw = due_v.get().strip()
                due_day = 0
                next_due_iso = ""
                if due_raw:
                    if "-" in due_raw:
                        try:
                            d_parsed = dt.date.fromisoformat(due_raw)
                            next_due_iso = d_parsed.isoformat()
                            due_day = d_parsed.day
                        except ValueError:
                            self._error("Invalid Date", "Use day 1–31 (e.g. 3) or YYYY-MM-DD (e.g. 2027-01-03).", parent=win)
                            return
                    else:
                        try:
                            due_day = int(due_raw)
                            if due_day < 1 or due_day > 31:
                                raise ValueError
                        except ValueError:
                            self._error("Invalid Day", "Enter a day of month between 1 and 31 (or leave blank).", parent=win)
                            return

                fi_payload = {
                    "name": src,
                    "incomeKind": ikind,
                    "amount": amt,
                    "frequency": freq_code,
                    "dueDay": due_day,
                    "nextDueDate": next_due_iso,
                    "bankId": bank_id,
                    "paymentMethod": pm_code,
                    "paymentLabel": chosen_m,
                    "receiptId": receipt_id,
                    "note": f"{ikind} ({chosen_m})",
                    "updatedAt": now,
                    "deviceId": dev_id,
                }
                if existing_fixed is not None:
                    existing_fixed.update(fi_payload)
                else:
                    fi_payload["id"] = generate_id("finc")
                    self.data.setdefault("fixedIncomes", []).append(fi_payload)
                win.destroy()
                freq_lbl_txt = FIXED_FREQUENCY_LABEL.get(freq_code, "Monthly")
                self.persist(f"Saved Fixed Income '{src}' (+{format_money(amt, self._sym())} · {freq_lbl_txt}).")
                return

            d_str = date_v.get().strip() or today_iso()
            try:
                dt.date.fromisoformat(d_str)
            except ValueError:
                self._error("Invalid Date", "Please use YYYY-MM-DD format.", parent=win)
                return

            if ikind == "Pay / Salary":
                cat_id = "cat_income_salary"
            elif ikind == "Stock Sales (Brokerage)":
                cat_id = "cat_income_stock_brokerage"
            elif ikind == "Stock Sales (IRA)":
                cat_id = "cat_income_stock_ira"
            else:
                cat_id = "cat_income_other"
            payload = {
                "date": d_str,
                "merchant": src,
                "amount": amt,
                "type": "income",
                "incomeKind": ikind,
                "incomeSchedule": "one_time",
                "categoryId": cat_id,
                "creditCardId": "",
                "bankId": bank_id,
                "paymentMethod": pm_code,
                "paymentLabel": chosen_m,
                "receiptId": receipt_id,
                "verificationStatus": "verified",
                "note": f"{ikind} ({chosen_m})",
                "updatedAt": now,
                "deviceId": dev_id,
            }
            if existing is not None:
                existing.update(payload)
            else:
                payload.update({"id": generate_id("tx"), "paidByMemberId": "member_primary", "splitMode": "personal"})
                self.data["transactions"].insert(0, payload)
            win.destroy()
            self.persist(f"Saved One-Time Income '{src}' (+{format_money(amt, self._sym())} · {chosen_m}).")

        def open_view_inc() -> None:
            win.destroy()
            self.open_view_income_dialog()

        btns = tk.Frame(body, bg=SURFACE)
        btns.pack(fill="x", side="bottom", pady=(10, 0))
        self._btn(btns, "Cancel", win.destroy, small=True).pack(side="left")
        if existing is None and existing_fixed is None:
            self._btn(btns, "View / Edit Income & Fixed Income...", open_view_inc, small=True).pack(side="left", padx=(8, 0))
        self._btn(btns, "Save Income", save_income, primary=True, small=True).pack(side="right")
        e_src.bind_entry("<Return>", save_income)
        e_amt.bind_entry("<Return>", save_income)
        e_date.bind_entry("<Return>", save_income)
        e_due.bind_entry("<Return>", save_income)
        e_src.focus_set()

    def open_view_income_dialog(self) -> None:
        win, outer = self._create_themed_dialog(
            "Income Manager — Fixed Recurring Income & One-Time History",
            960,
            610,
            resizable=True,
            modal=False,
            singleton_key="view_income",
        )
        if getattr(win, "_built", False):
            self.refresh_all()
            return
        setattr(win, "_built", True)

        body = tk.Frame(outer, bg=SURFACE)
        body.pack(fill="both", expand=True, padx=12, pady=10)

        # Top Section: Fixed / Recurring Income
        fi_hdr = tk.Frame(body, bg=SURFACE)
        fi_hdr.pack(fill="x", pady=(0, 4))
        fi_title_lbl = tk.Label(
            fi_hdr, text="Fixed / Recurring Income (Auto-Applied Every Cycle)", bg=SURFACE, fg=ACCENT, font=self._font(1, bold=True)
        )
        fi_title_lbl.pack(side="left")
        self._btn(
            fi_hdr, "+ Add Fixed Income", lambda: self.open_add_income_dialog(default_fixed=True, parent=win), primary=True, small=True
        ).pack(side="right")

        fi_cols = ("name", "kind", "freq", "sched", "account", "amount", "monthly")
        fi_box = tk.Frame(body, bg=SURFACE)
        fi_box.pack(fill="both", expand=True, pady=(0, 4))
        fi_tree = ttk.Treeview(fi_box, columns=fi_cols, show="headings", selectmode="browse", height=6)
        self.fixed_income_tree = fi_tree
        for cid, lbl, w in [
            ("name", "Source", 190),
            ("kind", "Type", 145),
            ("freq", "Frequency", 105),
            ("sched", "Deposit Day / Date", 115),
            ("account", "Deposit To", 150),
            ("amount", "Per Payment", 100),
            ("monthly", "Monthly Equiv", 105),
        ]:
            fi_tree.heading(cid, text=lbl)
            fi_tree.column(cid, width=w, anchor="e" if cid in ("amount", "monthly") else "w")
        fi_vsb = ttk.Scrollbar(fi_box, orient="vertical", command=fi_tree.yview)
        fi_tree.configure(yscrollcommand=fi_vsb.set)
        fi_tree.pack(side="left", fill="both", expand=True)
        fi_vsb.pack(side="right", fill="y")

        fi_btns = tk.Frame(body, bg=SURFACE)
        fi_btns.pack(fill="x", pady=(0, 10))
        fi_tot_lbl = tk.Label(fi_btns, text="", bg=SURFACE, fg=MUTED, font=self._font(-1))
        fi_tot_lbl.pack(side="right")

        # Bottom Section: One-Time & Logged Income History
        hdr = tk.Frame(body, bg=SURFACE)
        hdr.pack(fill="x", pady=(0, 4))
        tk.Label(
            hdr, text="One-Time & Logged Income History", bg=SURFACE, fg=BORDER, font=self._font(1, bold=True)
        ).pack(side="left")
        self._btn(
            hdr, "+ Add One-Time Income", lambda: self.open_add_income_dialog(default_fixed=False, parent=win), small=True
        ).pack(side="right")

        cols = ("date", "merchant", "kind", "account", "amount")
        box = tk.Frame(body, bg=SURFACE)
        box.pack(fill="both", expand=True, pady=(0, 8))
        tree = ttk.Treeview(box, columns=cols, show="headings", selectmode="browse", height=7)
        for cid, lbl, w in [
            ("date", "Date", 100),
            ("merchant", "Source / Description", 260),
            ("kind", "Type", 155),
            ("account", "Deposited To", 190),
            ("amount", "Amount", 115),
        ]:
            tree.heading(cid, text=lbl)
            tree.column(cid, width=w, anchor="e" if cid == "amount" else "w")
        vsb = ttk.Scrollbar(box, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=vsb.set)
        tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")

        def refresh_inc() -> None:
            bank_map = {b["id"]: format_account_label(b) for b in self.data.get("banks", [])}

            fi_tree.delete(*fi_tree.get_children())
            fi_sum = compute_fixed_income_summary(self.data)
            for row in fi_sum["rows"]:
                fi = row["fixedIncome"]
                fi_sym = symbol_from_currency_code(str(fi.get("currency") or "USD"))
                flbl = FIXED_FREQUENCY_LABEL.get(str(fi.get("frequency") or "monthly"), "Monthly")
                sched_txt = str(fi.get("nextDueDate") or (f"Day {fi['dueDay']}" if fi.get("dueDay") else "Auto"))
                fi_tree.insert(
                    "",
                    "end",
                    iid=fi["id"],
                    values=(
                        fi.get("name", ""),
                        fi.get("incomeKind", "Fixed Income"),
                        flbl,
                        sched_txt,
                        bank_map.get(fi.get("bankId") or "", "Cash / Unassigned"),
                        f"+{format_money(fi.get('amount', 0.0), fi_sym)}",
                        f"+{format_money(row['monthlyEquivalent'], fi_sym)}/mo",
                    ),
                )
            fi_tot_lbl.config(
                text=f"Total Monthly Fixed Income: +{format_money(fi_sum['monthlyFixedIncome'], '$')}/mo  ·  Pending This Month: +{format_money(fi_sum['remainingFixedThisMonth'], '$')}"
            )

            tree.delete(*tree.get_children())
            incs = [t for t in self.data["transactions"] if not t.get("deletedAt") and t.get("type") == "income"]
            incs.sort(key=lambda t: (t.get("date", ""), t.get("updatedAt", 0)), reverse=True)
            for tx in incs:
                tx_sym = symbol_from_currency_code(get_tx_currency(tx, self.data))
                tree.insert(
                    "",
                    "end",
                    iid=tx["id"],
                    values=(
                        tx.get("date", ""),
                        tx.get("merchant", ""),
                        tx.get("incomeKind") or tx.get("note") or "Income",
                        bank_map.get(tx.get("bankId") or "", "Cash / Unassigned"),
                        f"+{format_money(tx.get('amount', 0.0), tx_sym)}",
                    ),
                )

        def edit_fixed() -> None:
            sel = fi_tree.selection()
            if not sel:
                return
            fi = next((x for x in self.data.get("fixedIncomes", []) if x["id"] == sel[0]), None)
            if fi:
                self.open_add_income_dialog(existing_fixed=fi, parent=win)

        def del_fixed() -> None:
            sel = fi_tree.selection()
            if not sel:
                return
            fi = next((x for x in self.data.get("fixedIncomes", []) if x["id"] == sel[0]), None)
            if not fi:
                return
            if not self._ask_yesno("Delete Fixed Income", f"Remove recurring income '{fi['name']}'?", warning=True, parent=win):
                return
            now = now_ms()
            fi["deletedAt"] = now
            fi["updatedAt"] = now
            self.persist(f"Deleted Fixed Income '{fi['name']}'.")

        def edit_sel() -> None:
            sel = tree.selection()
            if not sel:
                return
            tx = next((t for t in self.data["transactions"] if t["id"] == sel[0]), None)
            if tx:
                self.open_add_income_dialog(existing=tx, parent=win)

        def del_sel() -> None:
            sel = tree.selection()
            if not sel:
                return
            now = now_ms()
            for t in self.data["transactions"]:
                if t["id"] == sel[0]:
                    t["deletedAt"] = now
                    t["updatedAt"] = now
                    break
            self.persist("Deleted income entry.")

        fi_tree.bind("<Double-1>", lambda _e: edit_fixed())
        self._btn(fi_btns, "Edit Fixed", edit_fixed, small=True).pack(side="left", padx=(0, 6))
        self._btn(fi_btns, "Delete Fixed", del_fixed, danger=True, small=True).pack(side="left")

        tree.bind("<Double-1>", lambda _e: edit_sel())
        foot = tk.Frame(body, bg=SURFACE)
        foot.pack(fill="x")
        self._btn(foot, "Edit Entry", edit_sel, small=True).pack(side="left", padx=(0, 6))
        self._btn(foot, "Delete Entry", del_sel, danger=True, small=True).pack(side="left")
        self._btn(foot, "Close", win.destroy, small=True).pack(side="right")

        self._register_window_refresher(win, refresh_inc)
        refresh_inc()

    # ------------------------------------------------------------------
    # ACTION 4: LOG TRANSFERS (Checking/Savings/CD/Brokerage/IRA/401K "XXXX")
    # ------------------------------------------------------------------
    def _all_transfer_account_options(self) -> tuple[list[str], dict[str, str]]:
        # Exclude Cash in Hand, Debit cards, and approx stock-holding accounts from transfers
        excluded_types = {"cash in hand", "debit", "brokerage stocks (approx.)", "ira stocks (approx.)"}
        banks = sorted(
            [
                b
                for b in self.data.get("banks", [])
                if not b.get("deletedAt")
                and str(b.get("accountType", "Checking")).strip().lower() not in excluded_types
            ],
            key=lambda b: (str(b.get("accountType", "Checking")).lower(), format_account_label(b).lower()),
        )
        cards = sorted(
            [c for c in self.data.get("creditCards", []) if not c.get("deletedAt")],
            key=lambda c: format_card_label(c).lower(),
        )
        id_by_lbl: dict[str, str] = {}
        labels: list[str] = []
        for b in banks:
            atype = str(b.get("accountType", "Checking")).strip()
            nm = str(b.get("name", "")).strip()
            l4 = re.sub(r"\D", "", str(b.get("last4") or ""))[-4:]
            if atype.lower() == "ira" and not l4 and nm.lower() in ("", "ira", "ira cash"):
                lbl = "IRA"
            else:
                lbl = format_account_label(b)
            labels.append(lbl)
            id_by_lbl[lbl] = b["id"]
        for c in cards:
            lbl = f"Credit Card: {format_card_label(c)}"
            labels.append(lbl)
            id_by_lbl[lbl] = c["id"]
        return labels, id_by_lbl

    def open_log_transfer_dialog(
        self, existing: dict[str, Any] | None = None, parent: tk.Misc | None = None
    ) -> None:
        OTHER_EXT_LABEL = "Other / External Recipient"
        win, outer = self._create_themed_dialog(
            "Edit Account Transfer" if existing else "Log Transfer Between Accounts", 620, 560, parent=parent
        )
        body = tk.Frame(outer, bg=SURFACE)
        body.pack(fill="both", expand=True, padx=16, pady=12)
        body.columnconfigure(1, weight=1)

        labels, id_by_lbl = self._all_transfer_account_options()
        if not labels:
            labels = ["(Click '+ Add Account' below to add Checking, Savings, CD, Brokerage, IRA, 401K)"]

        date_v = tk.StringVar(value=str(existing.get("date", today_iso())) if existing else today_iso())
        method_choices = ["Internal Transfer", "ACH", "Wire", "SWIFT"]
        init_method = str(existing.get("transferMethod", "Internal Transfer") or "Internal Transfer") if existing else "Internal Transfer"
        if init_method not in method_choices:
            init_method = "Internal Transfer"
        method_v = tk.StringVar(value=init_method)
        amt_v = tk.StringVar(value=f"{float(existing.get('amount', 0.0)):.2f}" if existing else "")
        purp_v = tk.StringVar(value=str(existing.get("purpose", "")) if existing else "")
        recip_name_v = tk.StringVar(value=str(existing.get("recipientName", "") or "") if existing else "")
        recip_acct_v = tk.StringVar(value=str(existing.get("recipientAccountNumber", "") or "") if existing else "")
        swift_v = tk.StringVar(value=str(existing.get("swiftCode", "") or "") if existing else "")
        mediator_v = tk.StringVar(value=str(existing.get("mediator", "") or "") if existing else "")

        init_from = labels[0]
        init_to = OTHER_EXT_LABEL
        if existing:
            for lbl, aid in id_by_lbl.items():
                if aid == existing.get("fromAccountId"):
                    init_from = lbl
                if aid == existing.get("toAccountId"):
                    init_to = lbl
            if not existing.get("toAccountId"):
                init_to = OTHER_EXT_LABEL
        else:
            other_opts = [lbl for lbl in labels if lbl != init_from]
            init_to = other_opts[0] if other_opts else OTHER_EXT_LABEL

        from_v = tk.StringVar(value=init_from)
        to_v = tk.StringVar(value=init_to)

        tk.Label(body, text="Date (YYYY-MM-DD):", bg=SURFACE, fg=MUTED, font=self._font(-1)).grid(
            row=0, column=0, sticky="w", pady=5, padx=(0, 10)
        )
        e_date = self._entry(body, date_v, width=28)
        e_date.grid(row=0, column=1, sticky="ew", pady=5)

        tk.Label(body, text="Transfer Method:", bg=SURFACE, fg=MUTED, font=self._font(-1)).grid(
            row=1, column=0, sticky="w", pady=5, padx=(0, 10)
        )
        method_drop = self._dropdown(
            body, method_v, method_choices, width=34, on_select=lambda _v: sync_transfer_fields()
        )
        method_drop.grid(row=1, column=1, sticky="ew", pady=5)

        tk.Label(body, text="From Account:", bg=SURFACE, fg=MUTED, font=self._font(-1)).grid(
            row=2, column=0, sticky="w", pady=5, padx=(0, 10)
        )
        from_drop = self._dropdown(
            body, from_v, labels, width=34, on_select=lambda _v: sync_to_options()
        )
        from_drop.grid(row=2, column=1, sticky="ew", pady=5)

        tk.Label(body, text="To Account:", bg=SURFACE, fg=MUTED, font=self._font(-1)).grid(
            row=3, column=0, sticky="w", pady=5, padx=(0, 10)
        )
        to_drop = self._dropdown(
            body, to_v, [lbl for lbl in labels if lbl != init_from] + [OTHER_EXT_LABEL], width=34,
            on_select=lambda _v: sync_transfer_fields(),
        )
        to_drop.grid(row=3, column=1, sticky="ew", pady=5)

        # Conditional SWIFT / Wire / External Recipient fields (rows 4..7)
        recip_name_lbl = tk.Label(body, text="Recipient Name:", bg=SURFACE, fg=ACCENT, font=self._font(-1, bold=True))
        e_recip_name = self._entry(body, recip_name_v, width=28)

        mediator_lbl = tk.Label(body, text="Mediating Entity:", bg=SURFACE, fg=MUTED, font=self._font(-1))
        e_mediator = self._entry(body, mediator_v, width=28)

        recip_acct_lbl = tk.Label(body, text="Recipient Acct #:", bg=SURFACE, fg=ACCENT, font=self._font(-1, bold=True))
        e_recip_acct = self._entry(body, recip_acct_v, width=28)

        swift_lbl = tk.Label(body, text="SWIFT / BIC #:", bg=SURFACE, fg=ACCENT, font=self._font(-1, bold=True))
        e_swift = self._entry(body, swift_v, width=28)

        tk.Label(body, text=f"Amount ({self._sym().strip()}):", bg=SURFACE, fg=MUTED, font=self._font(-1)).grid(
            row=8, column=0, sticky="w", pady=5, padx=(0, 10)
        )
        e_amt = self._entry(body, amt_v, width=28)
        e_amt.grid(row=8, column=1, sticky="ew", pady=5)

        tk.Label(body, text="Purpose:", bg=SURFACE, fg=MUTED, font=self._font(-1)).grid(
            row=9, column=0, sticky="w", pady=5, padx=(0, 10)
        )
        e_purp = self._entry(body, purp_v, width=28)
        e_purp.grid(row=9, column=1, sticky="ew", pady=5)

        def sync_transfer_fields() -> None:
            m = method_v.get().strip()
            is_ext = to_v.get().strip() == OTHER_EXT_LABEL
            is_swift_or_wire = m in ("SWIFT", "Wire")
            for w in (recip_name_lbl, e_recip_name, mediator_lbl, e_mediator, recip_acct_lbl, e_recip_acct, swift_lbl, e_swift):
                w.grid_forget()
            if is_ext:
                recip_name_lbl.grid(row=4, column=0, sticky="w", pady=4, padx=(0, 10))
                e_recip_name.grid(row=4, column=1, sticky="ew", pady=4)
                mediator_lbl.grid(row=5, column=0, sticky="w", pady=4, padx=(0, 10))
                e_mediator.grid(row=5, column=1, sticky="ew", pady=4)
            if is_ext or is_swift_or_wire:
                recip_acct_lbl.grid(row=6, column=0, sticky="w", pady=4, padx=(0, 10))
                e_recip_acct.grid(row=6, column=1, sticky="ew", pady=4)
            if is_swift_or_wire:
                swift_lbl.grid(row=7, column=0, sticky="w", pady=4, padx=(0, 10))
                e_swift.grid(row=7, column=1, sticky="ew", pady=4)

        def sync_to_options() -> None:
            cur_from = from_v.get().strip()
            valid_to = [lbl for lbl in labels if lbl != cur_from] + [OTHER_EXT_LABEL]
            to_drop.set_values(valid_to)
            if to_v.get().strip() not in valid_to:
                to_v.set(valid_to[0])
            sync_transfer_fields()

        def refresh_acct_choices() -> None:
            nonlocal labels, id_by_lbl
            labels, id_by_lbl = self._all_transfer_account_options()
            if labels:
                from_drop.set_values(labels)
                if from_v.get() not in labels:
                    from_v.set(labels[0])
                sync_to_options()

        sync_to_options()
        self._transfer_from_drop = from_drop
        self._transfer_to_drop = to_drop
        self._transfer_method_var = method_v
        self._transfer_sync_fields = sync_transfer_fields

        def save_transfer(_e: Any = None) -> None:
            if not id_by_lbl:
                self._error(
                    "Add An Account First",
                    "Click '+ Add Account' below to add an account (e.g. Checking, Savings, CD, Brokerage, IRA, 401K) before logging a transfer.",
                    parent=win,
                )
                return
            d_str = date_v.get().strip() or today_iso()
            try:
                dt.date.fromisoformat(d_str)
            except ValueError:
                self._error("Invalid Date", "Please use YYYY-MM-DD format.", parent=win)
                return
            fid = id_by_lbl.get(from_v.get().strip(), "")
            is_ext = to_v.get().strip() == OTHER_EXT_LABEL
            tid = "" if is_ext else id_by_lbl.get(to_v.get().strip(), "")
            if not fid:
                self._error("Select From Account", "Choose a valid From Account.", parent=win)
                return
            if not is_ext and not tid:
                self._error("Select To Account", "Choose a valid To Account.", parent=win)
                return
            if not is_ext and fid == tid:
                self._error("Same Account", "From Account and To Account must be different.", parent=win)
                return
            m = method_v.get().strip()
            r_name = recip_name_v.get().strip()
            r_acct = recip_acct_v.get().strip()
            r_swift = swift_v.get().strip()
            r_med = mediator_v.get().strip()
            if is_ext and not r_name:
                self._error("Missing Recipient Name", "Please enter the Recipient Name for this external transfer.", parent=win)
                return
            if m == "SWIFT" and not (r_acct or r_swift):
                self._error("Missing SWIFT / Account #", "For SWIFT transfers, enter the Recipient Acct # and/or SWIFT / BIC #.", parent=win)
                return
            try:
                amt = round_money(
                    float(amt_v.get().replace("$", "").replace("€", "").replace("£", "").replace(",", "").strip())
                )
                if amt <= 0:
                    raise ValueError
            except ValueError:
                self._error("Invalid Amount", "Please enter a transfer amount greater than 0.", parent=win)
                return

            now = now_ms()
            payload = {
                "date": d_str,
                "fromAccountId": fid,
                "toAccountId": tid,
                "transferMethod": m,
                "recipientName": r_name if is_ext else "",
                "recipientAccountNumber": r_acct if (is_ext or m in ("SWIFT", "Wire")) else "",
                "swiftCode": r_swift if m in ("SWIFT", "Wire") else "",
                "mediator": r_med if is_ext else "",
                "amount": amt,
                "purpose": purp_v.get().strip(),
                "updatedAt": now,
                "deviceId": self.data["settings"]["deviceId"],
            }
            if existing is not None:
                existing.update(payload)
            else:
                payload["id"] = generate_id("tr")
                self.data.setdefault("transfers", []).insert(0, payload)
            win.destroy()
            to_desc = r_name if is_ext else to_v.get()
            self.persist(
                f"Logged {m} {format_money(amt, self._sym())}: {from_v.get()} → {to_desc}."
            )

        def open_history() -> None:
            win.destroy()
            self.open_view_transfers_dialog()

        btns = tk.Frame(body, bg=SURFACE)
        btns.grid(row=10, column=0, columnspan=2, sticky="ew", pady=(14, 0))
        self._btn(btns, "Cancel", win.destroy, small=True).pack(side="left")
        self._btn(
            btns, "+ Add Account", lambda: self.open_bank_dialog(parent=win, on_saved=refresh_acct_choices), small=True
        ).pack(side="left", padx=(8, 0))
        if existing is None:
            self._btn(btns, "View Transfers...", open_history, small=True).pack(side="left", padx=(8, 0))
        self._btn(btns, "Save Transfer", save_transfer, primary=True, small=True).pack(side="right")

        e_amt.bind_entry("<Return>", save_transfer)
        e_purp.bind_entry("<Return>", save_transfer)
        e_amt.focus_set()

    def open_view_transfers_dialog(self) -> None:
        win, outer = self._create_themed_dialog(
            "Transfer History (Between Accounts)", 920, 500, resizable=True, modal=False, singleton_key="view_transfers"
        )
        if getattr(win, "_built", False):
            self.refresh_all()
            return
        setattr(win, "_built", True)

        body = tk.Frame(outer, bg=SURFACE)
        body.pack(fill="both", expand=True, padx=12, pady=10)

        hdr = tk.Frame(body, bg=SURFACE)
        hdr.pack(fill="x", pady=(0, 6))
        tk.Label(hdr, text="Logged Account Transfers", bg=SURFACE, fg=BORDER, font=self._font(1, bold=True)).pack(side="left")
        self._btn(hdr, "+ Log Transfer", lambda: self.open_log_transfer_dialog(parent=win), primary=True, small=True).pack(
            side="right"
        )

        cols = ("date", "from", "to", "amount", "purpose")
        box = tk.Frame(body, bg=SURFACE)
        box.pack(fill="both", expand=True, pady=(0, 8))
        tree = ttk.Treeview(box, columns=cols, show="headings", selectmode="browse")
        for cid, lbl, w in [
            ("date", "Date", 100),
            ("from", "From Account", 200),
            ("to", "To Account", 200),
            ("amount", "Amount", 110),
            ("purpose", "Purpose", 230),
        ]:
            tree.heading(cid, text=lbl)
            tree.column(cid, width=w, anchor="e" if cid == "amount" else "w")
        vsb = ttk.Scrollbar(box, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=vsb.set)
        tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")

        def refresh_trs() -> None:
            tree.delete(*tree.get_children())
            bank_by_id = {b["id"]: b for b in self.data.get("banks", [])}
            id_to_lbl = {b["id"]: format_account_label(b) for b in self.data.get("banks", [])}
            id_to_lbl.update({c["id"]: format_card_label(c) for c in self.data.get("creditCards", [])})
            trs = [t for t in self.data.get("transfers", []) if not t.get("deletedAt")]
            trs.sort(key=lambda t: (t.get("date", ""), t.get("updatedAt", 0)), reverse=True)
            for tr in trs:
                from_b = bank_by_id.get(tr.get("fromAccountId", ""))
                tr_cur = str(tr.get("currency") or "").strip().upper() or (get_account_currency(from_b, self.data) if from_b else "USD")
                tr_sym = symbol_from_currency_code(tr_cur)
                to_tid = tr.get("toAccountId", "")
                if to_tid:
                    to_txt = id_to_lbl.get(to_tid, "Account")
                else:
                    to_txt = str(tr.get("recipientName") or "External Recipient")
                meta_parts = []
                if tr.get("transferMethod") and tr.get("transferMethod") != "Internal Transfer":
                    meta_parts.append(str(tr["transferMethod"]))
                if tr.get("mediator"):
                    meta_parts.append(f"via {tr['mediator']}")
                if tr.get("recipientAccountNumber"):
                    meta_parts.append(f"Acct #{tr['recipientAccountNumber']}")
                if tr.get("swiftCode"):
                    meta_parts.append(f"SWIFT: {tr['swiftCode']}")
                if tr.get("purpose"):
                    meta_parts.append(str(tr["purpose"]))
                tree.insert(
                    "",
                    "end",
                    iid=tr["id"],
                    values=(
                        tr.get("date", ""),
                        id_to_lbl.get(tr.get("fromAccountId", ""), "Account"),
                        to_txt,
                        format_money(tr.get("amount", 0.0), tr_sym),
                        " · ".join(meta_parts),
                    ),
                )

        def edit_sel() -> None:
            sel = tree.selection()
            if not sel:
                return
            tr = next((t for t in self.data.get("transfers", []) if t["id"] == sel[0]), None)
            if tr:
                self.open_log_transfer_dialog(existing=tr, parent=win)

        def del_sel() -> None:
            sel = tree.selection()
            if not sel:
                return
            now = now_ms()
            for t in self.data.get("transfers", []):
                if t["id"] == sel[0]:
                    t["deletedAt"] = now
                    t["updatedAt"] = now
                    break
            self.persist("Deleted transfer.")

        tree.bind("<Double-1>", lambda _e: edit_sel())
        foot = tk.Frame(body, bg=SURFACE)
        foot.pack(fill="x")
        self._btn(foot, "Edit", edit_sel, small=True).pack(side="left", padx=(0, 6))
        self._btn(foot, "Delete", del_sel, danger=True, small=True).pack(side="left")
        self._btn(foot, "Close", win.destroy, small=True).pack(side="right")

        self._register_window_refresher(win, refresh_trs)
        refresh_trs()

    # ------------------------------------------------------------------
    # ACTION 5: VIEW ALL TRANSACTIONS (Filter, Sort, Download Filtered CSV, CLEAR ALL)
    # ------------------------------------------------------------------
    def open_all_transactions_window(self) -> None:
        win, outer = self._create_themed_dialog(
            "View All Transactions — Filter, Sort & Download CSV",
            1140,
            680,
            resizable=True,
            modal=False,
            singleton_key="view_all_tx",
        )
        if getattr(win, "_built", False):
            self.refresh_all()
            return
        setattr(win, "_built", True)

        body = tk.Frame(outer, bg=SURFACE)
        body.pack(fill="both", expand=True, padx=10, pady=8)

        # Filter bar card
        filt_card = self._card(body, bg=BG, border_color=CTRL_BORDER, parent_bg=SURFACE)
        filt_card.pack(fill="x", pady=(0, 8))

        self.tx_search_var = tk.StringVar()
        self.tx_acct_filter_var = tk.StringVar(value="All Accounts")
        self.tx_cat_filter_var = tk.StringVar(value="All Categories")
        self.tx_status_filter_var = tk.StringVar(value="All")
        self.tx_date_from_var = tk.StringVar()
        self.tx_date_to_var = tk.StringVar()
        self.tx_amt_min_var = tk.StringVar()
        self.tx_amt_max_var = tk.StringVar()

        r1 = tk.Frame(filt_card.body, bg=BG)
        r1.pack(fill="x", padx=6, pady=(2, 4))
        tk.Label(r1, text="Search:", bg=BG, fg=MUTED, font=self._font(-1)).pack(side="left", padx=(0, 4))
        e_search = self._entry(r1, self.tx_search_var, width=18)
        e_search.pack(side="left", padx=(0, 8))

        tk.Label(r1, text="Account / Card:", bg=BG, fg=MUTED, font=self._font(-1)).pack(side="left", padx=(0, 4))
        self.tx_acct_filter_drop = self._dropdown(
            r1, self.tx_acct_filter_var, ["All Accounts"], width=20, on_select=lambda _v: refresh_tx_table()
        )
        self.tx_acct_filter_drop.pack(side="left", padx=(0, 8))

        tk.Label(r1, text="Category:", bg=BG, fg=MUTED, font=self._font(-1)).pack(side="left", padx=(0, 4))
        self.tx_cat_filter_drop = self._dropdown(
            r1, self.tx_cat_filter_var, ["All Categories"], width=18, on_select=lambda _v: refresh_tx_table()
        )
        self.tx_cat_filter_drop.pack(side="left", padx=(0, 8))

        def apply_filter() -> None:
            for lbl, val in (("Date From", self.tx_date_from_var.get().strip()), ("Date To", self.tx_date_to_var.get().strip())):
                if val:
                    try:
                        dt.date.fromisoformat(val)
                    except ValueError:
                        self._error("Invalid Date", f"{lbl} must be YYYY-MM-DD.", parent=win)
                        return
            for lbl, raw in (("Min Amount", self.tx_amt_min_var.get().strip()), ("Max Amount", self.tx_amt_max_var.get().strip())):
                if raw:
                    try:
                        float(raw.replace("$", "").replace("€", "").replace(",", ""))
                    except ValueError:
                        self._error("Invalid Amount", f"{lbl} must be a valid number.", parent=win)
                        return
            refresh_tx_table()

        def clear_filters() -> None:
            self.tx_search_var.set("")
            self.tx_acct_filter_var.set("All Accounts")
            self.tx_cat_filter_var.set("All Categories")
            self.tx_status_filter_var.set("All")
            self.tx_date_from_var.set("")
            self.tx_date_to_var.set("")
            self.tx_amt_min_var.set("")
            self.tx_amt_max_var.set("")
            refresh_tx_table()

        self._apply_transactions_filter = apply_filter  # type: ignore[method-assign]
        self._clear_transactions_filters = clear_filters  # type: ignore[method-assign]

        self._btn(r1, "Search / Filter", apply_filter, primary=True, small=True).pack(side="left", padx=(0, 6))
        self._btn(r1, "Clear Filters", clear_filters, small=True).pack(side="left")

        r2 = tk.Frame(filt_card.body, bg=BG)
        r2.pack(fill="x", padx=6, pady=(0, 2))
        tk.Label(r2, text="Date From:", bg=BG, fg=MUTED, font=self._font(-1)).pack(side="left", padx=(0, 4))
        e_df = self._entry(r2, self.tx_date_from_var, width=10)
        e_df.pack(side="left", padx=(0, 6))
        tk.Label(r2, text="To:", bg=BG, fg=MUTED, font=self._font(-1)).pack(side="left", padx=(0, 4))
        e_dt = self._entry(r2, self.tx_date_to_var, width=10)
        e_dt.pack(side="left", padx=(0, 8))
        tk.Label(r2, text=f"Amt ({self._sym().strip()}) Min:", bg=BG, fg=MUTED, font=self._font(-1)).pack(side="left", padx=(0, 4))
        e_min = self._entry(r2, self.tx_amt_min_var, width=7)
        e_min.pack(side="left", padx=(0, 6))
        tk.Label(r2, text="Max:", bg=BG, fg=MUTED, font=self._font(-1)).pack(side="left", padx=(0, 4))
        e_max = self._entry(r2, self.tx_amt_max_var, width=7)
        e_max.pack(side="left", padx=(0, 8))
        tk.Label(r2, text="Status:", bg=BG, fg=MUTED, font=self._font(-1)).pack(side="left", padx=(0, 4))
        self._dropdown(
            r2, self.tx_status_filter_var, ["All", "Interim Only", "Verified Only"], width=13, on_select=lambda _v: refresh_tx_table()
        ).pack(side="left")

        for ent in (e_search, e_df, e_dt, e_min, e_max):
            ent.bind_entry("<Return>", lambda _e: apply_filter())

        self._btn(r2, "Download Filtered CSV", lambda: self.export_filtered_csv_dialog(parent=win), primary=True, small=True).pack(
            side="right", padx=(6, 0)
        )
        self._btn(r2, "Import Statement File", lambda: self.import_bank_file(parent=win), small=True).pack(side="right")

        summary_lbl = tk.Label(
            body, text="", bg=SURFACE2, fg=BORDER, font=self._font(-1, bold=True), anchor="w", padx=10, pady=4
        )
        summary_lbl.pack(fill="x", pady=(0, 6))

        cols = ("date", "merchant", "account", "category", "amount", "receipt", "trip")
        col_labels = {
            "date": "Date",
            "merchant": "Business / Merchant",
            "account": "Account / Card",
            "category": "Category",
            "amount": "Amount",
            "receipt": "Receipt",
            "trip": "Trip Tag",
        }
        t_box = tk.Frame(body, bg=SURFACE)
        t_box.pack(fill="both", expand=True, pady=(0, 6))
        tree = ttk.Treeview(t_box, columns=cols, show="headings", selectmode="browse")
        self.tx_tree = tree

        def sort_by(c: str) -> None:
            self._tx_sort = self._toggle_sort_state(self._tx_sort, c)
            refresh_tx_table()

        self._sort_tx_by = sort_by  # type: ignore[method-assign]

        for cid, w in [
            ("date", 105),
            ("merchant", 250),
            ("account", 190),
            ("category", 155),
            ("amount", 110),
            ("receipt", 70),
            ("trip", 85),
        ]:
            tree.heading(cid, text=col_labels[cid], command=lambda c=cid: sort_by(c))
            tree.column(cid, width=w, anchor="e" if cid == "amount" else "w")
        vsb = ttk.Scrollbar(t_box, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=vsb.set)
        tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")

        def refresh_tx_table() -> None:
            banks = sorted([b for b in self.data.get("banks", []) if not b.get("deletedAt")], key=lambda b: format_account_label(b).lower())
            cards = sorted([c for c in self.data.get("creditCards", []) if not c.get("deletedAt")], key=lambda c: format_card_label(c).lower())
            acct_vals = ["All Accounts", "Cash", "Checking / Cash"] + [format_account_label(b) for b in banks] + [format_card_label(c) for c in cards]
            dedup_accts: list[str] = []
            for a in acct_vals:
                if a not in dedup_accts:
                    dedup_accts.append(a)
            self.tx_acct_filter_drop.set_values(dedup_accts)
            if self.tx_acct_filter_var.get() not in dedup_accts:
                self.tx_acct_filter_var.set("All Accounts")

            acodes_tx = get_category_account_codes(self.data)
            all_active_cats = sorted(
                [c for c in self.data["categories"] if not c.get("deletedAt")],
                key=lambda c: (int(acodes_tx.get(c["id"], "9999")), str(c["name"]).lower()),
            )
            cat_vals = ["All Categories"] + [
                f"{acodes_tx[c['id']]}  {c['name']}" if c["id"] in acodes_tx else c["name"]
                for c in all_active_cats
            ]
            self.tx_cat_filter_drop.set_values(cat_vals)
            if self.tx_cat_filter_var.get() not in cat_vals:
                self.tx_cat_filter_var.set("All Categories")

            tree.delete(*tree.get_children())
            sym = self._sym()
            q = self.tx_search_var.get().strip().lower()
            acct_f = self.tx_acct_filter_var.get().strip()
            cat_f = self.tx_cat_filter_var.get().strip()
            status_f = self.tx_status_filter_var.get().strip()
            d_from = self.tx_date_from_var.get().strip()
            d_to = self.tx_date_to_var.get().strip()
            amt_min = amt_max = None
            if self.tx_amt_min_var.get().strip():
                try:
                    amt_min = float(self.tx_amt_min_var.get().strip().replace("$", "").replace("€", "").replace(",", ""))
                except ValueError:
                    amt_min = None
            if self.tx_amt_max_var.get().strip():
                try:
                    amt_max = float(self.tx_amt_max_var.get().strip().replace("$", "").replace("€", "").replace(",", ""))
                except ValueError:
                    amt_max = None

            cat_map = {c["id"]: c for c in self.data["categories"]}
            card_map = {c["id"]: format_card_label(c) for c in self.data.get("creditCards", [])}
            bank_map = {b["id"]: format_account_label(b) for b in self.data.get("banks", [])}

            all_active = [t for t in self.data["transactions"] if not t.get("deletedAt")]
            enriched: list[dict[str, Any]] = []
            for tx in all_active:
                is_interim = tx.get("verificationStatus") == "interim"
                if status_f == "Interim Only" and not is_interim:
                    continue
                if status_f == "Verified Only" and is_interim:
                    continue
                cat = cat_map.get(tx.get("categoryId", ""), {"name": "Other"})
                cat_name = str(cat.get("name", "Other"))
                if tx.get("creditCardId"):
                    acct_base = card_map.get(tx["creditCardId"], "Credit Card")
                elif tx.get("bankId"):
                    acct_base = bank_map.get(tx["bankId"], "Checking / Cash")
                elif tx.get("paymentMethod") == "cash":
                    acct_base = "Cash"
                else:
                    acct_base = "Checking / Cash"

                if acct_f != "All Accounts" and acct_base != acct_f:
                    continue
                cat_f_clean = re.sub(r"^\d{4}\s+", "", cat_f).strip()
                if cat_f != "All Categories" and cat_name != cat_f_clean:
                    continue
                tx_date = str(tx.get("date", ""))
                if d_from and tx_date < d_from:
                    continue
                if d_to and tx_date > d_to:
                    continue
                raw_amt = float(tx.get("amount", 0.0))
                if amt_min is not None and raw_amt < amt_min:
                    continue
                if amt_max is not None and raw_amt > amt_max:
                    continue

                inst_disp = f"{self._format_payment_instrument(tx, card_map, bank_map)} [Interim]" if is_interim else acct_base
                hay = f"{tx.get('merchant','')} {tx.get('note','')} {cat_name} {acct_base} {inst_disp} {tx.get('tripTag','')} {tx_date}".lower()
                if q and q not in hay:
                    continue

                is_pos = tx.get("type") in ("income", "card_payment")
                signed_amt = raw_amt if is_pos else -raw_amt
                sign = "+" if is_pos else "-"
                note = tx.get("note", "")
                merch_disp = f"{tx['merchant']}  ({note})" if note else tx["merchant"]
                tx_ccode = acodes_tx.get(str(tx.get("categoryId", "")), "")
                cat_lbl_base = f"{tx_ccode}  {cat_name}" if tx_ccode else cat_name
                cat_disp = f"{cat_lbl_base} (Fixed Cost)" if cat.get("isFixedCost") else cat_lbl_base
                enriched.append(
                    {
                        "tx": tx,
                        "date": tx_date,
                        "merchant": str(tx.get("merchant", "")).lower(),
                        "merch_disp": merch_disp,
                        "account": inst_disp.lower(),
                        "acct_lbl": inst_disp,
                        "category": cat_name.lower(),
                        "cat_disp": cat_disp,
                        "amount": signed_amt,
                        "amt_str": f"{sign}{format_money(raw_amt, sym)}",
                        "receipt": "yes" if tx.get("receiptId") else "",
                        "receipt_disp": "Yes" if tx.get("receiptId") else "",
                        "trip": str(tx.get("tripTag", "")).lower(),
                        "trip_disp": f"#{tx['tripTag']}" if tx.get("tripTag") else "",
                        "updatedAt": int(tx.get("updatedAt", 0)),
                    }
                )

            scol, sdesc = self._tx_sort
            if scol == "date":
                enriched.sort(key=lambda r: (r["date"], r["updatedAt"]), reverse=sdesc)
            elif scol == "amount":
                enriched.sort(key=lambda r: (r["amount"], r["date"]), reverse=sdesc)
            else:
                enriched.sort(key=lambda r: (r[scol], r["date"]), reverse=sdesc)

            self._update_sort_headings(tree, col_labels, scol, sdesc)
            self._last_filtered_txs = [r["tx"] for r in enriched]
            for r in enriched:
                tree.insert(
                    "",
                    "end",
                    iid=r["tx"]["id"],
                    values=(r["date"], r["merch_disp"], r["acct_lbl"], r["cat_disp"], r["amt_str"], r["receipt_disp"], r["trip_disp"]),
                )
            filt_net = round_money(sum(r["amount"] for r in enriched))
            summary_lbl.config(
                text=f"Showing {len(enriched)} of {len(all_active)} entries   ·   Filtered Net: {format_money(filt_net, sym)}   ·   Click any heading to sort ▲/▼"
            )

        def edit_sel() -> None:
            sel = tree.selection()
            if not sel:
                return
            tx = next((t for t in self.data["transactions"] if t["id"] == sel[0]), None)
            if not tx:
                return
            if tx.get("type") == "income":
                self.open_add_income_dialog(existing=tx, parent=win)
            else:
                self.open_enter_expense_dialog(existing=tx, parent=win)

        def del_sel() -> None:
            sel = tree.selection()
            if not sel:
                return
            now = now_ms()
            for t in self.data["transactions"]:
                if t["id"] == sel[0]:
                    t["deletedAt"] = now
                    t["updatedAt"] = now
                    break
            self.persist("Deleted transaction.")

        tree.bind("<Double-1>", lambda _e: edit_sel())

        foot = tk.Frame(body, bg=SURFACE)
        foot.pack(fill="x")
        self._btn(foot, "Edit Entry", edit_sel, small=True).pack(side="left", padx=(0, 6))
        self._btn(foot, "Recategorize & Remember", lambda: self._recategorize_from_tree(tree, parent=win), small=True).pack(
            side="left", padx=(0, 6)
        )
        self._btn(
            foot, "View Receipt Photo", lambda: (tree.selection() and self._open_receipt_viewer_for_tx_id(tree.selection()[0], parent=win)), small=True
        ).pack(side="left")
        self._btn(foot, "Close", win.destroy, small=True).pack(side="right", padx=(6, 0))
        self._btn(foot, "CLEAR ALL", lambda: self.clear_all_transactions(parent=win), danger=True, small=True).pack(
            side="right", padx=(6, 0)
        )
        self._btn(foot, "Delete Selected", del_sel, danger=True, small=True).pack(side="right")

        self._register_window_refresher(win, refresh_tx_table)
        refresh_tx_table()

    # ------------------------------------------------------------------
    # ACTION 6: VIEW CREDIT/DEBIT TRANSACTIONS (With Closing Date, Cycle, Side Panel)
    # ------------------------------------------------------------------
    def open_credit_cards_window(self) -> None:
        win, outer = self._create_themed_dialog(
            "View Credit Card Transactions",
            1140,
            680,
            resizable=True,
            modal=False,
            singleton_key="view_cards",
        )
        if getattr(win, "_built", False):
            self.refresh_all()
            return
        setattr(win, "_built", True)

        stage = tk.Frame(outer, bg=SURFACE)
        stage.pack(fill="both", expand=True, padx=10, pady=8)
        main_host = tk.Frame(stage, bg=SURFACE)
        main_host.pack(side="left", fill="both", expand=True)

        sel_card = self._card(main_host, bg=BG, border_color=CTRL_BORDER, parent_bg=SURFACE)
        sel_card.pack(fill="x", pady=(0, 8))

        self.selected_card_var = tk.StringVar(value="All Credit Cards")

        row1 = tk.Frame(sel_card.body, bg=BG)
        row1.pack(fill="x", padx=6, pady=(2, 4))
        tk.Label(row1, text="View Credit Card:", bg=BG, fg=MUTED, font=self._font(0, bold=True)).pack(side="left", padx=(0, 8))
        self.card_selector_drop = self._dropdown(
            row1, self.selected_card_var, ["All Credit Cards"], width=26, on_select=lambda _v: refresh_cards()
        )
        self.card_selector_drop.pack(side="left", padx=(0, 10))
        self._btn(row1, "+ Add Card", lambda: self.open_credit_card_dialog(parent=win), primary=True, small=True).pack(
            side="left", padx=(0, 6)
        )
        self._btn(row1, "Edit", lambda: self.edit_selected_card(parent=win), small=True).pack(side="left", padx=(0, 6))
        self._btn(row1, "Delete", lambda: self.delete_selected_card(parent=win), danger=True, small=True).pack(side="left")

        side_panel_ctl = self._build_embedded_browser_panel(stage, win, "card")
        self._btn(
            row1,
            "Open Website ↗",
            lambda: side_panel_ctl["open"](self._get_selected_card(allow_fallback=True)),
            small=True,
        ).pack(side="right")

        row2 = tk.Frame(sel_card.body, bg=BG)
        row2.pack(fill="x", padx=6, pady=(2, 2))
        self._btn(
            row2, "Import Statement File", lambda: self.import_bank_file(target_kind="card", parent=win), primary=True, small=True
        ).pack(side="left", padx=(0, 6))
        self._btn(
            row2, "Set Default Folder", lambda: self.choose_default_statement_folder("card", parent=win), small=True
        ).pack(side="left", padx=(0, 6))
        self._btn(row2, "Log Payment", lambda: self.log_selected_card_payment(parent=win), small=True).pack(side="left")

        card_folder_lbl = tk.Label(
            sel_card.body, text="", bg=BG, fg=MUTED, font=self._font(-2), anchor="w", justify="left"
        )
        card_folder_lbl.pack(fill="x", padx=8, pady=(2, 2))

        info_lbl = tk.Label(
            main_host, text="", bg=SURFACE2, fg=WARN, font=self._font(0, bold=True), anchor="w", justify="left", wraplength=980, padx=10, pady=6
        )
        info_lbl.pack(fill="x", pady=(0, 2))
        contact_lbl = tk.Label(
            main_host, text="", bg=SURFACE2, fg=MUTED, font=self._font(-1), anchor="w", justify="left", wraplength=980, padx=10, pady=4
        )
        contact_lbl.pack(fill="x", pady=(0, 6))

        cc_cols = ("date", "merchant", "account", "category", "amount")
        col_labels = {
            "date": "Date",
            "merchant": "Business / Description",
            "account": "Credit Card",
            "category": "Category / Type",
            "amount": "Amount",
        }
        c_box = tk.Frame(main_host, bg=SURFACE)
        c_box.pack(fill="both", expand=True, pady=(0, 6))
        tree = ttk.Treeview(c_box, columns=cc_cols, show="headings", selectmode="browse")
        self.card_charges_tree = tree

        def sort_cards(c: str) -> None:
            self._card_sort = self._toggle_sort_state(self._card_sort, c)
            refresh_cards()

        self._sort_card_by = sort_cards  # type: ignore[method-assign]

        for cid, w in [("date", 105), ("merchant", 310), ("account", 180), ("category", 160), ("amount", 115)]:
            tree.heading(cid, text=col_labels[cid], command=lambda c=cid: sort_cards(c))
            tree.column(cid, width=w, anchor="e" if cid == "amount" else "w")
        vsb = ttk.Scrollbar(c_box, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=vsb.set)
        tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")

        def refresh_cards() -> None:
            sym = "$"
            self.statement_folders = get_statement_folders(self.vault_dir, self.data.get("settings"))
            card_folder_lbl.config(text=f"Default Statements Folder: {self.statement_folders['card']}")
            cards = sorted(
                [c for c in self.data.get("creditCards", []) if not c.get("deletedAt")],
                key=lambda c: format_card_label(c).lower(),
            )
            names = ["All Credit Cards"] + [format_card_label(c) for c in cards]
            self.card_selector_drop.set_values(names)
            if self.selected_card_var.get() not in names:
                self.selected_card_var.set("All Credit Cards")

            card_map = {c["id"]: format_card_label(c) for c in cards}
            cc_sum = compute_credit_card_summary(self.data)
            if not cards:
                tree.delete(*tree.get_children())
                info_lbl.config(text="No credit card added yet — click '+ Add Card' above to track closing dates, cycle debt & statements.")
                contact_lbl.config(text="")
                return

            chosen = self.selected_card_var.get().strip()
            if chosen == "All Credit Cards":
                card_ids = set(card_map.keys())
                txs = [t for t in self.data["transactions"] if not t.get("deletedAt") and t.get("creditCardId") in card_ids]
                next_close = min(r["cycleEnd"] for r in cc_sum["rows"])
                info_lbl.config(
                    text=(
                        f"All Credit Cards ({len(cards)})   ·   Entries: {len(txs)}   ·   "
                        f"Total Debt: {format_money(cc_sum['totalDebt'], sym)}   ·   "
                        f"Cycle Charges: {format_money(cc_sum['totalCycleCharges'], sym)}   ·   "
                        f"Carryover: {format_money(cc_sum['totalCarryover'], sym)}   ·   Next Close: {next_close}"
                    )
                )
                contact_lbl.config(text="Select an individual card above to view its billing cycle dates, APR, phone, email, website & address.")
            else:
                card = self._get_selected_card(allow_fallback=True)
                assert card is not None
                row = next((r for r in cc_sum["rows"] if r["card"]["id"] == card["id"]), None)
                carry = row["carryoverBalance"] if row else float(card.get("carryoverBalance", 0.0))
                cyc_chg = row["cycleCharges"] if row else 0.0
                debt = row["currentBalance"] if row else carry
                c_start = row["cycleStart"] if row else ""
                c_end = row["cycleEnd"] if row else ""
                apr_txt = f"   ·   APR: {float(card.get('apr', 0.0)):.2f}%" if float(card.get("apr", 0.0)) > 0 else ""
                info_lbl.config(
                    text=(
                        f"{format_card_label(card)}   ·   Total Debt: {format_money(debt, sym)}   ·   "
                        f"Cycle ({c_start} → {c_end}): {format_money(cyc_chg, sym)}   ·   "
                        f"Carryover: {format_money(carry, sym)}{apr_txt}"
                    )
                )
                parts = []
                if card.get("phone"):
                    parts.append(f"Phone: {card['phone']}")
                if card.get("email"):
                    parts.append(f"Email: {card['email']}")
                if card.get("website"):
                    parts.append(f"Website: {card['website']}")
                if card.get("address"):
                    parts.append(f"Address: {card['address']}")
                contact_lbl.config(text="   ·   ".join(parts) if parts else "Click 'Edit' to add Closing Date, Last 4, Phone, Email, Website & Address.")
                txs = [t for t in self.data["transactions"] if not t.get("deletedAt") and t.get("creditCardId") == card["id"]]

            self._populate_account_charges_tree(
                tree, txs, card_map, "creditCardId", "Credit Card", self._card_sort, col_labels, is_card_view=True
            )

        def del_entry() -> None:
            sel = tree.selection()
            if not sel:
                return
            now = now_ms()
            for t in self.data["transactions"]:
                if t["id"] == sel[0]:
                    t["deletedAt"] = now
                    t["updatedAt"] = now
                    break
            self.persist("Deleted credit card entry.")

        foot = tk.Frame(main_host, bg=SURFACE)
        foot.pack(fill="x")
        self._btn(foot, "Recategorize", lambda: self._recategorize_from_tree(tree, parent=win), small=True).pack(
            side="left", padx=(0, 6)
        )
        self._btn(foot, "Move to Debit", lambda: self.move_entries_to_destination(tree, "card", "debit", parent=win), small=True).pack(
            side="left", padx=(0, 5)
        )
        self._btn(foot, "Move to CC", lambda: self.move_entries_to_destination(tree, "card", "cc", parent=win), small=True).pack(
            side="left", padx=(0, 5)
        )
        self._btn(foot, "Move to Bank", lambda: self.move_entries_to_destination(tree, "card", "bank", parent=win), small=True).pack(
            side="left", padx=(0, 5)
        )
        self._btn(foot, "Move to Brokerage", lambda: self.move_entries_to_destination(tree, "card", "brokerage", parent=win), small=True).pack(
            side="left", padx=(0, 5)
        )
        self._btn(foot, "Move to Cash in Hand", lambda: self.move_entries_to_destination(tree, "card", "cash", parent=win), small=True).pack(
            side="left"
        )
        self._btn(foot, "Close", win.destroy, small=True).pack(side="right", padx=(6, 0))
        self._btn(foot, "CLEAR ALL", lambda: self.clear_all_card_charges(parent=win), danger=True, small=True).pack(
            side="right", padx=(6, 0)
        )
        self._btn(foot, "Delete Entry", del_entry, danger=True, small=True).pack(side="right")

        self._register_window_refresher(win, refresh_cards)
        refresh_cards()

    # ------------------------------------------------------------------
    # ACTION 7: VIEW BANKING TRANSACTIONS (Checking / Savings / CD / Brokerage / IRA / 401K)
    # ------------------------------------------------------------------
    def open_banking_window(self) -> None:
        win, outer = self._create_themed_dialog(
            "View Banking & Debit Accounts (Checking, Savings, Debit, Brokerage, CDs)",
            1140,
            680,
            resizable=True,
            modal=False,
            singleton_key="view_banks",
        )
        if getattr(win, "_built", False):
            self.refresh_all()
            return
        setattr(win, "_built", True)

        stage = tk.Frame(outer, bg=SURFACE)
        stage.pack(fill="both", expand=True, padx=10, pady=8)
        main_host = tk.Frame(stage, bg=SURFACE)
        main_host.pack(side="left", fill="both", expand=True)

        sel_card = self._card(main_host, bg=BG, border_color=CTRL_BORDER, parent_bg=SURFACE)
        sel_card.pack(fill="x", pady=(0, 8))

        self.selected_bank_var = tk.StringVar(value="All Accounts")

        row1 = tk.Frame(sel_card.body, bg=BG)
        row1.pack(fill="x", padx=6, pady=(2, 4))
        tk.Label(row1, text="View Account:", bg=BG, fg=MUTED, font=self._font(0, bold=True)).pack(side="left", padx=(0, 8))
        self.bank_selector_drop = self._dropdown(
            row1, self.selected_bank_var, ["All Accounts"], width=28, on_select=lambda _v: refresh_banks()
        )
        self.bank_selector_drop.pack(side="left", padx=(0, 10))
        self._btn(row1, "+ Add Account", lambda: self.open_bank_dialog(parent=win), primary=True, small=True).pack(
            side="left", padx=(0, 6)
        )
        self._btn(row1, "Edit", lambda: self.edit_selected_bank(parent=win), small=True).pack(side="left", padx=(0, 6))
        self._btn(row1, "Delete", lambda: self.delete_selected_bank(parent=win), danger=True, small=True).pack(side="left")

        side_panel_ctl = self._build_embedded_browser_panel(stage, win, "bank")
        self._btn(
            row1,
            "Open Online Banking ↗",
            lambda: side_panel_ctl["open"](self._get_selected_bank(allow_fallback=True)),
            small=True,
        ).pack(side="right")

        row2 = tk.Frame(sel_card.body, bg=BG)
        row2.pack(fill="x", padx=6, pady=(2, 2))
        self._btn(
            row2, "Import Statement File", lambda: self.import_bank_file(target_kind="bank", parent=win), primary=True, small=True
        ).pack(side="left", padx=(0, 6))
        self._btn(
            row2, "Set Default Folder", lambda: self.choose_default_statement_folder("bank", parent=win), small=True
        ).pack(side="left")

        bank_folder_lbl = tk.Label(
            sel_card.body, text="", bg=BG, fg=MUTED, font=self._font(-2), anchor="w", justify="left"
        )
        bank_folder_lbl.pack(fill="x", padx=8, pady=(2, 2))

        info_lbl = tk.Label(
            main_host, text="", bg=SURFACE2, fg=BORDER, font=self._font(0, bold=True), anchor="w", justify="left", wraplength=980, padx=10, pady=6
        )
        info_lbl.pack(fill="x", pady=(0, 2))
        contact_lbl = tk.Label(
            main_host, text="", bg=SURFACE2, fg=MUTED, font=self._font(-1), anchor="w", justify="left", wraplength=980, padx=10, pady=4
        )
        contact_lbl.pack(fill="x", pady=(0, 6))

        cols = ("date", "merchant", "account", "category", "amount")
        col_labels = {
            "date": "Date",
            "merchant": "Business / Description",
            "account": "Account",
            "category": "Category / Type",
            "amount": "Amount",
        }
        b_box = tk.Frame(main_host, bg=SURFACE)
        b_box.pack(fill="both", expand=True, pady=(0, 6))
        tree = ttk.Treeview(b_box, columns=cols, show="headings", selectmode="browse")
        self.bank_charges_tree = tree

        def sort_banks(c: str) -> None:
            self._bank_sort = self._toggle_sort_state(self._bank_sort, c)
            refresh_banks()

        self._sort_bank_by = sort_banks  # type: ignore[method-assign]

        for cid, w in [("date", 105), ("merchant", 310), ("account", 190), ("category", 160), ("amount", 115)]:
            tree.heading(cid, text=col_labels[cid], command=lambda c=cid: sort_banks(c))
            tree.column(cid, width=w, anchor="e" if cid == "amount" else "w")
        vsb = ttk.Scrollbar(b_box, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=vsb.set)
        tree.pack(side="left", fill="both", expand=True)
        vsb.pack(side="right", fill="y")

        def refresh_banks() -> None:
            sym = self._sym()
            self.statement_folders = get_statement_folders(self.vault_dir, self.data.get("settings"))
            bank_folder_lbl.config(text=f"Default Statements Folder: {self.statement_folders['bank']}")
            banks = sorted(
                [
                    b
                    for b in self.data.get("banks", [])
                    if not b.get("deletedAt") and str(b.get("accountType", "")).strip().lower() != "cash in hand"
                ],
                key=lambda b: format_account_label(b).lower(),
            )
            names = ["All Accounts"] + [format_account_label(b) for b in banks]
            self.bank_selector_drop.set_values(names)
            if self.selected_bank_var.get() not in names:
                self.selected_bank_var.set("All Accounts")

            bank_map = {b["id"]: format_account_label(b) for b in banks}
            acct_bal = compute_account_balances(self.data)
            if not banks:
                tree.delete(*tree.get_children())
                info_lbl.config(text="No bank/deposit account added yet — click '+ Add Account' above to add Checking, Savings, CD, Brokerage, IRA, or 401K.")
                contact_lbl.config(text="")
                return

            chosen = self.selected_bank_var.get().strip()
            if chosen == "All Accounts":
                bank_ids = set(bank_map.keys())
                txs = [
                    t
                    for t in self.data["transactions"]
                    if not t.get("deletedAt")
                    and not t.get("creditCardId")
                    and t.get("bankId") in bank_ids
                    and str(t.get("paymentMethod") or "").strip().lower() != "cash"
                ]
                for tr in self.data.get("transfers", []):
                    if tr.get("deletedAt"):
                        continue
                    fid = str(tr.get("fromAccountId") or "")
                    tid = str(tr.get("toAccountId") or "")
                    method = str(tr.get("transferMethod") or "Transfer").strip()
                    recip = str(tr.get("recipientName") or tr.get("purpose") or bank_map.get(tid, "External")).strip()
                    if fid in bank_ids:
                        txs.append({
                            "id": tr["id"],
                            "date": tr.get("date", ""),
                            "type": "expense",
                            "merchant": f"{method}: → {recip}",
                            "bankId": fid,
                            "categoryId": "",
                            "paymentMethod": method.lower(),
                            "amount": float(tr.get("amount", 0.0)),
                            "updatedAt": tr.get("updatedAt", 0),
                        })
                deb_part = (
                    f"   ·   Debit: {format_money(acct_bal['debitTotal'], '$')}"
                    if abs(float(acct_bal.get("debitTotal", 0.0))) >= 0.005
                    else ""
                )
                info_lbl.config(
                    text=(
                        f"All Accounts ({len(banks)})   ·   Checking: {format_money(acct_bal['checkingTotal'], '$')}"
                        f"{deb_part}   ·   "
                        f"Savings: {format_money(acct_bal['savingsTotal'], '$')}   ·   "
                        f"Brokerage: {format_money(acct_bal['brokerageTotal'], '$')}   ·   "
                        f"CDs: {format_money(acct_bal['cdTotal'], '$')}   ·   Entries: {len(txs)}"
                    )
                )
                contact_lbl.config(text="Select an individual account above to view its estimated balance, transfers, and contact details.")
            else:
                bank = self._get_selected_bank(allow_fallback=True)
                assert bank is not None
                row = next((r for r in acct_bal["rows"] if r["account"]["id"] == bank["id"]), None)
                est = row["estimatedBalance"] if row else float(bank.get("anchorBalance", 0.0))
                tr_net = round_money((row["transfersIn"] - row["transfersOut"]) if row else 0.0)
                txs = [t for t in self.data["transactions"] if not t.get("deletedAt") and not t.get("creditCardId") and t.get("bankId") == bank["id"]]
                for tr in self.data.get("transfers", []):
                    if tr.get("deletedAt"):
                        continue
                    fid = str(tr.get("fromAccountId") or "")
                    tid = str(tr.get("toAccountId") or "")
                    method = str(tr.get("transferMethod") or "Transfer").strip()
                    if fid == bank["id"]:
                        recip = str(tr.get("recipientName") or tr.get("purpose") or bank_map.get(tid, "External")).strip()
                        txs.append({
                            "id": tr["id"],
                            "date": tr.get("date", ""),
                            "type": "expense",
                            "merchant": f"{method}: → {recip}",
                            "bankId": fid,
                            "categoryId": "",
                            "paymentMethod": method.lower(),
                            "amount": float(tr.get("amount", 0.0)),
                            "updatedAt": tr.get("updatedAt", 0),
                        })
                    elif tid == bank["id"]:
                        src_lbl = bank_map.get(fid, "External")
                        txs.append({
                            "id": tr["id"],
                            "date": tr.get("date", ""),
                            "type": "income",
                            "merchant": f"{method}: ← {src_lbl}",
                            "bankId": tid,
                            "categoryId": "",
                            "incomeKind": f"{method} Transfer",
                            "paymentMethod": method.lower(),
                            "amount": float(tr.get("amount", 0.0)),
                            "updatedAt": tr.get("updatedAt", 0),
                        })
                info_lbl.config(
                    text=(
                        f"{format_account_label(bank)}   ·   Est. Balance: {format_money(est, sym)}   ·   "
                        f"Transfers Net: {format_money(tr_net, sym)}   ·   Entries: {len(txs)}"
                    )
                )
                parts = []
                if bank.get("phone"):
                    parts.append(f"Phone: {bank['phone']}")
                if bank.get("email"):
                    parts.append(f"Email: {bank['email']}")
                if bank.get("website"):
                    parts.append(f"Website: {bank['website']}")
                if bank.get("address"):
                    parts.append(f"Address: {bank['address']}")
                contact_lbl.config(text="   ·   ".join(parts) if parts else "Click 'Edit' to set Last 4, Last Known Balance, Phone, Email, Website & Address.")

            self._populate_account_charges_tree(
                tree, txs, bank_map, "bankId", "Account", self._bank_sort, col_labels, is_card_view=False
            )

        def del_entry() -> None:
            sel = tree.selection()
            if not sel:
                return
            now = now_ms()
            for tr in self.data.get("transfers", []):
                if tr["id"] == sel[0] and not tr.get("deletedAt"):
                    tr["deletedAt"] = now
                    tr["updatedAt"] = now
                    self.persist("Deleted transfer entry.")
                    return
            for t in self.data["transactions"]:
                if t["id"] == sel[0]:
                    t["deletedAt"] = now
                    t["updatedAt"] = now
                    break
            self.persist("Deleted bank entry.")

        foot = tk.Frame(main_host, bg=SURFACE)
        foot.pack(fill="x")
        self._btn(foot, "Recategorize", lambda: self._recategorize_from_tree(tree, parent=win), small=True).pack(
            side="left", padx=(0, 6)
        )
        self._btn(foot, "Move to Debit", lambda: self.move_entries_to_destination(tree, "bank", "debit", parent=win), small=True).pack(
            side="left", padx=(0, 5)
        )
        self._btn(foot, "Move to CC", lambda: self.move_entries_to_destination(tree, "bank", "cc", parent=win), small=True).pack(
            side="left", padx=(0, 5)
        )
        self._btn(foot, "Move to Bank", lambda: self.move_entries_to_destination(tree, "bank", "bank", parent=win), small=True).pack(
            side="left", padx=(0, 5)
        )
        self._btn(foot, "Move to Brokerage", lambda: self.move_entries_to_destination(tree, "bank", "brokerage", parent=win), small=True).pack(
            side="left", padx=(0, 5)
        )
        self._btn(foot, "Move to Cash in Hand", lambda: self.move_entries_to_destination(tree, "bank", "cash", parent=win), small=True).pack(
            side="left"
        )
        self._btn(foot, "Close", win.destroy, small=True).pack(side="right", padx=(6, 0))
        self._btn(foot, "CLEAR ALL", lambda: self.clear_all_bank_charges(parent=win), danger=True, small=True).pack(
            side="right", padx=(6, 0)
        )
        self._btn(foot, "Delete Entry", del_entry, danger=True, small=True).pack(side="right")

        self._register_window_refresher(win, refresh_banks)
        refresh_banks()

    def _build_embedded_browser_panel(
        self, stage: tk.Frame, owner_win: tk.Toplevel, target_kind: str
    ) -> dict[str, Any]:
        """Collapsible Preferred Browser Side Panel docked on the right side of Banks or Cards window."""
        panel = self._card(stage, bg=BG, border_color=BORDER, parent_bg=SURFACE)
        sp = panel.body
        sp.configure(width=300)

        state: dict[str, Any] = {"item": None}

        sph = tk.Frame(sp, bg=BG)
        sph.pack(fill="x", padx=6, pady=(2, 6))
        tk.Label(sph, text="Browser Side Panel", bg=BG, fg=BORDER, font=self._font(0, bold=True)).pack(side="left")

        acct_lbl = tk.Label(
            sp, text="", bg=SURFACE2, fg=FG, font=self._font(-1, bold=True), anchor="w", padx=8, pady=5, wraplength=270, justify="left"
        )
        acct_lbl.pack(fill="x", padx=6, pady=(0, 8))

        installed_names = [b["name"] for b in detect_installed_browsers()] + ["Custom Browser..."]
        saved_browser = str(self.data["settings"].get("preferredBrowser", "System Default Browser"))
        if saved_browser not in installed_names:
            saved_browser = installed_names[0]
        pref_var = tk.StringVar(value=saved_browser)

        def on_browser_pick(chosen: str) -> None:
            if chosen == "Custom Browser...":
                exe = filedialog.askopenfilename(
                    parent=owner_win, title="Select Preferred Browser Executable", filetypes=[("Browser Application", "*.exe")]
                )
                if exe:
                    self.data["settings"]["preferredBrowser"] = "Custom Browser..."
                    self.data["settings"]["customBrowserExe"] = exe
                    save_vault(self.data, self.vault_path)
                    return
                pref_var.set("System Default Browser")
                chosen = "System Default Browser"
            self.data["settings"]["preferredBrowser"] = chosen
            save_vault(self.data, self.vault_path)

        tk.Label(sp, text="Preferred Browser:", bg=BG, fg=MUTED, font=self._font(-1)).pack(anchor="w", padx=6, pady=(0, 2))
        self._dropdown(sp, pref_var, installed_names, width=24, on_select=on_browser_pick).pack(fill="x", padx=6, pady=(0, 8))

        tk.Label(sp, text="Website URL:", bg=BG, fg=MUTED, font=self._font(-1)).pack(anchor="w", padx=6, pady=(0, 2))
        url_var = tk.StringVar()
        url_ent = self._entry(sp, url_var, width=24)
        url_ent.pack(fill="x", padx=6, pady=(0, 8))

        def close_panel() -> None:
            if panel.winfo_ismapped():
                panel.pack_forget()
            prev = self._pre_split_geometry.pop(id(owner_win), None)
            if prev:
                try:
                    owner_win.geometry(prev)
                except Exception:
                    pass

        def launch_browser(_e: Any = None) -> None:
            raw_url = url_var.get().strip()
            if not raw_url:
                self._info("Enter Website URL", "Type your bank or card website URL (e.g. https://www.chase.com).", parent=owner_win)
                return
            try:
                safe_url = normalize_bank_url(raw_url)
            except ValueError as exc:
                self._error("Invalid URL", str(exc), parent=owner_win)
                return
            item = state["item"]
            if item is not None and item.get("website", "") != safe_url:
                item["website"] = safe_url
                item["updatedAt"] = now_ms()
                save_vault(self.data, self.vault_path)
                self.refresh_all()
            wx, wy, ww, wh = get_windows_work_area(owner_win)
            left_w = max(620, int(ww * 0.50))
            right_w = max(480, ww - left_w)
            right_x = wx + left_w
            if id(owner_win) not in self._pre_split_geometry:
                try:
                    self._pre_split_geometry[id(owner_win)] = owner_win.geometry()
                except Exception:
                    pass
            try:
                owner_win.geometry(f"{left_w}x{wh}+{wx}+{wy}")
            except Exception:
                pass
            try:
                bname = pref_var.get() or "System Default Browser"
                msg = launch_url_in_preferred_browser(
                    safe_url,
                    browser_name=bname,
                    custom_exe=str(self.data["settings"].get("customBrowserExe", "")),
                    dock_rect=(right_x, wy, right_w, wh),
                )
                self.status_var.set(f"{msg} (Docked right half)")
                if bname in ("System Default Browser", "Mozilla Firefox", "Custom Browser..."):
                    owner_win.after(900, lambda: snap_external_foreground_window(owner_win, right_x, wy, right_w, wh))
            except Exception as exc:
                self._error("Cannot Open Browser", str(exc), parent=owner_win)

        url_ent.bind_entry("<Return>", launch_browser)
        self._btn(sph, "✕", close_panel, small=True).pack(side="right")
        self._btn(sp, "Open Browser Side-by-Side →", launch_browser, primary=True, small=True).pack(fill="x", padx=6, pady=(0, 8))
        self._btn(
            sp, "Import Statement File", lambda: self.import_bank_file(target_kind=target_kind, parent=owner_win), small=True
        ).pack(fill="x", padx=6, pady=(0, 6))
        self._btn(
            sp, "Set Default Folder", lambda: self.choose_default_statement_folder(target_kind, parent=owner_win), small=True
        ).pack(fill="x", padx=6, pady=(0, 6))
        self._btn(sp, "Restore Window", close_panel, small=True).pack(fill="x", padx=6, pady=(4, 4))

        def open_for(item: dict[str, Any] | None) -> None:
            state["item"] = item
            if not panel.winfo_ismapped():
                panel.pack(side="right", fill="y", padx=(8, 0))
            if item is not None:
                lbl = format_card_label(item) if target_kind == "card" else format_account_label(item)
                acct_lbl.config(text=lbl)
                url_var.set(item.get("website", ""))
                if url_var.get().strip():
                    launch_browser()
            else:
                acct_lbl.config(text="Enter Website URL Below")
                url_var.set("")
                url_ent.focus_set()

        return {"open": open_for, "close": close_panel}

    def _populate_account_charges_tree(
        self,
        tree: ttk.Treeview,
        txs: list[dict[str, Any]],
        acct_name_map: dict[str, str],
        acct_key: str,
        default_acct_label: str,
        sort_state: tuple[str, bool],
        col_labels: dict[str, str],
        is_card_view: bool = False,
    ) -> None:
        tree.delete(*tree.get_children())
        sym = self._sym()
        acodes_acct = get_category_account_codes(self.data)
        cat_map = {
            c["id"]: (f"{acodes_acct[c['id']]}  {c['name']}" if c["id"] in acodes_acct else c["name"])
            for c in self.data["categories"]
        }
        sort_col, sort_desc = sort_state

        def cat_label_for(tx: dict[str, Any]) -> str:
            if is_card_view and tx.get("type") == "card_payment":
                return "Card Payment"
            if tx.get("type") == "income":
                ik = str(tx.get("incomeKind") or "").strip()
                if ik:
                    ik_l = ik.lower()
                    inc_code = (
                        "1010" if any(k in ik_l for k in ("pay", "salary")) else
                        "1020" if ("social security" in ik_l or "pension" in ik_l) else
                        "1030" if ("interest" in ik_l or "dividend" in ik_l) else
                        "1040" if "rent" in ik_l else
                        "1060" if ("stock sale" in ik_l and "ira" in ik_l) else
                        "1050" if "stock sale" in ik_l else "1070"
                    )
                    return f"{inc_code}  {ik}"
            return cat_map.get(tx.get("categoryId", ""), "Misc / General")

        rows_data: list[dict[str, Any]] = []
        for tx in txs:
            is_pos = tx.get("type") in ("income", "card_payment")
            raw_amt = float(tx.get("amount", 0.0))
            signed_amt = raw_amt if is_pos else -raw_amt
            sign = "+" if is_pos else "-"
            tx_sym = "$" if is_card_view else symbol_from_currency_code(get_tx_currency(tx, self.data))
            acct_lbl = acct_name_map.get(tx.get(acct_key, ""), default_acct_label)
            cat_lbl = cat_label_for(tx)
            interim_tag = " [Interim]" if tx.get("verificationStatus") == "interim" else ""
            rows_data.append(
                {
                    "id": tx["id"],
                    "date": str(tx.get("date", "")),
                    "merchant": str(tx.get("merchant", "")).lower(),
                    "merch_disp": f"{tx.get('merchant', '')}{interim_tag}",
                    "account": acct_lbl.lower(),
                    "acct_lbl": acct_lbl,
                    "category": cat_lbl.lower(),
                    "cat_lbl": cat_lbl,
                    "amount": signed_amt,
                    "amt_disp": f"{sign}{format_money(raw_amt, tx_sym)}",
                    "updatedAt": int(tx.get("updatedAt", 0)),
                }
            )

        if sort_col == "date":
            rows_data.sort(key=lambda r: (r["date"], r["updatedAt"]), reverse=sort_desc)
        elif sort_col == "amount":
            rows_data.sort(key=lambda r: (r["amount"], r["date"]), reverse=sort_desc)
        else:
            rows_data.sort(key=lambda r: (r[sort_col], r["date"]), reverse=sort_desc)

        self._update_sort_headings(tree, col_labels, sort_col, sort_desc)
        for r in rows_data:
            tree.insert(
                "",
                "end",
                iid=r["id"],
                values=(r["date"], r["merch_disp"], r["acct_lbl"], r["cat_lbl"], r["amt_disp"]),
            )

    # ------------------------------------------------------------------
    # ACTION 8: ADD/DEL DEVICES (Wireless Phones, iPads, Tablets on Home Wi-Fi)
    # ------------------------------------------------------------------
    def open_devices_window(self) -> None:
        win, outer = self._create_themed_dialog(
            "Add / Delete Connected Wireless Devices", 640, 440, modal=False, singleton_key="devices_win"
        )
        if getattr(win, "_built", False):
            self.refresh_all()
            return
        setattr(win, "_built", True)

        body = tk.Frame(outer, bg=SURFACE)
        body.pack(fill="both", expand=True, padx=14, pady=12)

        hdr = tk.Frame(body, bg=SURFACE)
        hdr.pack(fill="x", pady=(0, 6))
        tk.Label(hdr, text="Connected Wireless Devices (Home Wi-Fi)", bg=SURFACE, fg=ACCENT, font=self._font(1, bold=True)).pack(
            side="left"
        )
        self._btn(hdr, "+ Add Device", lambda: self.open_add_device_dialog(parent=win), primary=True, small=True).pack(
            side="right"
        )

        tk.Label(
            body,
            text="Pair Android phones, iPhones, iPads, or tablets to auto-sync privately over your Home Wi-Fi router (zero cloud).",
            bg=SURFACE,
            fg=MUTED,
            wraplength=580,
            justify="left",
            font=self._font(-1),
        ).pack(anchor="w", pady=(0, 8))

        lb = tk.Listbox(
            body, bg=BG, fg=FG, selectbackground=ACCENT, selectforeground="#ffffff", highlightthickness=0, bd=0, font=self._font(0)
        )
        lb.pack(fill="both", expand=True, pady=(0, 10))

        def refresh_devs() -> None:
            lb.delete(0, tk.END)
            devs = self.data.get("settings", {}).get("pairedDevices", [])
            if not devs:
                lb.insert(tk.END, "No wireless devices paired yet. Click '+ Add Device' above to connect a phone, iPad, or tablet.")
            else:
                for d in devs:
                    lb.insert(
                        tk.END,
                        f"• {d.get('name', 'Device')} ({d.get('deviceType', 'Wireless')}) — Last synced: {d.get('lastSyncedAt', 'Never')}",
                    )

        def remove_dev() -> None:
            sel = lb.curselection()
            devs = self.data.get("settings", {}).get("pairedDevices", [])
            if not sel or int(sel[0]) >= len(devs):
                self._info("Select a Device", "Click a connected wireless device first.", parent=win)
                return
            dev = devs[int(sel[0])]
            if not self._ask_yesno("Remove Device", f"Disconnect '{dev['name']}' from Home Sync?", warning=True, parent=win):
                return
            devs.pop(int(sel[0]))
            self.data["settings"]["updatedAt"] = now_ms()
            self.persist(f"Disconnected '{dev['name']}'.")

        foot = tk.Frame(body, bg=SURFACE)
        foot.pack(fill="x")
        self._btn(foot, "Remove Selected Device", remove_dev, danger=True, small=True).pack(side="left")
        self._btn(foot, "Close", win.destroy, small=True).pack(side="right")

        self._register_window_refresher(win, refresh_devs)
        refresh_devs()

    def open_add_device_dialog(self, parent: tk.Misc | None = None) -> None:
        if not self.lan_sync.is_running:
            self.lan_sync.start()
        code, url = self.lan_sync.generate_pairing_code(ttl_seconds=600)
        self._refresh_sync_badge()

        win, outer = self._create_themed_dialog("Pair Wireless Device (Home Wi-Fi)", 520, 390, parent=parent)
        body = tk.Frame(outer, bg=SURFACE)
        body.pack(fill="both", expand=True, padx=16, pady=12)

        tk.Label(body, text="Connect a Phone, iPad, or Tablet on Home Wi-Fi", bg=SURFACE, fg=FG, font=self._font(2, bold=True)).pack(anchor="w")
        tk.Label(
            body,
            text="Connect your phone or tablet to the SAME Home Wi-Fi router as this computer. Zero internet or cloud servers are used.",
            bg=SURFACE, fg=MUTED, wraplength=460, justify="left", font=self._font(-1),
        ).pack(anchor="w", pady=(4, 12))

        info_card = self._card(body, bg=BG, border_color=BORDER, parent_bg=SURFACE)
        info_card.pack(fill="x", pady=(0, 12))
        ic = info_card.body
        tk.Label(ic, text="1. Home Wi-Fi Address:", bg=BG, fg=MUTED, font=self._font(-1)).pack(anchor="w", padx=8, pady=(4, 0))
        tk.Label(ic, text=url, bg=BG, fg=BORDER, font=self._font(2, bold=True)).pack(anchor="w", padx=8, pady=(0, 8))
        tk.Label(ic, text="2. 6-Digit Pairing Code (valid 10 minutes):", bg=BG, fg=MUTED, font=self._font(-1)).pack(anchor="w", padx=8)
        tk.Label(ic, text=f"{code[:3]}  {code[3:]}", bg=BG, fg=ACCENT, font=self._font(10, bold=True)).pack(anchor="w", padx=8, pady=(2, 6))

        tk.Label(
            body,
            text="• ClearBudget Android: Open Sync & Devices → Pair with Home Desktop → enter address & code.\n"
                 "• iPhone / iPad / Tablet: Open the Home Wi-Fi address above on your home network and enter the 6-digit code.",
            bg=SURFACE, fg=FG, wraplength=460, justify="left", font=self._font(-1),
        ).pack(anchor="w", pady=(0, 14))

        btns = tk.Frame(body, bg=SURFACE)
        btns.pack(fill="x")
        self._btn(
            btns,
            "Copy Address & Code",
            lambda: (self.root.clipboard_clear(), self.root.clipboard_append(f"{url} | Code: {code}"), self.status_var.set("Copied Home Wi-Fi address & code.")),
            small=True,
        ).pack(side="left")
        self._btn(btns, "Done", win.destroy, primary=True, small=True).pack(side="right")

    # ------------------------------------------------------------------
    # ACTION 9: SYNC DEVICES (Home Wi-Fi Sync, Private Users, Local Files & Backups)
    # ------------------------------------------------------------------
    def open_sync_window(self) -> None:
        win, outer = self._create_themed_dialog(
            "Sync Devices, Private Users & Local Backups", 860, 560, resizable=True, modal=False, singleton_key="sync_win"
        )
        if getattr(win, "_built", False):
            self.refresh_all()
            return
        setattr(win, "_built", True)

        body = tk.Frame(outer, bg=SURFACE)
        body.pack(fill="both", expand=True, padx=12, pady=10)
        body.columnconfigure(0, weight=1)
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)
        body.rowconfigure(1, weight=1)

        # Card 1: Home Wi-Fi Auto-Sync
        c1_wrap = self._card(body, bg=BG, border_color=ACCENT, parent_bg=SURFACE)
        c1_wrap.grid(row=0, column=0, sticky="nsew", padx=(0, 8), pady=(0, 8))
        c1 = c1_wrap.body
        tk.Label(c1, text="1. Home Wi-Fi Auto-Sync", bg=BG, fg=ACCENT, font=self._font(0, bold=True)).pack(anchor="w", padx=6, pady=(2, 4))
        sync_lbl = tk.Label(c1, text="", bg=BG, fg=MUTED, font=self._font(-1, bold=True), wraplength=370, justify="left")
        sync_lbl.pack(anchor="w", padx=6, pady=(0, 6))

        auto_var = tk.BooleanVar(value=bool(self.data["settings"].get("autoStartHomeSync", False)))

        def save_auto() -> None:
            self.data["settings"]["autoStartHomeSync"] = bool(auto_var.get())
            self.data["settings"]["updatedAt"] = now_ms()
            save_vault(self.data, self.vault_path)

        tk.Checkbutton(
            c1, text="Auto-start Home Wi-Fi Sync when ClearBudget opens", variable=auto_var, command=save_auto,
            bg=BG, fg=FG, selectcolor=SURFACE, activebackground=BG, activeforeground=FG, font=self._font(-1),
        ).pack(anchor="w", padx=6, pady=(0, 8))

        act_lbl = tk.Label(c1, text="", bg=BG, fg=MUTED, font=self._font(-2), wraplength=370, justify="left")
        act_lbl.pack(anchor="w", padx=6, pady=(0, 8))

        def toggle_sync() -> None:
            if self.lan_sync.is_running:
                self.lan_sync.stop()
                self.status_var.set("Home Wi-Fi Auto-Sync stopped.")
            else:
                url = self.lan_sync.start()
                self.status_var.set(f"Home Wi-Fi Auto-Sync active at {url}")
            self._refresh_sync_badge()
            refresh_sync_win()

        sb = tk.Frame(c1, bg=BG)
        sb.pack(fill="x", padx=6, side="bottom", pady=(0, 4))
        self._btn(sb, "Start / Stop Home Sync", toggle_sync, primary=True, small=True).pack(side="left", padx=(0, 6))
        self._btn(sb, "Add / Del Devices...", self.open_devices_window, small=True).pack(side="left")

        # Card 2: Private Household Users
        c2_wrap = self._card(body, bg=BG, border_color=CTRL_BORDER, parent_bg=SURFACE)
        c2_wrap.grid(row=0, column=1, sticky="nsew", pady=(0, 8))
        c2 = c2_wrap.body
        c2h = tk.Frame(c2, bg=BG)
        c2h.pack(fill="x", padx=6, pady=(2, 4))
        tk.Label(c2h, text="2. Private Household Users", bg=BG, fg=BORDER, font=self._font(0, bold=True)).pack(side="left")
        self._btn(c2h, "+ Add User", lambda: self.open_add_user_dialog(parent=win, on_done=refresh_sync_win), primary=True, small=True).pack(
            side="right"
        )
        u_lb = tk.Listbox(c2, bg=SURFACE, fg=FG, selectbackground=ACCENT, selectforeground="#ffffff", highlightthickness=0, bd=0, height=5, font=self._font(-1))
        u_lb.pack(fill="both", expand=True, padx=6, pady=(4, 6))

        def remove_user() -> None:
            sel = u_lb.curselection()
            profs = load_profiles(self.vault_dir)
            if not sel or int(sel[0]) >= len(profs):
                return
            prof = profs[int(sel[0])]
            if not self._ask_yesno("Remove User", f"Remove private user '{prof['username']}'?", warning=True, parent=win):
                return
            delete_user_profile(self.vault_dir, prof["id"], delete_vault_file=False)
            if self.active_profile and self.active_profile["id"] == prof["id"]:
                self.active_profile = None
                self.vault_path = get_profile_vault_path(self.vault_dir, None)
                self.data = load_vault(self.vault_path)
            self.refresh_all()

        ub = tk.Frame(c2, bg=BG)
        ub.pack(fill="x", padx=6, pady=(0, 4))
        self._btn(ub, "Switch User / Lock", self.switch_user_account, small=True).pack(side="left", padx=(0, 6))
        self._btn(ub, "Remove User", remove_user, danger=True, small=True).pack(side="right")

        # Card 3: Local Files, Offline Backups & Exports (full bottom row)
        c3_wrap = self._card(body, bg=BG, border_color=CTRL_BORDER, parent_bg=SURFACE)
        c3_wrap.grid(row=1, column=0, columnspan=2, sticky="nsew")
        c3 = c3_wrap.body
        tk.Label(c3, text="3. Local Data Folder, Backups & Exports", bg=BG, fg=FG, font=self._font(0, bold=True)).pack(anchor="w", padx=6, pady=(2, 4))
        info_lbl = tk.Label(c3, text="", bg=BG, fg=MUTED, justify="left", font=self._font(-1))
        info_lbl.pack(anchor="w", padx=6, pady=(0, 10))

        b1 = tk.Frame(c3, bg=BG)
        b1.pack(fill="x", padx=6, pady=(0, 6))
        self._btn(b1, "Open Data Folder", self.open_vault_folder, small=True).pack(side="left", padx=(0, 6))
        self._btn(b1, "Backup File...", lambda: self.export_sync_pack_dialog(parent=win), small=True).pack(side="left", padx=(0, 6))
        self._btn(b1, "Restore File...", lambda: self.import_sync_pack_dialog(parent=win), small=True).pack(side="left", padx=(0, 6))
        self._btn(b1, "Export All CSV", lambda: self.export_csv_dialog(parent=win), small=True).pack(side="left", padx=(0, 6))
        self._btn(b1, "Calendar Reminders (.ics)", lambda: self.export_ics_dialog(parent=win), small=True).pack(side="left")
        self._btn(b1, "Wipe Vault", lambda: self.wipe_vault_dialog(parent=win), danger=True, small=True).pack(side="right")

        def refresh_sync_win() -> None:
            if self.lan_sync.is_running:
                sync_lbl.config(text=f"● Active on Home Wi-Fi: {self.lan_sync.lan_url}", fg=ACCENT)
            else:
                sync_lbl.config(text="○ Stopped (click Start / Stop Home Sync)", fg=MUTED)
            logs = self.lan_sync.recent_activity()
            act_lbl.config(text=logs[-1] if logs else "Ready for private Home Wi-Fi sync.")

            u_lb.delete(0, tk.END)
            profs = load_profiles(self.vault_dir)
            if not profs:
                u_lb.insert(tk.END, "Single-user mode (no login needed).")
            else:
                for p in profs:
                    mark = "  [Signed In]" if (self.active_profile and p["id"] == self.active_profile["id"]) else ""
                    u_lb.insert(tk.END, f"• {p['username']}{mark}")

            active_txs = [t for t in self.data["transactions"] if not t.get("deletedAt")]
            rcpt_count = len([r for r in self.data.get("receipts", []) if not r.get("deletedAt")])
            who = self.active_profile["username"] if self.active_profile else "Default Local User"
            info_lbl.config(
                text=(
                    f"Active User: {who}   ·   Entries: {len(active_txs)}   ·   Saved Receipts: {rcpt_count}\n"
                    f"Local Data Folder: {self.vault_dir}  (contains Bank Statements & Credit Card Statements folders)"
                )
            )

        self._register_window_refresher(win, refresh_sync_win)
        refresh_sync_win()

    # ------------------------------------------------------------------
    # ACTION 10: PERSONALIZE (Currency, Computer Name, Trip Tag + SERA Display Theme)
    # ------------------------------------------------------------------
    def open_personalize_window(self) -> None:
        win, outer = self._create_themed_dialog("Personalize — Currency, Device & SERA Display Theme", 760, 690)
        working = dict(self.prefs)
        body = tk.Frame(outer, bg=SURFACE)
        body.pack(fill="both", expand=True, padx=14, pady=10)

        # Device, Currency & Trip Tag row
        dev_card = self._card(body, bg=BG, border_color=CTRL_BORDER, parent_bg=SURFACE)
        dev_card.pack(fill="x", pady=(0, 10))
        dg = dev_card.body
        dg.columnconfigure(1, weight=1)
        dg.columnconfigure(3, weight=1)

        dev_name_v = tk.StringVar(value=str(self.data["settings"].get("deviceName", "Home Desktop")))
        cur_code = self.data["settings"].get("currency", "USD")
        cur_sym = self.data["settings"].get("currencySymbol", "$").strip()
        cur_v = tk.StringVar(value=f"{cur_code} ({cur_sym})")
        trip_v = tk.StringVar(value=str(self.data["settings"].get("activeTripTag", "")))

        tk.Label(dg, text="Computer Name:", bg=BG, fg=MUTED, font=self._font(-1)).grid(row=0, column=0, sticky="w", pady=4, padx=(4, 8))
        self._entry(dg, dev_name_v, width=20).grid(row=0, column=1, sticky="ew", pady=4, padx=(0, 12))

        tk.Label(dg, text="Currency ($ / € / £):", bg=BG, fg=MUTED, font=self._font(-1)).grid(row=0, column=2, sticky="w", pady=4, padx=(0, 8))
        self._dropdown(dg, cur_v, [f"{c} ({s.strip()})" for c, s, _ in CURRENCIES], width=18).grid(row=0, column=3, sticky="ew", pady=4, padx=(0, 4))

        tk.Label(dg, text="Active Trip Tag (optional):", bg=BG, fg=MUTED, font=self._font(-1)).grid(row=1, column=0, sticky="w", pady=4, padx=(4, 8))
        self._entry(dg, trip_v, width=20).grid(row=1, column=1, sticky="ew", pady=4, padx=(0, 12))

        tk.Label(
            body, text="SERA / ClearPDF Display Personalization (Saved Locally)", bg=SURFACE, fg=FG, font=self._font(1, bold=True)
        ).pack(anchor="w", pady=(0, 6))

        top_grid = tk.Frame(body, bg=SURFACE)
        top_grid.pack(fill="x", pady=(0, 8))
        top_grid.columnconfigure(1, weight=1)
        top_grid.columnconfigure(3, weight=1)

        preset_v = tk.StringVar(value=working["presetName"])
        font_v = tk.StringVar(value=working["fontFamily"])
        size_v = tk.StringVar(value=str(working["baseFontSize"]))
        weight_v = tk.StringVar(value=working["fontWeightMode"])
        rad_v = tk.StringVar(value=str(working["buttonCornerRadius"]))
        card_rad_v = tk.StringVar(value=str(working.get("cardCornerRadius", 14)))

        def on_preset_change(pname: str) -> None:
            if pname in DISPLAY_PRESETS:
                working.update(DISPLAY_PRESETS[pname])
                font_v.set(working["fontFamily"])
                size_v.set(str(working["baseFontSize"]))
                weight_v.set(working["fontWeightMode"])
                rad_v.set(str(working["buttonCornerRadius"]))
                card_rad_v.set(str(working.get("cardCornerRadius", 14)))
                refresh_preview()

        tk.Label(top_grid, text="Theme Preset:", bg=SURFACE, fg=MUTED, font=self._font(-1)).grid(row=0, column=0, sticky="w", pady=4, padx=(0, 8))
        self._dropdown(top_grid, preset_v, list(DISPLAY_PRESETS.keys()), width=20, on_select=on_preset_change).grid(row=0, column=1, sticky="ew", pady=4, padx=(0, 14))
        tk.Label(top_grid, text="Font Family:", bg=SURFACE, fg=MUTED, font=self._font(-1)).grid(row=0, column=2, sticky="w", pady=4, padx=(0, 8))
        self._dropdown(top_grid, font_v, FONT_FAMILIES, width=20, on_select=lambda _v: refresh_preview()).grid(row=0, column=3, sticky="ew", pady=4)
        tk.Label(top_grid, text="Base Font Size (8–14):", bg=SURFACE, fg=MUTED, font=self._font(-1)).grid(row=1, column=0, sticky="w", pady=4, padx=(0, 8))
        self._dropdown(top_grid, size_v, [str(i) for i in range(8, 15)], width=20, on_select=lambda _v: refresh_preview()).grid(row=1, column=1, sticky="ew", pady=4, padx=(0, 14))
        tk.Label(top_grid, text="Font Weight:", bg=SURFACE, fg=MUTED, font=self._font(-1)).grid(row=1, column=2, sticky="w", pady=4, padx=(0, 8))
        self._dropdown(top_grid, weight_v, FONT_WEIGHT_MODES, width=20, on_select=lambda _v: refresh_preview()).grid(row=1, column=3, sticky="ew", pady=4)
        tk.Label(top_grid, text="Button Oval Radius:", bg=SURFACE, fg=MUTED, font=self._font(-1)).grid(row=2, column=0, sticky="w", pady=4, padx=(0, 8))
        self._dropdown(top_grid, rad_v, ["6", "10", "14", "16", "18", "20"], width=20, on_select=lambda _v: refresh_preview()).grid(row=2, column=1, sticky="ew", pady=4, padx=(0, 14))
        tk.Label(top_grid, text="Frame Corner Radius:", bg=SURFACE, fg=MUTED, font=self._font(-1)).grid(row=2, column=2, sticky="w", pady=4, padx=(0, 8))
        self._dropdown(top_grid, card_rad_v, ["8", "12", "14", "16", "20", "24"], width=20, on_select=lambda _v: refresh_preview()).grid(row=2, column=3, sticky="ew", pady=4)

        color_frame = tk.Frame(body, bg=SURFACE)
        color_frame.pack(fill="x", pady=(2, 8))
        color_frame.columnconfigure(1, weight=1)
        color_frame.columnconfigure(3, weight=1)

        color_specs = [
            ("windowBg", "Window & Title Bar:"), ("surfaceBg", "Card Surface:"),
            ("windowBorder", "Continuous Border:"), ("textColor", "Text Color:"),
            ("standardBtnFill", "Standard Button:"), ("buttonBorderColor", "Button / Input Border:"),
            ("primaryBtnFill", "Primary Button:"), ("dangerBtnFill", "Danger Button:"),
        ]
        swatches: dict[str, tk.Button] = {}

        prev_outer = RoundedCard(body, working, bg=working["windowBg"], border_color=working["windowBorder"], radius=int(working.get("cardCornerRadius", 14)), parent_bg=SURFACE)
        prev_outer.pack(fill="x", pady=(2, 8))
        prev_title = tk.Label(prev_outer.body, text="Live SERA Rounded Window, Inputs & Oval Buttons Preview", bg=working["windowBg"], fg=working["textColor"], anchor="w", padx=6, pady=2)
        prev_title.pack(fill="x")
        prev_inner = RoundedCard(prev_outer.body, working, bg=working["surfaceBg"], border_color=control_border_for(working), radius=int(working.get("cardCornerRadius", 14)), parent_bg=working["windowBg"])
        prev_inner.pack(fill="x", padx=4, pady=(2, 4))
        prev_btns = tk.Frame(prev_inner.body, bg=working["surfaceBg"])
        prev_btns.pack(fill="x", padx=6, pady=4)

        def refresh_preview(*_args: Any) -> None:
            working["fontFamily"] = font_v.get()
            working["baseFontSize"] = int(size_v.get() or 10)
            working["fontWeightMode"] = weight_v.get()
            working["buttonCornerRadius"] = int(rad_v.get() or 16)
            working["cardCornerRadius"] = int(card_rad_v.get() or 14)
            for k, sw in swatches.items():
                sw.config(bg=working[k], text=working[k])
            prev_outer.update_style(bg=working["windowBg"], border_color=working["windowBorder"], radius=working["cardCornerRadius"], parent_bg=SURFACE)
            prev_title.config(bg=working["windowBg"], fg=working["textColor"], font=make_font(working, 0, True))
            prev_inner.update_style(bg=working["surfaceBg"], border_color=control_border_for(working), radius=working["cardCornerRadius"], parent_bg=working["windowBg"])
            prev_btns.config(bg=working["surfaceBg"])
            for child in prev_btns.winfo_children():
                child.destroy()
            OvalButton(prev_btns, "Primary Oval", lambda: None, working, role="primary", small=True, parent_bg=working["surfaceBg"]).pack(side="left", padx=(0, 8))
            OvalButton(prev_btns, "Standard Oval", lambda: None, working, role="standard", small=True, parent_bg=working["surfaceBg"]).pack(side="left", padx=(0, 8))
            OvalButton(prev_btns, "Danger Oval", lambda: None, working, role="danger", small=True, parent_bg=working["surfaceBg"]).pack(side="left")

        def pick_color(key: str, label: str) -> None:
            chosen = colorchooser.askcolor(color=working[key], title=f"Choose {label}", parent=win)
            if chosen and chosen[1]:
                working[key] = chosen[1]
                working["presetName"] = "Custom"
                preset_v.set("Custom")
                refresh_preview()

        for idx, (ckey, clbl) in enumerate(color_specs):
            r, c = divmod(idx, 2)
            tk.Label(color_frame, text=clbl, bg=SURFACE, fg=MUTED, font=self._font(-1)).grid(row=r, column=c * 2, sticky="w", pady=3, padx=(0, 8))
            sw = tk.Button(color_frame, text=working[ckey], bg=working[ckey], fg="#ffffff", relief="solid", bd=1, width=14, cursor="hand2", command=lambda k=ckey, l=clbl: pick_color(k, l))
            sw.grid(row=r, column=c * 2 + 1, sticky="w", pady=3, padx=(0, 14))
            swatches[ckey] = sw

        refresh_preview()

        def reset_classic() -> None:
            working.clear()
            working.update(default_display_prefs())
            preset_v.set(working["presetName"])
            font_v.set(working["fontFamily"])
            size_v.set(str(working["baseFontSize"]))
            weight_v.set(working["fontWeightMode"])
            rad_v.set(str(working["buttonCornerRadius"]))
            card_rad_v.set(str(working.get("cardCornerRadius", 14)))
            refresh_preview()

        def apply_and_save() -> None:
            code = cur_v.get().split(" ")[0] if cur_v.get() else "USD"
            sym = next((s for c, s, _ in CURRENCIES if c == code), "$")
            self.data["settings"]["deviceName"] = dev_name_v.get().strip() or "Home Desktop"
            self.data["settings"]["currency"] = code
            self.data["settings"]["currencySymbol"] = sym
            self.data["settings"]["activeTripTag"] = trip_v.get().strip()
            win.destroy()
            self._apply_display_prefs(working)

        btns = tk.Frame(body, bg=SURFACE)
        btns.pack(fill="x", side="bottom")
        self._btn(btns, "Reset to SERA Classic", reset_classic, small=True).pack(side="left")
        self._btn(btns, "Cancel", win.destroy, small=True).pack(side="left", padx=8)
        self._btn(btns, "Apply & Save", apply_and_save, primary=True, small=True).pack(side="right")

    # ------------------------------------------------------------------
    # Bank / Account & Credit Card CRUD + Statement Import + Correlation
    # ------------------------------------------------------------------
    def _get_selected_bank(self, allow_fallback: bool = True) -> dict[str, Any] | None:
        banks = sorted(
            [b for b in self.data.get("banks", []) if not b.get("deletedAt")],
            key=lambda b: format_account_label(b).lower(),
        )
        if not banks:
            return None
        chosen = self.selected_bank_var.get().strip() if hasattr(self, "selected_bank_var") else "All Accounts"
        if chosen in ("All Accounts", "All Banks"):
            return banks[0] if allow_fallback else None
        return next((b for b in banks if format_account_label(b) == chosen or b["name"] == chosen), banks[0] if allow_fallback else None)

    def _get_selected_card(self, allow_fallback: bool = True) -> dict[str, Any] | None:
        cards = sorted(
            [c for c in self.data.get("creditCards", []) if not c.get("deletedAt")],
            key=lambda c: format_card_label(c).lower(),
        )
        if not cards:
            return None
        chosen = self.selected_card_var.get().strip() if hasattr(self, "selected_card_var") else "All Credit Cards"
        if chosen == "All Credit Cards":
            return cards[0] if allow_fallback else None
        return next((c for c in cards if format_card_label(c) == chosen or c["name"] == chosen), cards[0] if allow_fallback else None)

    def _prompt_pick_account(
        self, kind: str, items: list[dict[str, Any]], parent: tk.Misc | None = None
    ) -> dict[str, Any] | None:
        if len(items) == 1:
            return items[0]
        label = "Credit Card" if kind == "card" else "Account"
        win, outer = self._create_themed_dialog(f"Choose {label}", 440, 210, parent=parent)
        body = tk.Frame(outer, bg=SURFACE)
        body.pack(fill="both", expand=True, padx=14, pady=12)
        tk.Label(
            body, text=f"Select which {label} to use:", bg=SURFACE, fg=FG, font=self._font(0, bold=True)
        ).pack(anchor="w", pady=(0, 10))
        fmt = format_card_label if kind == "card" else format_account_label
        names = [fmt(x) for x in items]
        chosen_v = tk.StringVar(value=names[0])
        self._dropdown(body, chosen_v, names, width=32).pack(fill="x", pady=(0, 14))
        result: dict[str, Any] = {"item": None}

        def ok() -> None:
            result["item"] = next((x for x in items if fmt(x) == chosen_v.get()), items[0])
            win.destroy()

        btns = tk.Frame(body, bg=SURFACE)
        btns.pack(fill="x")
        self._btn(btns, "Cancel", win.destroy, small=True).pack(side="left")
        self._btn(btns, "Continue", ok, primary=True, small=True).pack(side="right")
        win.protocol("WM_DELETE_WINDOW", win.destroy)
        self.root.wait_window(win)
        return result["item"]

    def open_bank_dialog(
        self,
        existing: dict[str, Any] | None = None,
        parent: tk.Misc | None = None,
        on_saved: Callable[[], None] | None = None,
    ) -> None:
        win, outer = self._create_themed_dialog(
            "Edit Account" if existing else "Add Account (Cash in Hand, Checking, Savings, Debit, Brokerage, CD, IRA, 401K)",
            540,
            535,
            parent=parent,
        )
        body = tk.Frame(outer, bg=SURFACE)
        body.pack(fill="both", expand=True, padx=14, pady=12)
        body.columnconfigure(1, weight=1)

        atype_v = tk.StringVar(value=str(existing.get("accountType", "Checking")) if existing else "Checking")
        init_acct_cur = get_account_currency(existing, self.data) if existing else "USD"
        acct_cur_v = tk.StringVar(value="EUR (€)" if init_acct_cur == "EUR" else "USD ($)")
        name_v = tk.StringVar(value=existing.get("name", "") if existing else "")
        last4_v = tk.StringVar(value=str(existing.get("last4", "")) if existing else "")
        bal_v = tk.StringVar(value=f"{float(existing.get('anchorBalance', 0.0)):.2f}" if existing else "0.00")
        bdate_v = tk.StringVar(value=str(existing.get("anchorDate", "")) if existing else "")
        addr_v = tk.StringVar(value=existing.get("address", "") if existing else "")
        phone_v = tk.StringVar(value=existing.get("phone", "") if existing else "")
        email_v = tk.StringVar(value=existing.get("email", "") if existing else "")
        web_v = tk.StringVar(value=existing.get("website", "") if existing else "")

        tk.Label(body, text="Account Type:", bg=SURFACE, fg=MUTED, font=self._font(-1)).grid(row=0, column=0, sticky="w", pady=4, padx=(0, 10))
        self._dropdown(body, atype_v, list(ACCOUNT_TYPES), width=28).grid(row=0, column=1, sticky="ew", pady=4)

        tk.Label(body, text="Account Currency:", bg=SURFACE, fg=MUTED, font=self._font(-1)).grid(row=1, column=0, sticky="w", pady=4, padx=(0, 10))
        self._dropdown(body, acct_cur_v, ["USD ($)", "EUR (€)"], width=28).grid(row=1, column=1, sticky="ew", pady=4)

        specs = [
            ("Institution / Account Name:", name_v),
            ("Last 4 Digits (XXXX):", last4_v),
            ("Starting Balance (in acct currency):", bal_v),
            ("Balance As-Of Date (YYYY-MM-DD, opt):", bdate_v),
            ("Address:", addr_v),
            ("Phone:", phone_v),
            ("Email:", email_v),
            ("Website (Online Banking):", web_v),
        ]
        entries: list[RoundedEntry] = []
        for idx, (lbl, var) in enumerate(specs, start=2):
            tk.Label(body, text=lbl, bg=SURFACE, fg=MUTED, font=self._font(-1)).grid(row=idx, column=0, sticky="w", pady=4, padx=(0, 10))
            ent = self._entry(body, var, width=28)
            ent.grid(row=idx, column=1, sticky="ew", pady=4)
            entries.append(ent)

        def save_bank(_e: Any = None) -> None:
            bname = name_v.get().strip() or atype_v.get().strip()
            last4 = re.sub(r"\D", "", last4_v.get().strip())[-4:]
            try:
                safe_url = normalize_bank_url(web_v.get())
                abal = round_money(float(bal_v.get().replace("$", "").replace("€", "").replace(",", "").strip() or 0.0))
                adate = bdate_v.get().strip()
                if adate:
                    dt.date.fromisoformat(adate)
            except ValueError as exc:
                self._error("Invalid Input", str(exc), parent=win)
                return

            now = now_ms()
            payload = {
                "accountType": atype_v.get().strip() or "Checking",
                "currency": "EUR" if "EUR" in acct_cur_v.get().upper() else "USD",
                "name": bname,
                "last4": last4,
                "anchorBalance": abal,
                "anchorDate": adate,
                "address": addr_v.get().strip(),
                "phone": phone_v.get().strip(),
                "email": email_v.get().strip(),
                "website": safe_url,
                "updatedAt": now,
                "deviceId": self.data["settings"]["deviceId"],
            }
            if existing is not None:
                existing.update(payload)
                saved_obj = existing
            else:
                payload["id"] = generate_id("bank")
                payload["lastImportedAt"] = ""
                self.data.setdefault("banks", []).append(payload)
                saved_obj = payload
            if hasattr(self, "selected_bank_var"):
                self.selected_bank_var.set(format_account_label(saved_obj))
            win.destroy()
            self.persist(f"Saved account '{format_account_label(saved_obj)}' locally.")
            if callable(on_saved):
                on_saved()

        for ent in entries:
            ent.bind_entry("<Return>", save_bank)
        btns = tk.Frame(body, bg=SURFACE)
        btns.grid(row=len(specs) + 2, column=0, columnspan=2, sticky="ew", pady=(12, 0))
        self._btn(btns, "Cancel", win.destroy, small=True).pack(side="left")
        self._btn(btns, "Save Account", save_bank, primary=True, small=True).pack(side="right")
        entries[0].focus_set()

    def edit_selected_bank(self, parent: tk.Misc | None = None) -> None:
        banks = sorted([b for b in self.data.get("banks", []) if not b.get("deletedAt")], key=lambda b: format_account_label(b).lower())
        if not banks:
            self._info("No Accounts", "Click '+ Add Account' first.", parent=parent)
            return
        bank = self._get_selected_bank(allow_fallback=False) or self._prompt_pick_account("bank", banks, parent=parent)
        if bank:
            self.open_bank_dialog(existing=bank, parent=parent)

    def delete_selected_bank(self, parent: tk.Misc | None = None) -> None:
        banks = sorted([b for b in self.data.get("banks", []) if not b.get("deletedAt")], key=lambda b: format_account_label(b).lower())
        if not banks:
            return
        bank = self._get_selected_bank(allow_fallback=False) or self._prompt_pick_account("bank", banks, parent=parent)
        if not bank:
            return
        if not self._ask_yesno("Delete Account", f"Remove '{format_account_label(bank)}'?", warning=True, parent=parent):
            return
        now = now_ms()
        bank["deletedAt"] = now
        bank["updatedAt"] = now
        self.persist(f"Removed '{format_account_label(bank)}'.")

    def open_credit_card_dialog(
        self, existing: dict[str, Any] | None = None, parent: tk.Misc | None = None
    ) -> None:
        win, outer = self._create_themed_dialog(
            "Edit Credit Card" if existing else "Add Credit Card", 540, 560, parent=parent
        )
        body = tk.Frame(outer, bg=SURFACE)
        body.pack(fill="both", expand=True, padx=14, pady=12)
        body.columnconfigure(1, weight=1)

        name_v = tk.StringVar(value=existing.get("name", "") if existing else "")
        last4_v = tk.StringVar(value=str(existing.get("last4", "")) if existing else "")
        close_v = tk.StringVar(value=str(existing.get("closingDate", "")) if existing else "")
        cdays_v = tk.StringVar(value=str(existing.get("cycleDays", "")) if (existing and existing.get("cycleDays")) else "")
        carry_v = tk.StringVar(value=str(existing.get("carryoverBalance", 0.0)) if existing else "0.00")
        limit_v = tk.StringVar(value=str(existing.get("creditLimit", 0.0)) if existing else "0.00")
        apr_v = tk.StringVar(value=str(existing.get("apr", 0.0)) if existing else "0.00")
        addr_v = tk.StringVar(value=existing.get("address", "") if existing else "")
        phone_v = tk.StringVar(value=existing.get("phone", "") if existing else "")
        email_v = tk.StringVar(value=existing.get("email", "") if existing else "")
        web_v = tk.StringVar(value=existing.get("website", "") if existing else "")

        specs = [
            ("Credit Card Name:", name_v),
            ("Last 4 Digits (XXXX):", last4_v),
            ("Closing Date (YYYY-MM-DD):", close_v),
            ("Cycle Length in Days (optional, e.g. 30):", cdays_v),
            (f"Carryover Balance ({self._sym().strip()}):", carry_v),
            (f"Credit Limit ({self._sym().strip()}, optional):", limit_v),
            ("Interest Rate / APR %:", apr_v),
            ("Address:", addr_v),
            ("Phone Number:", phone_v),
            ("Email:", email_v),
            ("Website:", web_v),
        ]
        entries: list[RoundedEntry] = []
        for idx, (lbl, var) in enumerate(specs):
            tk.Label(body, text=lbl, bg=SURFACE, fg=MUTED, font=self._font(-1)).grid(row=idx, column=0, sticky="w", pady=3, padx=(0, 10))
            ent = self._entry(body, var, width=26)
            ent.grid(row=idx, column=1, sticky="ew", pady=3)
            entries.append(ent)

        def save_card(_e: Any = None) -> None:
            cname = name_v.get().strip()
            if not cname:
                self._error("Missing Card Name", "Please enter the credit card name.", parent=win)
                return
            last4 = re.sub(r"\D", "", last4_v.get().strip())[-4:]
            try:
                safe_url = normalize_bank_url(web_v.get())
                c_date = close_v.get().strip()
                if c_date:
                    dt.date.fromisoformat(c_date)
                c_days = int(cdays_v.get().strip()) if cdays_v.get().strip() else 0
                carry = round_money(max(0.0, float(carry_v.get() or 0.0)))
                lim = round_money(max(0.0, float(limit_v.get() or 0.0)))
                apr = round(max(0.0, float(apr_v.get() or 0.0)), 2)
            except ValueError as exc:
                self._error("Invalid Input", str(exc), parent=win)
                return

            now = now_ms()
            payload = {
                "name": cname,
                "last4": last4,
                "closingDate": c_date,
                "cycleDays": c_days,
                "carryoverBalance": carry,
                "creditLimit": lim,
                "apr": apr,
                "address": addr_v.get().strip(),
                "phone": phone_v.get().strip(),
                "email": email_v.get().strip(),
                "website": safe_url,
                "updatedAt": now,
                "deviceId": self.data["settings"]["deviceId"],
            }
            if existing is not None:
                existing.update(payload)
                saved_obj = existing
            else:
                payload["id"] = generate_id("cc")
                self.data.setdefault("creditCards", []).append(payload)
                saved_obj = payload
            if hasattr(self, "selected_card_var"):
                self.selected_card_var.set(format_card_label(saved_obj))
            win.destroy()
            self.persist(f"Saved credit card '{format_card_label(saved_obj)}' locally.")

        for ent in entries:
            ent.bind_entry("<Return>", save_card)
        btns = tk.Frame(body, bg=SURFACE)
        btns.grid(row=len(specs), column=0, columnspan=2, sticky="ew", pady=(10, 0))
        self._btn(btns, "Cancel", win.destroy, small=True).pack(side="left")
        self._btn(btns, "Save Credit Card", save_card, primary=True, small=True).pack(side="right")
        entries[0].focus_set()

    def edit_selected_card(self, parent: tk.Misc | None = None) -> None:
        cards = sorted([c for c in self.data.get("creditCards", []) if not c.get("deletedAt")], key=lambda c: format_card_label(c).lower())
        if not cards:
            self._info("No Credit Cards", "Click '+ Add Card' first.", parent=parent)
            return
        card = self._get_selected_card(allow_fallback=False) or self._prompt_pick_account("card", cards, parent=parent)
        if card:
            self.open_credit_card_dialog(existing=card, parent=parent)

    def delete_selected_card(self, parent: tk.Misc | None = None) -> None:
        cards = sorted([c for c in self.data.get("creditCards", []) if not c.get("deletedAt")], key=lambda c: format_card_label(c).lower())
        if not cards:
            return
        card = self._get_selected_card(allow_fallback=False) or self._prompt_pick_account("card", cards, parent=parent)
        if not card:
            return
        if not self._ask_yesno("Delete Credit Card", f"Remove '{format_card_label(card)}'?", warning=True, parent=parent):
            return
        now = now_ms()
        card["deletedAt"] = now
        card["updatedAt"] = now
        self.persist(f"Removed '{format_card_label(card)}'.")

    def log_selected_card_payment(self, parent: tk.Misc | None = None) -> None:
        cards = sorted([c for c in self.data.get("creditCards", []) if not c.get("deletedAt")], key=lambda c: format_card_label(c).lower())
        if not cards:
            self._info("No Credit Card", "Click '+ Add Card' first.", parent=parent)
            return
        card = self._get_selected_card(allow_fallback=False) or self._prompt_pick_account("card", cards, parent=parent)
        if not card:
            return
        cc_sum = compute_credit_card_summary(self.data)
        row = next((r for r in cc_sum["rows"] if r["card"]["id"] == card["id"]), None)
        cur_bal = row["currentBalance"] if row else 0.0
        pay = self._ask_float(
            "Log Credit Card Payment",
            f"Payment amount toward '{format_card_label(card)}'\n(Current debt: {format_money(cur_bal, self._sym())}):",
            initial=cur_bal if cur_bal > 0 else 100.0,
            min_val=0.01,
            parent=parent,
        )
        if pay is None:
            return
        amt = round_money(pay)
        now = now_ms()
        self.data["transactions"].insert(
            0,
            {
                "id": generate_id("tx"),
                "date": today_iso(),
                "merchant": f"Payment — {format_card_label(card)}",
                "amount": amt,
                "type": "card_payment",
                "categoryId": "cat_other",
                "creditCardId": card["id"],
                "verificationStatus": "verified",
                "paidByMemberId": "member_primary",
                "splitMode": "personal",
                "note": "Credit card payment",
                "updatedAt": now,
                "deviceId": self.data["settings"]["deviceId"],
            },
        )
        self.persist(f"Logged {format_money(amt, self._sym())} payment toward '{format_card_label(card)}'.")

    # ------------------------------------------------------------------
    # Statement Import (Check For Files) + Interim Correlation + Move + Clear All
    # ------------------------------------------------------------------
    def open_statement_folder(self, kind: str = "bank") -> None:
        self.statement_folders = get_statement_folders(self.vault_dir, self.data.get("settings"))
        target_dir = self.statement_folders.get(kind, self.statement_folders["base"])
        target_dir.mkdir(parents=True, exist_ok=True)
        if hasattr(os, "startfile"):
            os.startfile(str(target_dir))  # type: ignore[attr-defined]
        self.status_var.set(f"Opened folder: {target_dir}")

    def choose_default_statement_folder(self, kind: str = "bank", parent: tk.Misc | None = None) -> None:
        self.statement_folders = get_statement_folders(self.vault_dir, self.data.get("settings"))
        cur_dir = self.statement_folders.get(kind, self.statement_folders["base"])
        label = "Credit Card Statements" if kind == "card" else "Bank Statements"
        chosen = filedialog.askdirectory(
            parent=parent or self.root,
            initialdir=str(cur_dir),
            title=f"Select Default Folder for {label}",
        )
        if not chosen:
            return
        setting_key = "cardStatementsDir" if kind == "card" else "bankStatementsDir"
        self.data.setdefault("settings", {})[setting_key] = str(Path(chosen))
        self.statement_folders = get_statement_folders(self.vault_dir, self.data.get("settings"))
        self.persist(f"Default {label} folder set to: {chosen}")
        self._info(
            "Default Folder Saved",
            f"Default {label} folder is now:\n{chosen}\n\n"
            f"Click 'Import Statement File' whenever you want to pick a statement file from this folder and click Open to load it into ClearBudget.",
            parent=parent,
        )

    def import_bank_file(
        self, preset_path: Path | None = None, target_kind: str | None = None, parent: tk.Misc | None = None
    ) -> None:
        self.statement_folders = get_statement_folders(self.vault_dir, self.data.get("settings"))
        target_bank = None
        target_card = None
        if target_kind == "bank":
            banks = sorted([b for b in self.data.get("banks", []) if not b.get("deletedAt")], key=lambda b: format_account_label(b).lower())
            if not banks:
                self._info("Add an Account First", "Click '+ Add Account' first so imported statement activity attaches to that account.", parent=parent)
                return
            target_bank = self._get_selected_bank(allow_fallback=False) or self._prompt_pick_account("bank", banks, parent=parent)
            if not target_bank:
                return
            if hasattr(self, "selected_bank_var"):
                self.selected_bank_var.set(format_account_label(target_bank))
                self.refresh_all()
        elif target_kind == "card":
            cards = sorted([c for c in self.data.get("creditCards", []) if not c.get("deletedAt")], key=lambda c: format_card_label(c).lower())
            if not cards:
                self._info("Add a Credit Card First", "Click '+ Add Card' first so imported charges attach to that credit card.", parent=parent)
                return
            target_card = self._get_selected_card(allow_fallback=False) or self._prompt_pick_account("card", cards, parent=parent)
            if not target_card:
                return
            if hasattr(self, "selected_card_var"):
                self.selected_card_var.set(format_card_label(target_card))
                self.refresh_all()

        title_target = (
            f" for {format_card_label(target_card)}"
            if target_card
            else (f" for {format_account_label(target_bank)}" if target_bank else "")
        )
        default_dir = (
            self.statement_folders["card"]
            if target_kind == "card"
            else (self.statement_folders["bank"] if target_kind == "bank" else self.statement_folders["base"])
        )
        if preset_path is not None:
            selected_paths = [str(preset_path)]
        else:
            picked = filedialog.askopenfilenames(
                parent=parent or self.root,
                initialdir=str(default_dir),
                title=f"Select Statement File(s) to Import (CSV, OFX, QFX){title_target}",
                filetypes=[("Statement Files (CSV, OFX, QFX)", "*.csv *.ofx *.qfx *.txt"), ("All Files", "*.*")],
            )
            if isinstance(picked, str):
                selected_paths = list(self.root.tk.splitlist(picked)) if picked.strip() else []
            else:
                selected_paths = [str(p) for p in picked if str(p).strip()]
        if not selected_paths:
            return

        for fpath in selected_paths:
            self._import_single_statement_file(Path(fpath), target_bank=target_bank, target_card=target_card, parent=parent)

    def _open_csv_column_mapper_dialog(
        self,
        file_path: Path,
        parent: tk.Misc | None = None,
        initial_map: dict[str, int] | None = None,
    ) -> dict[str, int] | None:
        """Interactive CSV Column Mapper dialog so ANY bank/card CSV layout can be imported cleanly."""
        info = inspect_csv_headers(file_path)
        headers = info["headers"]
        if not headers:
            self._error("Empty File", "Could not read any columns from this CSV file.", parent=parent)
            return None

        dlg, d_out = self._create_themed_dialog(f"Map CSV Columns — {file_path.name}", 820, 600, modal=True)
        db = tk.Frame(d_out, bg=SURFACE)
        db.pack(fill="both", expand=True, padx=14, pady=12)

        tk.Label(
            db,
            text="Match your bank/card CSV columns below. Preview shows the first 3 rows from your file.",
            bg=SURFACE,
            fg=MUTED,
            font=self._font(-1),
            anchor="w",
        ).pack(fill="x", pady=(0, 8))

        # Sample preview table (first 3 rows)
        prev_card = self._card(db, bg=BG, border_color=CTRL_BORDER, parent_bg=SURFACE)
        prev_card.pack(fill="x", pady=(0, 10))
        prev_tree = ttk.Treeview(prev_card.body, columns=[f"c{i}" for i in range(len(headers))], show="headings", height=3)
        for i, h in enumerate(headers):
            prev_tree.heading(f"c{i}", text=f"[{i + 1}] {h or f'Col {i + 1}'}")
            prev_tree.column(f"c{i}", width=max(90, min(155, 760 // max(1, len(headers)))), anchor="w")
        for srow in info["sampleRows"]:
            padded = [srow[i] if i < len(srow) else "" for i in range(len(headers))]
            prev_tree.insert("", "end", values=padded)
        prev_tree.pack(fill="x", expand=True)

        choices = ["(None)"] + [f"[{i + 1}] {h or f'Column {i + 1}'}" for i, h in enumerate(headers)]
        det = initial_map if initial_map is not None else info["detected"]

        def _choice_for(idx: int) -> str:
            return choices[idx + 1] if (0 <= idx < len(headers)) else "(None)"

        def _idx_from_choice(val: str) -> int:
            if not val or val == "(None)":
                return -1
            m = re.match(r"^\[(\d+)\]", val.strip())
            return (int(m.group(1)) - 1) if m else -1

        grid = tk.Frame(db, bg=SURFACE)
        grid.pack(fill="x", pady=(0, 10))
        grid.columnconfigure(1, weight=1)
        grid.columnconfigure(3, weight=1)

        field_specs = [
            ("date", "DATE COLUMN *:", 0, 0),
            ("desc", "DESCRIPTION / PAYEE *:", 0, 2),
            ("amount", "AMOUNT (SINGLE SIGNED):", 1, 0),
            ("currency", "CURRENCY (USD/EUR):", 1, 2),
            ("debit", "DEBIT / OUTFLOW:", 2, 0),
            ("credit", "CREDIT / INFLOW:", 2, 2),
            ("cat_code", "CATEGORY CODE:", 3, 0),
            ("cat_name", "CATEGORY NAME:", 3, 2),
            ("action", "ACTION / TYPE:", 4, 0),
        ]
        dd_vars: dict[str, tk.StringVar] = {}
        for fkey, flbl, r_i, c_i in field_specs:
            tk.Label(grid, text=flbl, bg=SURFACE, fg=FG, font=self._font(-2, bold=True)).grid(
                row=r_i, column=c_i, sticky="w", padx=(0 if c_i == 0 else 14, 6), pady=5
            )
            dv = tk.StringVar(value=_choice_for(int(det.get(fkey, -1))))
            self._dropdown(grid, dv, choices, width=24).grid(row=r_i, column=c_i + 1, sticky="ew", pady=5)
            dd_vars[fkey] = dv

        has_hdr_var = tk.BooleanVar(value=True)
        tk.Checkbutton(
            db,
            text="First row contains column headers (skip row 1 on import)",
            variable=has_hdr_var,
            bg=SURFACE,
            fg=MUTED,
            selectcolor=BG,
            activebackground=SURFACE,
            activeforeground=FG,
            font=self._font(-1),
        ).pack(anchor="w", pady=(0, 10))

        result: dict[str, Any] = {"map": None}

        def apply_map() -> None:
            m = {k: _idx_from_choice(dv.get()) for k, dv in dd_vars.items()}
            m["type"] = m.get("action", -1)
            m["start_row"] = 1 if has_hdr_var.get() else 0
            if m["date"] == -1:
                self._error("Date Required", "Please select the Date column.", parent=dlg)
                return
            if m["desc"] == -1:
                self._error("Description Required", "Please select the Description / Payee column.", parent=dlg)
                return
            if m["amount"] == -1 and m["debit"] == -1 and m["credit"] == -1:
                self._error("Amount Required", "Please select an Amount column, or Debit/Credit columns.", parent=dlg)
                return
            result["map"] = m
            dlg.destroy()

        bf = tk.Frame(db, bg=SURFACE)
        bf.pack(fill="x")
        self._btn(bf, "Use This Mapping", apply_map, primary=True, small=True).pack(side="left", padx=(0, 8))
        self._btn(bf, "Cancel", dlg.destroy, small=True).pack(side="right")

        dlg.wait_window()
        return result["map"]

    def _import_single_statement_file(
        self,
        file_path: Path,
        target_bank: dict[str, Any] | None = None,
        target_card: dict[str, Any] | None = None,
        parent: tk.Misc | None = None,
    ) -> None:
        fpath = str(file_path)
        title_target = (
            f" for {format_card_label(target_card)}"
            if target_card
            else (f" for {format_account_label(target_bank)}" if target_bank else "")
        )
        if file_path.suffix.lower() == ".pdf":
            self._info(
                "PDF Statement Selected",
                f"{file_path.name} is a PDF file.\n\n"
                "ClearBudget currently imports CSV, OFX, and QFX statement files.\n"
                "Tip: On your bank or credit card website (e.g. chase.com), click the Download icon on Account Activity and choose 'Spreadsheet (Excel, CSV)'.",
                parent=parent,
            )
            return

        is_csv = file_path.suffix.lower() not in (".ofx", ".qfx")
        col_map: dict[str, int] | None = None
        if is_csv:
            hdr_info = inspect_csv_headers(file_path)
            if hdr_info.get("needsMapping"):
                col_map = self._open_csv_column_mapper_dialog(file_path, parent=parent)
                if col_map is None:
                    return

        while True:
            rows = parse_bank_statement_file(
                file_path,
                self.data["rules"],
                self.data["categories"],
                self.data["transactions"],
                is_credit_card=bool(target_card),
                target_card_id=target_card["id"] if target_card else "",
                target_bank_id=target_bank["id"] if target_bank else "",
                column_map=col_map,
            )
            if not rows:
                if is_csv and self._ask_yesno(
                    "No Rows Found",
                    "Could not auto-detect Date, Description, and Amount rows in this CSV.\n\n"
                    "Would you like to map the columns manually?",
                    parent=parent,
                ):
                    col_map = self._open_csv_column_mapper_dialog(file_path, parent=parent, initial_map=col_map)
                    if col_map is None:
                        return
                    continue
                self._info("No Rows Found", "Could not find recognizable Date, Business, and Amount rows in this file.", parent=parent)
                return

            tx_by_id = {t["id"]: t for t in self.data["transactions"]}
            correlate_rows = [r for r in rows if not r["isDuplicate"] and r.get("correlatesInterimTxId")]
            new_rows = [r for r in rows if not r["isDuplicate"] and not r.get("correlatesInterimTxId")]
            relink_rows = []
            for r in rows:
                if not r["isDuplicate"] or not r.get("matchedTxId"):
                    continue
                matched_tx = tx_by_id.get(r["matchedTxId"])
                needs_account_relink = (
                    (target_card and r.get("matchedCardId") != target_card["id"])
                    or (target_bank and (r.get("matchedBankId") != target_bank["id"] or r.get("matchedCardId")))
                )
                needs_code_update = bool(
                    matched_tx
                    and r.get("hasExplicitCategory")
                    and (
                        matched_tx.get("categoryId") != r["categoryId"]
                        or (r.get("type") == "expense_refund" and matched_tx.get("type") != "expense_refund")
                        or (r.get("incomeKind") and matched_tx.get("incomeKind") != r["incomeKind"])
                        or (r.get("currency") and matched_tx.get("currency") != r["currency"])
                    )
                )
                if needs_account_relink or needs_code_update:
                    relink_rows.append(r)

            dups_skipped = len(rows) - len(new_rows) - len(correlate_rows) - len(relink_rows)
            if not new_rows and not correlate_rows and not relink_rows:
                self._info("Already Imported", f"All {len(rows)} rows in {Path(fpath).name} are already loaded.", parent=parent)
                return

            sym = self._sym()
            preview_src = correlate_rows + new_rows + relink_rows
            sample_lines = []
            for r in preview_src[:3]:
                sgn = "+" if r["type"] == "income" else "-"
                r_sym = symbol_from_currency_code(r["currency"]) if r.get("currency") else sym
                tag = " [Verifies Interim ✓]" if r.get("correlatesInterimTxId") else ""
                sample_lines.append(f"  {r['date']} · {r['merchant'][:28]} ({sgn}{format_money(r['amount'], r_sym)}){tag}")
            corr_line = f"• {len(correlate_rows)} Interim Expense(s) matched & will be VERIFIED ✓\n" if correlate_rows else ""
            relink_line = f"• {len(relink_rows)} existing entries will be updated (category/account/currency)\n" if relink_rows else ""

            msg = (
                f"File: {Path(fpath).name}\n\n"
                f"• {len(new_rows)} new entries ready to import\n"
                f"{corr_line}{relink_line}"
                f"• {dups_skipped} duplicates skipped\n\n"
                f"Preview:\n" + "\n".join(sample_lines) + "\n\nProceed now?"
            )
            if is_csv and "_ask_yesno" not in self.__dict__:
                cdlg, c_out = self._create_themed_dialog("Confirm Statement Import", 520, 310, modal=True)
                cb = tk.Frame(c_out, bg=SURFACE)
                cb.pack(fill="both", expand=True, padx=16, pady=14)
                tk.Label(cb, text=msg, bg=SURFACE, fg=FG, font=self._font(-1), justify="left", anchor="w").pack(fill="both", expand=True)
                choice = {"act": "cancel"}

                def _pick(a: str) -> None:
                    choice["act"] = a
                    cdlg.destroy()

                bf = tk.Frame(cb, bg=SURFACE)
                bf.pack(fill="x", pady=(10, 0))
                self._btn(bf, "Import Now", lambda: _pick("import"), primary=True, small=True).pack(side="left", padx=(0, 8))
                self._btn(bf, "Map Columns...", lambda: _pick("map"), small=True).pack(side="left", padx=(0, 8))
                self._btn(bf, "Cancel", lambda: _pick("cancel"), small=True).pack(side="right")
                cdlg.wait_window()
                if choice["act"] == "map":
                    new_map = self._open_csv_column_mapper_dialog(file_path, parent=parent, initial_map=col_map)
                    if new_map is not None:
                        col_map = new_map
                    continue
                if choice["act"] != "import":
                    return
                break
            else:
                if not self._ask_yesno("Confirm Statement Import", msg, parent=parent):
                    return
                break

        now = now_ms()
        dev_id = self.data["settings"]["deviceId"]
        verified_count = 0
        for r in correlate_rows:
            tx = tx_by_id.get(r["correlatesInterimTxId"])
            if not tx:
                continue
            tx["date"] = r["date"]
            tx["importHash"] = r["importHash"]
            tx["verificationStatus"] = "verified"
            tx["verifiedAt"] = today_iso()
            tx["verifiedSource"] = Path(fpath).name
            if target_card:
                tx["creditCardId"] = target_card["id"]
                tx["bankId"] = ""
            elif target_bank:
                tx["bankId"] = target_bank["id"]
                tx["creditCardId"] = ""
            prev_note = str(tx.get("note", "")).strip()
            tx["note"] = f"{prev_note} · Verified ✓" if prev_note and "Verified" not in prev_note else f"Verified from {Path(fpath).name}"
            tx["updatedAt"] = now
            verified_count += 1

        for r in relink_rows:
            tx = tx_by_id.get(r["matchedTxId"])
            if not tx:
                continue
            tx_type = "card_payment" if (target_card and r["type"] == "income") else r["type"]
            tx["type"] = tx_type
            tx["categoryId"] = r["categoryId"]
            if r.get("incomeKind"):
                tx["incomeKind"] = r["incomeKind"]
            if r.get("currency"):
                tx["currency"] = r["currency"]
            if r.get("paymentMethod"):
                tx["paymentMethod"] = r["paymentMethod"]
            elif target_bank and str(target_bank.get("accountType") or "") == "Debit":
                tx["paymentMethod"] = "debit"
            tx["creditCardId"] = target_card["id"] if target_card else ""
            tx["bankId"] = target_bank["id"] if target_bank else ""
            tx["verificationStatus"] = "verified"
            tx["updatedAt"] = now

        for r in new_rows:
            tx_type = "card_payment" if (target_card and r["type"] == "income") else r["type"]
            new_tx: dict[str, Any] = {
                "id": generate_id("tx"),
                "date": r["date"],
                "merchant": r["merchant"],
                "amount": r["amount"],
                "type": tx_type,
                "categoryId": r["categoryId"],
                "creditCardId": target_card["id"] if target_card else "",
                "bankId": target_bank["id"] if target_bank else "",
                "verificationStatus": "verified",
                "paidByMemberId": "member_primary",
                "splitMode": "personal",
                "note": f"Imported from {Path(fpath).name}",
                "importHash": r["importHash"],
                "updatedAt": now,
                "deviceId": dev_id,
            }
            if r.get("incomeKind"):
                new_tx["incomeKind"] = r["incomeKind"]
            if r.get("currency"):
                new_tx["currency"] = r["currency"]
            if r.get("paymentMethod"):
                new_tx["paymentMethod"] = r["paymentMethod"]
            elif target_bank and str(target_bank.get("accountType") or "") == "Debit":
                new_tx["paymentMethod"] = "debit"
            self.data["transactions"].insert(0, new_tx)
        if target_bank is not None:
            target_bank["lastImportedAt"] = today_iso()
            target_bank["updatedAt"] = now
        self.persist(
            f"Loaded {len(new_rows)} new, verified {verified_count} interim, linked {len(relink_rows)}{title_target} ({dups_skipped} skipped)."
        )
        self._info(
            "Statement Imported",
            f"File: {Path(fpath).name}\n\n"
            f"• {len(new_rows)} new entries loaded\n"
            f"• {verified_count} interim expense(s) verified ✓\n"
            f"• {len(relink_rows)} existing entries linked\n"
            f"• {dups_skipped} duplicates skipped",
            parent=parent,
        )

    def _recategorize_from_tree(self, tree: ttk.Treeview, parent: tk.Misc | None = None) -> None:
        sel = tree.selection()
        if not sel:
            self._info("Select an Entry", "Click a transaction row first.", parent=parent)
            return
        tx = next((t for t in self.data["transactions"] if t["id"] == sel[0]), None)
        if not tx:
            return
        acodes = get_category_account_codes(self.data)
        cats = sorted(
            [c for c in self.data["categories"] if not c.get("deletedAt") and c["kind"] == ("income" if tx["type"] == "income" else "expense")],
            key=lambda c: (int(acodes.get(c["id"], "9999")), str(c["name"]).lower()),
        )
        if not cats:
            return
        win, outer = self._create_themed_dialog("Recategorize Entry", 440, 230, parent=parent)
        body = tk.Frame(outer, bg=SURFACE)
        body.pack(fill="both", expand=True, padx=14, pady=12)
        tk.Label(body, text=f"Category for '{tx['merchant']}':", bg=SURFACE, fg=FG, font=self._font(0, bold=True)).pack(anchor="w", pady=(0, 8))
        cat_by_disp = {
            (f"{acodes[c['id']]}  {c['name']}" if c["id"] in acodes else c["name"]): c
            for c in cats
        }
        cat_names = list(cat_by_disp.keys())
        chosen_v = tk.StringVar(value=cat_names[0])
        self._dropdown(body, chosen_v, cat_names, width=32).pack(fill="x", pady=(0, 10))
        learn_v = tk.BooleanVar(value=True)
        tk.Checkbutton(
            body, text="Remember this category for future imports", variable=learn_v,
            bg=SURFACE, fg=FG, selectcolor=BG, activebackground=SURFACE, activeforeground=FG, font=self._font(-1),
        ).pack(anchor="w", pady=(0, 12))

        def apply_cat() -> None:
            chosen = cat_by_disp.get(chosen_v.get(), cats[0])
            now = now_ms()
            tx["categoryId"] = chosen["id"]
            tx["updatedAt"] = now
            if learn_v.get():
                pat = tx["merchant"].strip().lower()
                if not any(not r.get("deletedAt") and r["pattern"].lower() == pat for r in self.data["rules"]):
                    self.data["rules"].insert(
                        0,
                        {"id": generate_id("rule"), "pattern": pat, "categoryId": chosen["id"], "learned": True, "updatedAt": now, "deviceId": self.data["settings"]["deviceId"]},
                    )
            win.destroy()
            self.persist(f"Updated '{tx['merchant']}' → {chosen['name']}.")

        btns = tk.Frame(body, bg=SURFACE)
        btns.pack(fill="x")
        self._btn(btns, "Cancel", win.destroy, small=True).pack(side="left")
        self._btn(btns, "Save", apply_cat, primary=True, small=True).pack(side="right")

    def move_entries_to_destination(
        self,
        tree: ttk.Treeview,
        source_view: str,
        dest_kind: str,
        parent: tk.Misc | None = None,
    ) -> None:
        """
        Moves the selected entry (or all entries in the currently viewed card/account scope)
        to a chosen Debit, Credit Card (CC), Bank (Checking/Savings/CD), or Brokerage account.
        """
        dk = dest_kind.strip().lower()
        all_banks = sorted(
            [b for b in self.data.get("banks", []) if not b.get("deletedAt")],
            key=lambda b: format_account_label(b).lower(),
        )
        all_cards = sorted(
            [c for c in self.data.get("creditCards", []) if not c.get("deletedAt")],
            key=lambda c: format_card_label(c).lower(),
        )

        if dk == "cc":
            candidates = all_cards
            if not candidates:
                self._info("No Credit Card", "Add a Credit Card first (in Settings → Accounts & Cards or View CC).", parent=parent)
                return
            target = self._prompt_pick_account("card", candidates, parent=parent)
            if not target:
                return
            target_label = format_card_label(target)
        elif dk == "debit":
            candidates = [
                b
                for b in all_banks
                if str(b.get("accountType", "")).strip().lower() in ("debit", "brokerage cash", "brokerage")
            ]
            candidates.sort(
                key=lambda b: (
                    0 if str(b.get("accountType", "")).strip().lower() == "debit" else 1,
                    format_account_label(b).lower(),
                )
            )
            if not candidates:
                self._info(
                    "No Debit Account",
                    "No Debit or Brokerage Cash account found. Add one in Settings → Accounts & Cards (or + Add Account).",
                    parent=parent,
                )
                return
            target = self._prompt_pick_account("bank", candidates, parent=parent)
            if not target:
                return
            target_label = format_account_label(target)
        elif dk == "brokerage":
            candidates = [
                b for b in all_banks if str(b.get("accountType", "")).strip().lower() in ("brokerage", "brokerage cash", "ira", "401k")
            ]
            candidates.sort(
                key=lambda b: (0 if str(b.get("accountType", "")).strip().lower() in ("brokerage", "brokerage cash") else 1, format_account_label(b).lower())
            )
            if not candidates:
                self._info(
                    "No Brokerage Account",
                    "No Brokerage account found. Add one with Account Type 'Brokerage' in Settings → Accounts & Cards (or + Add Account).",
                    parent=parent,
                )
                return
            target = self._prompt_pick_account("bank", candidates, parent=parent)
            if not target:
                return
            target_label = format_account_label(target)
        elif dk == "cash":
            candidates = [b for b in all_banks if str(b.get("accountType", "")).strip().lower() == "cash in hand"]
            if len(candidates) > 1:
                target = self._prompt_pick_account("bank", candidates, parent=parent)
                if not target:
                    return
                target_label = format_account_label(target)
            elif len(candidates) == 1:
                target = candidates[0]
                target_label = format_account_label(target)
            else:
                target = None
                target_label = "Cash in Hand"
        else:  # "bank" -> Checking / Savings / CD
            candidates = [
                b for b in all_banks if str(b.get("accountType", "")).strip().lower() in ("checking", "savings", "cd", "")
            ]
            if not candidates:
                candidates = all_banks
            if not candidates:
                self._info(
                    "No Bank Account",
                    "Add a Bank Account (Checking / Savings / CD) first in Settings → Accounts & Cards (or + Add Account).",
                    parent=parent,
                )
                return
            target = self._prompt_pick_account("bank", candidates, parent=parent)
            if not target:
                return
            target_label = format_account_label(target)

        target_id = target["id"] if target else ""

        def _apply_move(tx: dict[str, Any], ts: int) -> None:
            if dk == "cc":
                tx["bankId"] = ""
                tx["creditCardId"] = target_id
                if tx.get("type") == "expense":
                    tx["paymentMethod"] = "credit"
                    tx["paymentLabel"] = f"Paid Credit Card — {target_label}"
            elif dk == "cash":
                tx["creditCardId"] = ""
                tx["bankId"] = target_id
                if tx.get("type") == "card_payment":
                    tx["type"] = "income"
                tx["paymentMethod"] = "cash"
                tx["paymentLabel"] = "Cash in Hand" if tx.get("type") == "income" else "Paid Cash in Hand"
            elif dk == "debit":
                tx["creditCardId"] = ""
                tx["bankId"] = target_id
                if tx.get("type") == "card_payment":
                    tx["type"] = "income"
                tx["paymentMethod"] = "debit"
                tx["paymentLabel"] = f"Paid Debit — {target_label}"
            elif dk == "brokerage":
                tx["creditCardId"] = ""
                tx["bankId"] = target_id
                if tx.get("type") == "card_payment":
                    tx["type"] = "income"
                tx["paymentMethod"] = "brokerage"
                tx["paymentLabel"] = f"Paid Brokerage — {target_label}"
            else:  # "bank"
                tx["creditCardId"] = ""
                tx["bankId"] = target_id
                if tx.get("type") == "card_payment":
                    tx["type"] = "income"
                if str(tx.get("paymentMethod") or "").strip().lower() in ("", "cash", "credit", "brokerage"):
                    tx["paymentMethod"] = "check"
                tx["paymentLabel"] = f"Paid Bank / Check — {target_label}"
            tx["updatedAt"] = ts

        sel = tree.selection()
        now = now_ms()
        if sel:
            for t in self.data["transactions"]:
                if t["id"] == sel[0] and not t.get("deletedAt"):
                    _apply_move(t, now)
                    self.persist(f"Moved '{t['merchant']}' to '{target_label}'.")
                    return
            if any(tr["id"] == sel[0] and not tr.get("deletedAt") for tr in self.data.get("transfers", [])):
                self._info(
                    "Transfer Entry Selected",
                    "Account transfers cannot be moved with this button — use Log Transfers → View Transfers... to edit or delete a transfer.",
                    parent=parent,
                )
            return

        # No single row selected -> confirm bulk move for current view scope
        if source_view == "card":
            chosen_card = self._get_selected_card(allow_fallback=False)
            scope = format_card_label(chosen_card) if chosen_card else "ALL Credit Cards"
            if not self._ask_yesno("Move All Entries", f"Move ALL entries under {scope} to '{target_label}'?", parent=parent):
                return
            card_ids = {c["id"] for c in all_cards}
            moved = 0
            for t in self.data["transactions"]:
                if t.get("deletedAt"):
                    continue
                if chosen_card and t.get("creditCardId") != chosen_card["id"]:
                    continue
                if not chosen_card and t.get("creditCardId") not in card_ids:
                    continue
                if dk == "cc" and t.get("creditCardId") == target_id:
                    continue
                _apply_move(t, now)
                moved += 1
            self.persist(f"Moved {moved} entries to '{target_label}'.")
        else:
            chosen_bank = self._get_selected_bank(allow_fallback=False)
            scope = format_account_label(chosen_bank) if chosen_bank else "ALL Accounts"
            if not self._ask_yesno("Move All Entries", f"Move ALL entries under {scope} to '{target_label}'?", parent=parent):
                return
            bank_ids = {
                b["id"] for b in all_banks if str(b.get("accountType", "")).strip().lower() != "cash in hand"
            }
            moved = 0
            for t in self.data["transactions"]:
                if t.get("deletedAt") or t.get("creditCardId"):
                    continue
                if chosen_bank and t.get("bankId") != chosen_bank["id"]:
                    continue
                if not chosen_bank and t.get("bankId") not in bank_ids:
                    continue
                if dk == "cash" and str(t.get("paymentMethod", "")).lower() == "cash" and t.get("bankId", "") == target_id:
                    continue
                if dk not in ("cc", "cash") and t.get("bankId") == target_id:
                    continue
                _apply_move(t, now)
                moved += 1
            self.persist(f"Moved {moved} entries to '{target_label}'.")

    def move_bank_charge_to_card(self, tree: ttk.Treeview, parent: tk.Misc | None = None) -> None:
        self.move_entries_to_destination(tree, "bank", "cc", parent=parent)

    def move_card_charge_to_bank(self, tree: ttk.Treeview, parent: tk.Misc | None = None) -> None:
        self.move_entries_to_destination(tree, "card", "bank", parent=parent)

    def clear_all_transactions(self, confirm: bool = True, parent: tk.Misc | None = None) -> None:
        targets = list(self._last_filtered_txs) if self._last_filtered_txs else [t for t in self.data["transactions"] if not t.get("deletedAt")]
        if not targets:
            self._info("Nothing to Clear", "No transactions are currently displayed.", parent=parent)
            return
        if confirm and not self._ask_yesno(
            "Clear All Displayed Transactions",
            f"Clear all {len(targets)} displayed transaction(s)?\n\nYou can re-import your downloaded CSV/OFX files anytime.",
            warning=True,
            parent=parent,
        ):
            return
        now = now_ms()
        target_ids = {t["id"] for t in targets}
        for t in self.data["transactions"]:
            if not t.get("deletedAt") and t["id"] in target_ids:
                t["deletedAt"] = now
                t["updatedAt"] = now
        self.persist(f"Cleared {len(target_ids)} transactions.")

    def clear_all_card_charges(self, confirm: bool = True, parent: tk.Misc | None = None) -> None:
        card_ids = {c["id"] for c in self.data.get("creditCards", []) if not c.get("deletedAt")}
        chosen_card = self._get_selected_card(allow_fallback=False)
        scope = format_card_label(chosen_card) if chosen_card else "ALL Credit Cards"
        targets = [
            t for t in self.data["transactions"]
            if not t.get("deletedAt")
            and ((chosen_card and t.get("creditCardId") == chosen_card["id"]) or (not chosen_card and t.get("creditCardId") in card_ids))
        ]
        if not targets:
            self._info("Nothing to Clear", f"No entries displayed for {scope}.", parent=parent)
            return
        if confirm and not self._ask_yesno(
            "Clear Credit Card Entries",
            f"Clear all {len(targets)} displayed entries under {scope}?\n\nYou can re-import your CSV/OFX file anytime.",
            warning=True,
            parent=parent,
        ):
            return
        now = now_ms()
        for t in targets:
            t["deletedAt"] = now
            t["updatedAt"] = now
        self.persist(f"Cleared {len(targets)} entries from {scope}.")

    def clear_all_bank_charges(self, confirm: bool = True, parent: tk.Misc | None = None) -> None:
        bank_ids = {b["id"] for b in self.data.get("banks", []) if not b.get("deletedAt")}
        chosen_bank = self._get_selected_bank(allow_fallback=False)
        scope = format_account_label(chosen_bank) if chosen_bank else "ALL Accounts"
        targets = [
            t for t in self.data["transactions"]
            if not t.get("deletedAt")
            and not t.get("creditCardId")
            and ((chosen_bank and t.get("bankId") == chosen_bank["id"]) or (not chosen_bank and t.get("bankId") in bank_ids))
        ]
        if not targets:
            self._info("Nothing to Clear", f"No entries displayed for {scope}.", parent=parent)
            return
        if confirm and not self._ask_yesno(
            "Clear Banking Entries",
            f"Clear all {len(targets)} displayed entries under {scope}?\n\nYou can re-import your CSV/OFX file anytime.",
            warning=True,
            parent=parent,
        ):
            return
        now = now_ms()
        for t in targets:
            t["deletedAt"] = now
            t["updatedAt"] = now
        self.persist(f"Cleared {len(targets)} entries from {scope}.")

    # ------------------------------------------------------------------
    # Backups, Exports, Sample Data & Zero-Network Proof
    # ------------------------------------------------------------------
    def export_filtered_csv_dialog(self, parent: tk.Misc | None = None) -> None:
        txs = list(self._last_filtered_txs)
        if not txs:
            self._info("Nothing to Download", "No transactions match your current filters.", parent=parent)
            return
        out = filedialog.asksaveasfilename(
            parent=parent or self.root,
            title=f"Download {len(txs)} Filtered Transactions to CSV",
            defaultextension=".csv",
            initialfile=f"clearbudget-filtered-{today_iso()}.csv",
            filetypes=[("CSV Spreadsheet", "*.csv")],
        )
        if not out:
            return
        count = export_transactions_csv(self.data, Path(out), transactions=txs)
        self.status_var.set(f"Downloaded {count} filtered transactions to {out}")
        self._info("Filtered CSV Downloaded", f"Saved {count} filtered & sorted transaction(s) to:\n{out}", parent=parent)

    def export_csv_dialog(self, parent: tk.Misc | None = None) -> None:
        out = filedialog.asksaveasfilename(
            parent=parent or self.root,
            title="Export All Transactions to CSV Spreadsheet",
            defaultextension=".csv",
            initialfile=f"clearbudget-transactions-{today_iso()}.csv",
            filetypes=[("CSV Spreadsheet", "*.csv")],
        )
        if not out:
            return
        count = export_transactions_csv(self.data, Path(out))
        self.status_var.set(f"Exported {count} transactions to {out}")
        self._info("CSV Exported", f"Saved {count} transactions to:\n{out}", parent=parent)

    def export_ics_dialog(self, parent: tk.Misc | None = None) -> None:
        out = filedialog.asksaveasfilename(
            parent=parent or self.root,
            title="Save Calendar Bill Reminders (.ics)",
            defaultextension=".ics",
            initialfile="clearbudget-bill-reminders.ics",
            filetypes=[("Calendar File (.ics)", "*.ics")],
        )
        if not out:
            return
        ics = build_subscriptions_ics(self.data["subscriptions"], self._sym())
        Path(out).write_text(ics, encoding="utf-8")
        self.status_var.set(f"Saved calendar reminders to {out}")
        self._info("Calendar Reminders Saved", f"Saved calendar reminders to:\n{out}", parent=parent)

    def export_sync_pack_dialog(self, parent: tk.Misc | None = None) -> None:
        pw = self._ask_string(
            "Optional File Password",
            "Enter an optional password to lock this backup file (or leave blank):",
            show="*",
            parent=parent,
        )
        if pw is None:
            return
        pw = pw.strip()
        if pw and len(pw) < 4:
            self._error("Password Too Short", "Optional password must be at least 4 characters (or blank).", parent=parent)
            return
        out = filedialog.asksaveasfilename(
            parent=parent or self.root,
            title="Save Local ClearBudget Backup File",
            defaultextension=".clearbudget",
            initialfile=f"clearbudget-backup-{today_iso()}.clearbudget",
            filetypes=[("ClearBudget Backup", "*.clearbudget *.json")],
        )
        if not out:
            return
        try:
            pack = create_sync_pack(self.data, include_receipts=True)
            payload = encrypt_sync_pack(pack, pw) if pw else pack
            Path(out).write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
            self._info("Backup Saved", f"Saved local ClearBudget backup:\n{out}", parent=parent)
        except Exception as exc:
            self._error("Backup Error", str(exc), parent=parent)

    def import_sync_pack_dialog(self, parent: tk.Misc | None = None) -> None:
        fpath = filedialog.askopenfilename(
            parent=parent or self.root,
            title="Restore / Merge ClearBudget Backup File",
            filetypes=[("ClearBudget Backup", "*.clearbudget *.json")],
        )
        if not fpath:
            return
        try:
            raw = json.loads(Path(fpath).read_text(encoding="utf-8"))
            if raw.get("format") == "clearbudget-encrypted-v1":
                pw = self._ask_string("Locked Backup File", "Enter the password used to lock this backup:", show="*", parent=parent)
                if not pw:
                    return
                pack = decrypt_sync_pack(raw, pw)
            elif raw.get("format") == "clearbudget-sync-pack":
                pack = raw
            else:
                raise ValueError("Selected file is not a valid ClearBudget backup.")
            merged, summary = merge_sync_pack(self.data, pack)
            self.data = merged
            self.persist(f"Merged backup from {summary['sourceDeviceName']}.")
            self._info(
                "Restore Complete",
                f"Merged data from {summary['sourceDeviceName']}:\n"
                f"• +{summary['transactionsAdded']} new transactions\n"
                f"• {summary['transactionsUpdated']} updated transactions\n"
                f"• +{summary['receiptsAdded']} receipt photos",
                parent=parent,
            )
        except Exception as exc:
            self._error("Restore Error", str(exc), parent=parent)

    def open_vault_folder(self) -> None:
        self.vault_dir.mkdir(parents=True, exist_ok=True)
        if hasattr(os, "startfile"):
            os.startfile(str(self.vault_dir))  # type: ignore[attr-defined]

    def load_sample_data(self) -> None:
        self.data = create_sample_household_data(
            self.data["settings"]["deviceId"], self.data["settings"].get("deviceName", "Home Desktop")
        )
        for cat in self.data["categories"]:
            if cat["id"] == "cat_housing":
                cat["isFixedCost"] = True
                cat["fixedKind"] = "bill"
                cat["dueDay"] = 1
        self.persist("Loaded sample household balances, transfers & upcoming bills (100% local).")

    def wipe_vault_dialog(self, parent: tk.Misc | None = None) -> None:
        if not self._ask_yesno(
            "Wipe Local Vault",
            "Permanently erase all local accounts, transactions, transfers, receipts, and settings for this user?",
            warning=True,
            parent=parent,
        ):
            return
        self.data = create_empty_data(self.data["settings"].get("deviceName", "Home Desktop"))
        self.persist("Local vault wiped clean.")

    def show_zero_network_proof(self) -> None:
        loaded_out = [m for m in OUTBOUND_NETWORK_MODULES if m in sys.modules]
        status_line = (
            "✓ ZERO outbound internet client modules loaded!"
            if not loaded_out
            else f"Loaded: {', '.join(loaded_out)}"
        )
        sync_state = (
            f"Active on Private Home Wi-Fi LAN only ({self.lan_sync.lan_url})"
            if self.lan_sync.is_running
            else "Stopped (100% offline)"
        )
        self._info(
            "ClearBudget — Live Privacy Proof",
            f"{status_line}\n\n"
            f"• Cloud Servers / Accounts / Cookies: ZERO\n"
            f"• Receipt Photo Reader: 100% local on Windows (0 bytes uploaded)\n"
            f"• Home Wi-Fi Auto-Sync: {sync_state}\n"
            f"  (Strictly blocks any external internet IP — private Home Router LAN only)\n"
            f"• Local Data Folder: {self.vault_dir}",
        )


def run_app() -> None:
    root = tk.Tk()
    try:
        ClearBudgetDesktopApp(root)
    except Exception:
        try:
            root.destroy()
        except Exception:
            pass
        raise
    root.mainloop()
