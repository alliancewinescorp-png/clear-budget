"""
ClearBudget Core Engine — 100% Local, Zero-Network Personal & Household Finance Engine.

Strictly imports ZERO networking libraries (no socket, http, urllib, requests,
webbrowser, ftplib, ssl, httpx, aiohttp). Enforced by automated AST unit tests.
"""

from __future__ import annotations

import base64
import csv
import datetime as dt
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from PIL import Image, ImageEnhance, ImageOps

PBKDF2_ITERATIONS = 210_000
FOLDER_SYNC_FILENAME = "clearbudget-live-sync.clearbudget"
VAULT_FILENAME = "clearbudget-vault.json"

CURRENCIES: list[tuple[str, str, str]] = [
    ("USD", "$", "US Dollar ($)"),
    ("EUR", "€", "Euro (€)"),
    ("GBP", "£", "British Pound (£)"),
    ("CAD", "CA$", "Canadian Dollar (CA$)"),
    ("AUD", "A$", "Australian Dollar (A$)"),
    ("MXN", "MX$", "Mexican Peso (MX$)"),
    ("CHF", "CHF ", "Swiss Franc (CHF)"),
    ("JPY", "¥", "Japanese Yen (¥)"),
]

ACCOUNT_TYPES: tuple[str, ...] = (
    "Cash in Hand",
    "Checking",
    "Savings",
    "Debit",
    "CD",
    "Brokerage Cash",
    "Brokerage Stocks (Approx.)",
    "IRA",
    "Roth IRA",
    "401K",
)

FIXED_FREQUENCIES: tuple[tuple[str, str], ...] = (
    ("weekly", "Weekly"),
    ("biweekly", "Bi-Weekly"),
    ("semimonthly", "Semi-Monthly"),
    ("monthly", "Monthly"),
    ("quarterly", "Quarterly"),
    ("semiannual", "Semi-Annually"),
    ("annual", "Annually"),
)
FIXED_FREQUENCY_LABEL: dict[str, str] = dict(FIXED_FREQUENCIES)
FIXED_FREQUENCY_CODE: dict[str, str] = {lbl: code for code, lbl in FIXED_FREQUENCIES}


def format_account_label(acct: dict[str, Any]) -> str:
    """Formats a bank/investment account cleanly with type and last 4 digits, e.g. 'Checking 4821 — Chase'."""
    atype = str(acct.get("accountType") or "Checking").strip()
    name = str(acct.get("name") or atype).strip()
    last4 = re.sub(r"\D", "", str(acct.get("last4") or ""))[-4:]
    if last4:
        if atype.lower() in name.lower():
            return f'{name} "{last4}"'
        return f'{atype} "{last4}" ({name})'
    if atype.lower() in name.lower():
        return name
    return f"{atype} ({name})"


def format_card_label(card: dict[str, Any]) -> str:
    """Formats a credit card cleanly with optional last 4 digits, e.g. 'Chase Visa \"1234\"'."""
    name = str(card.get("name") or "Credit Card").strip()
    last4 = re.sub(r"\D", "", str(card.get("last4") or ""))[-4:]
    return f'{name} "{last4}"' if last4 else name


def now_ms() -> int:
    return int(time.time() * 1000)


def today_iso() -> str:
    return dt.date.today().isoformat()


def generate_id(prefix: str = "") -> str:
    token = str(uuid.uuid4())
    return f"{prefix}_{token}" if prefix else token


def round_money(value: float) -> float:
    return round(float(value) + 1e-12, 2)


DEFAULT_EUR_TO_USD: float = 1.08


def currency_code_from_symbol(symbol: str) -> str:
    s = (symbol or "$").strip().upper()
    if "€" in s or "EUR" in s:
        return "EUR"
    if "£" in s or "GBP" in s:
        return "GBP"
    return "USD"


def symbol_from_currency_code(code: str) -> str:
    c = (code or "USD").strip().upper()
    if c == "EUR":
        return "€"
    if c == "GBP":
        return "£"
    return "$"


def get_eur_to_usd_rate(data: dict[str, Any]) -> float:
    try:
        r = float(data.get("settings", {}).get("fxEurToUsd", DEFAULT_EUR_TO_USD) or DEFAULT_EUR_TO_USD)
        return r if r > 0.01 else DEFAULT_EUR_TO_USD
    except (TypeError, ValueError):
        return DEFAULT_EUR_TO_USD


def get_account_currency(acct: dict[str, Any] | None, data: dict[str, Any]) -> str:
    """Returns 'USD' or 'EUR' for an account. Cash in Hand defaults to vault currency; Bank/Brokerage/IRA default to USD."""
    if acct:
        explicit = str(acct.get("currency") or "").strip().upper()
        if explicit in ("USD", "EUR"):
            return explicit
        atype = str(acct.get("accountType") or "Checking").strip()
        if atype == "Cash in Hand":
            return currency_code_from_symbol(str(data.get("settings", {}).get("currencySymbol", "$")))
    return "USD"


def get_tx_currency(tx: dict[str, Any], data: dict[str, Any]) -> str:
    """
    Returns 'USD' or 'EUR' for a transaction.
    If not explicitly tagged: ONLY Cash in Hand and regular Debit purchases default to
    the vault's currency (e.g. EUR); all Income, Credit Cards, Bank/Check, Wire, Brokerage,
    IRA, Fixed Costs (Mortgage/Rent), and Health Insurance/Medicare default to USD.
    """
    explicit = str(tx.get("currency") or "").strip().upper()
    if explicit in ("USD", "EUR"):
        return explicit
    if str(tx.get("type") or "expense").lower() == "income":
        return "USD"
    if tx.get("creditCardId"):
        return "USD"
    pm = str(tx.get("paymentMethod") or "").strip().lower()
    if pm not in ("cash", "debit"):
        return "USD"
    cid = str(tx.get("categoryId") or "")
    if cid:
        cat = next((c for c in data.get("categories", []) if c["id"] == cid), None)
        if cat:
            cname = str(cat.get("name") or "").strip().lower()
            if cat.get("isFixedCost") or any(k in cname for k in ("health insurance", "medicare", "medicaid", "mortgage", "rent")):
                return "USD"
    return currency_code_from_symbol(str(data.get("settings", {}).get("currencySymbol", "$")))


def convert_currency(amount: float, from_cur: str, to_cur: str, eur_to_usd: float = DEFAULT_EUR_TO_USD) -> float:
    fc = (from_cur or "USD").strip().upper()
    tc = (to_cur or "USD").strip().upper()
    val = float(amount or 0.0)
    if fc == tc:
        return round_money(val)
    rate = eur_to_usd if eur_to_usd > 0.01 else DEFAULT_EUR_TO_USD
    if fc == "EUR" and tc == "USD":
        return round_money(val * rate)
    if fc == "USD" and tc == "EUR":
        return round_money(val / rate)
    return round_money(val)


def format_dual_eur_usd(amount: float, native_cur: str, eur_to_usd: float = DEFAULT_EUR_TO_USD) -> str:
    """Formats an amount showing BOTH Dollars ($) and Euros (€), with the native currency first."""
    nc = (native_cur or "USD").strip().upper()
    if nc == "EUR":
        eur_s = format_money(amount, "€")
        usd_s = format_money(convert_currency(amount, "EUR", "USD", eur_to_usd), "$")
        return f"{eur_s} ({usd_s})"
    usd_s = format_money(amount, "$")
    eur_s = format_money(convert_currency(amount, "USD", "EUR", eur_to_usd), "€")
    return f"{usd_s} ({eur_s})"


def format_money(amount: float, symbol: str = "$") -> str:
    val = round_money(amount)
    abs_str = f"{abs(val):,.2f}"
    return f"-{symbol}{abs_str}" if val < 0 else f"{symbol}{abs_str}"


def get_default_vault_dir() -> Path:
    """
    Portable-first vault location:
    - If a `ClearBudget-Data` folder exists beside the executable (e.g., on a USB stick),
      use it directly so the whole app + vault is 100% portable!
    - Otherwise store in the user's local Documents/ClearBudget folder so files are
      always easy to find and back up.
    """
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
    else:
        exe_dir = Path(__file__).resolve().parent.parent

    portable_dir = exe_dir / "ClearBudget-Data"
    if portable_dir.exists():
        return portable_dir

    docs_dir = Path.home() / "Documents" / "ClearBudget"
    docs_dir.mkdir(parents=True, exist_ok=True)
    return docs_dir


def get_statement_folders(
    vault_dir: Path | None = None, settings: dict[str, Any] | None = None
) -> dict[str, Path]:
    """
    Creates & returns dedicated local folders for Bank statements vs Credit Card
    statements so the two never get mixed up. Honors user-chosen default folders
    in settings (`bankStatementsDir` / `cardStatementsDir`) when set and available.
    """
    base = vault_dir or get_default_vault_dir()
    base.mkdir(parents=True, exist_ok=True)
    default_banks_dir = base / "Bank Statements"
    default_cards_dir = base / "Credit Card Statements"
    default_banks_dir.mkdir(parents=True, exist_ok=True)
    default_cards_dir.mkdir(parents=True, exist_ok=True)

    banks_dir = default_banks_dir
    cards_dir = default_cards_dir
    if isinstance(settings, dict):
        custom_bank = str(settings.get("bankStatementsDir", "") or "").strip()
        if custom_bank:
            p_bank = Path(custom_bank)
            if p_bank.exists() and p_bank.is_dir():
                banks_dir = p_bank
        custom_card = str(settings.get("cardStatementsDir", "") or "").strip()
        if custom_card:
            p_card = Path(custom_card)
            if p_card.exists() and p_card.is_dir():
                cards_dir = p_card

    return {"base": base, "bank": banks_dir, "card": cards_dir}


BUDGET_REGULAR_GROUPS: tuple[tuple[str, str, str], ...] = (
    ("general", "GENERAL", "Subtotal — General Expenses"),
    ("taxes", "TAXES", "Subtotal — Taxes"),
    ("insurance", "INSURANCE", "Subtotal — Insurance"),
    ("home", "HOME", "Subtotal — Home Maintenance"),
    ("vehicle", "VEHICLE", "Subtotal — Vehicle Maintenance"),
)

# (id, name, emoji, color, defaultBudget, rollover, budgetGroup)
REGULAR_EXPENSE_CATEGORY_SPECS: tuple[tuple[str, str, str, str, float, bool, str], ...] = (
    # GENERAL
    ("cat_electrical", "Electrical", "⚡", "#eab308", 0.0, False, "general"),
    ("cat_nat_gas", "Nat Gas", "🔥", "#f97316", 0.0, False, "general"),
    ("cat_groceries", "Groceries", "🛒", "#10b981", 0.0, False, "general"),
    ("cat_cash_advances", "Cash Advances / Withdrawals", "💵", "#22c55e", 0.0, False, "general"),
    ("cat_clothing", "Clothing", "👕", "#ec4899", 0.0, False, "general"),
    ("cat_doctor_visit", "Doctor Visit", "🩺", "#ef4444", 0.0, False, "general"),
    ("cat_health", "Medications / Prescriptions", "💊", "#ef4444", 0.0, True, "general"),
    ("cat_dining", "Restaurants/Meals", "🍴", "#f59e0b", 0.0, False, "general"),
    ("cat_subscriptions", "Subscriptions", "🔁", "#ec4899", 0.0, False, "general"),
    ("cat_fees", "Fees", "🧾", "#94a3b8", 0.0, False, "general"),
    ("cat_other", "Misc", "📦", "#64748b", 0.0, False, "general"),
    ("cat_donations", "Donations / Charitable Contributions", "❤️", "#f43f5e", 0.0, False, "general"),
    ("cat_stock_purchases_brokerage", "Stock Purchases (Brokerage)", "📈", "#38bdf8", 0.0, False, "general"),
    ("cat_stock_purchases_ira", "Stock Purchases (IRA)", "🏦", "#38bdf8", 0.0, False, "general"),
    # TAXES
    ("cat_tax_fed", "Income Taxes Federal", "🏛️", "#f59e0b", 0.0, False, "taxes"),
    ("cat_tax_state", "Income Taxes State", "🏛️", "#f59e0b", 0.0, False, "taxes"),
    ("cat_tax_property", "Property Taxes", "🏠", "#f59e0b", 0.0, False, "taxes"),
    ("cat_tax_vehicle", "Veh Taxes", "🚗", "#f59e0b", 0.0, False, "taxes"),
    ("cat_tax_other", "Other Taxes", "📋", "#f59e0b", 0.0, False, "taxes"),
    # INSURANCE
    ("cat_ins_health", "Health Insurance", "🛡️", "#38bdf8", 0.0, False, "insurance"),
    ("cat_ins_dental", "Dental Insurance", "🦷", "#38bdf8", 0.0, False, "insurance"),
    ("cat_ins_home", "Home/Rental Property Insurance", "🏡", "#38bdf8", 0.0, False, "insurance"),
    ("cat_ins_vehicle", "Vehicle(s) Insurance", "🚙", "#38bdf8", 0.0, False, "insurance"),
    ("cat_ins_other", "Other Insurance", "🛡️", "#38bdf8", 0.0, False, "insurance"),
    # HOME
    ("cat_home_improvement", "Home Improvement/Construction", "🔨", "#06b6d4", 0.0, False, "home"),
    ("cat_home_supplies", "Home Supplies", "🧹", "#06b6d4", 0.0, False, "home"),
    ("cat_furnishings", "Furnishings", "🛋️", "#a855f7", 0.0, False, "home"),
    ("cat_yard_maint", "Yard Maintenance", "🌿", "#22c55e", 0.0, False, "home"),
    # VEHICLE
    ("cat_transport", "Fuel", "⛽", "#14b8a6", 0.0, False, "vehicle"),
    ("cat_oil_change", "Oil Change", "🛢️", "#f59e0b", 0.0, False, "vehicle"),
    ("cat_vehicle_maint", "Vehicle General Repairs", "🔧", "#f97316", 0.0, False, "vehicle"),
    ("cat_tires", "Tires", "🛞", "#94a3b8", 0.0, False, "vehicle"),
    ("cat_vehicle_parts", "Vehicle Parts", "⚙️", "#fb923c", 0.0, False, "vehicle"),
    ("cat_vehicle_other", "Other Veh Expense", "🚘", "#fb923c", 0.0, False, "vehicle"),
)

FIXED_SUBTYPE_OPTIONS: dict[str, tuple[str, ...]] = {
    "memberships": ("Spa", "Gym", "Club"),
    "hired help": ("Maid", "Chef", "Yard"),
}

# (id, name, emoji, color, fixedKind, defaultSubType)
FIXED_EXPENSE_TEMPLATE_SPECS: tuple[tuple[str, str, str, str, str, str], ...] = (
    ("cat_housing", "Mortgage/Rent", "🏠", "#38bdf8", "bill", ""),
    ("cat_fixed_car_loan", "Car Loan/Lease", "🚗", "#38bdf8", "loan", ""),
    ("cat_fixed_other_loans", "Other Loan(s)", "💳", "#38bdf8", "loan", ""),
    ("cat_fixed_hired_help", "Hired Help", "🤝", "#38bdf8", "bill", "Maid"),
    ("cat_fixed_memberships", "Memberships", "🎟️", "#ec4899", "bill", "Spa"),
    ("cat_fixed_cable_tv", "Cable TV", "📺", "#6366f1", "bill", ""),
    ("cat_utilities", "Web Access/Internet Svc", "🌐", "#6366f1", "bill", ""),
    ("cat_fixed_phone", "Phone", "📱", "#6366f1", "bill", ""),
)

_REGULAR_GROUP_BY_ID: dict[str, str] = {cid: grp for cid, _, _, _, _, _, grp in REGULAR_EXPENSE_CATEGORY_SPECS}
_REGULAR_ORDER_BY_ID: dict[str, int] = {cid: idx for idx, (cid, *_) in enumerate(REGULAR_EXPENSE_CATEGORY_SPECS)}
_FIXED_ORDER_BY_ID: dict[str, int] = {cid: idx for idx, (cid, *_) in enumerate(FIXED_EXPENSE_TEMPLATE_SPECS)}


def infer_budget_group(cat: dict[str, Any]) -> str:
    """Returns 'fixed', 'general', 'taxes', 'insurance', 'home', or 'vehicle' for a category."""
    if cat.get("isFixedCost"):
        return "fixed"
    explicit = str(cat.get("budgetGroup") or "").strip().lower()
    if explicit in ("general", "taxes", "insurance", "home", "vehicle"):
        return explicit
    cid = str(cat.get("id") or "")
    if cid in _REGULAR_GROUP_BY_ID:
        return _REGULAR_GROUP_BY_ID[cid]
    nm = str(cat.get("name") or "").lower()
    if "tax" in nm:
        return "taxes"
    if "insurance" in nm or "insur" in nm:
        return "insurance"
    if any(w in nm for w in ("home", "yard", "furnish", "lawn", "roof", "plumb", "garden")):
        return "home"
    if any(w in nm for w in ("veh", "car", "auto", "fuel", "gas", "tire", "oil", "brake")):
        return "vehicle"
    return "general"


def create_default_categories(device_id: str) -> list[dict[str, Any]]:
    ts = 1700000000000
    base_cats: list[dict[str, Any]] = []
    # Fixed / Recurring Monthly Expense categories (start at $0.00 until user enters projections)
    for cid, name, emoji, color, fkind, default_sub in FIXED_EXPENSE_TEMPLATE_SPECS:
        base_cats.append(
            {
                "id": cid,
                "name": name,
                "emoji": emoji,
                "color": color,
                "monthlyBudget": 0.0,
                "rollover": False,
                "kind": "expense",
                "isFixedCost": True,
                "budgetGroup": "fixed",
                "fixedKind": fkind,
                "frequency": "monthly",
                "fixedSubType": default_sub,
                "updatedAt": ts,
                "deviceId": device_id,
            }
        )
    # Regular Expense categories across GENERAL, TAXES, INSURANCE, HOME, VEHICLE
    for cid, name, emoji, color, budget, rollover, bgrp in REGULAR_EXPENSE_CATEGORY_SPECS:
        base_cats.append(
            {
                "id": cid,
                "name": name,
                "emoji": emoji,
                "color": color,
                "monthlyBudget": budget,
                "rollover": rollover,
                "kind": "expense",
                "isFixedCost": False,
                "budgetGroup": bgrp,
                "updatedAt": ts,
                "deviceId": device_id,
            }
        )
    # Income categories
    for cid, name, emoji, color in (
        ("cat_income_salary", "Salary & Paycheck", "💼", "#22c55e"),
        ("cat_income_stock_brokerage", "Stock Sales (Brokerage)", "📈", "#22c55e"),
        ("cat_income_stock_ira", "Stock Sales (IRA)", "🏦", "#22c55e"),
        ("cat_income_other", "Other Income", "✨", "#34d399"),
    ):
        base_cats.append(
            {
                "id": cid,
                "name": name,
                "emoji": emoji,
                "color": color,
                "monthlyBudget": 0.0,
                "rollover": False,
                "kind": "income",
                "isFixedCost": False,
                "updatedAt": ts,
                "deviceId": device_id,
            }
        )
    return base_cats


def _dedupe_active_categories_by_id(cats: list[dict[str, Any]], ts: int) -> bool:
    """Ensure no two active categories share the same id (fixes duplicate Treeview iid crashes)."""
    seen: dict[str, dict[str, Any]] = {}
    to_remove: list[int] = []
    for idx, c in enumerate(cats):
        if c.get("deletedAt"):
            continue
        cid = str(c.get("id") or "").strip()
        if not cid:
            continue
        if cid in seen:
            kept = seen[cid]
            b_dup = float(c.get("monthlyBudget", 0.0) or 0.0)
            b_kept = float(kept.get("monthlyBudget", 0.0) or 0.0)
            if b_dup > b_kept:
                kept["monthlyBudget"] = b_dup
                kept["updatedAt"] = ts
            to_remove.append(idx)
        else:
            seen[cid] = c
    if not to_remove:
        return False
    for idx in reversed(to_remove):
        cats.pop(idx)
    return True


def ensure_regular_expense_categories(data: dict[str, Any]) -> bool:
    """
    One-time non-destructive migration (V5-V9) aligning existing vaults to the
    Budget Statement layout:
      - Fixed / Recurring: Mortgage/Rent, Car Loan/Lease, Other Loan(s),
        Hired Help, Memberships, Cable TV, Web Access/Internet Svc, Phone
      - Regular sub-groups: GENERAL, TAXES, INSURANCE, HOME, VEHICLE
    Preserves all existing user budgets, custom categories, and transactions.
    """
    settings = data.setdefault("settings", {})
    cats = data.setdefault("categories", [])
    ts = now_ms()
    deduped = _dedupe_active_categories_by_id(cats, ts)
    if settings.get("regularCategoriesSeededV9"):
        return deduped
    txs = data.setdefault("transactions", [])
    by_id = {str(c.get("id", "")): c for c in cats}
    dev_id = str(settings.get("deviceId") or "dev_local")

    # Merge legacy cat_meals into cat_dining ("Restaurants/Meals") so there are no duplicate dining rows
    meals_c = by_id.get("cat_meals")
    if meals_c and not meals_c.get("deletedAt"):
        for tx in txs:
            if tx.get("categoryId") == "cat_meals":
                tx["categoryId"] = "cat_dining"
                tx["updatedAt"] = ts
        dining_c = by_id.get("cat_dining")
        if dining_c and float(meals_c.get("monthlyBudget", 0.0)) > 0 and float(dining_c.get("monthlyBudget", 0.0)) == 0:
            dining_c["monthlyBudget"] = meals_c["monthlyBudget"]
        meals_c["deletedAt"] = ts
        meals_c["updatedAt"] = ts

    # Soft-delete unused legacy clutter categories (Home & Shopping, Trips & On-the-Run) if they have no transactions
    used_cat_ids = {str(t.get("categoryId") or "") for t in txs if not t.get("deletedAt")}
    for old_id in ("cat_shopping", "cat_travel"):
        oc = by_id.get(old_id)
        if oc and not oc.get("deletedAt") and old_id not in used_cat_ids:
            oc["deletedAt"] = ts
            oc["updatedAt"] = ts

    # Convert legacy 'General' -> 'Misc'
    active_names = {str(c.get("name", "")).strip().lower() for c in cats if not c.get("deletedAt")}
    gen_cat = by_id.get("cat_general")
    if gen_cat and not gen_cat.get("deletedAt") and str(gen_cat.get("name", "")).strip().lower() == "general":
        if "misc" in active_names:
            gen_cat["deletedAt"] = ts
            gen_cat["updatedAt"] = ts
        else:
            gen_cat["name"] = "Misc"
            gen_cat["updatedAt"] = ts
            active_names.discard("general")
            active_names.add("misc")

    # Rename built-in legacy names cleanly to match Budget Statement
    legacy_renames: dict[str, tuple[tuple[str, ...], str, bool | None, str | None]] = {
        "cat_housing": (("Housing & Rent", "Rent"), "Mortgage/Rent", True, "fixed"),
        "cat_utilities": (("Utilities & Internet", "Utilities"), "Web Access/Internet Svc", True, "fixed"),
        "cat_groceries": (("Grocery",), "Groceries", False, "general"),
        "cat_dining": (("Dining & Coffee", "Restaurants"), "Restaurants/Meals", False, "general"),
        "cat_transport": (("Transport & Fuel",), "Fuel", False, "vehicle"),
        "cat_health": (("Health & Pharmacy",), "Medications / Prescriptions", False, "general"),
        "cat_other": (("General & Misc",), "Misc", False, "general"),
        "cat_home_improvement": (("Home Improvement",), "Home Improvement/Construction", False, "home"),
        "cat_vehicle_maint": (("General Vehicle Maintenance / Repairs",), "Vehicle General Repairs", False, "vehicle"),
    }
    for cid, (old_names, new_name, force_fx, grp) in legacy_renames.items():
        c = by_id.get(cid)
        if c and not c.get("deletedAt"):
            cur_n = str(c.get("name", "")).strip()
            if cur_n in old_names:
                c["name"] = new_name
                c["updatedAt"] = ts
            if force_fx is not None and cur_n in old_names + (new_name,):
                c["isFixedCost"] = force_fx
            if grp:
                c["budgetGroup"] = grp

    # Ensure every existing active category has a valid budgetGroup
    for c in cats:
        if not c.get("deletedAt") and c.get("kind", "expense") == "expense":
            c["budgetGroup"] = infer_budget_group(c)

    # Rebuild active names map after renames
    active_names = {str(c.get("name", "")).strip().lower() for c in cats if not c.get("deletedAt")}

    # Ensure all 8 Fixed / Recurring Monthly Expense categories exist
    for cid, name, emoji, color, fkind, default_sub in FIXED_EXPENSE_TEMPLATE_SPECS:
        if name.lower() in active_names:
            continue
        existing_c = by_id.get(cid)
        if existing_c is not None:
            existing_c["deletedAt"] = None
            existing_c["name"] = name
            existing_c["kind"] = "expense"
            existing_c["isFixedCost"] = True
            existing_c["budgetGroup"] = "fixed"
            existing_c.setdefault("fixedKind", fkind)
            existing_c.setdefault("frequency", "monthly")
            if default_sub:
                existing_c.setdefault("fixedSubType", default_sub)
            existing_c["updatedAt"] = ts
        else:
            new_fx = {
                "id": cid,
                "name": name,
                "emoji": emoji,
                "color": color,
                "monthlyBudget": 0.0,
                "rollover": False,
                "kind": "expense",
                "isFixedCost": True,
                "budgetGroup": "fixed",
                "fixedKind": fkind,
                "frequency": "monthly",
                "fixedSubType": default_sub,
                "updatedAt": ts,
                "deviceId": dev_id,
            }
            cats.append(new_fx)
            by_id[cid] = new_fx
        active_names.add(name.lower())

    # Ensure all standard Regular Expense categories (GENERAL, TAXES, INSURANCE, HOME, VEHICLE) exist
    for cid, name, emoji, color, budget, rollover, bgrp in REGULAR_EXPENSE_CATEGORY_SPECS:
        if name.lower() in active_names:
            continue
        existing_c = by_id.get(cid)
        if existing_c is not None:
            existing_c["deletedAt"] = None
            existing_c["name"] = name
            existing_c["kind"] = "expense"
            existing_c["isFixedCost"] = False
            existing_c["budgetGroup"] = bgrp
            existing_c["updatedAt"] = ts
        else:
            new_reg = {
                "id": cid,
                "name": name,
                "emoji": emoji,
                "color": color,
                "monthlyBudget": budget,
                "rollover": rollover,
                "kind": "expense",
                "isFixedCost": False,
                "budgetGroup": bgrp,
                "updatedAt": ts,
                "deviceId": dev_id,
            }
            cats.append(new_reg)
            by_id[cid] = new_reg
        active_names.add(name.lower())

    settings["regularCategoriesSeeded"] = True
    settings["regularCategoriesSeededV2"] = True
    settings["regularCategoriesSeededV3"] = True
    settings["regularCategoriesSeededV4"] = True
    # Merge duplicate "Car Insurance" into "Vehicle(s) Insurance" (cat_ins_vehicle)
    veh_ins_c = next(
        (c for c in cats if not c.get("deletedAt") and (c.get("id") == "cat_ins_vehicle" or str(c.get("name", "")).strip().lower() == "vehicle(s) insurance")),
        None,
    )
    if veh_ins_c is not None:
        for c in cats:
            if c.get("deletedAt") or c["id"] == veh_ins_c["id"]:
                continue
            if str(c.get("name", "")).strip().lower() == "car insurance":
                for tx in txs:
                    if tx.get("categoryId") == c["id"]:
                        tx["categoryId"] = veh_ins_c["id"]
                        tx["updatedAt"] = ts
                if float(c.get("monthlyBudget", 0.0)) > 0 and float(veh_ins_c.get("monthlyBudget", 0.0)) == 0:
                    veh_ins_c["monthlyBudget"] = c["monthlyBudget"]
                    veh_ins_c["updatedAt"] = ts
                c["deletedAt"] = ts
                c["updatedAt"] = ts

    # Migrate legacy single "Stock Purchases" (cat_stock_purchases) into "Stock Purchases (Brokerage)"
    old_stk = by_id.get("cat_stock_purchases")
    brok_stk = by_id.get("cat_stock_purchases_brokerage")
    if old_stk and not old_stk.get("deletedAt"):
        if brok_stk is not None:
            for tx in txs:
                if tx.get("categoryId") == "cat_stock_purchases":
                    tx["categoryId"] = "cat_stock_purchases_brokerage"
                    tx["updatedAt"] = ts
            if float(old_stk.get("monthlyBudget", 0.0)) > 0 and float(brok_stk.get("monthlyBudget", 0.0)) == 0:
                brok_stk["monthlyBudget"] = old_stk["monthlyBudget"]
                brok_stk["updatedAt"] = ts
            old_stk["deletedAt"] = ts
            old_stk["updatedAt"] = ts
        else:
            old_stk["id"] = "cat_stock_purchases_brokerage"
            old_stk["name"] = "Stock Purchases (Brokerage)"
            old_stk["budgetGroup"] = "general"
            old_stk["updatedAt"] = ts
            for tx in txs:
                if tx.get("categoryId") == "cat_stock_purchases":
                    tx["categoryId"] = "cat_stock_purchases_brokerage"
                    tx["updatedAt"] = ts
            by_id["cat_stock_purchases_brokerage"] = old_stk

    # Ensure Stock Sales (Brokerage) and Stock Sales (IRA) income categories exist
    for icid, iname, iemoji, icolor in (
        ("cat_income_stock_brokerage", "Stock Sales (Brokerage)", "📈", "#22c55e"),
        ("cat_income_stock_ira", "Stock Sales (IRA)", "🏦", "#22c55e"),
    ):
        if icid not in by_id:
            cats.append(
                {
                    "id": icid,
                    "name": iname,
                    "emoji": iemoji,
                    "color": icolor,
                    "monthlyBudget": 0.0,
                    "rollover": False,
                    "kind": "income",
                    "isFixedCost": False,
                    "updatedAt": ts,
                    "deviceId": dev_id,
                }
            )

    _dedupe_active_categories_by_id(cats, ts)

    settings["regularCategoriesSeededV5"] = True
    settings["regularCategoriesSeededV6"] = True
    settings["regularCategoriesSeededV7"] = True
    settings["regularCategoriesSeededV8"] = True
    settings["regularCategoriesSeededV9"] = True
    return True


def create_default_rules(device_id: str) -> list[dict[str, Any]]:
    ts = 1700000000000
    pairs = [
        ("rule_netflix", "netflix", "cat_subscriptions"),
        ("rule_spotify", "spotify", "cat_subscriptions"),
        ("rule_icloud", "icloud", "cat_subscriptions"),
        ("rule_apple", "apple.com/bill", "cat_subscriptions"),
        ("rule_prime", "amazon prime", "cat_subscriptions"),
        ("rule_disney", "disney+", "cat_subscriptions"),
        ("rule_youtube", "youtube premium", "cat_subscriptions"),
        ("rule_hulu", "hulu", "cat_subscriptions"),
        ("rule_openai", "openai", "cat_subscriptions"),
        ("rule_costco", "costco", "cat_groceries"),
        ("rule_trader", "trader joe", "cat_groceries"),
        ("rule_wholefoods", "whole foods", "cat_groceries"),
        ("rule_kroger", "kroger", "cat_groceries"),
        ("rule_aldi", "aldi", "cat_groceries"),
        ("rule_lidl", "lidl", "cat_groceries"),
        ("rule_walmart", "walmart", "cat_groceries"),
        ("rule_mercadona", "mercadona", "cat_groceries"),
        ("rule_carrefour", "carrefour", "cat_groceries"),
        ("rule_starbucks", "starbucks", "cat_dining"),
        ("rule_chipotle", "chipotle", "cat_dining"),
        ("rule_coffee", "coffee", "cat_dining"),
        ("rule_cafe", "cafe", "cat_dining"),
        ("rule_shell", "shell", "cat_transport"),
        ("rule_chevron", "chevron", "cat_transport"),
        ("rule_exxon", "exxon", "cat_transport"),
        ("rule_uber", "uber", "cat_transport"),
        ("rule_parking", "parking", "cat_transport"),
        ("rule_electric", "electric", "cat_utilities"),
        ("rule_internet", "fiber", "cat_utilities"),
        ("rule_verizon", "verizon", "cat_utilities"),
        ("rule_pharmacy", "pharmacy", "cat_health"),
        ("rule_cvs", "cvs", "cat_health"),
        ("rule_rent", "rent", "cat_housing"),
        ("rule_mortgage", "mortgage", "cat_housing"),
        ("rule_hotel", "hotel", "cat_travel"),
        ("rule_airbnb", "airbnb", "cat_travel"),
        ("rule_payroll", "payroll", "cat_income_salary"),
        ("rule_directdep", "direct deposit", "cat_income_salary"),
    ]
    return [
        {
            "id": rid,
            "pattern": pat,
            "categoryId": cid,
            "updatedAt": ts,
            "deviceId": device_id,
        }
        for rid, pat, cid in pairs
    ]


def create_default_members(device_id: str) -> list[dict[str, Any]]:
    return [
        {
            "id": "member_primary",
            "name": "Me",
            "color": "#10b981",
            "sharePercent": 100.0,
            "updatedAt": 1700000000000,
            "deviceId": device_id,
        }
    ]


def create_empty_data(device_name: str = "Home Desktop") -> dict[str, Any]:
    device_id = generate_id("dev")
    return {
        "schemaVersion": 1,
        "transactions": [],
        "subscriptions": [],
        "categories": create_default_categories(device_id),
        "rules": create_default_rules(device_id),
        "members": create_default_members(device_id),
        "banks": [],
        "creditCards": [],
        "autoAccounts": [],
        "transfers": [],
        "fixedIncomes": [],
        "recurringExpenses": [],
        "receipts": [],
        "settings": {
            "currency": "USD",
            "currencySymbol": "$",
            "startingBalance": 2500.0,
            "deviceId": device_id,
            "deviceName": device_name,
            "lastSyncedAt": None,
            "lastSyncSummary": "",
            "lastSyncDeviceName": "",
            "activeTripTag": "",
            "syncFolderPath": "",
            "downloadsFolderPath": str(Path.home() / "Downloads"),
            "bankStatementsDir": "",
            "cardStatementsDir": "",
            "lastReceiptFolder": "",
            "lastInvoiceFolder": "",
            "brokerageStocksApprox": 0.0,
            "iraStocksApprox": 0.0,
            "rothIraStocksApprox": 0.0,
            "regularCategoriesSeeded": True,
            "regularCategoriesSeededV2": True,
            "regularCategoriesSeededV3": True,
            "regularCategoriesSeededV4": True,
            "regularCategoriesSeededV5": True,
            "regularCategoriesSeededV6": True,
            "regularCategoriesSeededV7": True,
            "regularCategoriesSeededV8": True,
            "lockEnabled": False,
            "lockSalt": "",
            "lockVerifier": "",
            "updatedAt": now_ms(),
        },
    }


def load_vault(vault_path: Path | None = None) -> dict[str, Any]:
    path = vault_path or (get_default_vault_dir() / VAULT_FILENAME)
    if path.exists():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, dict) and raw.get("schemaVersion") == 1:
                raw.setdefault("banks", [])
                raw.setdefault("creditCards", [])
                raw.setdefault("autoAccounts", [])
                raw.setdefault("transfers", [])
                raw.setdefault("fixedIncomes", [])
                raw.setdefault("recurringExpenses", [])
                raw.setdefault("receipts", [])
                raw.setdefault("settings", {}).setdefault(
                    "downloadsFolderPath", str(Path.home() / "Downloads")
                )
                raw["settings"].setdefault("bankStatementsDir", "")
                raw["settings"].setdefault("cardStatementsDir", "")
                raw["settings"].setdefault("lastReceiptFolder", "")
                raw["settings"].setdefault("lastInvoiceFolder", "")
                raw["settings"].setdefault("brokerageStocksApprox", 0.0)
                raw["settings"].setdefault("iraStocksApprox", 0.0)
                raw["settings"].setdefault("rothIraStocksApprox", 0.0)
                ensure_regular_expense_categories(raw)
                if materialize_recurring_expenses(raw) > 0:
                    try:
                        save_vault(raw, path)
                    except OSError:
                        pass
                return raw
        except Exception:
            pass
    return create_empty_data()


def save_vault(data: dict[str, Any], vault_path: Path | None = None) -> Path:
    path = vault_path or (get_default_vault_dir() / VAULT_FILENAME)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".tmp")
    tmp_path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp_path, path)
    return path


# ---------------------------------------------------------------------------
# AES-256-GCM Encryption & Local PIN/Passphrase Lock (Cross-Platform w/ Android)
# ---------------------------------------------------------------------------


def _derive_key(passphrase: str, salt: bytes) -> bytes:
    return hashlib.pbkdf2_hmac(
        "sha256", passphrase.encode("utf-8"), salt, PBKDF2_ITERATIONS, dklen=32
    )


def encrypt_sync_pack(pack: dict[str, Any], passphrase: str) -> dict[str, Any]:
    if not passphrase or len(passphrase) < 4:
        raise ValueError("Passphrase must be at least 4 characters.")
    salt = os.urandom(16)
    iv = os.urandom(12)
    key = _derive_key(passphrase, salt)
    plaintext = json.dumps(pack, ensure_ascii=False).encode("utf-8")
    ciphertext = AESGCM(key).encrypt(iv, plaintext, None)
    return {
        "format": "clearbudget-encrypted-v1",
        "salt": base64.b64encode(salt).decode("ascii"),
        "iv": base64.b64encode(iv).decode("ascii"),
        "ciphertext": base64.b64encode(ciphertext).decode("ascii"),
        "exportedAt": pack.get("exportedAt", now_ms()),
        "sourceDeviceName": pack.get("sourceDeviceName", "Other Device"),
    }


def decrypt_sync_pack(envelope: dict[str, Any], passphrase: str) -> dict[str, Any]:
    if envelope.get("format") != "clearbudget-encrypted-v1":
        raise ValueError("Unsupported encrypted sync format.")
    salt = base64.b64decode(envelope["salt"])
    iv = base64.b64decode(envelope["iv"])
    ciphertext = base64.b64decode(envelope["ciphertext"])
    key = _derive_key(passphrase, salt)
    try:
        plain = AESGCM(key).decrypt(iv, ciphertext, None)
        pack = json.loads(plain.decode("utf-8"))
    except Exception as exc:
        raise ValueError("Incorrect passphrase or corrupted encrypted sync pack.") from exc
    if pack.get("format") != "clearbudget-sync-pack":
        raise ValueError("Decrypted payload is not a valid ClearBudget sync pack.")
    return pack


def create_lock_verifier(passphrase: str) -> tuple[str, str]:
    salt = os.urandom(16)
    derived = _derive_key(passphrase, salt)
    return base64.b64encode(salt).decode("ascii"), base64.b64encode(derived).decode("ascii")


def verify_lock_passphrase(passphrase: str, salt_b64: str, expected_b64: str) -> bool:
    salt = base64.b64decode(salt_b64)
    derived = _derive_key(passphrase, salt)
    return base64.b64encode(derived).decode("ascii") == expected_b64


# ---------------------------------------------------------------------------
# Deterministic Multi-Device Sync (Desktop <-> Android <-> Partner)
# ---------------------------------------------------------------------------


def create_sync_pack(data: dict[str, Any], include_receipts: bool = True) -> dict[str, Any]:
    settings = data["settings"]
    return {
        "format": "clearbudget-sync-pack",
        "schemaVersion": 1,
        "exportedAt": now_ms(),
        "sourceDeviceId": settings["deviceId"],
        "sourceDeviceName": settings.get("deviceName", "Home Desktop"),
        "includesReceipts": include_receipts,
        "data": {
            **data,
            "receipts": data.get("receipts", []) if include_receipts else [],
        },
    }


def _merge_collection(
    local_items: list[dict[str, Any]], incoming_items: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], int, int]:
    by_id: dict[str, dict[str, Any]] = {item["id"]: item for item in local_items}
    added = 0
    updated = 0
    for inc in incoming_items:
        cid = inc["id"]
        existing = by_id.get(cid)
        if existing is None:
            by_id[cid] = inc
            added += 1
        elif inc.get("updatedAt", 0) > existing.get("updatedAt", 0) or (
            inc.get("updatedAt", 0) == existing.get("updatedAt", 0)
            and str(inc.get("deviceId", "")) > str(existing.get("deviceId", ""))
        ):
            by_id[cid] = inc
            updated += 1
    return list(by_id.values()), added, updated


def _merge_transactions(
    local_txs: list[dict[str, Any]], incoming_txs: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], int, int, int]:
    by_id: dict[str, dict[str, Any]] = {tx["id"]: tx for tx in local_txs}
    existing_hashes = {
        tx["importHash"]
        for tx in local_txs
        if tx.get("importHash") and not tx.get("deletedAt")
    }
    added = 0
    updated = 0
    dup_skipped = 0

    for inc in incoming_txs:
        tid = inc["id"]
        existing = by_id.get(tid)
        if existing is not None:
            if inc.get("updatedAt", 0) > existing.get("updatedAt", 0) or (
                inc.get("updatedAt", 0) == existing.get("updatedAt", 0)
                and str(inc.get("deviceId", "")) > str(existing.get("deviceId", ""))
            ):
                by_id[tid] = inc
                updated += 1
        elif inc.get("importHash") and not inc.get("deletedAt") and inc["importHash"] in existing_hashes:
            dup_skipped += 1
        else:
            by_id[tid] = inc
            if inc.get("importHash") and not inc.get("deletedAt"):
                existing_hashes.add(inc["importHash"])
            added += 1

    merged = sorted(by_id.values(), key=lambda x: x.get("date", ""), reverse=True)
    return merged, added, updated, dup_skipped


def merge_sync_pack(
    local: dict[str, Any], pack: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, Any]]:
    inc_data = pack.get("data", {})
    tx_merged, tx_add, tx_upd, dup_skip = _merge_transactions(
        local.get("transactions", []), inc_data.get("transactions", [])
    )
    sub_merged, sub_add, sub_upd = _merge_collection(
        local.get("subscriptions", []), inc_data.get("subscriptions", [])
    )
    cat_merged, cat_add, cat_upd = _merge_collection(
        local.get("categories", []), inc_data.get("categories", [])
    )
    rule_merged, rule_add, rule_upd = _merge_collection(
        local.get("rules", []), inc_data.get("rules", [])
    )
    mem_merged, mem_add, mem_upd = _merge_collection(
        local.get("members", []), inc_data.get("members", [])
    )
    bank_merged, bank_add, bank_upd = _merge_collection(
        local.get("banks", []), inc_data.get("banks", [])
    )
    cc_merged, cc_add, cc_upd = _merge_collection(
        local.get("creditCards", []), inc_data.get("creditCards", [])
    )
    auto_merged, auto_add, auto_upd = _merge_collection(
        local.get("autoAccounts", []), inc_data.get("autoAccounts", [])
    )
    tr_merged, tr_add, tr_upd = _merge_collection(
        local.get("transfers", []), inc_data.get("transfers", [])
    )
    fi_merged, fi_add, fi_upd = _merge_collection(
        local.get("fixedIncomes", []), inc_data.get("fixedIncomes", [])
    )
    re_merged, re_add, re_upd = _merge_collection(
        local.get("recurringExpenses", []), inc_data.get("recurringExpenses", [])
    )
    rec_merged, rec_add, _ = _merge_collection(
        local.get("receipts", []), inc_data.get("receipts", [])
    )

    merged_at = now_ms()
    src_name = pack.get("sourceDeviceName") or "Other Device"
    summary = {
        "transactionsAdded": tx_add,
        "transactionsUpdated": tx_upd,
        "subscriptionsAdded": sub_add,
        "subscriptionsUpdated": sub_upd,
        "categoriesUpdated": cat_add + cat_upd,
        "rulesUpdated": rule_add + rule_upd,
        "membersUpdated": mem_add + mem_upd,
        "banksUpdated": bank_add + bank_upd,
        "creditCardsUpdated": cc_add + cc_upd,
        "autoAccountsUpdated": auto_add + auto_upd,
        "transfersUpdated": tr_add + tr_upd,
        "fixedIncomesUpdated": fi_add + fi_upd,
        "recurringExpensesUpdated": re_add + re_upd,
        "receiptsAdded": rec_add,
        "duplicatesSkipped": dup_skip,
        "sourceDeviceName": src_name,
        "mergedAt": merged_at,
    }

    local_settings = dict(local["settings"])
    inc_settings = inc_data.get("settings", {})
    if inc_settings.get("updatedAt", 0) > local_settings.get("updatedAt", 0):
        local_settings["currency"] = inc_settings.get("currency", local_settings["currency"])
        local_settings["currencySymbol"] = inc_settings.get(
            "currencySymbol", local_settings["currencySymbol"]
        )
        local_settings["startingBalance"] = inc_settings.get(
            "startingBalance", local_settings["startingBalance"]
        )

    local_settings["lastSyncedAt"] = merged_at
    local_settings["lastSyncDeviceName"] = src_name
    local_settings["lastSyncSummary"] = (
        f"+{tx_add} tx, {tx_upd} updated, +{sub_add} bills, +{rec_add} receipts"
    )

    merged = {
        "schemaVersion": 1,
        "transactions": tx_merged,
        "subscriptions": sub_merged,
        "categories": cat_merged,
        "rules": rule_merged,
        "members": mem_merged,
        "banks": bank_merged,
        "creditCards": cc_merged,
        "autoAccounts": auto_merged,
        "transfers": tr_merged,
        "fixedIncomes": fi_merged,
        "recurringExpenses": re_merged,
        "receipts": rec_merged,
        "settings": local_settings,
    }
    materialize_recurring_expenses(merged)
    return merged, summary


def two_way_folder_sync(
    folder: Path,
    local_data: dict[str, Any],
    include_receipts: bool = True,
    passphrase: str = "",
) -> tuple[dict[str, Any], dict[str, Any] | None, Path]:
    """
    2-Way Local Folder Sync (Syncthing, home NAS/LAN share, or USB stick):
    1. Reads clearbudget-live-sync.clearbudget (and any *.clearbudget drop files in the folder)
       and merges incoming mobile/partner updates deterministically.
    2. Writes the freshly merged snapshot back to clearbudget-live-sync.clearbudget so
       mobile/other devices immediately get the latest home balances & budgets.
    """
    folder.mkdir(parents=True, exist_ok=True)
    sync_file = folder / FOLDER_SYNC_FILENAME
    merged = local_data
    last_summary: dict[str, Any] | None = None

    # Merge primary sync file plus any drop-in packs from phone/partner
    candidate_files = sorted(folder.glob("*.clearbudget"))
    for cf in candidate_files:
        try:
            raw = json.loads(cf.read_text(encoding="utf-8"))
        except Exception:
            continue
        pack: dict[str, Any] | None = None
        if raw.get("format") == "clearbudget-sync-pack":
            pack = raw
        elif raw.get("format") == "clearbudget-encrypted-v1" and passphrase:
            pack = decrypt_sync_pack(raw, passphrase)
        if pack:
            merged, last_summary = merge_sync_pack(merged, pack)

    merged["settings"]["lastSyncedAt"] = now_ms()
    merged["settings"]["syncFolderPath"] = str(folder)
    merged["settings"]["lastSyncDeviceName"] = f"Folder: {folder.name}"
    if last_summary:
        merged["settings"]["lastSyncSummary"] = (
            f"2-way folder sync (+{last_summary['transactionsAdded']} tx, "
            f"{last_summary['transactionsUpdated']} updated)"
        )
    else:
        merged["settings"]["lastSyncSummary"] = f"Published current snapshot to {folder.name}"

    out_pack = create_sync_pack(merged, include_receipts=include_receipts)
    payload = encrypt_sync_pack(out_pack, passphrase) if passphrase else out_pack
    tmp = sync_file.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, sync_file)
    return merged, last_summary, sync_file


def count_unsynced_changes(data: dict[str, Any]) -> int:
    since = data["settings"].get("lastSyncedAt") or 0
    if not since:
        return sum(1 for t in data["transactions"] if not t.get("deletedAt")) + sum(
            1 for s in data["subscriptions"] if not s.get("deletedAt")
        )
    count = 0
    for t in data["transactions"]:
        if t.get("updatedAt", 0) > since:
            count += 1
    for s in data["subscriptions"]:
        if s.get("updatedAt", 0) > since:
            count += 1
    for r in data.get("receipts", []):
        if r.get("updatedAt", 0) > since:
            count += 1
    for re_item in data.get("recurringExpenses", []):
        if re_item.get("updatedAt", 0) > since:
            count += 1
    return count


# ---------------------------------------------------------------------------
# Auto-Categorization & Natural-Language Quick Entry Parser
# ---------------------------------------------------------------------------


def match_category_by_rules(
    text: str,
    rules: list[dict[str, Any]],
    categories: list[dict[str, Any]],
    fallback_id: str = "cat_other",
) -> str:
    lower = text.lower()
    active_cat_ids = {c["id"] for c in categories if not c.get("deletedAt")}
    active_rules = [
        r for r in rules if not r.get("deletedAt") and str(r.get("pattern", "")).strip()
    ]
    active_rules.sort(key=lambda r: (not bool(r.get("learned")), -len(str(r.get("pattern", "")))))

    for rule in active_rules:
        if str(rule["pattern"]).lower().strip() in lower and rule["categoryId"] in active_cat_ids:
            return rule["categoryId"]

    heuristics = [
        (r"\b(lunch|dinner|breakfast|coffee|latte|pizza|burger|sushi|bar|taco|restaurant)\b", "cat_dining"),
        (r"\b(grocer|supermarket|market|milk|bread|fruit|produce)\b", "cat_groceries"),
        (r"\b(gas|fuel|diesel|taxi|metro|subway|bus|train|toll|uber|lyft|parking)\b", "cat_transport"),
        (r"\b(hotel|flight|airport|trip|vacation|hostel|souvenir)\b", "cat_travel"),
        (r"\b(doctor|dentist|meds|medicine|pharmacy|clinic|hospital)\b", "cat_health"),
        (r"\b(paycheck|salary|bonus|refund|freelance|dividend|income)\b", "cat_income_salary"),
        (r"\b(subscription|monthly|annual|yearly|membership|streaming)\b", "cat_subscriptions"),
    ]
    for pattern, cid in heuristics:
        if re.search(pattern, lower) and cid in active_cat_ids:
            return cid
    return fallback_id


def parse_quick_entry(
    raw_text: str,
    rules: list[dict[str, Any]],
    categories: list[dict[str, Any]],
    active_trip_tag: str = "",
) -> dict[str, Any]:
    trimmed = raw_text.strip()
    if not trimmed:
        return {
            "amount": None,
            "merchant": "",
            "type": "expense",
            "categoryId": "cat_other",
            "date": today_iso(),
            "cadence": None,
            "tripTag": active_trip_tag,
        }

    working = trimmed
    trip_tag = active_trip_tag
    tag_match = re.search(r"#([a-zA-Z0-9_-]+)", working)
    if tag_match:
        trip_tag = tag_match.group(1)
        working = working.replace(tag_match.group(0), " ")

    explicit_plus = bool(re.search(r"(?:^|\s)\+\s*[$€£¥]?\d", working))
    income_kw = bool(
        re.search(r"\b(income|salary|paycheck|received|refund|got paid|bonus|deposit)\b", working, re.I)
    )
    tx_type = "income" if (explicit_plus or income_kw) else "expense"

    # Date extraction
    entry_date = today_iso()
    iso_m = re.search(r"\b(20\d{2}-\d{2}-\d{2})\b", working)
    if iso_m:
        entry_date = iso_m.group(1)
        working = working.replace(iso_m.group(0), " ")
    elif re.search(r"\byesterday\b", working, re.I):
        entry_date = (dt.date.today() - dt.timedelta(days=1)).isoformat()
        working = re.sub(r"\byesterday\b", " ", working, flags=re.I)
    elif re.search(r"\btoday\b", working, re.I):
        working = re.sub(r"\btoday\b", " ", working, flags=re.I)

    # Cadence extraction
    cadence = None
    for regex, cad in [
        (r"\b(weekly|every week|/wk)\b", "weekly"),
        (r"\b(biweekly|every 2 weeks|fortnightly)\b", "biweekly"),
        (r"\b(monthly|every month|/mo|per month)\b", "monthly"),
        (r"\b(quarterly|every 3 months)\b", "quarterly"),
        (r"\b(annual|annually|yearly|every year|/yr|per year)\b", "annual"),
    ]:
        if re.search(regex, working, re.I):
            cadence = cad
            working = re.sub(regex, " ", working, flags=re.I)
            break

    # Amount extraction (supports $14.50, 17,99€, +3200, 1,250.00)
    amount = None
    amt_m = re.search(
        r"([+-]?\s*[$€£¥]?\s*(?:\d{1,3}(?:,\d{3})+|\d+)(?:[.,]\d{1,2})?)(?!\d)\s*[$€£¥]?",
        working,
    )
    if amt_m:
        num_str = re.sub(r"[$€£¥+\-\s]", "", amt_m.group(1))
        if re.match(r"^\d+,\d{1,2}$", num_str):
            num_str = num_str.replace(",", ".")
        else:
            num_str = num_str.replace(",", "")
        try:
            val = float(num_str)
            if val > 0:
                amount = round_money(val)
                working = working.replace(amt_m.group(0), " ", 1)
        except ValueError:
            pass

    cleaned = re.sub(
        r"\b(spent|paid|bought|for|at|on|in|got|from|usd|eur|gbp|dollars|euros)\b",
        " ",
        working,
        flags=re.I,
    )
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    merchant = (
        " ".join(w[0].upper() + w[1:] for w in cleaned.split(" ") if w)
        if cleaned
        else ("Income" if tx_type == "income" else "Quick Expense")
    )

    fallback = "cat_income_other" if tx_type == "income" else "cat_other"
    cat_id = match_category_by_rules(f"{trimmed} {merchant}", rules, categories, fallback)
    if tx_type == "income" and not cat_id.startswith("cat_income"):
        cat_id = "cat_income_salary"

    return {
        "amount": amount,
        "merchant": merchant,
        "type": tx_type,
        "categoryId": cat_id,
        "date": entry_date,
        "cadence": cadence,
        "tripTag": trip_tag,
    }


# ---------------------------------------------------------------------------
# Native Windows Offline Receipt OCR + Receipt Text Parser (0 Bytes Uploaded)
# ---------------------------------------------------------------------------


def parse_receipt_text(raw_text: str) -> dict[str, Any]:
    lines = [ln.strip() for ln in raw_text.splitlines() if ln.strip()]

    merchant = ""
    for line in lines[:6]:
        cleaned = re.sub(r"[^a-zA-Z0-9\s&'.,-]", "", line).strip()
        if (
            len(cleaned) >= 3
            and re.search(r"[a-zA-Z]{2,}", cleaned)
            and not re.match(
                r"^(receipt|invoice|welcome|thank you|tel|phone|fax|store\s*#|date|time|cashier|order)",
                cleaned,
                re.I,
            )
            and not re.match(r"^\d+\s+[a-zA-Z]+\s+(st|ave|rd|blvd|dr|ln|way)\b", cleaned, re.I)
        ):
            merchant = cleaned[:48]
            break

    receipt_date = today_iso()
    full_text = " ".join(lines)
    iso_m = re.search(r"\b(20\d{2})[-/.](\d{1,2})[-/.](\d{1,2})\b", full_text)
    if iso_m:
        receipt_date = f"{iso_m.group(1)}-{int(iso_m.group(2)):02d}-{int(iso_m.group(3)):02d}"
    else:
        us_m = re.search(r"\b(\d{1,2})[-/.](\d{1,2})[-/.](20\d{2}|\d{2})\b", full_text)
        if us_m:
            a, b, y = int(us_m.group(1)), int(us_m.group(2)), int(us_m.group(3))
            if y < 100:
                y += 2000
            month, day = (b, a) if a > 12 else (a, b)
            if 1 <= month <= 12 and 1 <= day <= 31:
                receipt_date = f"{y}-{month:02d}-{day:02d}"

    def extract_nums(ln: str) -> list[float]:
        found: list[float] = []
        for m in re.finditer(r"[$€£¥]?\s*(\d{1,4}(?:[,\s]\d{3})*[.,]\d{2})\b", ln):
            s = m.group(1).replace(" ", "")
            s = s.replace(",", ".") if re.match(r"^\d+,\d{2}$", s) else s.replace(",", "")
            try:
                val = round_money(float(s))
                if 0 < val < 100_000:
                    found.append(val)
            except ValueError:
                pass
        return found

    total: float | None = None
    for line in reversed(lines):
        if re.search(
            r"\b(grand\s*total|total\s*due|amount\s*due|balance\s*due|total|amount\s*paid|visa|mastercard|debit)\b",
            line,
            re.I,
        ) and not re.search(r"\b(sub\s*total|subtotal|tax|vat|tip|change|savings|discount|items?)\b", line, re.I):
            nums = extract_nums(line)
            if nums:
                total = nums[-1]
                break

    if total is None:
        bottom = lines[len(lines) // 3 :]
        all_nums = [n for ln in bottom for n in extract_nums(ln)]
        if all_nums:
            total = max(all_nums)

    return {
        "merchant": merchant or "Scanned Receipt",
        "total": total,
        "date": receipt_date,
        "rawText": raw_text,
    }


_HEIF_REGISTERED = False


def _ensure_heif_registered() -> None:
    """Registers 100% offline HEIC/HEIF image decoding in Pillow via pillow-heif (if installed)."""
    global _HEIF_REGISTERED
    if _HEIF_REGISTERED:
        return
    try:
        import pillow_heif  # type: ignore

        pillow_heif.register_heif_opener()
        _HEIF_REGISTERED = True
    except Exception:
        pass


_ensure_heif_registered()


def preprocess_receipt_image(image_path: Path) -> tuple[str, Path]:
    """
    Enhances receipt image locally using Pillow (supports JPG, PNG, BMP, WEBP, TIFF, HEIC/HEIF):
    - Returns a compact JPEG data URL for the local vault / sync pack
    - Writes a high-contrast upscaled grayscale PNG temp file for native offline OCR
    """
    _ensure_heif_registered()
    with Image.open(image_path) as raw_img:
        img = ImageOps.exif_transpose(raw_img).convert("RGB")

        # 1. Compact thumbnail for local vault
        thumb = img.copy()
        thumb.thumbnail((720, 1280), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        thumb.save(buf, format="JPEG", quality=74, optimize=True)
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        thumb_data_url = f"data:image/jpeg;base64,{b64}"

        # 2. High-contrast grayscale image for crisp OCR
        ocr_img = img.convert("L")
        if ocr_img.width < 1000:
            scale = min(2.0, 1200 / max(ocr_img.width, 1))
            ocr_img = ocr_img.resize(
                (int(ocr_img.width * scale), int(ocr_img.height * scale)),
                Image.Resampling.LANCZOS,
            )
        ocr_img = ImageOps.autocontrast(ocr_img, cutoff=2)
        ocr_img = ImageEnhance.Contrast(ocr_img).enhance(1.5).convert("RGB")

        fd, tmp_name = tempfile.mkstemp(prefix="clearbudget_ocr_", suffix=".png")
        os.close(fd)
        ocr_path = Path(tmp_name)
        ocr_img.save(ocr_path, format="PNG")
        return thumb_data_url, ocr_path


def run_native_windows_ocr(image_path: Path) -> str:
    """
    Runs 100% offline OCR via Windows 10/11's native WinRT `Windows.Media.Ocr.OcrEngine`.
    Zero internet, zero external servers, works with Windows Firewall outbound blocked.
    """
    escaped = str(image_path.resolve()).replace("'", "''")
    ps_script = f"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {{
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
}})[0]
function Await-WinRT($WinRtTask, $ResultType) {{
    $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
    $netTask = $asTask.Invoke($null, @($WinRtTask))
    $netTask.GetAwaiter().GetResult()
}}
[Windows.Storage.Streams.IRandomAccessStream, Windows.Storage.Streams, ContentType=WindowsRuntime] | Out-Null
[Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime] | Out-Null
[Windows.Graphics.Imaging.SoftwareBitmap, Windows.Graphics.Imaging, ContentType=WindowsRuntime] | Out-Null
[Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime] | Out-Null
[Windows.Media.Ocr.OcrResult, Windows.Foundation, ContentType=WindowsRuntime] | Out-Null

$fs = [System.IO.File]::OpenRead('{escaped}')
$stream = [System.IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream($fs)
$decoder = Await-WinRT ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bitmap = Await-WinRT ($decoder.GetSoftwareBitmapAsync([Windows.Graphics.Imaging.BitmapPixelFormat]::Bgra8, [Windows.Graphics.Imaging.BitmapAlphaMode]::Premultiplied)) ([Windows.Graphics.Imaging.SoftwareBitmap])
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
if (-not $engine) {{ throw 'Windows offline OCR language pack not available.' }}
$res = Await-WinRT ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
$bitmap.Dispose()
$stream.Dispose()
$fs.Dispose()
$lines = $res.Lines | ForEach-Object {{ $_.Text }}
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Write-Output ($lines -join "`n")
"""
    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        creationflags=creation_flags,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or "Windows native OCR failed.")
    return proc.stdout.strip()


def scan_receipt_offline(image_path: Path) -> dict[str, Any]:
    thumb_data_url, ocr_tmp = preprocess_receipt_image(image_path)
    try:
        raw_text = run_native_windows_ocr(ocr_tmp)
    finally:
        try:
            ocr_tmp.unlink(missing_ok=True)
        except Exception:
            pass

    parsed = parse_receipt_text(raw_text)
    parsed["thumbnailDataUrl"] = thumb_data_url
    return parsed


# ---------------------------------------------------------------------------
# Local Bank CSV / OFX / QFX Importer (Zero Bank Logins!)
# ---------------------------------------------------------------------------


def compute_import_hash(date_str: str, merchant: str, amount: float, tx_type: str) -> str:
    norm = re.sub(r"[^a-z0-9]", "", merchant.lower())[:32]
    return f"{date_str}|{tx_type}|{round_money(amount):.2f}|{norm}"


def _normalize_date(raw: str) -> str | None:
    s = raw.strip().strip("\"'")
    if not s:
        return None
    m = re.match(r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", s)
    if m:
        return f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    m = re.match(r"^(\d{4})(\d{2})(\d{2})", s)
    if m:
        return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
    m = re.match(r"^(\d{1,2})[-/.](\d{1,2})[-/.](\d{2,4})", s)
    if m:
        a, b, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if y < 100:
            y += 2000
        month, day = (b, a) if (a > 12 and b <= 12) else (a, b)
        if 1 <= month <= 12 and 1 <= day <= 31:
            return f"{y}-{month:02d}-{day:02d}"
    return None


def _parse_amount(raw: str) -> float | None:
    s = raw.strip().strip("\"'").lstrip("'’`").strip()
    if not s:
        return None
    neg_paren = s.startswith("(") and s.endswith(")")
    s = re.sub(r"[()$€£¥'’`\s]", "", s)
    if re.match(r"^-?\d{1,3}(\.\d{3})*,\d{1,2}$", s):
        s = s.replace(".", "").replace(",", ".")
    elif re.match(r"^-?\d+,\d{1,2}$", s):
        s = s.replace(",", ".")
    else:
        s = s.replace(",", "")
    try:
        val = float(s)
        return -abs(val) if neg_paren else val
    except ValueError:
        return None


def _detect_currency_from_raw(raw_amt: str, raw_cur: str = "") -> str:
    """Detects 'USD' or 'EUR' from an explicit Currency cell or a $/€ symbol in the Amount string."""
    c = str(raw_cur or "").strip().upper()
    if c in ("USD", "$", "US$"):
        return "USD"
    if c in ("EUR", "€", "EURO", "EUROS"):
        return "EUR"
    a = str(raw_amt or "")
    if "€" in a:
        return "EUR"
    if "$" in a:
        return "USD"
    return ""


def _resolve_csv_income_kind(code_raw: str, name_raw: str) -> tuple[str, str] | None:
    """
    Maps 1000-series Income Category Codes (1010-1090) or income category names
    to (categoryId, incomeKind) so imported CSV income lands on the exact Budget Sheet row.
    """
    code_clean = re.sub(r"[^0-9]", "", str(code_raw or "").strip())
    name_clean = str(name_raw or "").strip().lower()
    by_code: dict[str, tuple[str, str]] = {
        "1010": ("cat_income_salary", "Pay / Salary"),
        "1020": ("cat_income_other", "Social Security / Pension"),
        "1030": ("cat_income_other", "Interest / Dividends"),
        "1040": ("cat_income_other", "Rent Received"),
        "1050": ("cat_income_stock_brokerage", "Stock Sales (Brokerage)"),
        "1060": ("cat_income_stock_ira", "Stock Sales (IRA)"),
        "1070": ("cat_income_other", "Refunds"),
        "1080": ("cat_income_other", "Item Sold"),
        "1090": ("cat_income_other", "Other Income"),
    }
    if code_clean in by_code:
        return by_code[code_clean]
    if name_clean:
        if "stock sale" in name_clean and "ira" in name_clean:
            return ("cat_income_stock_ira", "Stock Sales (IRA)")
        if "stock sale" in name_clean:
            return ("cat_income_stock_brokerage", "Stock Sales (Brokerage)")
        if "dividend" in name_clean or "interest" in name_clean:
            return ("cat_income_other", "Interest / Dividends")
        if "refund" in name_clean:
            return ("cat_income_other", "Refunds")
        if "social security" in name_clean or "pension" in name_clean:
            return ("cat_income_other", "Social Security / Pension")
        if "rent" in name_clean and "mortgage" not in name_clean:
            return ("cat_income_other", "Rent Received")
        if name_clean in ("pay", "salary", "pay / salary", "salary & paycheck"):
            return ("cat_income_salary", "Pay / Salary")
    return None


def _resolve_csv_category(
    code_raw: str,
    name_raw: str,
    categories: list[dict[str, Any]],
    code_to_cat_id: dict[str, str],
    tx_type: str,
) -> str | None:
    """Resolves a CSV Category Code and/or Category Name column to an active ClearBudget categoryId."""
    active_cats = [c for c in categories if not c.get("deletedAt")]
    if tx_type == "income":
        # Refunds / credits on debit statements can keep expense category if explicitly coded,
        # or resolve to an income category if matched by 1000-series code.
        pass

    # 1. Try exact 4-digit code lookup (e.g. "3130", "3750", "2010")
    code_clean = re.sub(r"[^0-9]", "", str(code_raw or "").strip())
    name_clean = str(name_raw or "").strip().lower()

    # Cross-check by Category Name first if BOTH code and name are present and name is an exact/alias match
    # (prevents mismatch if e.g. Misc is 3210 in default vault vs 3240 in a customized vault).
    name_aliases: dict[str, tuple[str, ...]] = {
        "grocery": ("groceries", "grocery"),
        "groceries": ("groceries", "grocery"),
        "meals/restaurant": ("restaurants/meals", "dining", "meals"),
        "restaurants/meals": ("restaurants/meals", "dining", "meals"),
        "medications": ("medications / prescriptions", "medications", "pharmacy"),
        "veh maint": ("vehicle general repairs", "vehicle maint", "auto repair"),
        "gas": ("fuel", "gas"),
        "fuel": ("fuel", "gas"),
        "vehicle insurance": ("vehicle(s) insurance", "vehicle insurance"),
        "tools": ("tools/equipment", "tools and equipment", "tools", "home supplies"),
        "tools/equipment": ("tools/equipment", "tools and equipment", "tools", "home supplies"),
        "mortgage/rent": ("mortgage/rent", "rent", "mortgage"),
        "fees": ("fees",),
        "misc": ("misc", "other"),
    }

    def match_by_name(n_low: str) -> str | None:
        if not n_low:
            return None
        # Exact case-insensitive match
        for c in active_cats:
            if str(c.get("name") or "").strip().lower() == n_low:
                return c["id"]
        # Alias match
        targets = name_aliases.get(n_low, ())
        for t in targets:
            for c in active_cats:
                cn = str(c.get("name") or "").strip().lower()
                if cn == t or t in cn:
                    return c["id"]
        # Substring fallback
        for c in active_cats:
            cn = str(c.get("name") or "").strip().lower()
            if n_low in cn or cn in n_low:
                return c["id"]
        return None

    if code_clean and code_clean in code_to_cat_id:
        cid_by_code = code_to_cat_id[code_clean]
        if name_clean:
            cid_by_name = match_by_name(name_clean)
            if cid_by_name and cid_by_name != cid_by_code:
                # If the user's vault has a different code order (e.g. Misc = 3210 vs 3240),
                # trust the explicit category name match when they disagree!
                return cid_by_name
        return cid_by_code

    if name_clean:
        cid_by_name = match_by_name(name_clean)
        if cid_by_name:
            return cid_by_name
    return None


def _merchant_tokens(name: str) -> set[str]:
    cleaned = re.sub(r"[^a-z0-9\s]", " ", str(name or "").lower())
    stop = {"inc", "llc", "corp", "co", "the", "store", "pos", "debit", "purchase", "check", "payment"}
    return {w for w in cleaned.split() if len(w) >= 3 and w not in stop}


def _match_interim_expense(
    row: dict[str, Any],
    interim_pool: list[dict[str, Any]],
    claimed_ids: set[str],
    is_credit_card: bool,
    target_card_id: str,
    target_bank_id: str,
) -> dict[str, Any] | None:
    """
    Correlates a downloaded Bank or Credit Card statement row against an unverified
    Interim Expense (matching amount within 1 cent, date within ±7 days, and compatible
    payment instrument / account). Returns the best matching interim tx or None.
    """
    if row.get("type") != "expense":
        return None
    row_amt = round_money(float(row.get("amount", 0.0)))
    try:
        row_dt = dt.date.fromisoformat(str(row.get("date", "")))
    except ValueError:
        return None
    row_tokens = _merchant_tokens(str(row.get("merchant", "")))

    best_tx: dict[str, Any] | None = None
    best_score = -1
    for tx in interim_pool:
        tid = tx["id"]
        if tid in claimed_ids or tx.get("deletedAt"):
            continue
        if tx.get("type") != "expense":
            continue
        if abs(round_money(float(tx.get("amount", 0.0))) - row_amt) > 0.01:
            continue
        try:
            tx_dt = dt.date.fromisoformat(str(tx.get("date", "")))
        except ValueError:
            continue
        day_diff = abs((row_dt - tx_dt).days)
        if day_diff > 7:
            continue

        pm = str(tx.get("paymentMethod", "")).lower()
        tx_cc = str(tx.get("creditCardId") or "")
        tx_bk = str(tx.get("bankId") or "")

        # Instrument & account compatibility checks:
        # Physical cash never clears on a bank or credit card statement
        if pm == "cash":
            continue
        if is_credit_card:
            # Debit cards, checks, ACH & wire transfers draw from bank/brokerage accounts — never CC statements
            if pm in ("check", "debit", "ach", "wire"):
                continue
            if tx_bk and not tx_cc:
                continue
            if target_card_id and tx_cc and tx_cc != target_card_id:
                continue
        else:
            # Credit card charges never clear directly on a bank/debit/brokerage statement
            if pm == "credit" or tx_cc:
                continue
            if target_bank_id and tx_bk and tx_bk != target_bank_id:
                continue

        # Score: closer date + account match + merchant word overlap
        score = (10 - day_diff) * 5
        if is_credit_card and target_card_id and tx_cc == target_card_id:
            score += 40
        if not is_credit_card and target_bank_id and tx_bk == target_bank_id:
            score += 40
        tx_tokens = _merchant_tokens(str(tx.get("merchant", "")))
        overlap = len(row_tokens & tx_tokens)
        score += overlap * 30
        # Check number match in statement description (e.g. "CHECK 1042")
        chk_num = str(tx.get("checkNumber", "")).strip()
        if chk_num and chk_num in str(row.get("merchant", "")):
            score += 60

        if score > best_score:
            best_score = score
            best_tx = tx

    return best_tx


def inspect_csv_headers(file_path: Path) -> dict[str, Any]:
    """
    Reads a CSV statement's header row and first 3 sample rows, auto-detecting
    column indices and flagging whether manual column mapping is needed.
    """
    content = file_path.read_text(encoding="utf-8-sig", errors="replace")
    lines = [ln for ln in content.splitlines() if ln.strip()]
    if not lines:
        return {"headers": [], "sampleRows": [], "detected": {}, "needsMapping": True, "delimiter": ","}
    first = lines[0]
    delimiter = ";" if first.count(";") > first.count(",") else ("\t" if first.count("\t") > first.count(",") else ",")
    reader = list(csv.reader(lines[:6], delimiter=delimiter))
    raw_headers = [h.strip() for h in reader[0]]
    headers_low = [h.lower() for h in raw_headers]

    def find_col(patterns: list[str]) -> int:
        for idx, h in enumerate(headers_low):
            if any(re.search(p, h) for p in patterns):
                return idx
        return -1

    detected = {
        "date": find_col([r"date", r"posted", r"time", r"fecha"]),
        "desc": find_col([r"desc", r"merchant", r"payee", r"name", r"memo", r"concepto"]),
        "amount": find_col([r"^amount$", r"amt", r"importe", r"value", r"total"]),
        "debit": find_col([r"debit", r"withdrawal", r"outflow", r"cargo", r"expense"]),
        "credit": find_col([r"credit", r"deposit", r"inflow", r"abono", r"income"]),
        "type": find_col([r"^type$", r"dr/cr", r"direction"]),
        "cat_code": find_col([r"category\s*code", r"cat\s*code", r"acct\s*code", r"account\s*code", r"^code$"]),
        "cat_name": find_col([r"^category$", r"^cat$", r"category\s*name"]),
        "action": find_col([r"^action$"]),
        "currency": find_col([r"^currency$", r"^curr$", r"^cur$"]),
    }
    has_amt = (detected["amount"] != -1) or (detected["debit"] != -1) or (detected["credit"] != -1)
    needs_mapping = (detected["date"] == -1) or (detected["desc"] == -1) or (not has_amt)
    return {
        "headers": raw_headers,
        "sampleRows": reader[1:4],
        "detected": detected,
        "needsMapping": needs_mapping,
        "delimiter": delimiter,
    }


def parse_bank_statement_file(
    file_path: Path,
    rules: list[dict[str, Any]],
    categories: list[dict[str, Any]],
    existing_txs: list[dict[str, Any]],
    is_credit_card: bool = False,
    target_card_id: str = "",
    target_bank_id: str = "",
    column_map: dict[str, int] | None = None,
) -> list[dict[str, Any]]:
    content = file_path.read_text(encoding="utf-8-sig", errors="replace")
    existing_hashes: set[str] = set()
    hash_to_tx: dict[str, dict[str, Any]] = {}
    loose_to_tx: dict[tuple[str, str, float], dict[str, Any]] = {}
    interim_pool: list[dict[str, Any]] = []
    for tx in existing_txs:
        if tx.get("deletedAt"):
            continue
        if tx.get("verificationStatus") == "interim":
            interim_pool.append(tx)
            continue
        tx_cc = str(tx.get("creditCardId") or "")
        tx_bk = str(tx.get("bankId") or "")
        # When importing into a specific Credit Card, do NOT collide with charges
        # that belong to a DIFFERENT Credit Card (e.g. two cards with the same merchant/amount).
        if target_card_id and tx_cc and tx_cc != target_card_id:
            continue
        # Similarly, when importing into a specific Bank, do NOT collide with a DIFFERENT Bank.
        if target_bank_id and tx_bk and tx_bk != target_bank_id and not tx_cc:
            continue
        if tx.get("importHash"):
            existing_hashes.add(tx["importHash"])
            hash_to_tx.setdefault(tx["importHash"], tx)
        h = compute_import_hash(tx["date"], tx["merchant"], tx["amount"], tx["type"])
        existing_hashes.add(h)
        hash_to_tx.setdefault(h, tx)
        loose_key = (str(tx.get("date", "")), re.sub(r"\s+", " ", str(tx.get("merchant", "")).lower()).strip(), round_money(float(tx.get("amount", 0.0))))
        loose_to_tx.setdefault(loose_key, tx)

    lower_name = file_path.name.lower()
    if lower_name.endswith((".ofx", ".qfx")) or re.search(r"<STMTTRN>", content, re.I):
        rows = _parse_ofx(content, rules, categories, existing_hashes)
    else:
        rows = _parse_csv(content, rules, categories, existing_hashes, column_map=column_map)

    # Credit card CSVs (Amex, Discover, Citi, Capital One, etc.) often export
    # purchases/charges as POSITIVE numbers and payments/refunds as NEGATIVE numbers
    # (the exact opposite of checking bank statements). Auto-detect & normalize!
    if is_credit_card and rows:
        pos_count = sum(1 for r in rows if r["type"] == "income")
        neg_count = sum(1 for r in rows if r["type"] == "expense")
        pay_words = ("payment", "autopay", "thank you", "pymt", "credit -", "refund")
        neg_payments = sum(
            1 for r in rows if r["type"] == "expense" and any(w in r["merchant"].lower() for w in pay_words)
        )
        pos_payments = sum(
            1 for r in rows if r["type"] == "income" and any(w in r["merchant"].lower() for w in pay_words)
        )
        should_flip = (neg_payments > pos_payments) or (pos_count > neg_count and pos_payments == 0)
        if should_flip:
            for r in rows:
                r["type"] = "expense" if r["type"] == "income" else "income"
                r["categoryId"] = match_category_by_rules(
                    r["merchant"],
                    rules,
                    categories,
                    "cat_income_other" if r["type"] == "income" else "cat_other",
                )
                r["importHash"] = compute_import_hash(r["date"], r["merchant"], r["amount"], r["type"])

    # Attach exact or loose matching existing transaction info so UI can relink unassigned imports
    # AND correlate non-duplicate statement rows against unverified Interim Expenses!
    claimed_interim: set[str] = set()
    for r in rows:
        matched = hash_to_tx.get(r["importHash"])
        if matched is None:
            lkey = (str(r["date"]), re.sub(r"\s+", " ", str(r["merchant"]).lower()).strip(), round_money(float(r["amount"])))
            matched = loose_to_tx.get(lkey)
        r["isDuplicate"] = matched is not None
        r["matchedTxId"] = matched["id"] if matched else None
        r["matchedCardId"] = (matched.get("creditCardId") or "") if matched else ""
        r["matchedBankId"] = (matched.get("bankId") or "") if matched else ""
        r["correlatesInterimTxId"] = None
        r["correlatesInterimMerchant"] = ""
        if not r["isDuplicate"] and interim_pool:
            im = _match_interim_expense(
                r,
                interim_pool,
                claimed_interim,
                is_credit_card=is_credit_card,
                target_card_id=target_card_id,
                target_bank_id=target_bank_id,
            )
            if im is not None:
                claimed_interim.add(im["id"])
                r["correlatesInterimTxId"] = im["id"]
                r["correlatesInterimMerchant"] = str(im.get("merchant", ""))
    return rows


def _parse_ofx(
    content: str,
    rules: list[dict[str, Any]],
    categories: list[dict[str, Any]],
    existing_hashes: set[str],
) -> list[dict[str, Any]]:
    blocks = re.split(r"<STMTTRN>", content, flags=re.I)[1:]
    rows: list[dict[str, Any]] = []
    for block in blocks:
        def get_tag(tag: str) -> str:
            m = re.search(rf"<{tag}>([^<\r\n]+)", block, re.I)
            return m.group(1).strip() if m else ""

        d_str = _normalize_date(get_tag("DTPOSTED"))
        amt = _parse_amount(get_tag("TRNAMT"))
        name = get_tag("NAME") or get_tag("MEMO") or "Bank Transaction"
        if not d_str or amt is None or amt == 0:
            continue
        tx_type = "income" if amt > 0 else "expense"
        abs_amt = round_money(abs(amt))
        ihash = compute_import_hash(d_str, name, abs_amt, tx_type)
        cat_id = match_category_by_rules(
            name, rules, categories, "cat_income_other" if tx_type == "income" else "cat_other"
        )
        rows.append(
            {
                "date": d_str,
                "merchant": name,
                "amount": abs_amt,
                "type": tx_type,
                "categoryId": cat_id,
                "importHash": ihash,
                "isDuplicate": ihash in existing_hashes,
            }
        )
    return rows


def _parse_csv(
    content: str,
    rules: list[dict[str, Any]],
    categories: list[dict[str, Any]],
    existing_hashes: set[str],
    column_map: dict[str, int] | None = None,
) -> list[dict[str, Any]]:
    lines = [ln for ln in content.splitlines() if ln.strip()]
    if len(lines) < 2:
        return []
    first = lines[0]
    delimiter = ";" if first.count(";") > first.count(",") else ("\t" if first.count("\t") > first.count(",") else ",")
    reader = list(csv.reader(lines, delimiter=delimiter))
    headers = [h.strip().lower() for h in reader[0]]

    def find_col(patterns: list[str]) -> int:
        for idx, h in enumerate(headers):
            if any(re.search(p, h) for p in patterns):
                return idx
        return -1

    if column_map is not None:
        date_col = int(column_map.get("date", -1))
        desc_col = int(column_map.get("desc", -1))
        amt_col = int(column_map.get("amount", -1))
        debit_col = int(column_map.get("debit", -1))
        credit_col = int(column_map.get("credit", -1))
        type_col = int(column_map.get("type", -1))
        cat_code_col = int(column_map.get("cat_code", -1))
        cat_name_col = int(column_map.get("cat_name", -1))
        action_col = int(column_map.get("action", -1))
        cur_col = int(column_map.get("currency", -1))
        start_idx = int(column_map.get("start_row", 1))
    else:
        date_col = find_col([r"date", r"posted", r"time", r"fecha"])
        desc_col = find_col([r"desc", r"merchant", r"payee", r"name", r"memo", r"concepto"])
        amt_col = find_col([r"^amount$", r"amt", r"importe", r"value", r"total"])
        debit_col = find_col([r"debit", r"withdrawal", r"outflow", r"cargo", r"expense"])
        credit_col = find_col([r"credit", r"deposit", r"inflow", r"abono", r"income"])
        type_col = find_col([r"^type$", r"dr/cr", r"direction"])
        cat_code_col = find_col([r"category\s*code", r"cat\s*code", r"acct\s*code", r"account\s*code", r"^code$"])
        cat_name_col = find_col([r"^category$", r"^cat$", r"category\s*name"])
        action_col = find_col([r"^action$"])
        cur_col = find_col([r"^currency$", r"^curr$", r"^cur$"])

        has_header = any(c != -1 for c in (date_col, desc_col, amt_col, debit_col))
        start_idx = 1 if has_header else 0
        if date_col == -1:
            date_col = 0
        if desc_col == -1:
            desc_col = 1
        if amt_col == -1 and debit_col == -1 and credit_col == -1:
            amt_col = 2

    # Build reverse map {account_code: category_id} for CSV Category Code imports
    cat_codes_by_id = get_category_account_codes({"categories": categories})
    code_to_cat_id: dict[str, str] = {code: cid for cid, code in cat_codes_by_id.items()}

    rows: list[dict[str, Any]] = []
    for cols in reader[start_idx:]:
        if len(cols) < 2:
            continue
        d_str = _normalize_date(cols[date_col] if date_col < len(cols) else "")
        if not d_str:
            continue
        merchant = re.sub(r"\s+", " ", cols[desc_col]).strip() if desc_col < len(cols) else "Bank Entry"
        merchant = merchant or "Bank Entry"

        raw_amt_str = ""
        signed: float | None = None
        if amt_col != -1 and amt_col < len(cols) and cols[amt_col].strip():
            raw_amt_str = cols[amt_col]
            signed = _parse_amount(raw_amt_str)
            if signed is not None and type_col != -1 and type_col < len(cols):
                tval = cols[type_col].lower()
                if "debit" in tval or tval == "dr" or "expense" in tval:
                    signed = -abs(signed)
                elif "credit" in tval or tval == "cr" or "income" in tval:
                    signed = abs(signed)
        else:
            deb_raw = cols[debit_col] if (debit_col != -1 and debit_col < len(cols)) else ""
            cred_raw = cols[credit_col] if (credit_col != -1 and credit_col < len(cols)) else ""
            deb = _parse_amount(deb_raw) if deb_raw else None
            cred = _parse_amount(cred_raw) if cred_raw else None
            if deb is not None and deb != 0:
                raw_amt_str = deb_raw
                signed = -abs(deb)
            elif cred is not None and cred != 0:
                raw_amt_str = cred_raw
                signed = abs(cred)

        if signed is None or signed == 0:
            continue
        tx_type = "income" if signed > 0 else "expense"
        abs_amt = round_money(abs(signed))

        action_val = str(cols[action_col]).strip().lower() if (action_col != -1 and action_col < len(cols)) else ""
        code_val = cols[cat_code_col] if (cat_code_col != -1 and cat_code_col < len(cols)) else ""
        cat_name_val = cols[cat_name_col] if (cat_name_col != -1 and cat_name_col < len(cols)) else ""
        inc_resolved = _resolve_csv_income_kind(code_val, cat_name_val) if tx_type == "income" else None
        if inc_resolved is not None:
            cat_id, inc_kind = inc_resolved
            has_explicit_cat = True
        else:
            inc_kind = ""
            resolved_cat = _resolve_csv_category(code_val, cat_name_val, categories, code_to_cat_id, tx_type)
            has_explicit_cat = bool(resolved_cat)
            # If this is a positive merchant Return / Refund / Visa Credit / Adjustment tagged with an
            # expense category (e.g. 3940 Tires, 3750 Tools, 3130 Groceries), treat it as `expense_refund`
            # so it shows right inside that category's drill-down AND subtracts from the category total!
            is_merchant_return = (
                tx_type == "income"
                and resolved_cat is not None
                and any(k in action_val for k in ("return", "refund", "visa credit", "adjustment"))
            )
            if is_merchant_return:
                tx_type = "expense_refund"
            cat_id = resolved_cat or match_category_by_rules(
                merchant, rules, categories, "cat_income_other" if tx_type == "income" else "cat_other"
            )

        ihash = compute_import_hash(d_str, merchant, abs_amt, "income" if tx_type == "expense_refund" else tx_type)
        pm = "debit" if ("visa purchase" in action_val or "visa credit" in action_val or "debit" in action_val) else ""
        cur_val = cols[cur_col] if (cur_col != -1 and cur_col < len(cols)) else ""
        detected_cur = _detect_currency_from_raw(raw_amt_str, cur_val)

        row_dict: dict[str, Any] = {
            "date": d_str,
            "merchant": merchant,
            "amount": abs_amt,
            "type": tx_type,
            "categoryId": cat_id,
            "hasExplicitCategory": has_explicit_cat,
            "importHash": ihash,
            "isDuplicate": ihash in existing_hashes,
        }
        if inc_kind:
            row_dict["incomeKind"] = inc_kind
        if detected_cur:
            row_dict["currency"] = detected_cur
        if pm:
            row_dict["paymentMethod"] = pm
        rows.append(row_dict)
    return rows


# ---------------------------------------------------------------------------
# Cash-Flow, Safe-to-Spend, Subscriptions, Price Hikes & Household Splits
# ---------------------------------------------------------------------------


def to_monthly_equivalent(amount: float, cadence: str) -> float:
    return round_money(
        {
            "weekly": amount * 52 / 12,
            "biweekly": amount * 26 / 12,
            "semimonthly": amount * 2,
            "monthly": amount,
            "quarterly": amount / 3,
            "semiannual": amount / 6,
            "annual": amount / 12,
        }.get(cadence, amount)
    )


def to_annual_equivalent(amount: float, cadence: str) -> float:
    return round_money(
        {
            "weekly": amount * 52,
            "biweekly": amount * 26,
            "semimonthly": amount * 24,
            "monthly": amount * 12,
            "quarterly": amount * 4,
            "semiannual": amount * 2,
            "annual": amount,
        }.get(cadence, amount * 12)
    )


def add_days_iso(iso_date: str, days: int) -> str:
    return (dt.date.fromisoformat(iso_date) + dt.timedelta(days=days)).isoformat()


def advance_by_cadence(iso_date: str, cadence: str) -> str:
    d = dt.date.fromisoformat(iso_date)
    if cadence == "weekly":
        return (d + dt.timedelta(days=7)).isoformat()
    if cadence == "biweekly":
        return (d + dt.timedelta(days=14)).isoformat()
    if cadence == "semimonthly":
        if d.day < 15:
            return dt.date(d.year, d.month, min(d.day + 15, 28)).isoformat()
        m = d.month + 1
        y = d.year + (1 if m > 12 else 0)
        m = 1 if m > 12 else m
        return dt.date(y, m, max(1, d.day - 15)).isoformat()
    if cadence == "monthly":
        m = d.month + 1
        y = d.year + (1 if m > 12 else 0)
        m = 1 if m > 12 else m
        day = min(d.day, 28)
        return dt.date(y, m, day).isoformat()
    if cadence == "quarterly":
        m = d.month + 3
        y = d.year + (m - 1) // 12
        m = ((m - 1) % 12) + 1
        day = min(d.day, 28)
        return dt.date(y, m, day).isoformat()
    if cadence == "semiannual":
        m = d.month + 6
        y = d.year + (m - 1) // 12
        m = ((m - 1) % 12) + 1
        day = min(d.day, 28)
        return dt.date(y, m, day).isoformat()
    if cadence == "annual":
        day = min(d.day, 28) if d.month == 2 else d.day
        return dt.date(d.year + 1, d.month, day).isoformat()
    return add_days_iso(iso_date, 30)


def days_between_iso(from_iso: str, to_iso: str) -> int:
    return (dt.date.fromisoformat(to_iso) - dt.date.fromisoformat(from_iso)).days


def get_upcoming_bills(
    subscriptions: list[dict[str, Any]], horizon_days: int = 30, from_iso: str | None = None
) -> list[dict[str, Any]]:
    start = from_iso or today_iso()
    end = add_days_iso(start, horizon_days)
    out: list[dict[str, Any]] = []
    for sub in subscriptions:
        if sub.get("deletedAt") or sub.get("status") in ("cancelled", "paused"):
            continue
        cursor = sub["nextDueDate"]
        guard = 0
        while cursor < start and guard < 24:
            cursor = advance_by_cadence(cursor, sub["cadence"])
            guard += 1
        guard = 0
        while cursor <= end and guard < 12:
            out.append(
                {
                    "subscription": sub,
                    "dueDate": cursor,
                    "daysUntil": days_between_iso(start, cursor),
                }
            )
            cursor = advance_by_cadence(cursor, sub["cadence"])
            guard += 1
    out.sort(key=lambda x: x["dueDate"])
    return out


def get_upcoming_expenses(
    data: dict[str, Any], horizon_days: int = 35, from_iso: str | None = None
) -> list[dict[str, Any]]:
    """
    Combines upcoming Fixed Cost categories (with dueDay 1–31), active scheduled
    subscriptions/bills, and upcoming Credit Card closing dates into one clean
    chronological list for Overview.
    """
    start = dt.date.fromisoformat(from_iso or today_iso())
    end = start + dt.timedelta(days=horizon_days)
    items: list[dict[str, Any]] = []

    # 1. Fixed Cost categories (supports dueDay 1-31 OR explicit nextDueDate + frequency)
    for cat in data.get("categories", []):
        if cat.get("deletedAt") or not cat.get("isFixedCost"):
            continue
        amt = round_money(float(cat.get("monthlyBudget", 0.0)))
        if amt <= 0:
            continue
        freq = str(cat.get("frequency") or "monthly")
        freq_lbl = FIXED_FREQUENCY_LABEL.get(freq, "Monthly")
        raw_next = str(cat.get("nextDueDate") or "").strip()
        due_day = int(cat.get("dueDay") or 0)

        if raw_next:
            try:
                cursor = dt.date.fromisoformat(raw_next).isoformat()
            except ValueError:
                cursor = ""
            if cursor:
                guard = 0
                while cursor < start.isoformat() and guard < 120:
                    cursor = advance_by_cadence(cursor, freq)
                    guard += 1
                guard = 0
                while cursor <= end.isoformat() and guard < 12:
                    c_dt = dt.date.fromisoformat(cursor)
                    items.append(
                        {
                            "dueDate": cursor,
                            "daysUntil": (c_dt - start).days,
                            "name": str(cat.get("name", "Fixed Expense")),
                            "kind": f"Fixed ({freq_lbl})",
                            "amount": amt,
                            "currency": str(cat.get("currency") or "USD").strip().upper(),
                        }
                    )
                    cursor = advance_by_cadence(cursor, freq)
                    guard += 1
                continue

        if due_day < 1 or due_day > 31:
            continue
        # Anchor on due_day in current month and advance cleanly by frequency
        nxt_m = start.month + 1 if start.month < 12 else 1
        nxt_y = start.year if start.month < 12 else start.year + 1
        last_dom = (dt.date(nxt_y, nxt_m, 1) - dt.timedelta(days=1)).day
        cursor = dt.date(start.year, start.month, min(due_day, last_dom)).isoformat()
        guard = 0
        while cursor < start.isoformat() and guard < 48:
            cursor = advance_by_cadence(cursor, freq)
            guard += 1
        guard = 0
        while cursor <= end.isoformat() and guard < 12:
            c_dt = dt.date.fromisoformat(cursor)
            items.append(
                {
                    "dueDate": cursor,
                    "daysUntil": (c_dt - start).days,
                    "name": str(cat.get("name", "Fixed Expense")),
                    "kind": f"Fixed ({freq_lbl})",
                    "amount": amt,
                    "currency": str(cat.get("currency") or "USD").strip().upper(),
                }
            )
            cursor = advance_by_cadence(cursor, freq)
            guard += 1

    # 2. Scheduled subscriptions / bills
    for u in get_upcoming_bills(data.get("subscriptions", []), horizon_days, start.isoformat()):
        sub = u["subscription"]
        items.append(
            {
                "dueDate": u["dueDate"],
                "daysUntil": u["daysUntil"],
                "name": str(sub.get("name", "Scheduled Bill")),
                "kind": "Bill" if sub.get("kind") == "bill" else "Subscription",
                "amount": round_money(float(sub.get("amount", 0.0))),
                "currency": str(sub.get("currency") or "USD").strip().upper(),
            }
        )

    # 2b. Auto-Monthly Regular Expenses (e.g. Medicare / Health Insurance — stays under Regular Expenses)
    posted_rec_months = {
        (str(t.get("recurringExpenseId") or ""), str(t.get("recurringMonth") or str(t.get("date", ""))[:7]))
        for t in data.get("transactions", [])
        if not t.get("deletedAt") and t.get("recurringExpenseId")
    }
    for rec in data.get("recurringExpenses", []):
        if rec.get("deletedAt") or not rec.get("active", True) or rec.get("isFixedCategory"):
            continue
        amt = round_money(float(rec.get("amount", 0.0)))
        if amt <= 0:
            continue
        dom = max(1, min(31, int(rec.get("dayOfMonth") or 1)))
        raw_start = str(rec.get("startDate") or "").strip()
        try:
            rec_start = dt.date.fromisoformat(raw_start) if raw_start else start
        except ValueError:
            rec_start = start
        y, m = start.year, start.month
        for _ in range(3):
            occ = _clamp_month_date(y, m, dom)
            occ_mk = f"{y:04d}-{m:02d}"
            if occ >= rec_start and start <= occ <= end and (rec["id"], occ_mk) not in posted_rec_months:
                items.append(
                    {
                        "dueDate": occ.isoformat(),
                        "daysUntil": (occ - start).days,
                        "name": str(rec.get("merchant", "Recurring Expense")),
                        "kind": "Auto-Monthly (Regular)",
                        "amount": amt,
                        "currency": str(rec.get("currency") or "USD").strip().upper(),
                    }
                )
            m += 1
            if m > 12:
                m, y = 1, y + 1

    # 3. Credit Card statement closing dates
    cc_sum = compute_credit_card_summary(data, ref_date=start.isoformat())
    for row in cc_sum["rows"]:
        c_end = dt.date.fromisoformat(row["cycleEnd"])
        if start <= c_end <= end:
            items.append(
                {
                    "dueDate": row["cycleEnd"],
                    "daysUntil": (c_end - start).days,
                    "name": f"{row['label']} (Statement Closes)",
                    "kind": "CC Closing",
                    "amount": row["currentBalance"],
                }
            )

    items.sort(key=lambda x: (x["dueDate"], str(x["name"]).lower()))
    return items


def _clamp_month_date(year: int, month: int, day: int) -> dt.date:
    nxt_m = month + 1 if month < 12 else 1
    nxt_y = year if month < 12 else year + 1
    last_dom = (dt.date(nxt_y, nxt_m, 1) - dt.timedelta(days=1)).day
    return dt.date(year, month, min(max(1, int(day)), last_dom))


def next_recurring_expense_date(
    rec: dict[str, Any],
    data: dict[str, Any] | None = None,
    from_iso: str | None = None,
) -> str:
    """Returns the next upcoming monthly auto-add ISO date for a recurring regular expense."""
    if rec.get("deletedAt") or not rec.get("active", True):
        return "Paused"
    ref = dt.date.fromisoformat(from_iso or today_iso())
    dom = max(1, min(31, int(rec.get("dayOfMonth") or 1)))
    raw_start = str(rec.get("startDate") or "").strip()
    try:
        rec_start = dt.date.fromisoformat(raw_start) if raw_start else ref
    except ValueError:
        rec_start = ref
    posted_months: set[str] = set()
    if data is not None:
        rid = str(rec.get("id") or "")
        for tx in data.get("transactions", []):
            if tx.get("recurringExpenseId") == rid:
                mk = str(tx.get("recurringMonth") or str(tx.get("date", ""))[:7])
                if mk:
                    posted_months.add(mk)
    y, m = max((ref.year, ref.month), (rec_start.year, rec_start.month))
    for _ in range(24):
        occ = _clamp_month_date(y, m, dom)
        mk = f"{y:04d}-{m:02d}"
        if occ >= rec_start and mk not in posted_months:
            return occ.isoformat()
        m += 1
        if m > 12:
            m, y = 1, y + 1
    return _clamp_month_date(y, m, dom).isoformat()


def materialize_recurring_expenses(
    data: dict[str, Any], as_of_iso: str | None = None
) -> int:
    """
    Auto-generates monthly expense transactions for active Regular Recurring Expenses
    (e.g., Medicare under Health Insurance) up through `as_of_iso`, without moving
    their category into the Fixed / Recurring Expenses block of the Budget Sheet.

    - Respects deleted individual occurrences (never re-spawns a manually deleted month).
    - Deduplicates cleanly against already-imported Bank / Credit Card statements.
    """
    recs = data.get("recurringExpenses") or []
    if not recs:
        return 0
    as_of = dt.date.fromisoformat(as_of_iso or today_iso())
    txs = data.setdefault("transactions", [])
    dev_id = str(data.get("settings", {}).get("deviceId") or "dev_local")
    ts = now_ms()

    # Track ALL (recurringExpenseId, YYYY-MM) pairs including soft-deleted rows so a deleted month is not respawned
    recorded_pairs: set[tuple[str, str]] = set()
    for tx in txs:
        rid = str(tx.get("recurringExpenseId") or "")
        if rid:
            mk = str(tx.get("recurringMonth") or str(tx.get("date", ""))[:7])
            if mk:
                recorded_pairs.add((rid, mk))

    added = 0
    for rec in recs:
        if rec.get("deletedAt") or not rec.get("active", True):
            continue
        amt = round_money(float(rec.get("amount", 0.0)))
        if amt <= 0:
            continue
        rid = str(rec.get("id") or "")
        if not rid:
            continue
        raw_start = str(rec.get("startDate") or "").strip()
        try:
            start_dt = dt.date.fromisoformat(raw_start) if raw_start else as_of
        except ValueError:
            start_dt = as_of
        dom = max(1, min(31, int(rec.get("dayOfMonth") or start_dt.day)))
        freq = str(rec.get("frequency") or "monthly").strip().lower()
        rec_tokens = _merchant_tokens(str(rec.get("merchant") or ""))
        rec_bank = str(rec.get("bankId") or "")
        rec_cc = str(rec.get("creditCardId") or "")

        occ_list: list[tuple[dt.date, str]] = []
        if freq == "monthly":
            y, m = start_dt.year, start_dt.month
            guard = 0
            while (y, m) <= (as_of.year, as_of.month) and guard < 120:
                guard += 1
                occ = _clamp_month_date(y, m, dom)
                if start_dt <= occ <= as_of:
                    occ_list.append((occ, f"{y:04d}-{m:02d}"))
                m += 1
                if m > 12:
                    m, y = 1, y + 1
        else:
            cursor_iso = start_dt.isoformat()
            guard = 0
            while cursor_iso <= as_of.isoformat() and guard < 260:
                guard += 1
                occ = dt.date.fromisoformat(cursor_iso)
                occ_list.append((occ, occ.isoformat()))
                cursor_iso = advance_by_cadence(cursor_iso, freq)

        for occ, period_key in occ_list:
            if (rid, period_key) not in recorded_pairs:
                mk = occ.isoformat()[:7]
                # Avoid duplicating if an imported Bank / CC statement already posted this exact charge
                already_matched = False
                for ex in txs:
                    if ex.get("deletedAt") or ex.get("type") != "expense":
                        continue
                    if not str(ex.get("date", "")).startswith(mk):
                        continue
                    if ex.get("recurringExpenseId"):
                        continue
                    if abs(round_money(float(ex.get("amount", 0.0))) - amt) > 0.01:
                        continue
                    same_acct = (
                        (rec_cc and ex.get("creditCardId") == rec_cc)
                        or (rec_bank and ex.get("bankId") == rec_bank)
                    )
                    token_hit = bool(rec_tokens and (rec_tokens & _merchant_tokens(str(ex.get("merchant") or ""))))
                    if token_hit or (same_acct and ex.get("categoryId") == rec.get("categoryId")):
                        ex["recurringExpenseId"] = rid
                        ex["recurringMonth"] = period_key
                        ex["updatedAt"] = ts
                        recorded_pairs.add((rid, period_key))
                        already_matched = True
                        break
                if not already_matched:
                    pm_lbl = str(rec.get("paymentLabel") or "Auto-Monthly")
                    flbl = FIXED_FREQUENCY_LABEL.get(freq, "Monthly")
                    txs.insert(
                        0,
                        {
                            "id": generate_id("tx"),
                            "date": occ.isoformat(),
                            "merchant": str(rec.get("merchant") or "Recurring Expense"),
                            "amount": amt,
                            "type": "expense",
                            "categoryId": str(rec.get("categoryId") or "cat_other"),
                            "fixedSubType": str(rec.get("fixedSubType") or ""),
                            "creditCardId": rec_cc,
                            "bankId": rec_bank,
                            "paymentMethod": str(rec.get("paymentMethod") or "credit"),
                            "paymentLabel": pm_lbl,
                            "checkNumber": str(rec.get("checkNumber") or ""),
                            "receiptId": None,
                            "verificationStatus": "interim",
                            "paidByMemberId": "member_primary",
                            "splitMode": "personal",
                            "note": f"{pm_lbl} · Auto-{flbl}",
                            "tripTag": "",
                            "recurringExpenseId": rid,
                            "recurringMonth": period_key,
                            "updatedAt": ts,
                            "deviceId": dev_id,
                        },
                    )
                    recorded_pairs.add((rid, period_key))
                    added += 1
    return added


def compute_cash_flow_summary(
    data: dict[str, Any], month_key: str | None = None, from_iso: str | None = None
) -> dict[str, Any]:
    mk = month_key or today_iso()[:7]
    start = from_iso or today_iso()
    txs = [t for t in data["transactions"] if not t.get("deletedAt")]
    subs = data["subscriptions"]
    cats = data["categories"]
    starting_bal = float(data["settings"].get("startingBalance", 0.0))

    all_net = 0.0
    income = 0.0
    expenses = 0.0
    for tx in txs:
        amt = float(tx["amount"])
        tx_type = tx["type"]
        cc_id = tx.get("creditCardId") or ""
        if tx_type == "income":
            all_net += amt
            if tx["date"].startswith(mk):
                income += amt
        elif tx_type == "card_payment":
            # Cash leaves checking to pay down credit card debt (not double-counted as category expense)
            all_net -= amt
        elif tx_type == "expense_refund":
            if not cc_id:
                all_net += amt
            if tx["date"].startswith(mk):
                expenses -= amt
        else:
            # Only non-credit-card expenses reduce checking cash immediately
            if not cc_id:
                all_net -= amt
            if tx["date"].startswith(mk):
                expenses += amt

    # External outgoing transfers (Wire / SWIFT / External ACH) also reduce cash and count as monthly outflows
    for tr in data.get("transfers", []):
        if tr.get("deletedAt") or str(tr.get("toAccountId") or "").strip():
            continue
        amt = float(tr.get("amount", 0.0))
        all_net -= amt
        if str(tr.get("date", "")).startswith(mk):
            expenses += amt

    cc_summary = compute_credit_card_summary(data)
    auto_summary = compute_auto_summary(data)

    current_balance = round_money(starting_bal + all_net)
    upcoming = get_upcoming_bills(subs, 30, start)
    upcoming_30d = round_money(sum(float(u["subscription"]["amount"]) for u in upcoming))
    safe_to_spend = round_money(current_balance - upcoming_30d)

    live_subs = [
        s for s in subs if not s.get("deletedAt") and s.get("status") not in ("cancelled", "paused")
    ]
    monthly_subs = round_money(
        sum(to_monthly_equivalent(float(s["amount"]), s["cadence"]) for s in live_subs)
    )
    annual_subs = round_money(
        sum(to_annual_equivalent(float(s["amount"]), s["cadence"]) for s in live_subs)
    )
    total_budget = round_money(
        sum(float(c.get("monthlyBudget", 0)) for c in cats if not c.get("deletedAt") and c.get("kind") == "expense")
    )

    # Calculate unpaid monthly fixed costs for the selected month so Overview can display
    # a crystal-clear monthly "Safe to Spend" without needing any Starting Balance:
    #   Monthly Safe to Spend = Monthly Income - Monthly Spent - Unpaid Fixed Costs
    spent_by_cat: dict[str, float] = {}
    for tx in txs:
        if tx.get("type") == "expense" and str(tx.get("date", "")).startswith(mk):
            cid = str(tx.get("categoryId", ""))
            spent_by_cat[cid] = spent_by_cat.get(cid, 0.0) + float(tx.get("amount", 0.0))
    unpaid_fixed = 0.0
    for cat in cats:
        if not cat.get("deletedAt") and cat.get("kind") == "expense" and cat.get("isFixedCost"):
            target_amt = to_monthly_equivalent(
                float(cat.get("monthlyBudget", 0.0)), str(cat.get("frequency") or "monthly")
            )
            already_paid = spent_by_cat.get(cat["id"], 0.0)
            unpaid_fixed += max(0.0, target_amt - already_paid)
    unpaid_fixed = round_money(unpaid_fixed)

    fi_summary = compute_fixed_income_summary(data, mk)
    projected_income = fi_summary["projectedMonthIncome"]
    monthly_safe = round_money(projected_income - expenses - unpaid_fixed)

    return {
        "monthKey": mk,
        "income": round_money(income),
        "projectedIncome": projected_income,
        "fixedIncomeMonthly": fi_summary["monthlyFixedIncome"],
        "remainingFixedIncome": fi_summary["remainingFixedThisMonth"],
        "oneTimeIncome": fi_summary["oneTimeIncomeThisMonth"],
        "projectedNextMonthNet": fi_summary["projectedNextMonthNet"],
        "expenses": round_money(expenses),
        "net": round_money(projected_income - expenses),
        "currentBalance": current_balance,
        "upcoming30dBills": upcoming_30d,
        "safeToSpend": safe_to_spend,
        "unpaidFixedCosts": unpaid_fixed,
        "monthlySafeToSpend": monthly_safe,
        "monthlySubscriptionsTotal": monthly_subs,
        "annualSubscriptionsTotal": annual_subs,
        "totalMonthlyBudget": total_budget,
        "totalCreditCardDebt": cc_summary["totalDebt"],
        "totalCreditCardCarryover": cc_summary["totalCarryover"],
        "totalAutoLoanBalance": auto_summary["totalRemainingLoanBalance"],
        "totalAutoMonthlyPayment": auto_summary["totalMonthlyPayment"],
    }


def compute_credit_card_cycle(
    card: dict[str, Any], ref_date: str | None = None
) -> tuple[str, str]:
    """
    Computes the active billing cycle (cycleStart, cycleEnd/closingDate) for a Credit Card.
    - Uses `closingDate` (YYYY-MM-DD) and optional `cycleDays` (default: calendar month).
    - Auto-rolls forward if the saved closing date is already in the past.
    """
    ref = dt.date.fromisoformat(ref_date or today_iso())
    raw_close = str(card.get("closingDate") or "").strip()
    cycle_days = int(card.get("cycleDays") or 0)

    if raw_close:
        try:
            close_dt = dt.date.fromisoformat(raw_close)
        except ValueError:
            close_dt = ref
    else:
        # Default to end of current month if user hasn't set a closing date yet
        nxt_m = ref.month + 1 if ref.month < 12 else 1
        nxt_y = ref.year if ref.month < 12 else ref.year + 1
        close_dt = dt.date(nxt_y, nxt_m, 1) - dt.timedelta(days=1)

    if cycle_days >= 14:
        guard = 0
        while close_dt < ref and guard < 120:
            close_dt = close_dt + dt.timedelta(days=cycle_days)
            guard += 1
        start_dt = close_dt - dt.timedelta(days=cycle_days - 1)
        return start_dt.isoformat(), close_dt.isoformat()

    # Monthly closing day (e.g. 18th of every month; handles 28–31 day months cleanly)
    target_day = close_dt.day
    guard = 0
    while close_dt < ref and guard < 120:
        m = close_dt.month + 1
        y = close_dt.year
        if m > 12:
            m, y = 1, y + 1
        # Clamp day to last day of target month
        nxt_m = m + 1 if m < 12 else 1
        nxt_y = y if m < 12 else y + 1
        last_dom = (dt.date(nxt_y, nxt_m, 1) - dt.timedelta(days=1)).day
        close_dt = dt.date(y, m, min(target_day, last_dom))
        guard += 1

    prev_m = close_dt.month - 1
    prev_y = close_dt.year
    if prev_m < 1:
        prev_m, prev_y = 12, prev_y - 1
    nxt_pm = prev_m + 1 if prev_m < 12 else 1
    nxt_py = prev_y if prev_m < 12 else prev_y + 1
    last_prev_dom = (dt.date(nxt_py, nxt_pm, 1) - dt.timedelta(days=1)).day
    prev_close = dt.date(prev_y, prev_m, min(target_day, last_prev_dom))
    start_dt = prev_close + dt.timedelta(days=1)
    return start_dt.isoformat(), close_dt.isoformat()


def compute_credit_card_summary(
    data: dict[str, Any], ref_date: str | None = None
) -> dict[str, Any]:
    """Compute live debt/balance, carryover balance, and current billing cycle charges per card."""
    cards = sorted(
        [c for c in data.get("creditCards", []) if not c.get("deletedAt")],
        key=lambda c: str(c.get("name", "")).lower(),
    )
    cycle_bounds: dict[str, tuple[str, str]] = {
        c["id"]: compute_credit_card_cycle(c, ref_date=ref_date) for c in cards
    }
    charges_map: dict[str, float] = {}
    cycle_charges_map: dict[str, float] = {}
    payments_map: dict[str, float] = {}

    for tx in data.get("transactions", []):
        if tx.get("deletedAt"):
            continue
        cid = tx.get("creditCardId") or ""
        if not cid:
            continue
        amt = float(tx.get("amount", 0.0))
        if tx.get("type") in ("card_payment", "expense_refund"):
            payments_map[cid] = payments_map.get(cid, 0.0) + amt
        elif tx.get("type") == "expense":
            charges_map[cid] = charges_map.get(cid, 0.0) + amt
            bounds = cycle_bounds.get(cid)
            d_str = str(tx.get("date", ""))
            if bounds and bounds[0] <= d_str <= bounds[1]:
                cycle_charges_map[cid] = cycle_charges_map.get(cid, 0.0) + amt

    # Also apply transfers into a credit card as card payments
    for tr in data.get("transfers", []):
        if tr.get("deletedAt"):
            continue
        to_id = str(tr.get("toAccountId") or "")
        if to_id in cycle_bounds:
            payments_map[to_id] = payments_map.get(to_id, 0.0) + float(tr.get("amount", 0.0))

    rows: list[dict[str, Any]] = []
    tot_debt = 0.0
    tot_carry = 0.0
    tot_charges = 0.0
    tot_cycle_charges = 0.0
    tot_payments = 0.0

    for card in cards:
        cid = card["id"]
        c_start, c_end = cycle_bounds[cid]
        carry = round_money(max(0.0, float(card.get("carryoverBalance", 0.0))))
        charges = round_money(charges_map.get(cid, 0.0))
        cyc_chg = round_money(cycle_charges_map.get(cid, 0.0))
        payments = round_money(payments_map.get(cid, 0.0))
        current = round_money(max(0.0, carry + charges - payments))
        limit = round_money(max(0.0, float(card.get("creditLimit", 0.0))))
        util = int(round((current / limit) * 100)) if limit > 0 else 0

        tot_carry = round_money(tot_carry + carry)
        tot_charges = round_money(tot_charges + charges)
        tot_cycle_charges = round_money(tot_cycle_charges + cyc_chg)
        tot_payments = round_money(tot_payments + payments)
        tot_debt = round_money(tot_debt + current)

        rows.append(
            {
                "card": card,
                "label": format_card_label(card),
                "cycleStart": c_start,
                "cycleEnd": c_end,
                "cycleCharges": cyc_chg,
                "carryoverBalance": carry,
                "newCharges": charges,
                "payments": payments,
                "currentBalance": current,
                "creditLimit": limit,
                "utilizationPct": util,
            }
        )

    return {
        "rows": rows,
        "totalDebt": tot_debt,
        "totalCarryover": tot_carry,
        "totalNewCharges": tot_charges,
        "totalCycleCharges": tot_cycle_charges,
        "totalPayments": tot_payments,
    }


def compute_account_balances(data: dict[str, Any]) -> dict[str, Any]:
    """
    Computes live Estimated Balances individually for every account across the 4 Cash
    categories (Cash in Hand, Cash in Bank, Cash in Brokerage, Cash in IRA) plus CDs & 401K:
      Estimated Balance = anchorBalance + deposits + transfersIn - withdrawals - transfersOut
    (Only transactions/transfers on or after anchorDate apply when anchorDate is set.)
    """
    accounts = sorted(
        [b for b in data.get("banks", []) if not b.get("deletedAt")],
        key=lambda b: (str(b.get("accountType", "Checking")).lower(), str(b.get("name", "")).lower()),
    )
    active_txs = [t for t in data.get("transactions", []) if not t.get("deletedAt")]
    active_trs = [tr for tr in data.get("transfers", []) if not tr.get("deletedAt")]

    cash_hand_accts = [a for a in accounts if str(a.get("accountType") or "") == "Cash in Hand"]
    brok_accts = [a for a in accounts if str(a.get("accountType") or "") in ("Brokerage", "Brokerage Cash")]
    ira_accts = [a for a in accounts if str(a.get("accountType") or "") == "IRA"]
    default_cash_hand_id = cash_hand_accts[0]["id"] if cash_hand_accts else ""
    sole_brok_id = brok_accts[0]["id"] if len(brok_accts) == 1 else ""
    sole_ira_id = ira_accts[0]["id"] if len(ira_accts) == 1 else ""

    # If a Debit card account shares the same last 4 digits as a Brokerage Cash account,
    # roll all of its transactions & transfers directly into that Brokerage Cash account
    # so Brokerage Cash always reflects Debit card spending with zero split-balance discrepancy.
    brok_by_last4: dict[str, str] = {}
    for ba in brok_accts:
        l4 = re.sub(r"\D", "", str(ba.get("last4") or ""))[-4:]
        if l4 and l4 not in brok_by_last4:
            brok_by_last4[l4] = ba["id"]
    debit_to_brok_id: dict[str, str] = {}
    for a in accounts:
        if str(a.get("accountType") or "").strip() == "Debit":
            l4 = re.sub(r"\D", "", str(a.get("last4") or ""))[-4:]
            if l4 and l4 in brok_by_last4:
                debit_to_brok_id[a["id"]] = brok_by_last4[l4]

    def _effective_bank_id(tx: dict[str, Any]) -> str:
        if tx.get("creditCardId"):
            return ""
        bid = str(tx.get("bankId") or "")
        if bid:
            return debit_to_brok_id.get(bid, bid)
        cid = str(tx.get("categoryId") or "")
        ik = str(tx.get("incomeKind") or "").strip().lower()
        pm = str(tx.get("paymentMethod") or "").strip().lower()
        if (cid == "cat_stock_purchases_brokerage" or cid == "cat_income_stock_brokerage" or "stock sales (brokerage)" in ik or pm == "brokerage") and sole_brok_id:
            return sole_brok_id
        if (cid == "cat_stock_purchases_ira" or cid == "cat_income_stock_ira" or "stock sales (ira)" in ik or pm == "ira") and sole_ira_id:
            return sole_ira_id
        if pm == "cash" and default_cash_hand_id:
            return default_cash_hand_id
        return ""

    rows: list[dict[str, Any]] = []
    totals_by_type: dict[str, float] = {k: 0.0 for k in ACCOUNT_TYPES}
    totals_usd_by_type: dict[str, float] = {k: 0.0 for k in ACCOUNT_TYPES}
    totals_eur_by_type: dict[str, float] = {k: 0.0 for k in ACCOUNT_TYPES}
    eur_to_usd = get_eur_to_usd_rate(data)
    vault_cur = currency_code_from_symbol(str(data.get("settings", {}).get("currencySymbol", "$")))

    for acct in accounts:
        aid = acct["id"]
        if aid in debit_to_brok_id:
            # Rolled into parent Brokerage Cash account above — avoid double counting
            continue
        atype = str(acct.get("accountType") or "Checking")
        acct_cur = get_account_currency(acct, data)
        anchor = round_money(float(acct.get("anchorBalance", 0.0)))
        anchor_date = str(acct.get("anchorDate") or "").strip()

        deposits = 0.0
        withdrawals = 0.0
        for tx in active_txs:
            if _effective_bank_id(tx) != aid:
                continue
            if anchor_date and str(tx.get("date", "")) < anchor_date:
                continue
            tx_cur = get_tx_currency(tx, data)
            tx_rate = float(tx.get("fxEurToUsd") or eur_to_usd)
            amt = convert_currency(float(tx.get("amount", 0.0)), tx_cur, acct_cur, tx_rate)
            if tx.get("type") in ("income", "expense_refund"):
                deposits += amt
            else:
                withdrawals += amt

        tr_in = 0.0
        tr_out = 0.0
        for tr in active_trs:
            if anchor_date and str(tr.get("date", "")) < anchor_date:
                continue
            tr_cur = str(tr.get("currency") or "").strip().upper() or acct_cur
            tr_rate = float(tr.get("fxEurToUsd") or eur_to_usd)
            amt = convert_currency(float(tr.get("amount", 0.0)), tr_cur, acct_cur, tr_rate)
            eff_to = debit_to_brok_id.get(str(tr.get("toAccountId") or ""), str(tr.get("toAccountId") or ""))
            eff_from = debit_to_brok_id.get(str(tr.get("fromAccountId") or ""), str(tr.get("fromAccountId") or ""))
            if eff_to == aid:
                tr_in += amt
            if eff_from == aid:
                tr_out += amt

        est = round_money(anchor + deposits + tr_in - withdrawals - tr_out)
        est_usd = convert_currency(est, acct_cur, "USD", eur_to_usd)
        est_eur = convert_currency(est, acct_cur, "EUR", eur_to_usd)
        totals_by_type[atype] = round_money(totals_by_type.get(atype, 0.0) + est)
        totals_usd_by_type[atype] = round_money(totals_usd_by_type.get(atype, 0.0) + est_usd)
        totals_eur_by_type[atype] = round_money(totals_eur_by_type.get(atype, 0.0) + est_eur)
        rows.append(
            {
                "account": acct,
                "accountType": atype,
                "currency": acct_cur,
                "label": format_account_label(acct),
                "anchorBalance": anchor,
                "deposits": round_money(deposits),
                "withdrawals": round_money(withdrawals),
                "transfersIn": round_money(tr_in),
                "transfersOut": round_money(tr_out),
                "estimatedBalance": est,
                "estimatedUsd": est_usd,
                "estimatedEur": est_eur,
            }
        )

    # Track unattached Cash in Hand transactions even if user hasn't added an explicit "Cash in Hand" account yet
    unattached_cash = 0.0
    if not default_cash_hand_id:
        for tx in active_txs:
            if not tx.get("creditCardId") and not tx.get("bankId") and str(tx.get("paymentMethod") or "").lower() == "cash":
                tx_cur = get_tx_currency(tx, data)
                tx_rate = float(tx.get("fxEurToUsd") or eur_to_usd)
                amt = convert_currency(float(tx.get("amount", 0.0)), tx_cur, vault_cur, tx_rate)
                if tx.get("type") in ("income", "expense_refund"):
                    unattached_cash += amt
                else:
                    unattached_cash -= amt
        unattached_cash = round_money(unattached_cash)

    cash_hand_tot = round_money(totals_by_type.get("Cash in Hand", 0.0) + unattached_cash)
    cash_hand_usd = round_money(totals_usd_by_type.get("Cash in Hand", 0.0) + convert_currency(unattached_cash, vault_cur, "USD", eur_to_usd))
    cash_hand_eur = round_money(totals_eur_by_type.get("Cash in Hand", 0.0) + convert_currency(unattached_cash, vault_cur, "EUR", eur_to_usd))
    chk_tot = round_money(totals_by_type.get("Checking", 0.0))
    sav_tot = round_money(totals_by_type.get("Savings", 0.0))
    debit_tot = round_money(totals_by_type.get("Debit", 0.0))
    brok_tot = round_money(totals_by_type.get("Brokerage", 0.0) + totals_by_type.get("Brokerage Cash", 0.0))
    brok_usd = round_money(totals_usd_by_type.get("Brokerage", 0.0) + totals_usd_by_type.get("Brokerage Cash", 0.0))
    brok_eur = round_money(totals_eur_by_type.get("Brokerage", 0.0) + totals_eur_by_type.get("Brokerage Cash", 0.0))
    brok_stocks_acct_tot = round_money(totals_by_type.get("Brokerage Stocks (Approx.)", 0.0))
    ira_tot = round_money(totals_by_type.get("IRA", 0.0))
    bank_cash_tot = round_money(chk_tot + sav_tot + debit_tot)
    return {
        "eurToUsd": eur_to_usd,
        "rows": rows,
        "cashInHandTotal": cash_hand_tot,
        "cashInHandUsd": cash_hand_usd,
        "cashInHandEur": cash_hand_eur,
        "cashInBankTotal": bank_cash_tot,
        "cashInBrokerageTotal": brok_tot,
        "cashInBrokerageUsd": brok_usd,
        "cashInBrokerageEur": brok_eur,
        "brokerageStocksAccountTotal": brok_stocks_acct_tot,
        "cashInIraTotal": ira_tot,
        "cashInHandRows": [r for r in rows if r["accountType"] == "Cash in Hand"],
        "bankCashRows": [r for r in rows if r["accountType"] in ("Checking", "Savings", "Debit")],
        "brokerageCashRows": [r for r in rows if r["accountType"] in ("Brokerage", "Brokerage Cash")],
        "brokerageStocksRows": [r for r in rows if r["accountType"] == "Brokerage Stocks (Approx.)"],
        "iraCashRows": [r for r in rows if r["accountType"] == "IRA"],
        "rothIraCashRows": [r for r in rows if r["accountType"] == "Roth IRA"],
        "checkingTotal": chk_tot,
        "checkingUsd": round_money(totals_usd_by_type.get("Checking", 0.0)),
        "checkingEur": round_money(totals_eur_by_type.get("Checking", 0.0)),
        "savingsTotal": sav_tot,
        "savingsUsd": round_money(totals_usd_by_type.get("Savings", 0.0)),
        "savingsEur": round_money(totals_eur_by_type.get("Savings", 0.0)),
        "debitTotal": debit_tot,
        "cdTotal": round_money(totals_by_type.get("CD", 0.0)),
        "cdUsd": round_money(totals_usd_by_type.get("CD", 0.0)),
        "cdEur": round_money(totals_eur_by_type.get("CD", 0.0)),
        "brokerageTotal": brok_tot,
        "debitAndBrokerageTotal": round_money(debit_tot + brok_tot),
        "iraTotal": ira_tot,
        "iraUsd": round_money(totals_usd_by_type.get("IRA", 0.0)),
        "iraEur": round_money(totals_eur_by_type.get("IRA", 0.0)),
        "rothIraTotal": round_money(totals_by_type.get("Roth IRA", 0.0)),
        "rothIraUsd": round_money(totals_usd_by_type.get("Roth IRA", 0.0)),
        "rothIraEur": round_money(totals_eur_by_type.get("Roth IRA", 0.0)),
        "k401Total": round_money(totals_by_type.get("401K", 0.0)),
        "totalsByType": totals_by_type,
    }


def compute_net_worth(data: dict[str, Any]) -> dict[str, Any]:
    """
    Computes total Net Worth in USD and EUR from:
      - Liquid Assets: Cash in Hand + Checking + Savings + CDs + Brokerage Cash + IRA Cash
      - Investment Assets: Brokerage Stocks (Approx.) + IRA Stocks (Approx.) + 401K
      - Other Assets: settings['otherAssets'] (vehicles, real estate, etc., USD or EUR)
      - Liabilities: Credit Card Debt + settings['otherLiabilities'] (loans, mortgages, etc.)
    """
    fx = get_eur_to_usd_rate(data)
    acct_bal = compute_account_balances(data)
    cc_sum = compute_credit_card_summary(data)
    settings = data.get("settings", {})

    liquid_usd = round_money(
        float(acct_bal.get("cashInHandUsd", 0.0))
        + float(acct_bal.get("checkingUsd", 0.0))
        + float(acct_bal.get("savingsUsd", 0.0))
        + float(acct_bal.get("cdUsd", 0.0))
        + float(acct_bal.get("cashInBrokerageUsd", 0.0))
        + float(acct_bal.get("iraUsd", 0.0))
        + float(acct_bal.get("rothIraUsd", 0.0))
    )

    brok_stk_rows = acct_bal.get("brokerageStocksRows") or []
    brok_stocks_val = (
        round_money(sum(float(r.get("estimatedUsd", 0.0)) for r in brok_stk_rows))
        if brok_stk_rows
        else float(settings.get("brokerageStocksApprox", settings.get("brokerageStocksApproxValue", 0.0)) or 0.0)
    )
    ira_stocks_val = float(settings.get("iraStocksApprox", settings.get("iraStocksApproxValue", 0.0)) or 0.0)
    roth_ira_stocks_val = float(settings.get("rothIraStocksApprox", 0.0) or 0.0)
    k401_val = float(acct_bal.get("k401Total", 0.0))
    investments_usd = round_money(brok_stocks_val + ira_stocks_val + roth_ira_stocks_val + k401_val)

    other_assets_list = [a for a in (settings.get("otherAssets") or []) if not a.get("deletedAt")]
    other_assets_usd = round_money(
        sum(
            convert_currency(float(a.get("value", 0.0) or 0.0), str(a.get("currency") or "USD"), "USD", fx)
            for a in other_assets_list
        )
    )

    cc_debt_usd = round_money(max(0.0, float(cc_sum.get("totalDebt", 0.0) or 0.0)))
    other_liab_list = [l for l in (settings.get("otherLiabilities") or []) if not l.get("deletedAt")]
    other_liab_usd = round_money(
        sum(
            convert_currency(float(l.get("value", 0.0) or 0.0), str(l.get("currency") or "USD"), "USD", fx)
            for l in other_liab_list
        )
    )

    total_assets_usd = round_money(liquid_usd + investments_usd + other_assets_usd)
    total_liab_usd = round_money(cc_debt_usd + other_liab_usd)
    net_worth_usd = round_money(total_assets_usd - total_liab_usd)
    net_worth_eur = convert_currency(net_worth_usd, "USD", "EUR", fx)

    return {
        "eurToUsd": fx,
        "liquidAssetsUsd": liquid_usd,
        "investmentAssetsUsd": investments_usd,
        "otherAssetsUsd": other_assets_usd,
        "otherAssetsCount": len(other_assets_list),
        "totalAssetsUsd": total_assets_usd,
        "ccDebtUsd": cc_debt_usd,
        "otherLiabilitiesUsd": other_liab_usd,
        "otherLiabilitiesCount": len(other_liab_list),
        "totalLiabilitiesUsd": total_liab_usd,
        "netWorthUsd": net_worth_usd,
        "netWorthEur": net_worth_eur,
    }


def compute_auto_summary(data: dict[str, Any]) -> dict[str, Any]:
    """Compute summary across all Auto Loans & Leases."""
    items = sorted(
        [a for a in data.get("autoAccounts", []) if not a.get("deletedAt")],
        key=lambda a: str(a.get("name", "")).lower(),
    )
    tot_monthly = round_money(sum(float(a.get("monthlyPayment", 0.0)) for a in items if int(a.get("remainingPayments", 0)) > 0))
    tot_loan_bal = round_money(
        sum(float(a.get("remainingBalance", 0.0)) for a in items if a.get("kind") == "loan")
    )
    tot_lease_rem = round_money(
        sum(
            float(a.get("monthlyPayment", 0.0)) * max(0, int(a.get("remainingPayments", 0)))
            for a in items
            if a.get("kind") == "lease"
        )
    )
    return {
        "items": items,
        "totalMonthlyPayment": tot_monthly,
        "totalRemainingLoanBalance": tot_loan_bal,
        "totalRemainingLeaseObligation": tot_lease_rem,
    }


def apply_auto_monthly_payment(auto_item: dict[str, Any], device_id: str) -> dict[str, Any]:
    """
    Records one monthly Auto Loan or Lease payment:
    - Decrements remainingPayments by 1.
    - For Loans, applies standard monthly amortization (interest = bal * apr/100/12;
      principal = payment - interest) to reduce remainingBalance.
    - Returns the transaction dict to insert into transactions.
    """
    now = now_ms()
    pay = round_money(float(auto_item.get("monthlyPayment", 0.0)))
    rem_pmts = max(0, int(auto_item.get("remainingPayments", 0)))
    if rem_pmts > 0:
        auto_item["remainingPayments"] = rem_pmts - 1

    note = f"Auto {auto_item.get('kind', 'loan').title()} monthly payment"
    if auto_item.get("kind") == "loan":
        bal = max(0.0, float(auto_item.get("remainingBalance", 0.0)))
        apr = max(0.0, float(auto_item.get("interestRate", 0.0)))
        monthly_interest = round_money(bal * (apr / 100.0 / 12.0))
        principal = round_money(max(0.0, pay - monthly_interest))
        new_bal = round_money(max(0.0, bal - principal))
        auto_item["remainingBalance"] = new_bal
        note = f"Auto Loan payment (Principal {principal:.2f}, Interest {monthly_interest:.2f})"

    auto_item["updatedAt"] = now
    auto_item["deviceId"] = device_id

    return {
        "id": generate_id("tx"),
        "date": today_iso(),
        "merchant": auto_item.get("name", "Auto Payment"),
        "amount": pay,
        "type": "expense",
        "categoryId": "cat_transport",
        "paidByMemberId": "member_primary",
        "splitMode": "personal",
        "note": note,
        "updatedAt": now,
        "deviceId": device_id,
    }


def build_cash_flow_forecast(
    current_balance: float,
    subscriptions: list[dict[str, Any]],
    horizon_days: int = 30,
    from_iso: str | None = None,
) -> list[dict[str, Any]]:
    start = from_iso or today_iso()
    upcoming = get_upcoming_bills(subscriptions, horizon_days, start)
    by_date: dict[str, list[dict[str, Any]]] = {}
    for u in upcoming:
        by_date.setdefault(u["dueDate"], []).append(u)

    points: list[dict[str, Any]] = []
    running = current_balance
    for offset in range(horizon_days + 1):
        iso = add_days_iso(start, offset)
        day_items = by_date.get(iso, [])
        for item in day_items:
            running = round_money(running - float(item["subscription"]["amount"]))
        points.append(
            {
                "date": iso,
                "label": iso[5:],
                "balance": running,
                "events": [f"{i['subscription']['name']} (-{i['subscription']['amount']:.2f})" for i in day_items],
            }
        )
    return points


def compute_category_budgets(
    data: dict[str, Any], month_key: str | None = None
) -> list[dict[str, Any]]:
    mk = month_key or today_iso()[:7]
    year, month = map(int, mk.split("-"))
    prev_m = month - 1 if month > 1 else 12
    prev_y = year if month > 1 else year - 1
    prev_mk = f"{prev_y:04d}-{prev_m:02d}"

    spent_map: dict[str, float] = {}
    prev_map: dict[str, float] = {}
    for tx in data["transactions"]:
        if tx.get("deletedAt") or tx["type"] != "expense":
            continue
        if tx["date"].startswith(mk):
            spent_map[tx["categoryId"]] = spent_map.get(tx["categoryId"], 0.0) + float(tx["amount"])
        elif tx["date"].startswith(prev_mk):
            prev_map[tx["categoryId"]] = prev_map.get(tx["categoryId"], 0.0) + float(tx["amount"])

    rows = []
    for cat in data["categories"]:
        if cat.get("deletedAt") or cat.get("kind") != "expense":
            continue
        spent = round_money(spent_map.get(cat["id"], 0.0))
        prev_spent = round_money(prev_map.get(cat["id"], 0.0))
        base = float(cat.get("monthlyBudget", 0.0))
        rollover = round_money(max(0.0, base - prev_spent)) if (cat.get("rollover") and prev_spent > 0) else 0.0
        eff = round_money(base + rollover)
        rem = round_money(eff - spent)
        pct = min(200, int(round((spent / eff) * 100))) if eff > 0 else 0
        rows.append(
            {
                "category": cat,
                "spent": spent,
                "effectiveBudget": eff,
                "rolloverAmount": rollover,
                "remaining": rem,
                "percentUsed": pct,
            }
        )
    rows.sort(key=lambda r: str(r["category"]["name"]).lower())
    return rows


def detect_recurring_charges(
    transactions: list[dict[str, Any]], subscriptions: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    tracked = {
        re.sub(r"[^a-z0-9]", "", s["name"].lower())
        for s in subscriptions
        if not s.get("deletedAt") and s.get("status") != "cancelled"
    }
    grouped: dict[str, list[dict[str, Any]]] = {}
    for tx in transactions:
        if tx.get("deletedAt") or tx["type"] != "expense":
            continue
        key = re.sub(r"[^a-z0-9]", "", tx["merchant"].lower())
        if len(key) < 3 or key in tracked:
            continue
        grouped.setdefault(key, []).append(tx)

    candidates: list[dict[str, Any]] = []
    for key, txs in grouped.items():
        if len(txs) < 2:
            continue
        ordered = sorted(txs, key=lambda x: x["date"])
        gaps = [
            days_between_iso(ordered[i - 1]["date"], ordered[i]["date"])
            for i in range(1, len(ordered))
        ]
        gaps = [g for g in gaps if g >= 5]
        if not gaps:
            continue
        avg_gap = sum(gaps) / len(gaps)
        cadence = None
        if 5 <= avg_gap <= 9:
            cadence = "weekly"
        elif 12 <= avg_gap <= 17:
            cadence = "biweekly"
        elif 25 <= avg_gap <= 36:
            cadence = "monthly"
        elif 80 <= avg_gap <= 100:
            cadence = "quarterly"
        elif 350 <= avg_gap <= 380:
            cadence = "annual"
        if not cadence:
            continue

        amounts = [float(t["amount"]) for t in ordered]
        avg_amt = round_money(sum(amounts) / len(amounts))
        if not all(abs(a - avg_amt) <= max(5.0, avg_amt * 0.30) for a in amounts):
            continue

        latest = ordered[-1]
        prev = ordered[-2]
        candidates.append(
            {
                "merchantKey": key,
                "displayName": latest["merchant"],
                "averageAmount": avg_amt,
                "latestAmount": float(latest["amount"]),
                "previousAmount": float(prev["amount"]),
                "priceHike": float(latest["amount"]) > float(prev["amount"]) + 0.01,
                "cadence": cadence,
                "estimatedNextDate": advance_by_cadence(latest["date"], cadence),
                "occurrences": len(ordered),
                "categoryId": latest["categoryId"],
            }
        )
    candidates.sort(key=lambda c: c["latestAmount"], reverse=True)
    return candidates


def compute_household_settlement(
    data: dict[str, Any], month_key: str | None = None
) -> dict[str, Any]:
    members = [m for m in data["members"] if not m.get("deletedAt")]
    if not members:
        return {"totalSharedExpenses": 0.0, "memberRows": [], "transfers": []}

    total_weight = sum(max(0.0, float(m.get("sharePercent", 0))) for m in members) or 100.0
    paid_shared: dict[str, float] = {}
    paid_personal: dict[str, float] = {}
    total_shared = 0.0

    for tx in data["transactions"]:
        if tx.get("deletedAt") or tx["type"] != "expense":
            continue
        if month_key and not tx["date"].startswith(month_key):
            continue
        amt = float(tx["amount"])
        mid = tx.get("paidByMemberId", members[0]["id"])
        if tx.get("splitMode") == "shared":
            total_shared += amt
            paid_shared[mid] = paid_shared.get(mid, 0.0) + amt
        else:
            paid_personal[mid] = paid_personal.get(mid, 0.0) + amt

    total_shared = round_money(total_shared)
    rows = []
    for m in members:
        ps = round_money(paid_shared.get(m["id"], 0.0))
        pp = round_money(paid_personal.get(m["id"], 0.0))
        fair = round_money(total_shared * (float(m.get("sharePercent", 0)) / total_weight))
        net = round_money(ps - fair)
        rows.append(
            {
                "member": m,
                "paidShared": ps,
                "paidPersonal": pp,
                "fairShare": fair,
                "netBalance": net,
            }
        )

    debtors = [{"name": r["member"]["name"], "owed": abs(r["netBalance"])} for r in rows if r["netBalance"] < -0.01]
    creditors = [{"name": r["member"]["name"], "credit": r["netBalance"]} for r in rows if r["netBalance"] > 0.01]
    transfers = []
    di = ci = 0
    while di < len(debtors) and ci < len(creditors):
        amt = round_money(min(debtors[di]["owed"], creditors[ci]["credit"]))
        if amt > 0.01:
            transfers.append({"fromName": debtors[di]["name"], "toName": creditors[ci]["name"], "amount": amt})
        debtors[di]["owed"] = round_money(debtors[di]["owed"] - amt)
        creditors[ci]["credit"] = round_money(creditors[ci]["credit"] - amt)
        if debtors[di]["owed"] <= 0.01:
            di += 1
        if creditors[ci]["credit"] <= 0.01:
            ci += 1

    return {"totalSharedExpenses": total_shared, "memberRows": rows, "transfers": transfers}


# ---------------------------------------------------------------------------
# Accessible Exporters (.csv Spreadsheet & .ics Calendar Renewal Alerts)
# ---------------------------------------------------------------------------


def export_transactions_csv(
    data: dict[str, Any],
    out_path: Path,
    transactions: list[dict[str, Any]] | None = None,
) -> int:
    cat_map = {c["id"]: c["name"] for c in data["categories"]}
    cc_map = {c["id"]: c["name"] for c in data.get("creditCards", [])}
    bank_map = {b["id"]: b["name"] for b in data.get("banks", [])}
    if transactions is not None:
        txs = [t for t in transactions if not t.get("deletedAt")]
    else:
        txs = sorted(
            [t for t in data["transactions"] if not t.get("deletedAt")],
            key=lambda x: x["date"],
            reverse=True,
        )
    with open(out_path, "w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.writer(fh)
        writer.writerow(
            [
                "Date",
                "Business / Merchant",
                "Account / Card",
                "Payment Method",
                "Category",
                "Type",
                "Amount",
                "Status",
                "Receipt",
                "Trip Tag",
                "Note",
            ]
        )
        for t in txs:
            signed = float(t["amount"]) if t["type"] in ("income", "card_payment", "expense_refund") else -float(t["amount"])
            if t.get("creditCardId"):
                acct = cc_map.get(t["creditCardId"], "Credit Card")
            elif t.get("bankId"):
                acct = bank_map.get(t["bankId"], "Checking / Cash")
            else:
                acct = "Cash" if t.get("paymentMethod") == "cash" else "Checking / Cash"
            pm_lbl = str(t.get("paymentLabel") or ("Cash" if t.get("paymentMethod") == "cash" else ""))
            st_lbl = "Interim" if t.get("verificationStatus") == "interim" else "Verified"
            writer.writerow(
                [
                    t["date"],
                    t["merchant"],
                    acct,
                    pm_lbl,
                    cat_map.get(t["categoryId"], "General"),
                    t["type"],
                    f"{signed:.2f}",
                    st_lbl,
                    "Yes" if t.get("receiptId") else "No",
                    t.get("tripTag", ""),
                    t.get("note", ""),
                ]
            )
    return len(txs)


def build_subscriptions_ics(subscriptions: list[dict[str, Any]], currency_symbol: str = "$") -> str:
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//ClearBudget Desktop//Zero-Network Local Finance//EN",
        "CALSCALE:GREGORIAN",
        "X-WR-CALNAME:ClearBudget Bills & Renewals",
    ]
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    rrule_map = {
        "weekly": "FREQ=WEEKLY",
        "biweekly": "FREQ=WEEKLY;INTERVAL=2",
        "monthly": "FREQ=MONTHLY",
        "quarterly": "FREQ=MONTHLY;INTERVAL=3",
        "annual": "FREQ=YEARLY",
    }

    for sub in subscriptions:
        if sub.get("deletedAt") or sub.get("status") in ("cancelled", "paused"):
            continue
        due = sub["nextDueDate"].replace("-", "")
        amt = float(sub["amount"])
        annual = to_annual_equivalent(amt, sub["cadence"])
        prefix = "[TRIAL ENDS] " if sub.get("status") == "trial" else ("[CANCEL WATCH] " if sub.get("status") == "watchlist" else "")
        summary = f"{prefix}{sub['name']} ({currency_symbol}{amt:.2f})".replace(",", " ").replace(";", " ")
        desc = f"ClearBudget {sub.get('kind', 'subscription')} — {currency_symbol}{amt:.2f} {sub['cadence']} ({currency_symbol}{annual:.2f}/yr). {sub.get('note', '')}".strip()
        remind = max(1, int(sub.get("reminderDaysBefore", 3)))

        lines.extend(
            [
                "BEGIN:VEVENT",
                f"UID:{sub['id']}@clearbudget.local",
                f"DTSTAMP:{stamp}",
                f"DTSTART;VALUE=DATE:{due}",
                f"RRULE:{rrule_map.get(sub['cadence'], 'FREQ=MONTHLY')}",
                f"SUMMARY:{summary}",
                f"DESCRIPTION:{desc}",
                "BEGIN:VALARM",
                f"TRIGGER:-P{remind}D",
                "ACTION:DISPLAY",
                f"DESCRIPTION:Upcoming renewal: {summary}",
                "END:VALARM",
                "END:VEVENT",
            ]
        )

    lines.append("END:VCALENDAR")
    return "\r\n".join(lines)


def create_sample_household_data(device_id: str, device_name: str = "Home Desktop") -> dict[str, Any]:
    now = now_ms()
    today = today_iso()
    members = [
        {"id": "member_primary", "name": "Alex", "color": "#10b981", "sharePercent": 55.0, "updatedAt": now, "deviceId": device_id},
        {"id": "member_partner", "name": "Sam", "color": "#38bdf8", "sharePercent": 45.0, "updatedAt": now, "deviceId": device_id},
    ]

    sample_bank_id = "bank_sample_checking"
    sample_cc_id = "cc_sample_visa"

    def tx(
        days_ago: int,
        merchant: str,
        amt: float,
        ttype: str,
        cid: str,
        mid: str,
        split: str,
        note: str = "",
        trip: str = "",
        bank_id: str = "",
        card_id: str = "",
    ) -> dict[str, Any]:
        return {
            "id": generate_id("tx"),
            "date": add_days_iso(today, -days_ago),
            "merchant": merchant,
            "amount": amt,
            "type": ttype,
            "categoryId": cid,
            "creditCardId": card_id,
            "bankId": bank_id,
            "paidByMemberId": mid,
            "splitMode": split,
            "note": note,
            "tripTag": trip,
            "updatedAt": now,
            "deviceId": device_id,
        }

    transactions = [
        tx(12, "Employer Payroll", 3450.0, "income", "cat_income_salary", "member_primary", "shared", "Biweekly salary", bank_id=sample_bank_id),
        tx(11, "Employer Payroll (Sam)", 2850.0, "income", "cat_income_salary", "member_partner", "shared", "Biweekly salary", bank_id=sample_bank_id),
        tx(10, "Oakwood Apartments Rent", 1480.0, "expense", "cat_housing", "member_primary", "shared", "Monthly rent", bank_id=sample_bank_id),
        tx(9, "Trader Joes Market", 134.65, "expense", "cat_groceries", "member_partner", "shared", "Weekly groceries", card_id=sample_cc_id),
        tx(8, "City Fiber Internet", 69.99, "expense", "cat_utilities", "member_primary", "shared", "Gigabit fiber", bank_id=sample_bank_id),
        tx(7, "Netflix Standard", 17.99, "expense", "cat_subscriptions", "member_primary", "shared", "Up from 15.49", card_id=sample_cc_id),
        tx(37, "Netflix Standard", 15.49, "expense", "cat_subscriptions", "member_primary", "shared", "Prior month", card_id=sample_cc_id),
        tx(6, "Cloud Photo Storage", 9.99, "expense", "cat_subscriptions", "member_partner", "shared", "Recurring cloud plan", card_id=sample_cc_id),
        tx(36, "Cloud Photo Storage", 9.99, "expense", "cat_subscriptions", "member_partner", "shared", "Recurring cloud plan", card_id=sample_cc_id),
        tx(5, "Shell Fuel Station", 54.20, "expense", "cat_transport", "member_primary", "shared", "Highway fill-up", "Coast-Trip", card_id=sample_cc_id),
        tx(4, "Harbor Coffee Roasters", 12.80, "expense", "cat_dining", "member_partner", "personal", "Morning lattes", "Coast-Trip", card_id=sample_cc_id),
        tx(3, "Costco Wholesale", 218.40, "expense", "cat_groceries", "member_primary", "shared", "Bulk supplies", card_id=sample_cc_id),
        tx(2, "Neighborhood Pharmacy", 28.50, "expense", "cat_health", "member_partner", "shared", "Pharmacy", card_id=sample_cc_id),
        tx(1, "Chipotle Grill", 24.90, "expense", "cat_dining", "member_primary", "shared", "Quick dinner", card_id=sample_cc_id),
    ]

    subscriptions = [
        {
            "id": generate_id("sub"),
            "name": "Oakwood Apartments Rent",
            "amount": 1480.0,
            "cadence": "monthly",
            "nextDueDate": add_days_iso(today, 18),
            "categoryId": "cat_housing",
            "paidByMemberId": "member_primary",
            "splitMode": "shared",
            "kind": "bill",
            "status": "active",
            "reminderDaysBefore": 5,
            "note": "Monthly auto-draft",
            "updatedAt": now,
            "deviceId": device_id,
        },
        {
            "id": generate_id("sub"),
            "name": "Spotify Duo",
            "amount": 16.99,
            "previousAmount": 14.99,
            "cadence": "monthly",
            "nextDueDate": add_days_iso(today, 4),
            "categoryId": "cat_subscriptions",
            "paidByMemberId": "member_partner",
            "splitMode": "shared",
            "kind": "subscription",
            "status": "active",
            "reminderDaysBefore": 3,
            "note": "Price increased by $2/mo",
            "updatedAt": now,
            "deviceId": device_id,
        },
        {
            "id": generate_id("sub"),
            "name": "City Electric & Gas",
            "amount": 142.0,
            "cadence": "monthly",
            "nextDueDate": add_days_iso(today, 9),
            "categoryId": "cat_utilities",
            "paidByMemberId": "member_primary",
            "splitMode": "shared",
            "kind": "bill",
            "status": "active",
            "reminderDaysBefore": 3,
            "note": "Winter estimate",
            "updatedAt": now,
            "deviceId": device_id,
        },
        {
            "id": generate_id("sub"),
            "name": "Streaming Sports Pass (Trial)",
            "amount": 29.99,
            "cadence": "monthly",
            "nextDueDate": add_days_iso(today, 3),
            "categoryId": "cat_subscriptions",
            "paidByMemberId": "member_primary",
            "splitMode": "personal",
            "kind": "subscription",
            "status": "trial",
            "reminderDaysBefore": 2,
            "note": "Cancel before renewal if unused!",
            "updatedAt": now,
            "deviceId": device_id,
        },
        {
            "id": generate_id("sub"),
            "name": "Annual Warehouse Membership",
            "amount": 120.0,
            "cadence": "annual",
            "nextDueDate": add_days_iso(today, 22),
            "categoryId": "cat_subscriptions",
            "paidByMemberId": "member_partner",
            "splitMode": "shared",
            "kind": "subscription",
            "status": "watchlist",
            "reminderDaysBefore": 7,
            "note": "Review annual value",
            "updatedAt": now,
            "deviceId": device_id,
        },
    ]

    return {
        "schemaVersion": 1,
        "transactions": transactions,
        "subscriptions": subscriptions,
        "categories": create_default_categories(device_id),
        "rules": create_default_rules(device_id),
        "members": members,
        "banks": [
            {
                "id": sample_bank_id,
                "name": "Sample Checking Bank",
                "accountType": "Checking",
                "last4": "4821",
                "anchorBalance": 1850.0,
                "anchorDate": "",
                "address": "100 Main St, Suite 200",
                "phone": "(800) 555-0199",
                "email": "support@example-bank.local",
                "website": "https://www.example.com",
                "lastImportedAt": "",
                "updatedAt": now,
                "deviceId": device_id,
            },
            {
                "id": "bank_sample_savings",
                "name": "High-Yield Savings",
                "accountType": "Savings",
                "last4": "9910",
                "anchorBalance": 6500.0,
                "anchorDate": "",
                "address": "",
                "phone": "",
                "email": "",
                "website": "",
                "lastImportedAt": "",
                "updatedAt": now,
                "deviceId": device_id,
            },
            {
                "id": "bank_sample_cd",
                "name": "12-Month CD",
                "accountType": "CD",
                "last4": "2210",
                "anchorBalance": 10000.0,
                "anchorDate": "",
                "address": "",
                "phone": "",
                "email": "",
                "website": "",
                "lastImportedAt": "",
                "updatedAt": now,
                "deviceId": device_id,
            },
        ],
        "creditCards": [
            {
                "id": "cc_sample_visa",
                "name": "Everyday Rewards Visa",
                "last4": "1234",
                "closingDate": add_days_iso(today, 12),
                "cycleDays": 30,
                "address": "PO Box 15298, Wilmington, DE",
                "phone": "(800) 555-0142",
                "email": "cards@example-visa.local",
                "website": "https://www.example.com",
                "carryoverBalance": 420.50,
                "creditLimit": 6000.0,
                "apr": 19.99,
                "updatedAt": now,
                "deviceId": device_id,
            }
        ],
        "autoAccounts": [
            {
                "id": "auto_sample_loan",
                "name": "2024 Family SUV — Credit Union",
                "kind": "loan",
                "monthlyPayment": 465.0,
                "remainingBalance": 16840.0,
                "interestRate": 5.49,
                "termMonths": 60,
                "remainingPayments": 41,
                "updatedAt": now,
                "deviceId": device_id,
            }
        ],
        "transfers": [
            {
                "id": "tr_sample_1",
                "date": add_days_iso(today, -5),
                "fromAccountId": sample_bank_id,
                "toAccountId": "bank_sample_savings",
                "amount": 500.0,
                "purpose": "Monthly emergency fund savings",
                "updatedAt": now,
                "deviceId": device_id,
            }
        ],
        "fixedIncomes": [],
        "receipts": [],
        "settings": {
            "currency": "USD",
            "currencySymbol": "$",
            "startingBalance": 1850.0,
            "deviceId": device_id,
            "deviceName": device_name,
            "lastSyncedAt": None,
            "lastSyncSummary": "",
            "lastSyncDeviceName": "",
            "activeTripTag": "",
            "syncFolderPath": "",
            "downloadsFolderPath": str(Path.home() / "Downloads"),
            "bankStatementsDir": "",
            "cardStatementsDir": "",
            "lastReceiptFolder": "",
            "lastInvoiceFolder": "",
            "brokerageStocksApprox": 0.0,
            "iraStocksApprox": 0.0,
            "rothIraStocksApprox": 0.0,
            "regularCategoriesSeeded": True,
            "regularCategoriesSeededV2": True,
            "regularCategoriesSeededV3": True,
            "regularCategoriesSeededV4": True,
            "regularCategoriesSeededV5": True,
            "regularCategoriesSeededV6": True,
            "regularCategoriesSeededV7": True,
            "regularCategoriesSeededV8": True,
            "lockEnabled": False,
            "lockSalt": "",
            "lockVerifier": "",
            "updatedAt": now,
        },
    }


def normalize_bank_url(raw_url: str) -> str:
    """Validate and normalize a bank or credit card website URL (http/https only)."""
    cleaned = raw_url.strip()
    if not cleaned:
        return ""
    if not re.match(r"^https?://", cleaned, re.I):
        cleaned = f"https://{cleaned}"
    if not re.match(r"^https?://[a-zA-Z0-9.-]+(?::\d+)?(?:[/?#].*)?$", cleaned):
        raise ValueError("Please enter a valid website URL (e.g. https://online.mybank.com).")
    return cleaned


def detect_installed_browsers() -> list[dict[str, str]]:
    """Detects locally installed desktop browsers on Windows without any network calls."""
    browsers: list[dict[str, str]] = [
        {"name": "System Default Browser", "exe": "", "family": "default"}
    ]
    if sys.platform != "win32":
        return browsers

    pf = os.environ.get("ProgramFiles", r"C:\Program Files")
    pf86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    local = os.environ.get("LOCALAPPDATA", "")

    candidates = [
        (
            "Microsoft Edge",
            "chromium",
            [
                Path(pf86) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
                Path(pf) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
            ],
        ),
        (
            "Google Chrome",
            "chromium",
            [
                Path(pf) / "Google" / "Chrome" / "Application" / "chrome.exe",
                Path(pf86) / "Google" / "Chrome" / "Application" / "chrome.exe",
                Path(local) / "Google" / "Chrome" / "Application" / "chrome.exe",
            ],
        ),
        (
            "Mozilla Firefox",
            "firefox",
            [
                Path(pf) / "Mozilla Firefox" / "firefox.exe",
                Path(pf86) / "Mozilla Firefox" / "firefox.exe",
            ],
        ),
        (
            "Brave",
            "chromium",
            [
                Path(pf) / "BraveSoftware" / "Brave-Browser" / "Application" / "brave.exe",
                Path(pf86) / "BraveSoftware" / "Brave-Browser" / "Application" / "brave.exe",
                Path(local) / "BraveSoftware" / "Brave-Browser" / "Application" / "brave.exe",
            ],
        ),
        (
            "Vivaldi",
            "chromium",
            [
                Path(local) / "Vivaldi" / "Application" / "vivaldi.exe",
                Path(pf) / "Vivaldi" / "Application" / "vivaldi.exe",
            ],
        ),
        (
            "Opera",
            "chromium",
            [
                Path(local) / "Programs" / "Opera" / "opera.exe",
                Path(pf) / "Opera" / "opera.exe",
            ],
        ),
    ]
    for name, family, paths in candidates:
        for p in paths:
            if str(p) and p.exists() and p.is_file():
                browsers.append({"name": name, "exe": str(p), "family": family})
                break
    return browsers


def launch_url_in_preferred_browser(
    raw_url: str,
    browser_name: str = "System Default Browser",
    custom_exe: str = "",
    dock_rect: tuple[int, int, int, int] | None = None,
) -> str:
    """
    Opens a bank/credit card website in the user's preferred local browser.
    When `dock_rect=(x, y, w, h)` is provided, Chromium browsers launch directly
    positioned into the right-hand side-by-side workspace pane alongside ClearBudget.
    """
    safe_url = normalize_bank_url(raw_url)
    if not safe_url:
        raise ValueError("Please enter a website URL first (e.g. https://www.chase.com).")

    exe_path = ""
    family = "default"
    if browser_name == "Custom Browser..." and custom_exe.strip():
        cp = Path(custom_exe.strip())
        if cp.exists() and cp.is_file():
            exe_path = str(cp)
            low = cp.name.lower()
            family = "firefox" if "firefox" in low else ("chromium" if any(k in low for k in ("chrome", "edge", "brave", "vivaldi", "opera")) else "custom")
    else:
        for b in detect_installed_browsers():
            if b["name"] == browser_name:
                exe_path = b["exe"]
                family = b["family"]
                break

    if exe_path:
        cmd: list[str] = [exe_path]
        if family == "chromium":
            cmd.append("--new-window")
            if dock_rect is not None:
                rx, ry, rw, rh = dock_rect
                cmd.append(f"--window-position={rx},{ry}")
                cmd.append(f"--window-size={rw},{rh}")
            cmd.append(safe_url)
        elif family == "firefox":
            cmd.extend(["-new-window", safe_url])
        else:
            cmd.append(safe_url)
        subprocess.Popen(cmd, close_fds=True)
        return f"Opened {safe_url} in {browser_name}."

    # System Default Browser fallback
    if hasattr(os, "startfile"):
        try:
            os.startfile(safe_url)  # type: ignore[attr-defined]
            return f"Opened {safe_url} in System Default Browser."
        except OSError:
            pass
    if sys.platform == "win32":
        subprocess.Popen(["cmd", "/c", "start", "", safe_url], shell=False)
        return f"Opened {safe_url} in System Default Browser."
    raise OSError("Could not launch a system browser on this platform.")


def scan_downloads_for_statements(
    folder: Path,
    rules: list[dict[str, Any]],
    categories: list[dict[str, Any]],
    existing_txs: list[dict[str, Any]],
    max_files: int = 20,
) -> list[dict[str, Any]]:
    """
    Scans a local Downloads folder for bank statement files (.csv, .ofx, .qfx).
    Plain-text data only — zero network calls, zero code execution, zero trackers.
    """
    if not folder.exists() or not folder.is_dir():
        return []

    candidates: list[Path] = []
    for ext in ("*.csv", "*.ofx", "*.qfx"):
        for f in folder.glob(ext):
            # Ignore ClearBudget's own exported CSV ledgers
            if f.name.lower().startswith("clearbudget-"):
                continue
            if f.is_file():
                candidates.append(f)

    candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    results: list[dict[str, Any]] = []

    for fpath in candidates[:max_files]:
        try:
            rows = parse_bank_statement_file(fpath, rules, categories, existing_txs)
        except Exception:
            continue
        if not rows:
            continue
        new_count = sum(1 for r in rows if not r["isDuplicate"])
        dup_count = len(rows) - new_count
        mtime = dt.datetime.fromtimestamp(fpath.stat().st_mtime).strftime("%Y-%m-%d %H:%M")
        results.append(
            {
                "path": str(fpath),
                "name": fpath.name,
                "modifiedAt": mtime,
                "totalRows": len(rows),
                "newRows": new_count,
                "duplicateRows": dup_count,
                "rows": rows,
            }
        )
    return results


# ---------------------------------------------------------------------------
# Private Multi-User Household Profiles (100% Local Username + Password)
# ---------------------------------------------------------------------------
def load_profiles(vault_dir: Path) -> list[dict[str, Any]]:
    """Loads local private household user profiles from profiles.json."""
    pf = vault_dir / "profiles.json"
    if not pf.exists():
        return []
    try:
        raw = json.loads(pf.read_text(encoding="utf-8"))
        if isinstance(raw, list):
            return [p for p in raw if isinstance(p, dict) and p.get("username")]
    except Exception:
        pass
    return []


def save_profiles(vault_dir: Path, profiles: list[dict[str, Any]]) -> None:
    """Persists local private user profiles safely to profiles.json."""
    vault_dir.mkdir(parents=True, exist_ok=True)
    pf = vault_dir / "profiles.json"
    tmp = pf.with_suffix(".tmp")
    tmp.write_text(json.dumps(profiles, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(pf)


def create_user_profile(
    vault_dir: Path,
    username: str,
    password: str,
    adopt_existing_vault: bool = False,
) -> dict[str, Any]:
    """
    Creates a private local user profile with PBKDF2-SHA256 password verification.
    Each household member/roommate gets their own completely isolated vault file.
    """
    uname = username.strip()
    if len(uname) < 2:
        raise ValueError("Username must be at least 2 characters.")
    if len(password) < 4:
        raise ValueError("Password must be at least 4 characters.")

    profiles = load_profiles(vault_dir)
    if any(p["username"].lower() == uname.lower() for p in profiles):
        raise ValueError(f"User '{uname}' already exists on this computer.")

    pid = generate_id("usr")
    salt, verifier = create_lock_verifier(password)
    vault_name = f"vault_{pid}.json"
    vault_file = vault_dir / vault_name

    default_vault = vault_dir / "clearbudget-vault.json"
    if adopt_existing_vault and default_vault.exists() and not vault_file.exists():
        vault_dir.mkdir(parents=True, exist_ok=True)
        vault_file.write_text(default_vault.read_text(encoding="utf-8"), encoding="utf-8")
    else:
        save_vault(create_empty_data(f"{uname}'s Desktop"), vault_file)

    profile = {
        "id": pid,
        "username": uname,
        "salt": salt,
        "verifier": verifier,
        "vaultFile": vault_name,
        "createdAt": now_ms(),
    }
    profiles.append(profile)
    save_profiles(vault_dir, profiles)
    return profile


def authenticate_user_profile(
    vault_dir: Path, username: str, password: str
) -> dict[str, Any] | None:
    """Verifies local username + password against PBKDF2-SHA256 verifier."""
    uname = username.strip().lower()
    for p in load_profiles(vault_dir):
        if str(p.get("username", "")).strip().lower() == uname:
            if verify_lock_passphrase(password, p.get("salt", ""), p.get("verifier", "")):
                return p
            return None
    return None


def delete_user_profile(vault_dir: Path, profile_id: str, delete_vault_file: bool = False) -> bool:
    """Removes a local user profile from profiles.json."""
    profiles = load_profiles(vault_dir)
    target = next((p for p in profiles if p.get("id") == profile_id), None)
    if not target:
        return False
    remaining = [p for p in profiles if p.get("id") != profile_id]
    save_profiles(vault_dir, remaining)
    if delete_vault_file:
        vf = vault_dir / str(target.get("vaultFile", ""))
        if vf.exists() and vf.is_file():
            try:
                vf.unlink()
            except OSError:
                pass
    return True


def get_profile_vault_path(vault_dir: Path, profile: dict[str, Any] | None) -> Path:
    if profile and profile.get("vaultFile"):
        return vault_dir / str(profile["vaultFile"])
    return vault_dir / "clearbudget-vault.json"


def _occurrences_in_month(
    month_key: str, frequency: str, due_day: int = 0, next_due_date: str = ""
) -> list[str]:
    """Return ISO dates inside `month_key` (YYYY-MM) where a recurring item occurs."""
    year, month = map(int, month_key.split("-"))
    m_start = dt.date(year, month, 1)
    nxt_m = month + 1 if month < 12 else 1
    nxt_y = year if month < 12 else year + 1
    m_end = dt.date(nxt_y, nxt_m, 1) - dt.timedelta(days=1)
    start_iso = m_start.isoformat()
    end_iso = m_end.isoformat()

    raw_next = str(next_due_date or "").strip()
    if raw_next:
        try:
            anchor = dt.date.fromisoformat(raw_next)
        except ValueError:
            anchor = None
        if anchor is not None:
            cursor = anchor.isoformat()
            # Walk backward if anchor is after m_end? Only project forward from anchor or within window
            if cursor <= end_iso:
                guard = 0
                while cursor < start_iso and guard < 240:
                    cursor = advance_by_cadence(cursor, frequency)
                    guard += 1
                dates: list[str] = []
                guard = 0
                while cursor <= end_iso and guard < 10:
                    if cursor >= start_iso:
                        dates.append(cursor)
                    cursor = advance_by_cadence(cursor, frequency)
                    guard += 1
                return dates
            return []

    if 1 <= due_day <= 31:
        cursor = dt.date(year, month, min(due_day, m_end.day)).isoformat()
        dates = []
        guard = 0
        while cursor <= end_iso and guard < 10:
            if cursor >= start_iso:
                dates.append(cursor)
            cursor = advance_by_cadence(cursor, frequency)
            guard += 1
        return dates
    return []


def compute_fixed_income_summary(
    data: dict[str, Any], month_key: str | None = None
) -> dict[str, Any]:
    """
    Aggregates Fixed / Recurring Income sources (Social Security, Tenant Rents,
    Regular Salary, etc.), separates them from One-Time / Variable income, and
    prevents double-counting once an actual bank deposit posts in `month_key`.
    """
    mk = month_key or today_iso()[:7]
    active_fixed = sorted(
        [fi for fi in data.get("fixedIncomes", []) if not fi.get("deletedAt")],
        key=lambda x: str(x.get("name", "")).lower(),
    )
    actual_incomes = [
        t
        for t in data.get("transactions", [])
        if not t.get("deletedAt") and t.get("type") == "income" and str(t.get("date", "")).startswith(mk)
    ]
    actual_total = round_money(sum(float(t.get("amount", 0.0)) for t in actual_incomes))

    monthly_fixed_total = 0.0
    expected_this_month = 0.0
    received_fixed_this_month = 0.0
    remaining_fixed_this_month = 0.0
    claimed_tx_ids: set[str] = set()
    rows: list[dict[str, Any]] = []

    for fi in active_fixed:
        amt = round_money(max(0.0, float(fi.get("amount", 0.0))))
        if amt <= 0:
            continue
        freq = str(fi.get("frequency") or "monthly")
        due_day = int(fi.get("dueDay") or 0)
        next_due = str(fi.get("nextDueDate") or "").strip()
        monthly_eq = round_money(to_monthly_equivalent(amt, freq))
        monthly_fixed_total = round_money(monthly_fixed_total + monthly_eq)

        occ_dates = _occurrences_in_month(mk, freq, due_day, next_due)
        if occ_dates:
            expected_amt = round_money(amt * len(occ_dates))
        elif due_day == 0 and not next_due:
            expected_amt = monthly_eq
        else:
            # Explicit nextDueDate falls in a different month (e.g. quarterly/annual)
            expected_amt = 0.0

        fi_id = str(fi.get("id", ""))
        fi_bank = str(fi.get("bankId") or "")
        fi_tokens = _merchant_tokens(str(fi.get("name", "")))

        matched_sum = 0.0
        for tx in actual_incomes:
            tid = tx["id"]
            if tid in claimed_tx_ids:
                continue
            tx_amt = round_money(float(tx.get("amount", 0.0)))
            same_link = bool(fi_id and tx.get("fixedIncomeId") == fi_id)
            same_amt = abs(tx_amt - amt) <= 0.01
            same_bank = bool(fi_bank and tx.get("bankId") == fi_bank)
            token_overlap = bool(fi_tokens & _merchant_tokens(str(tx.get("merchant", ""))))
            if same_link or (same_amt and (same_bank or token_overlap or not fi_bank)):
                claimed_tx_ids.add(tid)
                matched_sum = round_money(matched_sum + tx_amt)
                if matched_sum >= expected_amt - 0.01:
                    break

        pending_amt = round_money(max(0.0, expected_amt - matched_sum))
        expected_this_month = round_money(expected_this_month + expected_amt)
        received_fixed_this_month = round_money(received_fixed_this_month + min(expected_amt, matched_sum))
        remaining_fixed_this_month = round_money(remaining_fixed_this_month + pending_amt)

        rows.append(
            {
                "fixedIncome": fi,
                "monthlyEquivalent": monthly_eq,
                "expectedThisMonth": expected_amt,
                "receivedThisMonth": round_money(min(expected_amt, matched_sum)),
                "remainingThisMonth": pending_amt,
                "occurrences": occ_dates,
            }
        )

    one_time_total = round_money(max(0.0, actual_total - received_fixed_this_month))
    projected_month_income = round_money(actual_total + remaining_fixed_this_month)
    fixed_costs_monthly = compute_fixed_costs_summary(data)["totalMonthlyFixed"]
    projected_next_month_net = round_money(monthly_fixed_total - fixed_costs_monthly)

    return {
        "monthKey": mk,
        "count": len(rows),
        "monthlyFixedIncome": monthly_fixed_total,
        "expectedThisMonth": expected_this_month,
        "receivedFixedThisMonth": received_fixed_this_month,
        "remainingFixedThisMonth": remaining_fixed_this_month,
        "actualIncomeThisMonth": actual_total,
        "oneTimeIncomeThisMonth": one_time_total,
        "projectedMonthIncome": projected_month_income,
        "monthlyFixedCosts": fixed_costs_monthly,
        "projectedNextMonthNet": projected_next_month_net,
        "rows": rows,
    }


def get_upcoming_fixed_incomes(
    data: dict[str, Any], horizon_days: int = 35, from_iso: str | None = None
) -> list[dict[str, Any]]:
    """Returns upcoming expected Fixed / Recurring Income deposits within `horizon_days`."""
    start = dt.date.fromisoformat(from_iso or today_iso())
    end = start + dt.timedelta(days=horizon_days)
    items: list[dict[str, Any]] = []

    for fi in data.get("fixedIncomes", []):
        if fi.get("deletedAt"):
            continue
        amt = round_money(float(fi.get("amount", 0.0)))
        if amt <= 0:
            continue
        freq = str(fi.get("frequency") or "monthly")
        freq_lbl = FIXED_FREQUENCY_LABEL.get(freq, "Monthly")
        raw_next = str(fi.get("nextDueDate") or "").strip()
        due_day = int(fi.get("dueDay") or 0)

        if raw_next:
            try:
                cursor = dt.date.fromisoformat(raw_next).isoformat()
            except ValueError:
                cursor = ""
            if cursor:
                guard = 0
                while cursor < start.isoformat() and guard < 120:
                    cursor = advance_by_cadence(cursor, freq)
                    guard += 1
                guard = 0
                while cursor <= end.isoformat() and guard < 12:
                    c_dt = dt.date.fromisoformat(cursor)
                    items.append(
                        {
                            "dueDate": cursor,
                            "daysUntil": (c_dt - start).days,
                            "name": str(fi.get("name", "Fixed Income")),
                            "kind": f"Fixed Income ({freq_lbl})",
                            "amount": amt,
                            "currency": str(fi.get("currency") or "USD").strip().upper(),
                            "isIncome": True,
                        }
                    )
                    cursor = advance_by_cadence(cursor, freq)
                    guard += 1
                continue

        if due_day < 1 or due_day > 31:
            continue
        nxt_m = start.month + 1 if start.month < 12 else 1
        nxt_y = start.year if start.month < 12 else start.year + 1
        last_dom = (dt.date(nxt_y, nxt_m, 1) - dt.timedelta(days=1)).day
        cursor = dt.date(start.year, start.month, min(due_day, last_dom)).isoformat()
        guard = 0
        while cursor < start.isoformat() and guard < 48:
            cursor = advance_by_cadence(cursor, freq)
            guard += 1
        guard = 0
        while cursor <= end.isoformat() and guard < 12:
            c_dt = dt.date.fromisoformat(cursor)
            items.append(
                {
                    "dueDate": cursor,
                    "daysUntil": (c_dt - start).days,
                    "name": str(fi.get("name", "Fixed Income")),
                    "kind": f"Fixed Income ({freq_lbl})",
                    "amount": amt,
                    "isIncome": True,
                }
            )
            cursor = advance_by_cadence(cursor, freq)
            guard += 1

    items.sort(key=lambda x: (x["dueDate"], str(x["name"]).lower()))
    return items


# ---------------------------------------------------------------------------
# Unified Fixed Cost & Loan / Lease Helpers on Budget Categories
# ---------------------------------------------------------------------------
def compute_fixed_costs_summary(data: dict[str, Any]) -> dict[str, Any]:
    """Aggregates monthly fixed costs (normalized by frequency, in USD) and loan balances across categories."""
    fx = get_eur_to_usd_rate(data)
    cats = [c for c in data.get("categories", []) if not c.get("deletedAt") and c.get("isFixedCost")]
    cat_monthly = round_money(
        sum(
            convert_currency(
                to_monthly_equivalent(float(c.get("monthlyBudget", 0.0)), str(c.get("frequency") or "monthly")),
                str(c.get("currency") or "USD"),
                "USD",
                fx,
            )
            for c in cats
        )
    )
    cat_loan_bal = round_money(
        sum(float(c.get("remainingBalance", 0.0)) for c in cats if c.get("fixedKind") == "loan")
    )
    auto_sum = compute_auto_summary(data)
    subs_live = [
        s for s in data.get("subscriptions", [])
        if not s.get("deletedAt") and s.get("status") not in ("cancelled", "paused")
    ]
    subs_monthly = round_money(
        sum(to_monthly_equivalent(float(s.get("amount", 0.0)), s.get("cadence", "monthly")) for s in subs_live)
    )
    return {
        "fixedCategoryCount": len(cats),
        "totalMonthlyFixed": round_money(cat_monthly + auto_sum["totalMonthlyPayment"] + subs_monthly),
        "totalRemainingLoanBalance": round_money(cat_loan_bal + auto_sum["totalRemainingLoanBalance"]),
    }


def apply_category_fixed_payment(
    data: dict[str, Any], cat_id: str, pay_date: str | None = None
) -> dict[str, Any]:
    """
    Logs a monthly payment transaction for a Fixed Cost / Loan / Lease category.
    If the category tracks a Loan or Lease, decrements remainingPayments and
    amortizes remainingBalance using its APR.
    """
    cat = next((c for c in data.get("categories", []) if c["id"] == cat_id and not c.get("deletedAt")), None)
    if not cat:
        raise ValueError("Category not found.")

    amt = round_money(float(cat.get("monthlyBudget", 0.0)))
    if amt <= 0:
        raise ValueError("Set a monthly amount greater than 0 before logging a payment.")

    now = now_ms()
    dev_id = data["settings"]["deviceId"]
    fkind = str(cat.get("fixedKind", "bill"))
    note = "Fixed cost monthly payment"

    if fkind in ("loan", "lease"):
        rem = int(cat.get("remainingPayments", 0))
        if rem > 0:
            cat["remainingPayments"] = rem - 1
        if fkind == "loan":
            bal = float(cat.get("remainingBalance", 0.0))
            apr = float(cat.get("interestRate", 0.0))
            monthly_interest = bal * (apr / 100.0 / 12.0) if apr > 0 else 0.0
            principal = max(0.0, amt - monthly_interest)
            cat["remainingBalance"] = round_money(max(0.0, bal - principal))
            note = f"Loan payment (Bal: {cat['remainingBalance']:.2f}, {cat.get('remainingPayments', 0)} left)"
        else:
            note = f"Lease payment ({cat.get('remainingPayments', 0)} left)"
        cat["updatedAt"] = now
        cat["deviceId"] = dev_id

    tx = {
        "id": generate_id("tx"),
        "date": pay_date or today_iso(),
        "merchant": cat["name"],
        "amount": amt,
        "type": "expense",
        "categoryId": cat["id"],
        "paidByMemberId": "member_primary",
        "splitMode": "personal",
        "note": note,
        "updatedAt": now,
        "deviceId": dev_id,
    }
    data["transactions"].insert(0, tx)
    return tx


# ---------------------------------------------------------------------------
# Profit & Loss Style Budget Sheet (Income / Revenues + Itemized Expenses)
# ---------------------------------------------------------------------------
BUDGET_REGULAR_GROUP_CODES: dict[str, int] = {
    "general": 3100,
    "taxes": 3300,
    "insurance": 3500,
    "home": 3700,
    "vehicle": 3900,
}


def get_category_account_codes(data: dict[str, Any]) -> dict[str, str]:
    """
    Returns {category_id: account_code} matching the exact Budget Statement Chart of Accounts:
      - 2000s (2010, 2020, ...): Fixed / Recurring Monthly Expenses
      - 3100s (3110, 3120, ...): Regular Expenses — GENERAL
      - 3300s (3310, 3320, ...): Regular Expenses — TAXES
      - 3500s (3510, 3520, ...): Regular Expenses — INSURANCE
      - 3700s (3710, 3720, ...): Regular Expenses — HOME
      - 3900s (3910, 3920, ...): Regular Expenses — VEHICLE
    """
    codes: dict[str, str] = {}
    cats = [c for c in data.get("categories", []) if not c.get("deletedAt") and c.get("kind", "expense") == "expense"]

    fx_cats = [c for c in cats if bool(c.get("isFixedCost", False))]
    fx_cats.sort(key=lambda c: (_FIXED_ORDER_BY_ID.get(c["id"], 999), str(c.get("name", "")).lower()))
    for i, c in enumerate(fx_cats):
        codes[c["id"]] = str(2000 + (i + 1) * 10)

    reg_cats = [c for c in cats if not bool(c.get("isFixedCost", False))]
    for g_idx, (g_key, _g_title, _g_sub) in enumerate(BUDGET_REGULAR_GROUPS):
        g_base = BUDGET_REGULAR_GROUP_CODES.get(g_key, 4200 + g_idx * 200)
        g_cats = [c for c in reg_cats if infer_budget_group(c) == g_key]
        g_cats.sort(key=lambda c: (_REGULAR_ORDER_BY_ID.get(c["id"], 999), str(c.get("name", "")).lower()))
        for r_idx, c in enumerate(g_cats):
            codes[c["id"]] = str(g_base + (r_idx + 1) * 10)
    return codes


def compute_budget_pnl_sheet(
    data: dict[str, Any],
    period_mode: str = "monthly",
    month_key: str | None = None,
    exclude_stocks: bool = False,
) -> dict[str, Any]:
    """
    Builds a classic Profit & Loss style Budget Sheet:
      - Section 1 (Top): Income / Revenues (Fixed Recurring + One-Time / Variable)
      - Section 2 (Below): Itemized Expenses (Fixed Recurring + Regular Day-to-Day)
      - Bottom Line: Net Surplus / (Deficit) & Savings Rate %
    Supports `period_mode`: "monthly", "ytd", or "annual".
    """
    mk = month_key or today_iso()[:7]
    year, month = map(int, mk.split("-"))
    mode = (period_mode or "monthly").strip().lower()
    if mode not in ("monthly", "quarterly", "ytd", "annual"):
        mode = "monthly"

    month_names = [
        "January", "February", "March", "April", "May", "June",
        "July", "August", "September", "October", "November", "December",
    ]
    m_name = month_names[max(0, min(11, month - 1))]
    if mode == "monthly":
        period_months = [mk]
        mult = 1
        period_label = f"{m_name} {year}"
    elif mode == "quarterly":
        q = ((month - 1) // 3) + 1
        q_start = (q - 1) * 3 + 1
        period_months = [f"{year:04d}-{m:02d}" for m in range(q_start, q_start + 3)]
        mult = 3
        period_label = f"Q{q} {year}"
    elif mode == "ytd":
        period_months = [f"{year:04d}-{m:02d}" for m in range(1, month + 1)]
        mult = month
        period_label = f"{year} Year-to-Date (Jan – {m_name[:3]})"
    else:
        period_months = [f"{year:04d}-{m:02d}" for m in range(1, 13)]
        mult = 12
        period_label = f"{year} Annual Projection (12 Months)"

    month_set = set(period_months)
    active_txs = [
        t
        for t in data.get("transactions", [])
        if not t.get("deletedAt") and str(t.get("date", ""))[:7] in month_set
    ]

    # --- SECTION 1: INCOME / REVENUES ---
    active_fixed_inc = sorted(
        [fi for fi in data.get("fixedIncomes", []) if not fi.get("deletedAt")],
        key=lambda x: str(x.get("name", "")).lower(),
    )
    actual_incomes = [t for t in active_txs if t.get("type") == "income"]
    claimed_inc_ids: set[str] = set()

    fixed_income_rows: list[dict[str, Any]] = []
    for fi in active_fixed_inc:
        amt = round_money(max(0.0, float(fi.get("amount", 0.0))))
        if amt <= 0:
            continue
        freq = str(fi.get("frequency") or "monthly")
        flbl = FIXED_FREQUENCY_LABEL.get(freq, "Monthly")
        monthly_eq = round_money(to_monthly_equivalent(amt, freq))
        if mode == "monthly":
            occ = _occurrences_in_month(mk, freq, int(fi.get("dueDay") or 0), str(fi.get("nextDueDate") or ""))
            budgeted = round_money(amt * len(occ)) if occ else (
                monthly_eq if (int(fi.get("dueDay") or 0) == 0 and not str(fi.get("nextDueDate") or "").strip()) else 0.0
            )
        else:
            budgeted = round_money(monthly_eq * mult)

        fi_id = str(fi.get("id", ""))
        fi_bank = str(fi.get("bankId") or "")
        fi_tokens = _merchant_tokens(str(fi.get("name", "")))
        actual_for_fi = 0.0
        for tx in actual_incomes:
            tid = tx["id"]
            if tid in claimed_inc_ids:
                continue
            tx_amt = round_money(float(tx.get("amount", 0.0)))
            same_link = bool(fi_id and tx.get("fixedIncomeId") == fi_id)
            same_amt = abs(tx_amt - amt) <= 0.01
            same_bank = bool(fi_bank and tx.get("bankId") == fi_bank)
            token_overlap = bool(fi_tokens & _merchant_tokens(str(tx.get("merchant", ""))))
            if same_link or (same_amt and (same_bank or token_overlap or not fi_bank)):
                claimed_inc_ids.add(tid)
                actual_for_fi = round_money(actual_for_fi + tx_amt)

        fixed_income_rows.append(
            {
                "id": fi_id,
                "name": str(fi.get("name", "Fixed Income")),
                "detail": f"{fi.get('incomeKind', 'Fixed')} · {flbl}",
                "budgeted": budgeted,
                "actual": actual_for_fi,
                "variance": round_money(actual_for_fi - budgeted),
                "rowKind": "fixed_income",
            }
        )

    # Group unclaimed actual income entries (One-Time / Variable) by label
    one_time_groups: dict[str, dict[str, Any]] = {}
    for tx in actual_incomes:
        if tx["id"] in claimed_inc_ids:
            continue
        lbl = str(tx.get("merchant") or tx.get("incomeKind") or "Other Income").strip()
        ik = str(tx.get("incomeKind") or "One-Time / Variable")
        key = lbl.lower()
        if key not in one_time_groups:
            one_time_groups[key] = {
                "id": tx["id"],
                "name": lbl,
                "detail": f"{ik} (One-Time)",
                "budgeted": 0.0,
                "actual": 0.0,
                "variance": 0.0,
                "rowKind": "onetime_income",
            }
        one_time_groups[key]["actual"] = round_money(one_time_groups[key]["actual"] + float(tx.get("amount", 0.0)))
        one_time_groups[key]["variance"] = one_time_groups[key]["actual"]
    one_time_income_rows = sorted(one_time_groups.values(), key=lambda r: str(r["name"]).lower())

    # Group ALL income into the exact Budget Statement rows:
    # Always show Pay, Social Security / Pension, Interests, Rents, Stock Sales (Brokerage), Stock Sales (IRA)
    def _canon_income_label(raw_kind: str) -> str:
        s = (raw_kind or "").strip().lower()
        if s in ("pay", "pay / salary", "salary", "salary & paycheck"):
            return "Pay"
        if "social security" in s or "pension" in s:
            return "Social Security / Pension"
        if "interest" in s or "dividend" in s:
            return "Interest / Dividends"
        if "rent" in s:
            return "Rents"
        if "stock sale" in s and "ira" in s:
            return "Stock Sales (IRA)"
        if "stock sale" in s:
            return "Stock Sales (Brokerage)"
        return raw_kind.strip() or "Other Income"

    core_income_order = [
        "Pay",
        "Social Security / Pension",
        "Interest / Dividends",
        "Rents",
        "Stock Sales (Brokerage)",
        "Stock Sales (IRA)",
    ]
    inc_by_type: dict[str, dict[str, Any]] = {
        lbl.lower(): {
            "id": "",
            "name": lbl,
            "budgeted": 0.0,
            "actual": 0.0,
            "count": 0,
            "rowKind": "fixed_income",
        }
        for lbl in core_income_order
    }
    for fi_r in fixed_income_rows:
        fi_obj = next((x for x in active_fixed_inc if x["id"] == fi_r["id"]), {})
        ik = _canon_income_label(str(fi_obj.get("incomeKind") or "Pay"))
        key = ik.lower()
        if key not in inc_by_type:
            inc_by_type[key] = {
                "id": fi_r["id"],
                "name": ik,
                "budgeted": 0.0,
                "actual": 0.0,
                "count": 0,
                "rowKind": "fixed_income",
            }
        elif not inc_by_type[key]["id"]:
            inc_by_type[key]["id"] = fi_r["id"]
        inc_by_type[key]["budgeted"] = round_money(inc_by_type[key]["budgeted"] + fi_r["budgeted"])
        inc_by_type[key]["actual"] = round_money(inc_by_type[key]["actual"] + fi_r["actual"])
        inc_by_type[key]["count"] += 1

    for tx in actual_incomes:
        if tx["id"] in claimed_inc_ids:
            continue
        raw_ik = str(tx.get("incomeKind") or ("Pay / Salary" if tx.get("categoryId") == "cat_income_salary" else "Other Income"))
        ik = _canon_income_label(raw_ik)
        key = ik.lower()
        if key not in inc_by_type:
            inc_by_type[key] = {
                "id": tx["id"],
                "name": ik,
                "budgeted": 0.0,
                "actual": 0.0,
                "count": 0,
                "rowKind": "tx_income",
            }
        elif not inc_by_type[key]["id"]:
            inc_by_type[key]["id"] = tx["id"]
            inc_by_type[key]["rowKind"] = "tx_income"
        inc_by_type[key]["actual"] = round_money(inc_by_type[key]["actual"] + float(tx.get("amount", 0.0)))
        inc_by_type[key]["count"] += 1

    core_rank = {lbl.lower(): i for i, lbl in enumerate(core_income_order)}
    income_category_rows: list[dict[str, Any]] = []
    for key, g in sorted(inc_by_type.items(), key=lambda kv: (core_rank.get(kv[0], 99), str(kv[1]["name"]).lower())):
        bud = g["budgeted"]
        act = g["actual"]
        var = round_money(act - bud)
        if bud > 0:
            pct = int(round((act / bud) * 100.0))
            if act >= bud - 0.01:
                st = f"Received ({pct}%)"
                lvl = "under"
            elif act > 0:
                st = f"Partial ({pct}%)"
                lvl = "near"
            else:
                st = "Pending"
                lvl = "none"
        else:
            st = "Received" if act > 0 else "—"
            lvl = "under" if act > 0 else "none"
        g["variance"] = var
        g["status"] = st
        g["statusLevel"] = lvl
        income_category_rows.append(g)

    for i, g in enumerate(income_category_rows):
        g["accountCode"] = str(1000 + (i + 1) * 10)

    if exclude_stocks:
        income_category_rows = [
            g for g in income_category_rows if "stock sale" not in str(g.get("name", "")).lower()
        ]
        tot_inc_bud = round_money(sum(r["budgeted"] for r in income_category_rows))
        tot_inc_act = round_money(sum(r["actual"] for r in income_category_rows))
    else:
        tot_inc_bud = round_money(sum(r["budgeted"] for r in fixed_income_rows))
        tot_inc_act = round_money(
            sum(r["actual"] for r in fixed_income_rows) + sum(r["actual"] for r in one_time_income_rows)
        )
    tot_inc_var = round_money(tot_inc_act - tot_inc_bud)

    # --- SECTION 2: EXPENSES GROUPED BY CATEGORY (1 row per type, normalized to USD) ---
    fx_pnl = get_eur_to_usd_rate(data)
    spent_by_cat: dict[str, float] = {}
    count_by_cat: dict[str, int] = {}
    for tx in active_txs:
        tx_t = tx.get("type")
        if tx_t not in ("expense", "expense_refund"):
            continue
        cid = str(tx.get("categoryId") or "cat_other")
        tx_cur = get_tx_currency(tx, data)
        tx_rate = float(tx.get("fxEurToUsd") or fx_pnl)
        amt_usd = convert_currency(float(tx.get("amount", 0.0)), tx_cur, "USD", tx_rate)
        delta_usd = -amt_usd if tx_t == "expense_refund" else amt_usd
        spent_by_cat[cid] = round_money(spent_by_cat.get(cid, 0.0) + delta_usd)
        count_by_cat[cid] = count_by_cat.get(cid, 0) + 1

    expense_cats = sorted(
        [c for c in data.get("categories", []) if not c.get("deletedAt") and c.get("kind", "expense") == "expense"],
        key=lambda c: str(c.get("name", "")).lower(),
    )

    def _budget_status(budgeted: float, actual: float) -> tuple[int, str, str]:
        if budgeted > 0:
            pct = int(round((actual / budgeted) * 100.0))
            if actual > budgeted + 0.005:
                return pct, f"OVER BUDGET ({pct}%)", "over"
            if actual >= budgeted * 0.80:
                return pct, f"CLOSE TO LIMIT ({pct}%)", "near"
            return pct, f"Under Budget ({pct}%)", "under"
        if actual > 0:
            return 0, "No Budget Set", "near"
        return 0, "—", "none"

    fixed_expense_rows: list[dict[str, Any]] = []
    regular_expense_rows: list[dict[str, Any]] = []
    seen_cat_ids: set[str] = set()

    for cat in expense_cats:
        cid = cat["id"]
        seen_cat_ids.add(cid)
        is_fx = bool(cat.get("isFixedCost", False))
        freq = str(cat.get("frequency") or "monthly")
        flbl = FIXED_FREQUENCY_LABEL.get(freq, "Monthly")
        cat_cur = str(cat.get("currency") or "USD").strip().upper()
        base_bud = convert_currency(float(cat.get("monthlyBudget", 0.0)), cat_cur, "USD", fx_pnl)
        monthly_bud = round_money(to_monthly_equivalent(base_bud, freq) if is_fx else base_bud)
        budgeted = round_money(monthly_bud * mult)
        actual = round_money(spent_by_cat.get(cid, 0.0))
        variance = round_money(budgeted - actual)  # Positive = under budget / remaining; Negative = over budget
        pct, st_txt, st_lvl = _budget_status(budgeted, actual)
        row = {
            "id": cid,
            "name": str(cat.get("name", "Expense")),
            "detail": f"Fixed · {flbl}" if is_fx else "Regular",
            "budgetGroup": "fixed" if is_fx else infer_budget_group(cat),
            "budgeted": budgeted,
            "actual": actual,
            "variance": variance,
            "txCount": count_by_cat.get(cid, 0),
            "percentUsed": pct,
            "status": st_txt,
            "statusLevel": st_lvl,
            "rowKind": "fixed_expense" if is_fx else "regular_expense",
        }
        if is_fx:
            fixed_expense_rows.append(row)
        else:
            regular_expense_rows.append(row)

    # Sort Fixed Expenses in exact Budget Statement order (custom fixed items alphabetically after)
    fixed_expense_rows.sort(key=lambda r: (_FIXED_ORDER_BY_ID.get(r["id"], 999), str(r["name"]).lower()))
    for i, r in enumerate(fixed_expense_rows):
        r["accountCode"] = str(2000 + (i + 1) * 10)

    # Include external outgoing transfers (Wire / SWIFT / External ACH — no internal toAccountId)
    # under Regular Expenses -> GENERAL so Total Expenses & Net Profit reconcile 100% with All Expenses
    ext_transfers = [
        tr
        for tr in data.get("transfers", [])
        if not tr.get("deletedAt")
        and not str(tr.get("toAccountId") or "").strip()
        and str(tr.get("date", ""))[:7] in month_set
    ]
    if ext_transfers:
        ext_tot = round_money(
            sum(
                convert_currency(
                    float(tr.get("amount", 0.0)),
                    str(tr.get("currency") or "USD").strip().upper(),
                    "USD",
                    float(tr.get("fxEurToUsd") or fx_pnl),
                )
                for tr in ext_transfers
            )
        )
        if ext_tot > 0:
            pct, st_txt, st_lvl = _budget_status(0.0, ext_tot)
            regular_expense_rows.append(
                {
                    "id": "__ext_transfers__",
                    "name": "Wire / SWIFT / External Transfers",
                    "detail": "External Outgoing Transfer",
                    "budgetGroup": "general",
                    "budgeted": 0.0,
                    "actual": ext_tot,
                    "variance": round_money(-ext_tot),
                    "txCount": len(ext_transfers),
                    "percentUsed": pct,
                    "status": st_txt,
                    "statusLevel": st_lvl,
                    "rowKind": "regular_expense",
                }
            )

    # Include any uncategorized / deleted-category actual spend cleanly so Total Expenses always reconciles 100%
    orphan_spent = round_money(sum(v for k, v in spent_by_cat.items() if k not in seen_cat_ids))
    if orphan_spent > 0:
        regular_expense_rows.append(
            {
                "id": "",
                "name": "Uncategorized / Archived Category",
                "detail": "Regular",
                "budgetGroup": "general",
                "budgeted": 0.0,
                "actual": orphan_spent,
                "variance": round_money(-orphan_spent),
                "txCount": sum(count_by_cat.get(k, 0) for k in spent_by_cat if k not in seen_cat_ids),
                "percentUsed": 0,
                "status": "No Budget Set",
                "statusLevel": "near",
                "rowKind": "regular_expense",
            }
        )

    # Build the 5 Budget Statement Regular Expense sub-groups (3100 GENERAL, 3300 TAXES, 3500 INSURANCE, 3700 HOME, 3900 VEHICLE)
    def _is_stock_purchase_row(r: dict[str, Any]) -> bool:
        rid = str(r.get("id") or "")
        rnm = str(r.get("name") or "").lower()
        return rid in ("cat_stock_purchases_brokerage", "cat_stock_purchases_ira", "cat_stock_purchases") or "stock purchase" in rnm

    regular_expense_groups: list[dict[str, Any]] = []
    for g_idx, (g_key, g_title, g_sub_lbl) in enumerate(BUDGET_REGULAR_GROUPS):
        g_base = BUDGET_REGULAR_GROUP_CODES.get(g_key, 4100 + g_idx * 200)
        g_rows = [r for r in regular_expense_rows if r.get("budgetGroup") == g_key]
        g_rows.sort(key=lambda r: (_REGULAR_ORDER_BY_ID.get(r["id"], 999), str(r["name"]).lower()))
        for r_idx, r in enumerate(g_rows):
            r["accountCode"] = str(g_base + (r_idx + 1) * 10)
        if exclude_stocks:
            g_rows = [r for r in g_rows if not _is_stock_purchase_row(r)]
        g_bud = round_money(sum(r["budgeted"] for r in g_rows))
        g_act = round_money(sum(r["actual"] for r in g_rows))
        regular_expense_groups.append(
            {
                "groupKey": g_key,
                "groupCode": str(g_base),
                "groupTitle": g_title,
                "subtotalLabel": g_sub_lbl,
                "rows": g_rows,
                "totalBudgeted": g_bud,
                "totalActual": g_act,
                "totalVariance": round_money(g_bud - g_act),
            }
        )

    if exclude_stocks:
        regular_expense_rows = [r for r in regular_expense_rows if not _is_stock_purchase_row(r)]

    tot_fx_bud = round_money(sum(r["budgeted"] for r in fixed_expense_rows))
    tot_fx_act = round_money(sum(r["actual"] for r in fixed_expense_rows))
    tot_fx_var = round_money(tot_fx_bud - tot_fx_act)

    tot_reg_bud = round_money(sum(r["budgeted"] for r in regular_expense_rows))
    tot_reg_act = round_money(sum(r["actual"] for r in regular_expense_rows))
    tot_reg_var = round_money(tot_reg_bud - tot_reg_act)

    tot_exp_bud = round_money(tot_fx_bud + tot_reg_bud)
    tot_exp_act = round_money(tot_fx_act + tot_reg_act)
    tot_exp_var = round_money(tot_exp_bud - tot_exp_act)

    # --- BOTTOM LINE: NET SURPLUS / (DEFICIT) ---
    net_bud = round_money(tot_inc_bud - tot_exp_bud)
    net_act = round_money(tot_inc_act - tot_exp_act)
    net_var = round_money(net_act - net_bud)
    sav_rate_act = round((net_act / tot_inc_act) * 100.0, 1) if tot_inc_act > 0 else 0.0
    sav_rate_bud = round((net_bud / tot_inc_bud) * 100.0, 1) if tot_inc_bud > 0 else 0.0

    # Also build clean itemized P&L spreadsheet lines: (Category, Item, Amount)
    cat_by_id = {c["id"]: c for c in data.get("categories", [])}
    pnl_income_lines: list[dict[str, Any]] = []
    # Actual received income transactions in period (itemized)
    for tx in sorted(actual_incomes, key=lambda t: (str(t.get("incomeKind") or "Other Income").lower(), str(t.get("date", "")), str(t.get("merchant", "")).lower())):
        ik = str(tx.get("incomeKind") or ("Pay / Salary" if tx.get("categoryId") == "cat_income_salary" else "Other Income"))
        pnl_income_lines.append(
            {
                "id": tx["id"],
                "category": ik,
                "item": str(tx.get("merchant") or ik),
                "date": str(tx.get("date", "")),
                "amount": round_money(float(tx.get("amount", 0.0))),
                "rowKind": "tx_income",
            }
        )
    # Add any remaining scheduled Fixed Income not yet posted in period
    for r in fixed_income_rows:
        rem = round_money(max(0.0, r["budgeted"] - r["actual"]))
        if rem > 0.005:
            fi_obj = next((x for x in active_fixed_inc if x["id"] == r["id"]), {})
            ik = str(fi_obj.get("incomeKind") or "Fixed Income")
            pnl_income_lines.append(
                {
                    "id": r["id"],
                    "category": ik,
                    "item": f"{r['name']} (Scheduled Fixed)",
                    "date": "",
                    "amount": rem,
                    "rowKind": "fixed_income",
                }
            )
    pnl_income_lines.sort(key=lambda x: (x["category"].lower(), x["item"].lower()))
    pnl_total_income = round_money(sum(x["amount"] for x in pnl_income_lines))

    # Itemized Expense lines: actual transactions in period + any unpaid scheduled Fixed Costs
    actual_expenses = [t for t in active_txs if t.get("type") == "expense"]
    pnl_expense_lines: list[dict[str, Any]] = []
    for tx in sorted(actual_expenses, key=lambda t: (str(cat_by_id.get(t.get("categoryId", ""), {}).get("name", "Misc")).lower(), str(t.get("date", "")), str(t.get("merchant", "")).lower())):
        cobj = cat_by_id.get(tx.get("categoryId", ""), {})
        cname = str(cobj.get("name") or "Misc")
        pnl_expense_lines.append(
            {
                "id": tx["id"],
                "category": cname,
                "item": str(tx.get("merchant") or cname),
                "date": str(tx.get("date", "")),
                "amount": round_money(float(tx.get("amount", 0.0))),
                "isFixed": bool(cobj.get("isFixedCost", False)),
                "rowKind": "tx_expense",
            }
        )
    for r in fixed_expense_rows:
        rem = round_money(max(0.0, r["budgeted"] - r["actual"]))
        if rem > 0.005:
            pnl_expense_lines.append(
                {
                    "id": r["id"],
                    "category": r["name"],
                    "item": f"{r['name']} (Scheduled {r['detail']})",
                    "date": "",
                    "amount": rem,
                    "isFixed": True,
                    "rowKind": "fixed_expense",
                }
            )
    pnl_expense_lines.sort(key=lambda x: (0 if x["isFixed"] else 1, x["category"].lower(), x["item"].lower()))
    pnl_total_expenses = round_money(sum(x["amount"] for x in pnl_expense_lines))
    pnl_net = round_money(pnl_total_income - pnl_total_expenses)
    pnl_savings_pct = round((pnl_net / pnl_total_income) * 100.0, 1) if pnl_total_income > 0 else 0.0

    return {
        "periodMode": mode,
        "monthKey": mk,
        "periodLabel": period_label,
        "monthsCount": mult,
        "incomeLines": pnl_income_lines,
        "expenseLines": pnl_expense_lines,
        "incomeCategoryRows": income_category_rows,
        "pnlTotalIncome": pnl_total_income,
        "pnlTotalExpenses": pnl_total_expenses,
        "pnlNet": pnl_net,
        "pnlSavingsPct": pnl_savings_pct,
        "fixedIncomeRows": fixed_income_rows,
        "oneTimeIncomeRows": one_time_income_rows,
        "totalIncomeBudgeted": tot_inc_bud,
        "totalIncomeActual": tot_inc_act,
        "totalIncomeVariance": tot_inc_var,
        "fixedExpenseRows": fixed_expense_rows,
        "regularExpenseRows": regular_expense_rows,
        "regularExpenseGroups": regular_expense_groups,
        "totalFixedExpenseBudgeted": tot_fx_bud,
        "totalFixedExpenseActual": tot_fx_act,
        "totalFixedExpenseVariance": tot_fx_var,
        "totalRegularExpenseBudgeted": tot_reg_bud,
        "totalRegularExpenseActual": tot_reg_act,
        "totalRegularExpenseVariance": tot_reg_var,
        "totalExpenseBudgeted": tot_exp_bud,
        "totalExpenseActual": tot_exp_act,
        "totalExpenseVariance": tot_exp_var,
        "netBudgeted": net_bud,
        "netActual": net_act,
        "netVariance": net_var,
        "savingsRateActualPct": sav_rate_act,
        "savingsRateBudgetedPct": sav_rate_bud,
    }


def export_budget_pnl_csv(
    data: dict[str, Any],
    out_path: Path,
    period_mode: str = "monthly",
    month_key: str | None = None,
    include_zero_rows: bool = True,
) -> int:
    """Exports the exact Budget Statement spreadsheet (Category | Item | Projected | Actual | Over/Under) to CSV."""
    pnl = compute_budget_pnl_sheet(data, period_mode=period_mode, month_key=month_key)
    rows: list[list[str]] = [
        ["", "Budget Statement", pnl["periodLabel"], "", ""],
        ["Category", "Item", "Projected", "Actual", "Over/Under"],
        ["1000", "INCOME / REVENUES", "", "", ""],
    ]
    for r in pnl["incomeCategoryRows"]:
        code = r.get("accountCode", "")
        rows.append(["", f"{code}  {r['name']}" if code else r["name"], f"{r['budgeted']:.2f}", f"{r['actual']:.2f}", f"{r['variance']:.2f}"])
    rows.append([
        "",
        "TOTAL INCOME / REVENUES",
        f"{pnl['totalIncomeBudgeted']:.2f}",
        f"{pnl['totalIncomeActual']:.2f}",
        f"{pnl['totalIncomeVariance']:.2f}",
    ])
    rows.append(["", "", "", "", ""])
    rows.append(["2000", "FIXED / RECURRING MONTHLY EXPENSES", "", "", ""])
    for r in pnl["fixedExpenseRows"]:
        if not include_zero_rows and r["budgeted"] == 0 and r["actual"] == 0:
            continue
        code = r.get("accountCode", "")
        rows.append(["", f"{code}  {r['name']}" if code else r["name"], f"{r['budgeted']:.2f}", f"{r['actual']:.2f}", f"{r['variance']:.2f}"])
    rows.append([
        "",
        "Subtotal — Fixed/Recurring Expenses",
        f"{pnl['totalFixedExpenseBudgeted']:.2f}",
        f"{pnl['totalFixedExpenseActual']:.2f}",
        f"{pnl['totalFixedExpenseVariance']:.2f}",
    ])
    rows.append(["", "", "", "", ""])
    rows.append(["3000", "REGULAR EXPENSES", "", "", ""])
    for grp in pnl["regularExpenseGroups"]:
        g_code = grp.get("groupCode", "")
        rows.append([f"{g_code}  {grp['groupTitle']}" if g_code else grp["groupTitle"], "", "", "", ""])
        for r in grp["rows"]:
            if not include_zero_rows and r["budgeted"] == 0 and r["actual"] == 0:
                continue
            code = r.get("accountCode", "")
            rows.append(["", f"{code}  {r['name']}" if code else r["name"], f"{r['budgeted']:.2f}", f"{r['actual']:.2f}", f"{r['variance']:.2f}"])
        rows.append([
            "",
            grp["subtotalLabel"],
            f"{grp['totalBudgeted']:.2f}",
            f"{grp['totalActual']:.2f}",
            f"{grp['totalVariance']:.2f}",
        ])
        rows.append(["", "", "", "", ""])
    rows.append([
        "",
        "TOTAL EXPENSES",
        f"{pnl['totalExpenseBudgeted']:.2f}",
        f"{pnl['totalExpenseActual']:.2f}",
        f"{pnl['totalExpenseVariance']:.2f}",
    ])
    rows.append([
        "",
        "NET PROFIT / (LOSS)",
        f"{pnl['netBudgeted']:.2f}",
        f"{pnl['netActual']:.2f}",
        f"{pnl['netVariance']:.2f}",
    ])

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerows(rows)
    return len(rows)


def get_budget_row_transactions(
    data: dict[str, Any],
    row_kind: str,
    item_id: str = "",
    item_name: str = "",
    period_mode: str = "monthly",
    month_key: str | None = None,
) -> list[dict[str, Any]]:
    """
    Returns the exact list of active transactions that sum into a specific Budget Sheet
    category or income row for `period_mode` ('monthly' | 'ytd' | 'annual') and `month_key`.
    """
    mk = month_key or today_iso()[:7]
    year, month = map(int, mk.split("-"))
    mode = (period_mode or "monthly").strip().lower()
    if mode not in ("monthly", "ytd", "annual"):
        mode = "monthly"

    def _in_period(date_str: str) -> bool:
        if not date_str or len(date_str) < 7:
            return False
        if mode == "monthly":
            return date_str.startswith(mk)
        if mode == "ytd":
            return date_str.startswith(f"{year:04d}-") and date_str[:7] <= mk
        return date_str.startswith(f"{year:04d}-")

    def _canon_inc(raw_kind: str) -> str:
        s = (raw_kind or "").strip().lower()
        if s in ("pay", "pay / salary", "salary", "salary & paycheck"):
            return "Pay"
        if "social security" in s or "pension" in s:
            return "Social Security / Pension"
        if "interest" in s or "dividend" in s:
            return "Interest / Dividends"
        if "rent" in s:
            return "Rents"
        if "stock sale" in s and "ira" in s:
            return "Stock Sales (IRA)"
        if "stock sale" in s:
            return "Stock Sales (Brokerage)"
        return raw_kind.strip() or "Other Income"

    active_txs = [t for t in data.get("transactions", []) if not t.get("deletedAt") and _in_period(str(t.get("date", "")))]
    if row_kind in ("fixed_expense", "regular_expense"):
        if item_id == "__ext_transfers__":
            out = []
            for tr in data.get("transfers", []):
                if tr.get("deletedAt") or str(tr.get("toAccountId") or "").strip():
                    continue
                if not _in_period(str(tr.get("date", ""))):
                    continue
                method = str(tr.get("transferMethod") or "Wire").strip()
                recip = str(tr.get("recipientName") or tr.get("purpose") or "External Transfer").strip()
                purp = str(tr.get("purpose") or "").strip()
                merch = f"{recip} ({purp})" if purp and purp.lower() != recip.lower() else recip
                out.append(
                    {
                        "id": tr["id"],
                        "_transferId": tr["id"],
                        "date": str(tr.get("date", "")),
                        "merchant": merch,
                        "amount": round_money(float(tr.get("amount", 0.0))),
                        "type": "expense",
                        "categoryId": "__ext_transfers__",
                        "bankId": str(tr.get("fromAccountId") or ""),
                        "creditCardId": "",
                        "paymentMethod": method.lower(),
                        "paymentLabel": f"{method} Transfer",
                        "updatedAt": tr.get("updatedAt", 0),
                    }
                )
        elif item_id:
            out = [t for t in active_txs if t.get("type") in ("expense", "expense_refund") and str(t.get("categoryId") or "cat_other") == item_id]
        else:
            seen_ids = {c["id"] for c in data.get("categories", []) if not c.get("deletedAt") and c.get("kind", "expense") == "expense"}
            out = [t for t in active_txs if t.get("type") in ("expense", "expense_refund") and str(t.get("categoryId") or "cat_other") not in seen_ids]
    else:
        target_lbl = _canon_inc(item_name).lower()
        fi_kind_by_id = {
            fi["id"]: _canon_inc(str(fi.get("incomeKind") or "Pay")).lower()
            for fi in data.get("fixedIncomes", [])
        }
        out = []
        for t in active_txs:
            if t.get("type") != "income":
                continue
            fi_id = str(t.get("fixedIncomeId") or "")
            if fi_id and fi_id in fi_kind_by_id:
                lbl = fi_kind_by_id[fi_id]
            else:
                cid = str(t.get("categoryId") or "")
                raw_ik = str(
                    t.get("incomeKind")
                    or (
                        "Stock Sales (Brokerage)"
                        if cid == "cat_income_stock_brokerage"
                        else (
                            "Stock Sales (IRA)"
                            if cid == "cat_income_stock_ira"
                            else ("Pay / Salary" if cid == "cat_income_salary" else "Other Income")
                        )
                    )
                )
                lbl = _canon_inc(raw_ik).lower()
            if lbl == target_lbl:
                out.append(t)

    out.sort(key=lambda t: (str(t.get("date", "")), int(t.get("updatedAt", 0))), reverse=True)
    return out


# ---------------------------------------------------------------------------
# Multi-Year Comparison: Mo/Mo, Qt/Qt, Yr/Yr vs Previous 2 Years
# ---------------------------------------------------------------------------
def compute_period_comparison(
    data: dict[str, Any],
    mode: str = "monthly",
    year: int | None = None,
    month: int | None = None,
    quarter: int | None = None,
    exclude_stocks: bool = False,
) -> dict[str, Any]:
    """
    Compares a selected period (Monthly, Quarterly, or Annual) against the
    same period in the previous 2 years (Year, Year-1, Year-2).
    All amounts are in USD ($) with live EUR conversion rate included.
    """
    today = today_iso()
    cur_y = int(year if year is not None else int(today[:4]))
    cur_m = int(month if month is not None else int(today[5:7]))
    cur_m = max(1, min(12, cur_m))
    cur_q = int(quarter if quarter is not None else (((cur_m - 1) // 3) + 1))
    cur_q = max(1, min(4, cur_q))

    m_mode = (mode or "monthly").strip().lower()
    if m_mode not in ("monthly", "quarterly", "annual"):
        m_mode = "monthly"

    short_months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    years = [cur_y, cur_y - 1, cur_y - 2]

    if m_mode == "monthly":
        mk_list = [f"{y:04d}-{cur_m:02d}" for y in years]
        col_labels = [f"{short_months[cur_m - 1]} {y}" for y in years]
        title = f"Mo / Mo Comparison  ·  {short_months[cur_m - 1]} {years[0]} vs {years[1]} vs {years[2]}"
    elif m_mode == "quarterly":
        q_m = (cur_q - 1) * 3 + 1
        mk_list = [f"{y:04d}-{q_m:02d}" for y in years]
        col_labels = [f"Q{cur_q} {y}" for y in years]
        title = f"Qt / Qt Comparison  ·  Q{cur_q} {years[0]} vs Q{cur_q} {years[1]} vs Q{cur_q} {years[2]}"
    else:
        mk_list = [f"{y:04d}-12" for y in years]
        col_labels = [f"{y}" for y in years]
        title = f"Yr / Yr Comparison  ·  {years[0]} vs {years[1]} vs {years[2]}"

    pnls = [compute_budget_pnl_sheet(data, period_mode=m_mode, month_key=mk, exclude_stocks=exclude_stocks) for mk in mk_list]

    def _delta_pack(v0: float, v1: float, v2: float) -> dict[str, Any]:
        d = round_money(v0 - v1)
        pct = round((d / abs(v1)) * 100.0, 1) if abs(v1) > 0.005 else None
        return {"cur": round_money(v0), "prev1": round_money(v1), "prev2": round_money(v2), "delta": d, "deltaPct": pct}

    # Align Income rows (1000 series)
    inc_order: list[str] = []
    inc_code_by_name: dict[str, str] = {}
    inc_vals: list[dict[str, float]] = [{}, {}, {}]
    for idx, p in enumerate(pnls):
        for r in p["incomeCategoryRows"]:
            nm = str(r["name"])
            if nm not in inc_code_by_name:
                inc_order.append(nm)
                inc_code_by_name[nm] = str(r.get("accountCode") or "")
            inc_vals[idx][nm] = round_money(float(r.get("actual", 0.0)))
    income_rows = [
        {"code": inc_code_by_name[nm], "name": nm, **_delta_pack(inc_vals[0].get(nm, 0.0), inc_vals[1].get(nm, 0.0), inc_vals[2].get(nm, 0.0))}
        for nm in inc_order
    ]

    # Align Fixed Expense rows (2000 series)
    fx_order: list[str] = []
    fx_meta: dict[str, tuple[str, str]] = {}
    fx_vals: list[dict[str, float]] = [{}, {}, {}]
    for idx, p in enumerate(pnls):
        for r in p["fixedExpenseRows"]:
            key = str(r.get("id") or r["name"])
            if key not in fx_meta:
                fx_order.append(key)
                fx_meta[key] = (str(r.get("accountCode") or ""), str(r["name"]))
            fx_vals[idx][key] = round_money(float(r.get("actual", 0.0)))
    fixed_rows = [
        {"code": fx_meta[k][0], "name": fx_meta[k][1], **_delta_pack(fx_vals[0].get(k, 0.0), fx_vals[1].get(k, 0.0), fx_vals[2].get(k, 0.0))}
        for k in fx_order
    ]

    # Align Regular Expense groups (3100, 3300, 3500, 3700, 3900)
    regular_groups: list[dict[str, Any]] = []
    grp_by_key = [{g["groupKey"]: g for g in p["regularExpenseGroups"]} for p in pnls]
    for g0 in pnls[0]["regularExpenseGroups"]:
        g_key = g0["groupKey"]
        row_order: list[str] = []
        row_meta: dict[str, tuple[str, str]] = {}
        row_vals: list[dict[str, float]] = [{}, {}, {}]
        for idx in range(3):
            g = grp_by_key[idx].get(g_key)
            if not g:
                continue
            for r in g["rows"]:
                rk = str(r.get("id") or r["name"])
                if rk not in row_meta:
                    row_order.append(rk)
                    row_meta[rk] = (str(r.get("accountCode") or ""), str(r["name"]))
                row_vals[idx][rk] = round_money(float(r.get("actual", 0.0)))
        aligned_rows = [
            {"code": row_meta[rk][0], "name": row_meta[rk][1], **_delta_pack(row_vals[0].get(rk, 0.0), row_vals[1].get(rk, 0.0), row_vals[2].get(rk, 0.0))}
            for rk in row_order
        ]
        g_tots = [float((grp_by_key[i].get(g_key) or {}).get("totalActual", 0.0)) for i in range(3)]
        regular_groups.append(
            {
                "groupKey": g_key,
                "groupCode": g0["groupCode"],
                "groupTitle": g0["groupTitle"],
                "subtotalLabel": g0["subtotalLabel"],
                **_delta_pack(g_tots[0], g_tots[1], g_tots[2]),
                "rows": aligned_rows,
            }
        )

    tot_inc = _delta_pack(pnls[0]["totalIncomeActual"], pnls[1]["totalIncomeActual"], pnls[2]["totalIncomeActual"])
    tot_fx = _delta_pack(pnls[0]["totalFixedExpenseActual"], pnls[1]["totalFixedExpenseActual"], pnls[2]["totalFixedExpenseActual"])
    tot_exp = _delta_pack(pnls[0]["totalExpenseActual"], pnls[1]["totalExpenseActual"], pnls[2]["totalExpenseActual"])
    tot_net = _delta_pack(pnls[0]["netActual"], pnls[1]["netActual"], pnls[2]["netActual"])

    return {
        "mode": m_mode,
        "year": cur_y,
        "month": cur_m,
        "quarter": cur_q,
        "labels": col_labels,
        "title": title,
        "eurToUsd": get_eur_to_usd_rate(data),
        "totals": {"income": tot_inc, "fixedExpense": tot_fx, "expense": tot_exp, "net": tot_net},
        "incomeRows": income_rows,
        "fixedRows": fixed_rows,
        "regularGroups": regular_groups,
    }


def export_period_comparison_csv(comp: dict[str, Any]) -> str:
    """Exports a Mo/Mo, Qt/Qt, or Yr/Yr multi-year comparison table to CSV."""
    buf = io.StringIO()
    w = csv.writer(buf)
    l0, l1, l2 = comp["labels"]
    w.writerow(["Code", "Category / Item", l0, l1, l2, f"Delta ({l0} vs {l1})", "Delta %"])

    def _pct(p: float | None) -> str:
        return "" if p is None else f"{p:+.1f}%"

    w.writerow(["1000", "INCOME / REVENUES", "", "", "", "", ""])
    for r in comp["incomeRows"]:
        w.writerow([r["code"], r["name"], f"{r['cur']:.2f}", f"{r['prev1']:.2f}", f"{r['prev2']:.2f}", f"{r['delta']:+.2f}", _pct(r["deltaPct"])])
    ti = comp["totals"]["income"]
    w.writerow(["", "TOTAL INCOME", f"{ti['cur']:.2f}", f"{ti['prev1']:.2f}", f"{ti['prev2']:.2f}", f"{ti['delta']:+.2f}", _pct(ti["deltaPct"])])
    w.writerow([])

    w.writerow(["2000", "FIXED / RECURRING EXPENSES", "", "", "", "", ""])
    for r in comp["fixedRows"]:
        w.writerow([r["code"], r["name"], f"{r['cur']:.2f}", f"{r['prev1']:.2f}", f"{r['prev2']:.2f}", f"{r['delta']:+.2f}", _pct(r["deltaPct"])])
    tf = comp["totals"]["fixedExpense"]
    w.writerow(["", "Subtotal — Fixed Expenses", f"{tf['cur']:.2f}", f"{tf['prev1']:.2f}", f"{tf['prev2']:.2f}", f"{tf['delta']:+.2f}", _pct(tf["deltaPct"])])
    w.writerow([])

    for g in comp["regularGroups"]:
        w.writerow([g["groupCode"], g["groupTitle"], "", "", "", "", ""])
        for r in g["rows"]:
            w.writerow([r["code"], r["name"], f"{r['cur']:.2f}", f"{r['prev1']:.2f}", f"{r['prev2']:.2f}", f"{r['delta']:+.2f}", _pct(r["deltaPct"])])
        w.writerow(["", g["subtotalLabel"], f"{g['cur']:.2f}", f"{g['prev1']:.2f}", f"{g['prev2']:.2f}", f"{g['delta']:+.2f}", _pct(g["deltaPct"])])
        w.writerow([])

    te = comp["totals"]["expense"]
    tn = comp["totals"]["net"]
    w.writerow(["", "TOTAL EXPENSES", f"{te['cur']:.2f}", f"{te['prev1']:.2f}", f"{te['prev2']:.2f}", f"{te['delta']:+.2f}", _pct(te["deltaPct"])])
    w.writerow(["", "NET PROFIT / (LOSS)", f"{tn['cur']:.2f}", f"{tn['prev1']:.2f}", f"{tn['prev2']:.2f}", f"{tn['delta']:+.2f}", _pct(tn["deltaPct"])])
    return buf.getvalue()
