"""
ClearBudget Desktop Internationalization (English / Español) — 100% Local.

Stores user language preference in %LOCALAPPDATA%/ClearBudget/language.json
(with fallback to ~/.clearbudget/language.json) and provides instant EN <-> ES
translation for menus, buttons, dialogs, KPI cards, table headings, categories,
and help text. ZERO network libraries are imported.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

SUPPORTED_LANGUAGES = ("en", "es")
_CURRENT_LANG: str | None = None


def _lang_config_path() -> Path:
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
    if base:
        return Path(base) / "ClearBudget" / "language.json"
    return Path.home() / ".clearbudget" / "language.json"


def get_language() -> str:
    """Return active UI language ('en' or 'es')."""
    global _CURRENT_LANG
    if _CURRENT_LANG in SUPPORTED_LANGUAGES:
        return _CURRENT_LANG
    cfg = _lang_config_path()
    try:
        if cfg.exists():
            raw = json.loads(cfg.read_text(encoding="utf-8"))
            lang = str(raw.get("language", "en")).strip().lower()
            if lang in SUPPORTED_LANGUAGES:
                _CURRENT_LANG = lang
                return _CURRENT_LANG
    except Exception:
        pass
    _CURRENT_LANG = "en"
    return _CURRENT_LANG


def set_language(lang: str) -> str:
    """Persist and activate UI language ('en' or 'es')."""
    global _CURRENT_LANG
    clean = str(lang or "en").strip().lower()
    if clean not in SUPPORTED_LANGUAGES:
        clean = "en"
    _CURRENT_LANG = clean
    cfg = _lang_config_path()
    try:
        cfg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_text(json.dumps({"language": clean}, indent=2), encoding="utf-8")
    except Exception:
        pass
    return _CURRENT_LANG


# Canonical English -> Spanish UI Dictionary
EN_TO_ES: dict[str, str] = {
    # Main Menu & Top Bar
    "Welcome to ClearBudget": "Bienvenido a ClearBudget",
    "● Local": "● Local",
    "Users": "Usuarios",
    "? Help": "? Ayuda",
    "? Privacy": "? Privacidad",
    "? Help / Instructions": "? Ayuda / Instrucciones",
    "OVERVIEW / BALANCES": "RESUMEN / SALDOS",
    "BUDGET SHEET": "HOJA DE PRESUPUESTO",
    "ENTER EXPENSES / INCOME": "INGRESAR GASTOS / INGRESOS",
    "LOG TRANSFERS": "REGISTRAR TRANSFERENCIAS",
    "VIEW ALL EXPENSES (CASH/CC/DEBIT/BROK)": "VER TODOS LOS GASTOS (EFECT/TC/DÉB/CORR)",
    "VIEW ALL CASH IN HAND TRANSACTIONS": "VER TRANSACCIONES DE EFECTIVO EN MANO",
    "VIEW ALL DEBIT / BANKING TRANSACTIONS": "VER TRANSACCIONES BANCARIAS / DÉBITO",
    "VIEW CC TRANSACTIONS": "VER TRANSACCIONES DE TARJETA DE CRÉDITO",
    "SETTINGS": "CONFIGURACIÓN",
    "EXIT": "SALIR",
    "CLOSE": "CERRAR",
    "Close": "Cerrar",
    "Exit": "Salir",
    "Cancel": "Cancelar",
    "Save": "Guardar",
    "Apply": "Aplicar",
    "Apply & Save": "Aplicar y Guardar",
    "Continue": "Continuar",
    "Done": "Listo",
    "OK": "Aceptar",
    "Yes": "Sí",
    "No": "No",
    "Edit": "Editar",
    "[Edit]": "[Editar]",
    "Delete": "Eliminar",
    "Del": "Elim.",
    "Clear": "Limpiar",
    "Filter": "Filtrar",
    "Clear Filters": "Limpiar Filtros",
    "Search / Filter": "Buscar / Filtrar",
    "CLEAR ALL": "BORRAR TODO",

    # Sub-hubs (Enter Expenses/Income & Settings)
    "Enter Expenses / Income": "Ingresar Gastos / Ingresos",
    "Choose what you want to record or manage:": "Elige qué deseas registrar o gestionar:",
    "ENTER EXPENSE (CASH / CC / DEBIT / BANK)": "INGRESAR GASTO (EFECT / TC / DÉB / BANCO)",
    "ENTER INCOME (PAY / SSA / INTEREST / SALES)": "INGRESAR INGRESO (NÓMINA / PENSIÓN / INT.)",
    "AUTO-MONTHLY REGULAR EXPENSES": "GASTOS MENSUALES AUTOMÁTICOS",
    "MANAGE FIXED EXPENSES & BUDGETS": "GESTIONAR GASTOS FIJOS Y PRESUPUESTOS",
    "MANAGE FIXED / RECURRING INCOME": "GESTIONAR INGRESOS FIJOS / RECURRENTES",
    "IMPORT BANK / CC / BROKERAGE STATEMENT": "IMPORTAR EXTRACTO BANCARIO / TC / CORREDOR",
    "Settings": "Configuración",
    "Manage accounts, display theme, backups & sync:": "Gestiona cuentas, tema visual, respaldos y sincronización:",
    "ACCOUNTS & CREDIT CARDS": "CUENTAS Y TARJETAS DE CRÉDITO",
    "PERSONALIZE (CURRENCY / THEME / FONT)": "PERSONALIZAR (MONEDA / TEMA / FUENTE)",
    "SYNC DEVICES, USERS & BACKUPS": "SINCRONIZAR DISPOSITIVOS, USUARIOS Y RESPALDOS",
    "SET DEFAULT DOWNLOADS / IMPORT FOLDER": "CARPETA PREDETERMINADA DE DESCARGAS",
    "LOAD SAMPLE HOUSEHOLD DATA": "CARGAR DATOS DE EJEMPLO",
    "ZERO-NETWORK PRIVACY PROOF": "PRUEBA DE PRIVACIDAD SIN RED",

    # Dialog Titles
    "Overview — Balances, Cash-Flow Projections & Upcoming Schedule": "Resumen — Saldos, Proyecciones de Flujo y Próximos Pagos",
    "Budget Sheet — Profit & Loss (Income / Revenues & Itemized Expenses)": "Hoja de Presupuesto — Pérdidas y Ganancias (Ingresos y Gastos)",
    "Compare vs Prior 2 Years — Mo/Mo · Qt/Qt · Yr/Yr": "Comparar vs 2 Años Anteriores — Mes/Mes · Trim/Trim · Año/Año",
    "Accounts & Cards — All Banks, Brokerage, Retirement & Credit Cards": "Cuentas y Tarjetas — Bancos, Corretaje, Retiro y Tarjetas de Crédito",
    "All Expenses — Cash / CC / Debit / Bank / Brokerage / IRA": "Todos los Gastos — Efectivo / TC / Débito / Banco / Corretaje / IRA",
    "View All Cash in Hand Transactions": "Ver Todas las Transacciones de Efectivo en Mano",
    "View Banking & Debit Accounts (Checking, Savings, Debit, Brokerage, CDs)": "Ver Cuentas Bancarias y Débito (Corriente, Ahorros, Débito, Corretaje, CDs)",
    "View Credit Card Transactions": "Ver Transacciones de Tarjeta de Crédito",
    "View All Transactions — Filter, Sort & Download CSV": "Ver Todas las Transacciones — Filtrar, Ordenar y Descargar CSV",
    "Income Manager — Fixed Recurring Income & One-Time History": "Gestor de Ingresos — Ingresos Fijos Recurrentes e Historial",
    "Fixed Expenses & Monthly Budgets (A–Z)": "Gastos Fijos y Presupuestos Mensuales (A–Z)",
    "Auto-Monthly Regular Expenses": "Gastos Regulares Mensuales Automáticos",
    "Interim Expenses — Pending Statement Verification": "Gastos Provisionales — Pendientes de Verificación",
    "Net Worth — Other Assets & Liabilities": "Patrimonio Neto — Otros Activos y Pasivos",
    "Transfer History (Between Accounts)": "Historial de Transferencias (Entre Cuentas)",
    "Cash in Hand Editor": "Editor de Efectivo en Mano",
    "Personalize — Currency, Device & SERA Display Theme": "Personalizar — Moneda, Dispositivo y Tema SERA",
    "Sync Devices, Private Users & Local Backups": "Sincronizar Dispositivos, Usuarios Privados y Respaldos Locales",
    "Add / Delete Connected Wireless Devices": "Añadir / Eliminar Dispositivos Inalámbricos Conectados",
    "Pair Wireless Device (Home Wi-Fi)": "Emparejar Dispositivo Inalámbrico (Wi-Fi Local)",
    "Add Budget Category": "Añadir Categoría de Presupuesto",
    "Add Private Household User": "Añadir Usuario Privado del Hogar",
    "Confirm Statement Import": "Confirmar Importación de Extracto",
    "Edit Account": "Editar Cuenta",
    "Edit Account Transfer": "Editar Transferencia de Cuenta",
    "Edit Credit Card": "Editar Tarjeta de Crédito",
    "Edit Fixed / Recurring Income": "Editar Ingreso Fijo / Recurrente",
    "Edit Fixed Expense / Budget": "Editar Gasto Fijo / Presupuesto",
    "Edit Item": "Editar Elemento",
    "Recategorize Entry": "Recategorizar Movimiento",
    "Map CSV Columns": "Asignar Columnas del CSV",
    "Zero-Network Privacy Proof": "Prueba de Privacidad Sin Red",
    "Privacy Warning & Legal Notice": "Advertencia de Privacidad y Aviso Legal",

    # Overview KPI Cards & Sections
    "CASH IN HAND": "EFECTIVO EN MANO",
    "CASH IN BANK (CHECKING)": "EFECTIVO EN BANCO (CORRIENTE)",
    "SAVINGS & CDs": "AHORROS Y CDs",
    "CC DEBT (CYCLE / TOTAL)": "DEUDA TC (CICLO / TOTAL)",
    "BROKERAGE CASH": "EFECTIVO CORRETAJE",
    "BROKERAGE STOCKS": "ACCIONES CORRETAJE",
    "IRA CASH": "EFECTIVO IRA",
    "IRA STOCKS": "ACCIONES IRA",
    "ROTH IRA CASH": "EFECTIVO ROTH IRA",
    "ROTH IRA STOCKS": "ACCIONES ROTH IRA",
    "Other Assets / Debts...": "Otros Activos / Deudas...",
    "Fixed Income...": "Ingresos Fijos...",
    "Fixed Expenses...": "Gastos Fijos...",
    "Upcoming Deposits & Expenses (Next 35 Days)": "Próximos Depósitos y Gastos (Próximos 35 Días)",

    # Budget Sheet & Compare
    "MONTHLY": "MENSUAL",
    "YTD": "AÑO EN CURSO (YTD)",
    "ANNUAL (12-MO)": "ANUAL (12 MESES)",
    "MO / MO": "MES / MES",
    "QT / QT": "TRIM / TRIM",
    "YR / YR": "AÑO / AÑO",
    "TOTAL INCOME / REVENUES": "INGRESOS TOTALES",
    "TOTAL EXPENSES (VS BUDGET)": "GASTOS TOTALES (VS PRESUP.)",
    "TOTAL LIVING EXPENSES (VS BUDGET)": "GASTOS DE VIDA (VS PRESUP.)",
    "NET PROFIT / (LOSS)": "BENEFICIO / (PÉRDIDA) NETA",
    "NET LIVING SURPLUS / (DEFICIT)": "SUPERÁVIT / (DÉFICIT) DE VIDA",
    "Living Only (Excl. Stocks)": "Solo Vida (Sin Acciones)",
    "Show $0 categories": "Mostrar categorías $0",
    "Compare vs Prior Yrs": "Comparar Años Ant.",
    "Export P&L (CSV)": "Exportar P&G (CSV)",
    "Download Comparison CSV": "Descargar CSV Comparativo",
    "Code / Group": "Código / Grupo",
    "Category / Item (Double-click to inspect/edit)": "Categoría / Concepto (Doble clic para ver/editar)",
    "Projected": "Proyectado",
    "Actual": "Real",
    "Over/Under": "Diferencia",
    "INCOME / REVENUES": "INGRESOS / ENTRADAS",
    "TOTAL INCOME / REVENUES": "TOTAL INGRESOS / ENTRADAS",
    "FIXED / RECURRING MONTHLY EXPENSES": "GASTOS FIJOS / RECURRENTES MENSUALES",
    "Subtotal — Fixed/Recurring Expenses": "Subtotal — Gastos Fijos / Recurrentes",
    "FIXED EXPENSES": "GASTOS FIJOS",
    "GENERAL LIVING EXPENSES": "GASTOS GENERALES DE VIDA",
    "TAXES": "IMPUESTOS",
    "INSURANCE": "SEGUROS",
    "HOME & MAINTENANCE": "HOGAR Y MANTENIMIENTO",
    "VEHICLE & TRANSPORT": "VEHÍCULO Y TRANSPORTE",
    "TOTAL EXPENSES": "TOTAL GASTOS",
    "TOTAL LIVING EXPENSES": "TOTAL GASTOS DE VIDA",
    "NET SURPLUS / (DEFICIT)": "SUPERÁVIT / (DÉFICIT) NETO",

    # Action Buttons
    "+ Add": "+ Añadir",
    "+ Add Account": "+ Añadir Cuenta",
    "+ Add Asset": "+ Añadir Activo",
    "+ Add Auto-Monthly Expense": "+ Añadir Gasto Mensual Auto.",
    "+ Add Card": "+ Añadir Tarjeta",
    "+ Add Cash / Bank / Debit / Brokerage / IRA": "+ Añadir Efectivo / Banco / Débito / Corretaje / IRA",
    "+ Add Cash Expense": "+ Añadir Gasto en Efectivo",
    "+ Add Cat": "+ Añadir Cat.",
    "+ Add Credit Card": "+ Añadir Tarjeta de Crédito",
    "+ Add Debt": "+ Añadir Deuda",
    "+ Add Device": "+ Añadir Dispositivo",
    "+ Add Entry": "+ Añadir Movimiento",
    "+ Add Expense": "+ Añadir Gasto",
    "+ Add Fixed Income": "+ Añadir Ingreso Fijo",
    "+ Add New": "+ Añadir Nuevo",
    "+ Add One-Time Income": "+ Añadir Ingreso Único",
    "+ Add User": "+ Añadir Usuario",
    "+ Enter Expense": "+ Ingresar Gasto",
    "+ Expense": "+ Gasto",
    "+ Income": "+ Ingreso",
    "+ Log Transfer": "+ Registrar Transferencia",
    "1) Correction": "1) Corrección",
    "2) Add": "2) Añadir",
    "3) Delete": "3) Eliminar",
    "Add / Del Devices...": "Añadir / Elim. Dispositivos...",
    "Add Category": "Añadir Categoría",
    "All Transactions...": "Todas las Transacciones...",
    "Backup File...": "Archivo de Respaldo...",
    "Calendar Reminders (.ics)": "Recordatorios de Calendario (.ics)",
    "Copy Address & Code": "Copiar Dirección y Código",
    "Create Private User": "Crear Usuario Privado",
    "Del Cat": "Elim. Cat.",
    "Delete Entry": "Eliminar Movimiento",
    "Delete Fixed": "Eliminar Fijo",
    "Delete Invoice": "Eliminar Factura",
    "Delete Receipt": "Eliminar Recibo",
    "Delete Receipt Photo": "Eliminar Foto de Recibo",
    "Delete Selected": "Eliminar Seleccionado",
    "Download CSV": "Descargar CSV",
    "Download Filtered CSV": "Descargar CSV Filtrado",
    "Edit Actual": "Editar Real",
    "Edit Entry": "Editar Movimiento",
    "Edit Fixed": "Editar Fijo",
    "Edit Projected": "Editar Proyectado",
    "Edit Selected": "Editar Seleccionado",
    "Export All CSV": "Exportar Todo CSV",
    "FIXED / RECURRING": "FIJO / RECURRENTE",
    "FIXED / RECURRING EXPENSE": "GASTO FIJO / RECURRENTE",
    "Fixed List...": "Lista de Fijos...",
    "Import Now": "Importar Ahora",
    "Import Statement File": "Importar Extracto",
    "Interim List...": "Lista Provisional...",
    "Load Sample Household": "Cargar Hogar de Ejemplo",
    "Log Payment": "Registrar Pago",
    "Map Columns...": "Asignar Columnas...",
    "Mark Verified ✓": "Marcar Verificado ✓",
    "Move to Bank": "Mover a Banco",
    "Move to Brokerage": "Mover a Corretaje",
    "Move to CC": "Mover a Tarjeta (TC)",
    "Move to Cash in Hand": "Mover a Efectivo en Mano",
    "Move to Debit": "Mover a Débito",
    "ONE-TIME / VARIABLE": "ÚNICO / VARIABLE",
    "Open Browser Side-by-Side →": "Abrir Navegador al Lado →",
    "Open Camera": "Abrir Cámara",
    "Open Data Folder": "Abrir Carpeta de Datos",
    "Open Online Banking ↗": "Abrir Banca en Línea ↗",
    "Open Website ↗": "Abrir Sitio Web ↗",
    "Pause / Resume": "Pausar / Reanudar",
    "REGULAR EXPENSE": "GASTO REGULAR",
    "Recategorize": "Recategorizar",
    "Recategorize & Remember": "Recategorizar y Recordar",
    "Recurring List...": "Lista Recurrente...",
    "Remove Selected Device": "Quitar Dispositivo",
    "Remove User": "Quitar Usuario",
    "Reset to SERA Classic": "Restaurar SERA Clásico",
    "Restore File...": "Restaurar Archivo...",
    "Restore Window": "Restaurar Ventana",
    "SCAN / UPLOAD INVOICE": "ESCANEAR / SUBIR FACTURA",
    "SCAN / UPLOAD RECEIPT": "ESCANEAR / SUBIR RECIBO",
    "Save Account": "Guardar Cuenta",
    "Save Credit Card": "Guardar Tarjeta",
    "Save Income": "Guardar Ingreso",
    "Save Schedule": "Guardar Programación",
    "Save Transfer": "Guardar Transferencia",
    "Set Default Folder": "Fijar Carpeta Predeterminada",
    "Start / Stop Home Sync": "Iniciar / Detener Sincr. Local",
    "Switch User / Lock": "Cambiar Usuario / Bloquear",
    "Unlock My Budget": "Desbloquear Mi Presupuesto",
    "Use This Mapping": "Usar Esta Asignación",
    "View / Edit Entries": "Ver / Editar Movimientos",
    "View / Edit Income & Fixed Income...": "Ver / Editar Ingresos e Ingresos Fijos...",
    "View All Fixed Expenses & Budgets...": "Ver Todos los Gastos Fijos y Presupuestos...",
    "View Receipt": "Ver Recibo",
    "View Receipt Photo": "Ver Foto de Recibo",
    "View Transfers...": "Ver Transferencias...",
    "Wipe Vault": "Vaciar Bóveda",

    # Table Headings & Labels
    "Date": "Fecha",
    "Description": "Descripción",
    "Notes": "Notas",
    "Type": "Tipo",
    "Category": "Categoría",
    "Amount": "Importe",
    "Amount ($ / €)": "Importe ($ / €)",
    "Value ($ / €)": "Valor ($ / €)",
    "Status": "Estado",
    "Receipt": "Recibo",
    "Business / Paid To": "Comercio / Pagado A",
    "Paid To / Source": "Pagado A / Origen",
    "Method / Type": "Método / Tipo",
    "Entity / Card": "Entidad / Tarjeta",
    "Entity / Card Used": "Entidad / Tarjeta Usada",
    "Upcoming Deposit / Expense / CC Closing": "Próximo Depósito / Gasto / Cierre TC",
    "Account": "Cuenta",
    "Account Name": "Nombre de Cuenta",
    "Balance": "Saldo",
    "Currency": "Moneda",
    "Search:": "Buscar:",
    "List By:": "Ordenar por:",
    "Type:": "Tipo:",
    "Category:": "Categoría:",

    # Account Types & Filter Options
    "All Types": "Todos los Tipos",
    "All Categories": "Todas las Categorías",
    "Cash in Hand": "Efectivo en Mano",
    "Checking": "Cuenta Corriente",
    "Savings": "Ahorros",
    "Debit Card": "Tarjeta de Débito",
    "Credit Card": "Tarjeta de Crédito",
    "Brokerage": "Corretaje",
    "IRA": "IRA",
    "Roth IRA": "Roth IRA",
    "CD": "CD / Depósito",
    "401K": "401K",
    "Bank": "Banco",
    "Debit": "Débito",
    "Date (Newest)": "Fecha (Más Reciente)",
    "Date (Oldest)": "Fecha (Más Antigua)",
    "Amount (Highest)": "Importe (Mayor)",
    "Amount (Lowest)": "Importe (Menor)",

    # Chart of Accounts Categories (all 54 default categories)
    "Pay": "Nómina / Sueldo",
    "Pay / Salary": "Nómina / Sueldo",
    "Salary & Paycheck": "Salario y Nómina",
    "Social Security / Pension": "Seguridad Social / Pensión",
    "Interest / Dividends": "Intereses / Dividendos",
    "Interests": "Intereses / Dividendos",
    "Rents": "Alquileres Cobrados",
    "Rent Received": "Alquileres Cobrados",
    "Stock Sales (Brokerage)": "Venta de Acciones (Corretaje)",
    "Stock Sales (IRA)": "Venta de Acciones (IRA)",
    "Other Income": "Otros Ingresos",
    "Refunds": "Reembolsos",
    "Item Sold": "Artículo Vendido",
    "Mortgage/Rent": "Hipoteca / Alquiler",
    "Electrical": "Electricidad",
    "Nat Gas": "Gas Natural",
    "Phone": "Teléfono",
    "Web Access/Internet Svc": "Internet / Fibra",
    "Cable TV": "TV por Cable",
    "Car Loan/Lease": "Préstamo / Leasing Auto",
    "Other Loan(s)": "Otro(s) Préstamo(s)",
    "Subscriptions": "Suscripciones",
    "Memberships": "Membresías / Cuotas",
    "Cash Advances / Withdrawals": "Retiros / Avances de Efectivo",
    "Clothing": "Ropa y Calzado",
    "Groceries": "Supermercado / Comestibles",
    "Donations / Charitable Contributions": "Donaciones / Caridad",
    "Doctor Visit": "Consulta Médica",
    "Fees": "Comisiones / Tasas",
    "Medications / Prescriptions": "Medicamentos / Farmacia",
    "Restaurants/Meals": "Restaurantes / Comidas",
    "Stock Purchases (Brokerage)": "Compra de Acciones (Corretaje)",
    "Stock Purchases (IRA)": "Compra de Acciones (IRA)",
    "Misc": "Varios / Misceláneos",
    "Income Taxes Federal": "Impuestos Federales / IRPF",
    "Income Taxes State": "Impuestos Estatales / Auton.",
    "Property Taxes": "Impuesto Predial / IBI",
    "Veh Taxes": "Impuesto de Vehículo / IVTM",
    "Other Taxes": "Otros Impuestos",
    "Health Insurance": "Seguro Médico / Salud",
    "Dental Insurance": "Seguro Dental",
    "Home/Rental Property Insurance": "Seguro de Hogar / Alquiler",
    "Vehicle(s) Insurance": "Seguro de Vehículo(s)",
    "Other Insurance": "Otros Seguros",
    "Furnishings": "Muebles / Mobiliario",
    "Hired Help": "Servicio Doméstico / Ayuda",
    "Home Improvement/Construction": "Reformas / Construcción",
    "Home Supplies": "Artículos del Hogar",
    "Yard Maintenance": "Jardinería / Exterior",
    "Fuel": "Combustible / Gasolina",
    "Oil Change": "Cambio de Aceite",
    "Tires": "Neumáticos / Ruedas",
    "Vehicle General Repairs": "Reparaciones Generales Auto",
    "Vehicle Parts": "Repuestos de Vehículo",
    "Other Veh Expense": "Otros Gastos de Vehículo",
}

_CODED_CAT_RE = re.compile(r"^(\d{4})(\s+)(.+)$")
_INTERIM_BTN_RE = re.compile(r"^(?:View Interim Expenses|Interim)\s*\((\d+)\)$")


def translate_category_name(name: str) -> str:
    """Translate a category name (plain or 4-digit coded like '3940  Tires') when ES is active."""
    if get_language() != "es" or not name:
        return name
    m = _CODED_CAT_RE.match(name)
    if m:
        code, sep, label = m.group(1), m.group(2), m.group(3)
        return f"{code}{sep}{EN_TO_ES.get(label, label)}"
    return EN_TO_ES.get(name, name)


def tr(text: str) -> str:
    """Translate a UI string to the active language ('en' -> unchanged, 'es' -> Spanish)."""
    if get_language() != "es" or not text:
        return text
    if text in EN_TO_ES:
        return EN_TO_ES[text]

    # Coded category labels like "3940  Tires"
    m_cat = _CODED_CAT_RE.match(text)
    if m_cat:
        code, sep, label = m_cat.group(1), m_cat.group(2), m_cat.group(3)
        if label in EN_TO_ES:
            return f"{code}{sep}{EN_TO_ES[label]}"

    # Dynamic button: "Interim (N)" / "View Interim Expenses (N)"
    m_int = _INTERIM_BTN_RE.match(text)
    if m_int:
        return f"Provisional ({m_int.group(1)})"

    # Dynamic phrase replacements for status banners and headers
    out = text
    replacements = (
        ("BUDGET  ·  TRACK  ·  SYNC", "PRESUPUESTO  ·  CONTROL  ·  SINCR."),
        ("NET WORTH:", "PATRIMONIO NETO:"),
        ("Total Assets:", "Activos Totales:"),
        ("Cash & Bank", "Efectivo y Banco"),
        ("Stocks", "Acciones"),
        ("Other Assets", "Otros Activos"),
        ("Liabilities:", "Pasivos:"),
        ("CC Debt", "Deuda TC"),
        ("Other Debts:", "Otras Deudas:"),
        ("LEFT TO SPEND THIS MONTH:", "DISPONIBLE ESTE MES:"),
        ("Received:", "Recibido:"),
        ("Pending Fixed Inc:", "Ingr. Fijo Pend.:"),
        ("Spent:", "Gastado:"),
        ("Unpaid Fixed:", "Fijo Pendiente:"),
        ("Monthly Projection:", "Proyección Mensual:"),
        ("Fixed Income", "Ingresos Fijos"),
        ("Fixed Expenses", "Gastos Fijos"),
        ("Projected Net", "Neto Proyectado"),
        ("Budget Statement", "Estado de Presupuesto"),
        ("Annual Projection (12 Months)", "Proyección Anual (12 Meses)"),
        ("Year-to-Date", "Año en Curso (YTD)"),
        ("Monthly", "Mensual"),
        ("Projected:", "Proyectado:"),
        ("Over/Under:", "Diferencia:"),
        ("Projected Net:", "Neto Proyectado:"),
        ("Savings Rate:", "Tasa de Ahorro:"),
        ("Approx. market value · Click [Edit]", "Valor aprox. mercado · Clic [Editar]"),
        ("X-Rate:", "Tasa Cambio:"),
        ("Entries:", "Movimientos:"),
        ("Total:", "Total:"),
        ("Living Only", "Solo Vida"),
        ("Subtotal — ", "Subtotal — "),
        ("Double-click any entry to Edit", "Doble clic en cualquier movimiento para Editar"),
    )
    for en_sub, es_sub in replacements:
        if en_sub in out:
            out = out.replace(en_sub, es_sub)
    return out


def translate_widget_tree(root: Any) -> None:
    """Recursively translate visible labels, buttons, headings, and window titles when ES is active."""
    if get_language() != "es" or root is None:
        return
    try:
        if hasattr(root, "title") and callable(root.title):
            t = root.title()
            if isinstance(t, str) and t:
                nt = tr(t)
                if nt != t:
                    root.title(nt)
    except Exception:
        pass

    def _walk(w: Any) -> None:
        try:
            cls = w.winfo_class()
        except Exception:
            return
        # OvalButton stores _text and has set_text
        if hasattr(w, "_text") and hasattr(w, "set_text") and callable(w.set_text):
            try:
                cur = str(getattr(w, "_text", ""))
                nt = tr(cur)
                if nt != cur:
                    w.set_text(nt)
            except Exception:
                pass
        elif cls in ("Label", "TLabel", "Button", "TButton", "Checkbutton", "TCheckbutton", "Radiobutton", "TRadiobutton"):
            try:
                if not w.cget("textvariable"):
                    cur = str(w.cget("text") or "")
                    nt = tr(cur)
                    if nt != cur:
                        w.config(text=nt)
            except Exception:
                pass
        elif cls == "Treeview":
            try:
                for col in w["columns"]:
                    hd = w.heading(col)
                    cur = str(hd.get("text", "") or "")
                    nt = tr(cur)
                    if nt != cur:
                        w.heading(col, text=nt)
                for iid in w.get_children(""):
                    vals = list(w.item(iid, "values") or ())
                    changed = False
                    for i, v in enumerate(vals):
                        if isinstance(v, str) and v:
                            # Handle coded category with optional count suffix like "3940  Tires (3)"
                            nv = tr(v)
                            if nv == v and " (" in v and v.endswith(")"):
                                base, sfx = v.rsplit(" (", 1)
                                nb = tr(base)
                                if nb != base:
                                    nv = f"{nb} ({sfx}"
                            if nv != v:
                                vals[i] = nv
                                changed = True
                    if changed:
                        w.item(iid, values=tuple(vals))
            except Exception:
                pass
        try:
            for ch in w.winfo_children():
                _walk(ch)
        except Exception:
            pass

    _walk(root)
