package app.clearbudget.local

import android.content.Context
import android.util.Base64
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.security.SecureRandom
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneOffset
import java.time.format.DateTimeFormatter
import java.time.temporal.ChronoUnit
import java.util.UUID
import javax.crypto.Cipher
import javax.crypto.SecretKeyFactory
import javax.crypto.spec.GCMParameterSpec
import javax.crypto.spec.PBEKeySpec
import javax.crypto.spec.SecretKeySpec
import kotlin.math.abs
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToLong

/**
 * 100% Offline, Zero-Network ClearBudget Engine for Android.
 * Vault JSON schema and AES-256-GCM encrypted .clearbudget sync packs are
 * 100% compatible with ClearBudget-Desktop (ClearBudget.exe).
 */
object BudgetEngine {
    private const val VAULT_FILE = "clearbudget-vault.json"
    private const val PBKDF2_ITERATIONS = 210_000

    val CURRENCIES = listOf(
        Triple("USD", "$", "US Dollar ($)"),
        Triple("EUR", "€", "Euro (€)"),
        Triple("GBP", "£", "British Pound (£)"),
        Triple("CAD", "CA$", "Canadian Dollar (CA$)"),
        Triple("AUD", "A$", "Australian Dollar (A$)"),
        Triple("MXN", "MX$", "Mexican Peso (MX$)"),
        Triple("CHF", "CHF ", "Swiss Franc (CHF)"),
        Triple("JPY", "¥", "Japanese Yen (¥)")
    )

    fun todayIso(): String = LocalDate.now().toString()
    fun nowMs(): Long = System.currentTimeMillis()
    fun genId(prefix: String): String = "${prefix}_${UUID.randomUUID()}"
    fun roundMoney(v: Double): Double = (v * 100.0).roundToLong() / 100.0

    fun formatMoney(amount: Double, symbol: String = "$"): String {
        val v = roundMoney(amount)
        val absStr = "%,.2f".format(abs(v))
        return if (v < 0) "-$symbol$absStr" else "$symbol$absStr"
    }

    fun addDaysIso(isoDate: String, days: Long): String =
        LocalDate.parse(isoDate).plusDays(days).toString()

    fun daysBetweenIso(fromIso: String, toIso: String): Long =
        ChronoUnit.DAYS.between(LocalDate.parse(fromIso), LocalDate.parse(toIso))

    fun advanceByCadence(isoDate: String, cadence: String): String {
        val d = LocalDate.parse(isoDate)
        return when (cadence) {
            "weekly" -> d.plusDays(7)
            "biweekly" -> d.plusDays(14)
            "monthly" -> d.plusMonths(1)
            "quarterly" -> d.plusMonths(3)
            "annual" -> d.plusYears(1)
            else -> d.plusMonths(1)
        }.toString()
    }

    fun toMonthlyEquivalent(amount: Double, cadence: String): Double = roundMoney(
        when (cadence) {
            "weekly" -> amount * 52.0 / 12.0
            "biweekly" -> amount * 26.0 / 12.0
            "monthly" -> amount
            "quarterly" -> amount / 3.0
            "annual" -> amount / 12.0
            else -> amount
        }
    )

    fun toAnnualEquivalent(amount: Double, cadence: String): Double = roundMoney(
        when (cadence) {
            "weekly" -> amount * 52.0
            "biweekly" -> amount * 26.0
            "monthly" -> amount * 12.0
            "quarterly" -> amount * 4.0
            "annual" -> amount
            else -> amount * 12.0
        }
    )

    fun defaultCategories(deviceId: String): JSONArray {
        val ts = 1700000000000L
        val specs = listOf(
            listOf("cat_housing", "Housing & Rent", "🏠", "#38bdf8", 1500.0, "expense", false),
            listOf("cat_groceries", "Groceries", "🛒", "#10b981", 600.0, "expense", false),
            listOf("cat_dining", "Dining & Coffee", "☕", "#f59e0b", 250.0, "expense", false),
            listOf("cat_utilities", "Utilities & Internet", "⚡", "#6366f1", 260.0, "expense", false),
            listOf("cat_subscriptions", "Subscriptions", "🔁", "#ec4899", 120.0, "expense", false),
            listOf("cat_transport", "Transport & Fuel", "⛽", "#14b8a6", 240.0, "expense", false),
            listOf("cat_health", "Health & Pharmacy", "🩺", "#ef4444", 150.0, "expense", true),
            listOf("cat_shopping", "Home & Shopping", "🛍️", "#a855f7", 220.0, "expense", false),
            listOf("cat_travel", "Trips & On-the-Run", "🧳", "#06b6d4", 200.0, "expense", true),
            listOf("cat_other", "General & Misc", "📦", "#64748b", 150.0, "expense", false),
            listOf("cat_income_salary", "Salary & Paycheck", "💼", "#22c55e", 0.0, "income", false),
            listOf("cat_income_other", "Other Income", "✨", "#34d399", 0.0, "income", false),
        )
        val arr = JSONArray()
        for (s in specs) {
            arr.put(
                JSONObject()
                    .put("id", s[0])
                    .put("name", s[1])
                    .put("emoji", s[2])
                    .put("color", s[3])
                    .put("monthlyBudget", s[4])
                    .put("kind", s[5])
                    .put("rollover", s[6])
                    .put("updatedAt", ts)
                    .put("deviceId", deviceId)
            )
        }
        return arr
    }

    fun defaultRules(deviceId: String): JSONArray {
        val ts = 1700000000000L
        val pairs = listOf(
            Triple("rule_netflix", "netflix", "cat_subscriptions"),
            Triple("rule_spotify", "spotify", "cat_subscriptions"),
            Triple("rule_icloud", "icloud", "cat_subscriptions"),
            Triple("rule_prime", "amazon prime", "cat_subscriptions"),
            Triple("rule_costco", "costco", "cat_groceries"),
            Triple("rule_trader", "trader joe", "cat_groceries"),
            Triple("rule_aldi", "aldi", "cat_groceries"),
            Triple("rule_lidl", "lidl", "cat_groceries"),
            Triple("rule_mercadona", "mercadona", "cat_groceries"),
            Triple("rule_starbucks", "starbucks", "cat_dining"),
            Triple("rule_chipotle", "chipotle", "cat_dining"),
            Triple("rule_coffee", "coffee", "cat_dining"),
            Triple("rule_shell", "shell", "cat_transport"),
            Triple("rule_uber", "uber", "cat_transport"),
            Triple("rule_electric", "electric", "cat_utilities"),
            Triple("rule_pharmacy", "pharmacy", "cat_health"),
            Triple("rule_rent", "rent", "cat_housing"),
            Triple("rule_hotel", "hotel", "cat_travel"),
            Triple("rule_payroll", "payroll", "cat_income_salary"),
        )
        val arr = JSONArray()
        for ((id, pat, cid) in pairs) {
            arr.put(
                JSONObject()
                    .put("id", id)
                    .put("pattern", pat)
                    .put("categoryId", cid)
                    .put("updatedAt", ts)
                    .put("deviceId", deviceId)
            )
        }
        return arr
    }

    fun createEmptyData(deviceName: String = "Travel Phone"): JSONObject {
        val deviceId = genId("dev")
        val members = JSONArray().put(
            JSONObject()
                .put("id", "member_primary")
                .put("name", "Me")
                .put("color", "#10b981")
                .put("sharePercent", 100.0)
                .put("updatedAt", 1700000000000L)
                .put("deviceId", deviceId)
        )
        val settings = JSONObject()
            .put("currency", "USD")
            .put("currencySymbol", "$")
            .put("startingBalance", 2500.0)
            .put("deviceId", deviceId)
            .put("deviceName", deviceName)
            .put("activeTripTag", "")
            .put("lastSyncSummary", "")
            .put("lockEnabled", false)
            .put("updatedAt", nowMs())

        return JSONObject()
            .put("schemaVersion", 1)
            .put("transactions", JSONArray())
            .put("subscriptions", JSONArray())
            .put("categories", defaultCategories(deviceId))
            .put("rules", defaultRules(deviceId))
            .put("members", members)
            .put("banks", JSONArray())
            .put("creditCards", JSONArray())
            .put("autoAccounts", JSONArray())
            .put("receipts", JSONArray())
            .put("settings", settings)
    }

    fun createSampleHouseholdData(deviceId: String, deviceName: String = "Travel Phone"): JSONObject {
        val now = nowMs()
        val today = todayIso()
        val members = JSONArray()
            .put(JSONObject().put("id", "member_primary").put("name", "Alex").put("color", "#10b981").put("sharePercent", 55.0).put("updatedAt", now).put("deviceId", deviceId))
            .put(JSONObject().put("id", "member_partner").put("name", "Sam").put("color", "#38bdf8").put("sharePercent", 45.0).put("updatedAt", now).put("deviceId", deviceId))

        fun mkTx(daysAgo: Long, merch: String, amt: Double, type: String, cid: String, mid: String, split: String, note: String = "", trip: String = ""): JSONObject =
            JSONObject()
                .put("id", genId("tx"))
                .put("date", addDaysIso(today, -daysAgo))
                .put("merchant", merch)
                .put("amount", amt)
                .put("type", type)
                .put("categoryId", cid)
                .put("paidByMemberId", mid)
                .put("splitMode", split)
                .put("note", note)
                .put("tripTag", trip)
                .put("updatedAt", now)
                .put("deviceId", deviceId)

        val txs = JSONArray()
            .put(mkTx(12, "Employer Payroll", 3450.0, "income", "cat_income_salary", "member_primary", "shared", "Biweekly salary"))
            .put(mkTx(11, "Employer Payroll (Sam)", 2850.0, "income", "cat_income_salary", "member_partner", "shared", "Biweekly salary"))
            .put(mkTx(10, "Oakwood Apartments Rent", 1480.0, "expense", "cat_housing", "member_primary", "shared", "Monthly rent"))
            .put(mkTx(9, "Trader Joes Market", 134.65, "expense", "cat_groceries", "member_partner", "shared", "Groceries"))
            .put(mkTx(7, "Netflix Standard", 17.99, "expense", "cat_subscriptions", "member_primary", "shared", "Up from 15.49"))
            .put(mkTx(37, "Netflix Standard", 15.49, "expense", "cat_subscriptions", "member_primary", "shared", "Prior month"))
            .put(mkTx(5, "Shell Fuel Station", 54.20, "expense", "cat_transport", "member_primary", "shared", "Highway fill-up", "Coast-Trip"))
            .put(mkTx(4, "Harbor Coffee Roasters", 12.80, "expense", "cat_dining", "member_partner", "personal", "Lattes", "Coast-Trip"))
            .put(mkTx(2, "Chipotle Grill", 24.90, "expense", "cat_dining", "member_primary", "shared", "Quick dinner"))

        val subs = JSONArray()
            .put(JSONObject().put("id", genId("sub")).put("name", "Oakwood Apartments Rent").put("amount", 1480.0).put("cadence", "monthly").put("nextDueDate", addDaysIso(today, 18)).put("categoryId", "cat_housing").put("paidByMemberId", "member_primary").put("splitMode", "shared").put("kind", "bill").put("status", "active").put("reminderDaysBefore", 5).put("note", "Monthly rent").put("updatedAt", now).put("deviceId", deviceId))
            .put(JSONObject().put("id", genId("sub")).put("name", "Spotify Duo").put("amount", 16.99).put("previousAmount", 14.99).put("cadence", "monthly").put("nextDueDate", addDaysIso(today, 4)).put("categoryId", "cat_subscriptions").put("paidByMemberId", "member_partner").put("splitMode", "shared").put("kind", "subscription").put("status", "active").put("reminderDaysBefore", 3).put("note", "Price increased $2/mo").put("updatedAt", now).put("deviceId", deviceId))
            .put(JSONObject().put("id", genId("sub")).put("name", "Streaming Sports Pass (Trial)").put("amount", 29.99).put("cadence", "monthly").put("nextDueDate", addDaysIso(today, 3)).put("categoryId", "cat_subscriptions").put("paidByMemberId", "member_primary").put("splitMode", "personal").put("kind", "subscription").put("status", "trial").put("reminderDaysBefore", 2).put("note", "Cancel before renewal!").put("updatedAt", now).put("deviceId", deviceId))

        return JSONObject()
            .put("schemaVersion", 1)
            .put("transactions", txs)
            .put("subscriptions", subs)
            .put("categories", defaultCategories(deviceId))
            .put("rules", defaultRules(deviceId))
            .put("members", members)
            .put(
                "banks",
                JSONArray().put(
                    JSONObject()
                        .put("id", genId("bank"))
                        .put("name", "Sample Checking Bank")
                        .put("address", "100 Main St, Suite 200")
                        .put("phone", "(800) 555-0199")
                        .put("email", "support@example-bank.local")
                        .put("website", "https://www.example.com")
                        .put("lastImportedAt", "")
                        .put("updatedAt", now)
                        .put("deviceId", deviceId)
                )
            )
            .put(
                "creditCards",
                JSONArray().put(
                    JSONObject()
                        .put("id", "cc_sample_visa")
                        .put("name", "Everyday Rewards Visa")
                        .put("address", "PO Box 15298, Wilmington, DE")
                        .put("phone", "(800) 555-0142")
                        .put("email", "cards@example-visa.local")
                        .put("website", "https://www.example.com")
                        .put("carryoverBalance", 420.50)
                        .put("creditLimit", 6000.0)
                        .put("apr", 19.99)
                        .put("updatedAt", now)
                        .put("deviceId", deviceId)
                )
            )
            .put(
                "autoAccounts",
                JSONArray().put(
                    JSONObject()
                        .put("id", "auto_sample_loan")
                        .put("name", "2024 Family SUV — Credit Union")
                        .put("kind", "loan")
                        .put("monthlyPayment", 465.0)
                        .put("remainingBalance", 16840.0)
                        .put("interestRate", 5.49)
                        .put("termMonths", 60)
                        .put("remainingPayments", 41)
                        .put("updatedAt", now)
                        .put("deviceId", deviceId)
                )
            )
            .put("receipts", JSONArray())
            .put(
                "settings",
                JSONObject()
                    .put("currency", "USD")
                    .put("currencySymbol", "$")
                    .put("startingBalance", 1850.0)
                    .put("deviceId", deviceId)
                    .put("deviceName", deviceName)
                    .put("activeTripTag", "")
                    .put("lastSyncSummary", "")
                    .put("lockEnabled", false)
                    .put("updatedAt", now)
            )
    }

    fun loadVault(context: Context): JSONObject {
        val file = File(context.filesDir, VAULT_FILE)
        if (file.exists()) {
            try {
                val obj = JSONObject(file.readText(Charsets.UTF_8))
                if (obj.optInt("schemaVersion") == 1) {
                    if (!obj.has("banks")) obj.put("banks", JSONArray())
                    if (!obj.has("creditCards")) obj.put("creditCards", JSONArray())
                    if (!obj.has("autoAccounts")) obj.put("autoAccounts", JSONArray())
                    return obj
                }
            } catch (_: Exception) {
            }
        }
        return createEmptyData()
    }

    fun saveVault(context: Context, data: JSONObject) {
        val file = File(context.filesDir, VAULT_FILE)
        val tmp = File(context.filesDir, "$VAULT_FILE.tmp")
        tmp.writeText(data.toString(2), Charsets.UTF_8)
        tmp.renameTo(file)
    }

    fun listActive(arr: JSONArray?): List<JSONObject> {
        if (arr == null) return emptyList()
        val out = ArrayList<JSONObject>(arr.length())
        for (i in 0 until arr.length()) {
            val o = arr.getJSONObject(i)
            if (!o.has("deletedAt") || o.isNull("deletedAt") || o.optLong("deletedAt", 0L) == 0L) {
                out.add(o)
            }
        }
        return out
    }

    fun matchCategory(text: String, data: JSONObject, fallback: String): String {
        val lower = text.lowercase()
        val rules = listActive(data.optJSONArray("rules"))
            .sortedByDescending { it.optString("pattern").length }
        for (r in rules) {
            val pat = r.optString("pattern").trim().lowercase()
            if (pat.isNotEmpty() && lower.contains(pat)) {
                return r.optString("categoryId", fallback)
            }
        }
        return when {
            Regex("coffee|lunch|dinner|cafe|starbucks|chipotle|restaurant|pizza|burger").containsMatchIn(lower) -> "cat_dining"
            Regex("grocer|market|costco|aldi|lidl|trader|walmart|supermarket").containsMatchIn(lower) -> "cat_groceries"
            Regex("gas|fuel|shell|uber|taxi|parking|train|metro|toll").containsMatchIn(lower) -> "cat_transport"
            Regex("hotel|flight|airport|trip|airbnb|hostel").containsMatchIn(lower) -> "cat_travel"
            Regex("netflix|spotify|icloud|prime|subscription|monthly|annual").containsMatchIn(lower) -> "cat_subscriptions"
            Regex("pharmacy|doctor|clinic|meds").containsMatchIn(lower) -> "cat_health"
            Regex("paycheck|salary|bonus|refund|deposit").containsMatchIn(lower) -> "cat_income_salary"
            else -> fallback
        }
    }

    data class QuickParsed(
        val merchant: String,
        val amount: Double?,
        val type: String,
        val categoryId: String,
        val date: String,
        val cadence: String?,
        val tripTag: String
    )

    fun parseQuickEntry(raw: String, data: JSONObject, activeTripTag: String): QuickParsed {
        var working = raw.trim()
        var trip = activeTripTag
        Regex("#([a-zA-Z0-9_-]+)").find(working)?.let {
            trip = it.groupValues[1]
            working = working.replace(it.value, " ")
        }
        val isIncome = Regex("(?:^|\\s)\\+\\s*[$€£¥]?\\d").containsMatchIn(working) ||
            Regex("\\b(income|salary|paycheck|refund|bonus|deposit)\\b", RegexOption.IGNORE_CASE).containsMatchIn(working)
        val type = if (isIncome) "income" else "expense"

        var cadence: String? = null
        listOf(
            Regex("\\b(weekly|/wk)\\b", RegexOption.IGNORE_CASE) to "weekly",
            Regex("\\b(biweekly|every 2 weeks)\\b", RegexOption.IGNORE_CASE) to "biweekly",
            Regex("\\b(monthly|/mo|per month)\\b", RegexOption.IGNORE_CASE) to "monthly",
            Regex("\\b(quarterly)\\b", RegexOption.IGNORE_CASE) to "quarterly",
            Regex("\\b(annual|yearly|/yr)\\b", RegexOption.IGNORE_CASE) to "annual"
        ).forEach { (rgx, cad) ->
            if (cadence == null && rgx.containsMatchIn(working)) {
                cadence = cad
                working = working.replace(rgx, " ")
            }
        }

        var amount: Double? = null
        val amtRegex = Regex("([+-]?\\s*[$€£¥]?\\s*(?:\\d{1,3}(?:,\\d{3})+|\\d+)(?:[.,]\\d{1,2})?)(?!\\d)\\s*[$€£¥]?")
        amtRegex.find(working)?.let { m ->
            var numStr = m.groupValues[1].replace(Regex("[$€£¥+\\-\\s]"), "")
            numStr = if (Regex("^\\d+,\\d{1,2}$").matches(numStr)) numStr.replace(",", ".") else numStr.replace(",", "")
            numStr.toDoubleOrNull()?.takeIf { it > 0 }?.let {
                amount = roundMoney(it)
                working = working.replaceFirst(m.value, " ")
            }
        }

        val cleaned = working
            .replace(Regex("\\b(spent|paid|bought|for|at|on|in|got|from)\\b", RegexOption.IGNORE_CASE), " ")
            .replace(Regex("\\s+"), " ")
            .trim()
        val merchant = cleaned.ifEmpty { if (isIncome) "Income" else "Quick Expense" }
        val fallback = if (isIncome) "cat_income_salary" else "cat_other"
        var catId = matchCategory("$raw $merchant", data, fallback)
        if (isIncome && !catId.startsWith("cat_income")) catId = "cat_income_salary"

        return QuickParsed(merchant, amount, type, catId, todayIso(), cadence, trip)
    }

    data class ReceiptParsed(val merchant: String, val total: Double?, val date: String, val rawText: String)

    fun parseReceiptText(rawText: String): ReceiptParsed {
        val lines = rawText.lines().map { it.trim() }.filter { it.isNotEmpty() }
        val merchant = lines.take(6).firstOrNull { line ->
            val c = line.replace(Regex("[^a-zA-Z0-9\\s&'.,-]"), "").trim()
            c.length >= 3 && Regex("[a-zA-Z]{2,}").containsMatchIn(c) &&
                !Regex("^(receipt|invoice|welcome|thank you|tel|phone|date|time|order)", RegexOption.IGNORE_CASE).containsMatchIn(c)
        }?.take(48) ?: "Scanned Receipt"

        var date = todayIso()
        val joined = lines.joinToString(" ")
        Regex("\\b(20\\d{2})[-/.](\\d{1,2})[-/.](\\d{1,2})\\b").find(joined)?.let { m ->
            date = "${m.groupValues[1]}-${m.groupValues[2].padStart(2, '0')}-${m.groupValues[3].padStart(2, '0')}"
        }

        val numRegex = Regex("[$€£¥]?\\s*(\\d{1,4}(?:[,\\s]\\d{3})*[.,]\\d{2})\\b")
        fun extract(ln: String): List<Double> = numRegex.findAll(ln).mapNotNull { m ->
            var s = m.groupValues[1].replace(" ", "")
            s = if (Regex("^\\d+,\\d{2}$").matches(s)) s.replace(",", ".") else s.replace(",", "")
            s.toDoubleOrNull()?.takeIf { it > 0 && it < 100_000 }?.let { roundMoney(it) }
        }.toList()

        var total: Double? = null
        for (ln in lines.reversed()) {
            if (Regex("\\b(grand\\s*total|total\\s*due|amount\\s*due|balance\\s*due|total|amount\\s*paid)\\b", RegexOption.IGNORE_CASE).containsMatchIn(ln) &&
                !Regex("\\b(sub\\s*total|subtotal|tax|vat|tip|change|savings)\\b", RegexOption.IGNORE_CASE).containsMatchIn(ln)
            ) {
                val nums = extract(ln)
                if (nums.isNotEmpty()) {
                    total = nums.last()
                    break
                }
            }
        }
        if (total == null) {
            total = lines.drop(lines.size / 3).flatMap(::extract).maxOrNull()
        }
        return ReceiptParsed(merchant, total, date, rawText)
    }

    // Bank CSV / OFX Local Importer
    private fun computeImportHash(date: String, merchant: String, amount: Double, type: String): String {
        val norm = merchant.lowercase().replace(Regex("[^a-z0-9]"), "").take(32)
        return "$date|$type|${"%.2f".format(roundMoney(amount))}|$norm"
    }

    private fun normalizeDate(raw: String): String? {
        val s = raw.trim().trim('"', '\'')
        if (s.isEmpty()) return null
        Regex("^(\\d{4})[-/.](\\d{1,2})[-/.](\\d{1,2})").find(s)?.let { m ->
            return "${m.groupValues[1]}-${m.groupValues[2].padStart(2, '0')}-${m.groupValues[3].padStart(2, '0')}"
        }
        Regex("^(\\d{4})(\\d{2})(\\d{2})").find(s)?.let { m ->
            return "${m.groupValues[1]}-${m.groupValues[2]}-${m.groupValues[3]}"
        }
        Regex("^(\\d{1,2})[-/.](\\d{1,2})[-/.](\\d{2,4})").find(s)?.let { m ->
            val a = m.groupValues[1].toInt()
            val b = m.groupValues[2].toInt()
            var y = m.groupValues[3].toInt()
            if (y < 100) y += 2000
            val (mo, dy) = if (a > 12 && b <= 12) b to a else a to b
            if (mo in 1..12 && dy in 1..31) return "$y-${mo.toString().padStart(2, '0')}-${dy.toString().padStart(2, '0')}"
        }
        return null
    }

    private fun parseAmount(raw: String): Double? {
        var s = raw.trim().trim('"', '\'')
        if (s.isEmpty()) return null
        val parenNeg = s.startsWith("(") && s.endsWith(")")
        s = s.replace(Regex("[()$€£¥\\s]"), "")
        s = when {
            Regex("^-?\\d{1,3}(\\.\\d{3})*,\\d{1,2}$").matches(s) -> s.replace(".", "").replace(",", ".")
            Regex("^-?\\d+,\\d{1,2}$").matches(s) -> s.replace(",", ".")
            else -> s.replace(",", "")
        }
        val n = s.toDoubleOrNull() ?: return null
        return if (parenNeg) -abs(n) else n
    }

    fun importBankStatementText(content: String, data: JSONObject): Pair<JSONObject, String> {
        val next = JSONObject(data.toString())
        val existingHashes = HashSet<String>()
        for (tx in listActive(next.optJSONArray("transactions"))) {
            val h = tx.optString("importHash", "")
            if (h.isNotEmpty()) existingHashes.add(h)
            existingHashes.add(computeImportHash(tx.optString("date"), tx.optString("merchant"), tx.optDouble("amount"), tx.optString("type")))
        }

        val devId = next.getJSONObject("settings").optString("deviceId")
        val now = nowMs()
        val mems = listActive(next.optJSONArray("members"))
        val paidBy = mems.firstOrNull()?.optString("id") ?: "member_primary"
        val split = if (mems.size > 1) "shared" else "personal"
        var added = 0
        var skipped = 0

        fun addIfNew(date: String, merch: String, signedAmt: Double) {
            if (signedAmt == 0.0) return
            val type = if (signedAmt > 0) "income" else "expense"
            val amt = roundMoney(abs(signedAmt))
            val ihash = computeImportHash(date, merch, amt, type)
            if (existingHashes.contains(ihash)) {
                skipped++
                return
            }
            existingHashes.add(ihash)
            val catId = matchCategory(merch, next, if (type == "income") "cat_income_other" else "cat_other")
            next.getJSONArray("transactions").put(
                JSONObject()
                    .put("id", genId("tx"))
                    .put("date", date)
                    .put("merchant", merch)
                    .put("amount", amt)
                    .put("type", type)
                    .put("categoryId", catId)
                    .put("paidByMemberId", paidBy)
                    .put("splitMode", split)
                    .put("note", "Imported locally from bank statement")
                    .put("importHash", ihash)
                    .put("updatedAt", now)
                    .put("deviceId", devId)
            )
            added++
        }

        if (Regex("<STMTTRN>", RegexOption.IGNORE_CASE).containsMatchIn(content)) {
            val blocks = content.split(Regex("<STMTTRN>", RegexOption.IGNORE_CASE)).drop(1)
            for (b in blocks) {
                fun tag(t: String) = Regex("<$t>([^<\\r\\n]+)", RegexOption.IGNORE_CASE).find(b)?.groupValues?.get(1)?.trim() ?: ""
                val d = normalizeDate(tag("DTPOSTED")) ?: continue
                val a = parseAmount(tag("TRNAMT")) ?: continue
                val name = tag("NAME").ifEmpty { tag("MEMO").ifEmpty { "Bank Transaction" } }
                addIfNew(d, name, a)
            }
        } else {
            val lines = content.lines().map { it.trim() }.filter { it.isNotEmpty() }
            if (lines.size >= 2) {
                val delim = if (lines[0].count { it == ';' } > lines[0].count { it == ',' }) ';' else ','
                val headers = lines[0].split(delim).map { it.trim().trim('"').lowercase() }
                fun findCol(vararg pats: String) = headers.indexOfFirst { h -> pats.any { Regex(it).containsMatchIn(h) } }
                val dateCol = findCol("date", "posted", "fecha").let { if (it == -1) 0 else it }
                val descCol = findCol("desc", "merchant", "payee", "name", "memo").let { if (it == -1) 1 else it }
                val amtCol = findCol("^amount$", "amt", "importe", "value", "total").let { if (it == -1) 2 else it }

                for (ln in lines.drop(1)) {
                    val cols = ln.split(delim).map { it.trim().trim('"') }
                    val d = normalizeDate(cols.getOrElse(dateCol) { "" }) ?: continue
                    val a = parseAmount(cols.getOrElse(amtCol) { "" }) ?: continue
                    val m = cols.getOrElse(descCol) { "Bank Entry" }.ifEmpty { "Bank Entry" }
                    addIfNew(d, m, a)
                }
            }
        }
        return next to "Imported $added bank transactions locally ($skipped duplicates skipped)."
    }

    data class UpcomingBill(val sub: JSONObject, val dueDate: String, val daysUntil: Long)

    fun getUpcomingBills(data: JSONObject, horizonDays: Long = 30): List<UpcomingBill> {
        val start = todayIso()
        val end = addDaysIso(start, horizonDays)
        val out = mutableListOf<UpcomingBill>()
        for (sub in listActive(data.optJSONArray("subscriptions"))) {
            val st = sub.optString("status", "active")
            if (st == "cancelled" || st == "paused") continue
            var cursor = sub.optString("nextDueDate", start)
            var guard = 0
            while (cursor < start && guard < 24) {
                cursor = advanceByCadence(cursor, sub.optString("cadence", "monthly"))
                guard++
            }
            guard = 0
            while (cursor <= end && guard < 12) {
                out.add(UpcomingBill(sub, cursor, daysBetweenIso(start, cursor)))
                cursor = advanceByCadence(cursor, sub.optString("cadence", "monthly"))
                guard++
            }
        }
        return out.sortedBy { it.dueDate }
    }

    data class RecurringCandidate(
        val displayName: String,
        val latestAmount: Double,
        val previousAmount: Double,
        val priceHike: Boolean,
        val cadence: String,
        val nextDate: String,
        val categoryId: String
    )

    fun detectRecurringCharges(data: JSONObject): List<RecurringCandidate> {
        val tracked = listActive(data.optJSONArray("subscriptions"))
            .filter { it.optString("status") != "cancelled" }
            .map { it.optString("name").lowercase().replace(Regex("[^a-z0-9]"), "") }
            .toSet()

        val grouped = HashMap<String, MutableList<JSONObject>>()
        for (tx in listActive(data.optJSONArray("transactions"))) {
            if (tx.optString("type") != "expense") continue
            val key = tx.optString("merchant").lowercase().replace(Regex("[^a-z0-9]"), "")
            if (key.length < 3 || tracked.contains(key)) continue
            grouped.getOrPut(key) { mutableListOf() }.add(tx)
        }

        val out = mutableListOf<RecurringCandidate>()
        for ((_, list) in grouped) {
            if (list.size < 2) continue
            val sorted = list.sortedBy { it.optString("date") }
            val gaps = (1 until sorted.size).map {
                daysBetweenIso(sorted[it - 1].optString("date"), sorted[it].optString("date"))
            }.filter { it >= 5 }
            if (gaps.isEmpty()) continue
            val avg = gaps.average()
            val cadence = when {
                avg in 5.0..9.0 -> "weekly"
                avg in 12.0..17.0 -> "biweekly"
                avg in 25.0..36.0 -> "monthly"
                avg in 80.0..100.0 -> "quarterly"
                avg in 350.0..380.0 -> "annual"
                else -> null
            } ?: continue

            val latest = sorted.last()
            val prev = sorted[sorted.size - 2]
            val latAmt = latest.optDouble("amount")
            val prevAmt = prev.optDouble("amount")
            out.add(
                RecurringCandidate(
                    displayName = latest.optString("merchant"),
                    latestAmount = latAmt,
                    previousAmount = prevAmt,
                    priceHike = latAmt > prevAmt + 0.01,
                    cadence = cadence,
                    nextDate = advanceByCadence(latest.optString("date"), cadence),
                    categoryId = latest.optString("categoryId", "cat_subscriptions")
                )
            )
        }
        return out.sortedByDescending { it.latestAmount }
    }

    data class SettlementResult(val totalShared: Double, val transfers: List<Triple<String, String, Double>>)

    fun computeHouseholdSettlement(data: JSONObject, monthKey: String): SettlementResult {
        val members = listActive(data.optJSONArray("members"))
        if (members.isEmpty()) return SettlementResult(0.0, emptyList())
        val totalWeight = members.sumOf { max(0.0, it.optDouble("sharePercent", 0.0)) }.let { if (it <= 0.0) 100.0 else it }
        val paidShared = HashMap<String, Double>()
        var totalShared = 0.0

        for (tx in listActive(data.optJSONArray("transactions"))) {
            if (tx.optString("type") != "expense" || tx.optString("splitMode") != "shared") continue
            if (!tx.optString("date").startsWith(monthKey)) continue
            val amt = tx.optDouble("amount", 0.0)
            totalShared += amt
            val mid = tx.optString("paidByMemberId", members[0].optString("id"))
            paidShared[mid] = (paidShared[mid] ?: 0.0) + amt
        }
        totalShared = roundMoney(totalShared)

        val debtors = mutableListOf<Pair<String, Double>>()
        val creditors = mutableListOf<Pair<String, Double>>()
        for (m in members) {
            val paid = roundMoney(paidShared[m.optString("id")] ?: 0.0)
            val fair = roundMoney(totalShared * (m.optDouble("sharePercent", 0.0) / totalWeight))
            val net = roundMoney(paid - fair)
            if (net < -0.01) debtors.add(m.optString("name") to abs(net))
            else if (net > 0.01) creditors.add(m.optString("name") to net)
        }

        val transfers = mutableListOf<Triple<String, String, Double>>()
        var di = 0
        var ci = 0
        val dMut = debtors.map { it.first to it.second }.toMutableList()
        val cMut = creditors.map { it.first to it.second }.toMutableList()
        while (di < dMut.size && ci < cMut.size) {
            val amt = roundMoney(min(dMut[di].second, cMut[ci].second))
            if (amt > 0.01) transfers.add(Triple(dMut[di].first, cMut[ci].first, amt))
            dMut[di] = dMut[di].first to roundMoney(dMut[di].second - amt)
            cMut[ci] = cMut[ci].first to roundMoney(cMut[ci].second - amt)
            if (dMut[di].second <= 0.01) di++
            if (cMut[ci].second <= 0.01) ci++
        }
        return SettlementResult(totalShared, transfers)
    }

    fun buildTransactionsCsv(data: JSONObject): String {
        val catMap = listActive(data.optJSONArray("categories")).associate { it.optString("id") to it.optString("name") }
        val memMap = listActive(data.optJSONArray("members")).associate { it.optString("id") to it.optString("name") }
        val sb = StringBuilder("Date,Merchant,Type,Amount,Category,Paid By,Split,Trip Tag,Note\r\n")
        for (t in listActive(data.optJSONArray("transactions")).sortedByDescending { it.optString("date") }) {
            val signed = if (t.optString("type") == "expense") -t.optDouble("amount") else t.optDouble("amount")
            val cols = listOf(
                t.optString("date"),
                t.optString("merchant"),
                t.optString("type"),
                "%.2f".format(signed),
                catMap[t.optString("categoryId")] ?: "General",
                memMap[t.optString("paidByMemberId")] ?: "Me",
                t.optString("splitMode", "personal"),
                t.optString("tripTag", ""),
                t.optString("note", "")
            ).joinToString(",") { v -> if (v.contains(",") || v.contains("\"")) "\"${v.replace("\"", "\"\"")}\"" else v }
            sb.append(cols).append("\r\n")
        }
        return sb.toString()
    }

    fun buildSubscriptionsIcs(data: JSONObject): String {
        val sym = data.getJSONObject("settings").optString("currencySymbol", "$")
        val stamp = DateTimeFormatter.ofPattern("yyyyMMdd'T'HHmmss'Z'").withZone(ZoneOffset.UTC).format(Instant.now())
        val sb = StringBuilder()
            .append("BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//ClearBudget Android//Zero-Network//EN\r\n")
        for (s in listActive(data.optJSONArray("subscriptions"))) {
            val st = s.optString("status", "active")
            if (st == "cancelled" || st == "paused") continue
            val due = s.optString("nextDueDate").replace("-", "")
            val amt = s.optDouble("amount", 0.0)
            val rrule = when (s.optString("cadence", "monthly")) {
                "weekly" -> "FREQ=WEEKLY"
                "biweekly" -> "FREQ=WEEKLY;INTERVAL=2"
                "quarterly" -> "FREQ=MONTHLY;INTERVAL=3"
                "annual" -> "FREQ=YEARLY"
                else -> "FREQ=MONTHLY"
            }
            val rem = max(1, s.optInt("reminderDaysBefore", 3))
            val title = "${s.optString("name")} ($sym${"%.2f".format(amt)})".replace(",", " ")
            sb.append("BEGIN:VEVENT\r\n")
                .append("UID:${s.optString("id")}@clearbudget.local\r\n")
                .append("DTSTAMP:$stamp\r\n")
                .append("DTSTART;VALUE=DATE:$due\r\n")
                .append("RRULE:$rrule\r\n")
                .append("SUMMARY:$title\r\n")
                .append("BEGIN:VALARM\r\nTRIGGER:-P${rem}D\r\nACTION:DISPLAY\r\nDESCRIPTION:Renewal: $title\r\nEND:VALARM\r\n")
                .append("END:VEVENT\r\n")
        }
        sb.append("END:VCALENDAR\r\n")
        return sb.toString()
    }

    data class CardDebtRow(
        val card: JSONObject,
        val carryover: Double,
        val charges: Double,
        val payments: Double,
        val currentDebt: Double
    )

    fun computeCreditCardRows(data: JSONObject): List<CardDebtRow> {
        val cards = listActive(data.optJSONArray("creditCards")).sortedBy { it.optString("name").lowercase() }
        val chargesMap = HashMap<String, Double>()
        val payMap = HashMap<String, Double>()
        for (tx in listActive(data.optJSONArray("transactions"))) {
            val cid = tx.optString("creditCardId", "")
            if (cid.isEmpty()) continue
            val amt = tx.optDouble("amount", 0.0)
            if (tx.optString("type") == "card_payment") payMap[cid] = (payMap[cid] ?: 0.0) + amt
            else if (tx.optString("type") == "expense") chargesMap[cid] = (chargesMap[cid] ?: 0.0) + amt
        }
        return cards.map { c ->
            val id = c.optString("id")
            val carry = roundMoney(max(0.0, c.optDouble("carryoverBalance", 0.0)))
            val chg = roundMoney(chargesMap[id] ?: 0.0)
            val pay = roundMoney(payMap[id] ?: 0.0)
            val cur = roundMoney(max(0.0, carry + chg - pay))
            CardDebtRow(c, carry, chg, pay, cur)
        }
    }

    fun applyAutoMonthlyPayment(data: JSONObject, autoId: String): Pair<JSONObject, String> {
        val next = JSONObject(data.toString())
        val arr = next.optJSONArray("autoAccounts") ?: return next to "Not found."
        val devId = next.getJSONObject("settings").optString("deviceId")
        val now = nowMs()
        for (i in 0 until arr.length()) {
            val item = arr.getJSONObject(i)
            if (item.optString("id") == autoId) {
                val pay = roundMoney(item.optDouble("monthlyPayment", 0.0))
                val rem = max(0, item.optInt("remainingPayments", 0))
                if (rem > 0) item.put("remainingPayments", rem - 1)
                var note = "Auto ${item.optString("kind", "loan")} monthly payment"
                if (item.optString("kind") == "loan") {
                    val bal = max(0.0, item.optDouble("remainingBalance", 0.0))
                    val apr = max(0.0, item.optDouble("interestRate", 0.0))
                    val interest = roundMoney(bal * (apr / 100.0 / 12.0))
                    val principal = roundMoney(max(0.0, pay - interest))
                    item.put("remainingBalance", roundMoney(max(0.0, bal - principal)))
                    note = "Auto Loan payment (Principal ${"%.2f".format(principal)}, Interest ${"%.2f".format(interest)})"
                }
                item.put("updatedAt", now).put("deviceId", devId)
                next.getJSONArray("transactions").put(
                    JSONObject()
                        .put("id", genId("tx"))
                        .put("date", todayIso())
                        .put("merchant", item.optString("name", "Auto Payment"))
                        .put("amount", pay)
                        .put("type", "expense")
                        .put("categoryId", "cat_transport")
                        .put("paidByMemberId", "member_primary")
                        .put("splitMode", "personal")
                        .put("note", note)
                        .put("updatedAt", now)
                        .put("deviceId", devId)
                )
                return next to "Logged payment for ${item.optString("name")} (${item.optInt("remainingPayments")} left)."
            }
        }
        return next to "Auto account not found."
    }

    // Sync Packs (100% compatible with ClearBudget-Desktop .exe)
    fun createSyncPack(data: JSONObject, includeReceipts: Boolean = true): JSONObject {
        val settings = data.getJSONObject("settings")
        val copy = JSONObject(data.toString())
        if (!includeReceipts) copy.put("receipts", JSONArray())
        return JSONObject()
            .put("format", "clearbudget-sync-pack")
            .put("schemaVersion", 1)
            .put("exportedAt", nowMs())
            .put("sourceDeviceId", settings.optString("deviceId"))
            .put("sourceDeviceName", settings.optString("deviceName", "Travel Phone"))
            .put("includesReceipts", includeReceipts)
            .put("data", copy)
    }

    private fun deriveAesKey(passphrase: String, salt: ByteArray): SecretKeySpec {
        val spec = PBEKeySpec(passphrase.toCharArray(), salt, PBKDF2_ITERATIONS, 256)
        val factory = SecretKeyFactory.getInstance("PBKDF2WithHmacSHA256")
        return SecretKeySpec(factory.generateSecret(spec).encoded, "AES")
    }

    fun encryptSyncPack(pack: JSONObject, passphrase: String): JSONObject {
        require(passphrase.length >= 4) { "Passphrase must be at least 4 characters." }
        val rng = SecureRandom()
        val salt = ByteArray(16).also(rng::nextBytes)
        val iv = ByteArray(12).also(rng::nextBytes)
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.ENCRYPT_MODE, deriveAesKey(passphrase, salt), GCMParameterSpec(128, iv))
        val ct = cipher.doFinal(pack.toString().toByteArray(Charsets.UTF_8))
        return JSONObject()
            .put("format", "clearbudget-encrypted-v1")
            .put("salt", Base64.encodeToString(salt, Base64.NO_WRAP))
            .put("iv", Base64.encodeToString(iv, Base64.NO_WRAP))
            .put("ciphertext", Base64.encodeToString(ct, Base64.NO_WRAP))
            .put("exportedAt", pack.optLong("exportedAt", nowMs()))
            .put("sourceDeviceName", pack.optString("sourceDeviceName", "Travel Phone"))
    }

    fun decryptSyncPack(envelope: JSONObject, passphrase: String): JSONObject {
        val salt = Base64.decode(envelope.getString("salt"), Base64.DEFAULT)
        val iv = Base64.decode(envelope.getString("iv"), Base64.DEFAULT)
        val ct = Base64.decode(envelope.getString("ciphertext"), Base64.DEFAULT)
        val cipher = Cipher.getInstance("AES/GCM/NoPadding")
        cipher.init(Cipher.DECRYPT_MODE, deriveAesKey(passphrase, salt), GCMParameterSpec(128, iv))
        val plain = String(cipher.doFinal(ct), Charsets.UTF_8)
        return JSONObject(plain)
    }

    private fun mergeArrayById(local: JSONArray, incoming: JSONArray): Triple<JSONArray, Int, Int> {
        val map = LinkedHashMap<String, JSONObject>()
        for (i in 0 until local.length()) {
            val obj = local.getJSONObject(i)
            map[obj.getString("id")] = obj
        }
        var added = 0
        var updated = 0
        for (i in 0 until incoming.length()) {
            val inc = incoming.getJSONObject(i)
            val id = inc.getString("id")
            val ex = map[id]
            if (ex == null) {
                map[id] = inc
                added++
            } else if (inc.optLong("updatedAt", 0) > ex.optLong("updatedAt", 0)) {
                map[id] = inc
                updated++
            }
        }
        val out = JSONArray()
        map.values.forEach(out::put)
        return Triple(out, added, updated)
    }

    fun mergeSyncPack(local: JSONObject, pack: JSONObject): Pair<JSONObject, String> {
        val incData = pack.getJSONObject("data")
        val (txs, txAdd, txUpd) = mergeArrayById(local.getJSONArray("transactions"), incData.optJSONArray("transactions") ?: JSONArray())
        val (subs, subAdd, _) = mergeArrayById(local.getJSONArray("subscriptions"), incData.optJSONArray("subscriptions") ?: JSONArray())
        val (cats, _, _) = mergeArrayById(local.getJSONArray("categories"), incData.optJSONArray("categories") ?: JSONArray())
        val (rules, _, _) = mergeArrayById(local.getJSONArray("rules"), incData.optJSONArray("rules") ?: JSONArray())
        val (mems, _, _) = mergeArrayById(local.getJSONArray("members"), incData.optJSONArray("members") ?: JSONArray())
        val (banks, _, _) = mergeArrayById(local.optJSONArray("banks") ?: JSONArray(), incData.optJSONArray("banks") ?: JSONArray())
        val (cards, _, _) = mergeArrayById(local.optJSONArray("creditCards") ?: JSONArray(), incData.optJSONArray("creditCards") ?: JSONArray())
        val (autos, _, _) = mergeArrayById(local.optJSONArray("autoAccounts") ?: JSONArray(), incData.optJSONArray("autoAccounts") ?: JSONArray())
        val (rcpts, rcptAdd, _) = mergeArrayById(local.optJSONArray("receipts") ?: JSONArray(), incData.optJSONArray("receipts") ?: JSONArray())

        val merged = JSONObject(local.toString())
            .put("transactions", txs)
            .put("subscriptions", subs)
            .put("categories", cats)
            .put("rules", rules)
            .put("members", mems)
            .put("banks", banks)
            .put("creditCards", cards)
            .put("autoAccounts", autos)
            .put("receipts", rcpts)

        val src = pack.optString("sourceDeviceName", "Home Desktop")
        val msg = "Synced with $src: +$txAdd tx, $txUpd updated, +$subAdd bills, +$rcptAdd receipts"
        val settings = merged.getJSONObject("settings")
        settings.put("lastSyncedAt", nowMs())
        settings.put("lastSyncSummary", msg)
        val incSettings = incData.optJSONObject("settings")
        if (incSettings != null && incSettings.optLong("updatedAt", 0) > settings.optLong("updatedAt", 0)) {
            settings.put("currency", incSettings.optString("currency", settings.optString("currency")))
            settings.put("currencySymbol", incSettings.optString("currencySymbol", settings.optString("currencySymbol")))
            settings.put("startingBalance", incSettings.optDouble("startingBalance", settings.optDouble("startingBalance")))
        }
        return merged to msg
    }
}
