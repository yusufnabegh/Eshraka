"""Eshraka's starting chart of accounts (trading and manufacturing).
The accountant reviews it and can add accounts later from the admin."""

from django.db import transaction

from .models import Account

A, L, E, I, X = (Account.Type.ASSET, Account.Type.LIABILITY, Account.Type.EQUITY,
                 Account.Type.INCOME, Account.Type.EXPENSE)

# (code, parent code, type, is_group, Arabic, English)
CHART = [
    ("1", None, A, True, "الأصول", "Assets"),
    ("11", "1", A, True, "الأصول المتداولة", "Current assets"),
    ("1101", "11", A, False, "النقدية بالصندوق", "Cash on hand"),
    ("1102", "11", A, False, "البنك", "Bank"),
    ("1110", "11", A, False, "العملاء", "Customers (receivables)"),
    ("1120", "11", A, False, "ضريبة القيمة المضافة - مدخلات", "VAT input"),
    ("1130", "11", A, False, "دفعات مقدمة للموردين", "Advances to suppliers"),
    ("1140", "11", A, False, "مخزون الخامات", "Raw materials inventory"),
    ("1141", "11", A, False, "إنتاج تحت التشغيل", "Work in progress"),
    ("1142", "11", A, False, "مخزون الإنتاج التام", "Finished goods inventory"),
    ("1143", "11", A, False, "مخزون البواقي", "Offcuts inventory"),
    ("12", "1", A, True, "الأصول الثابتة", "Fixed assets"),
    ("1201", "12", A, False, "الآلات والمعدات", "Machinery and equipment"),
    ("1202", "12", A, False, "مجمع إهلاك الآلات", "Accumulated depreciation"),
    ("2", None, L, True, "الخصوم", "Liabilities"),
    ("21", "2", L, True, "الخصوم المتداولة", "Current liabilities"),
    ("2101", "21", L, False, "الموردون", "Suppliers (payables)"),
    ("2102", "21", L, False, "بضاعة مستلمة لم تصل فاتورتها", "Goods received not invoiced"),
    ("2103", "21", L, False, "المقاولون من الباطن", "Subcontractors payable"),
    ("2104", "21", L, False, "تأمينات محتجزة للمقاولين", "Retention payable"),
    ("2110", "21", L, False, "ضريبة القيمة المضافة - مخرجات", "VAT output"),
    ("2111", "21", L, False, "ضريبة الخصم والتحصيل تحت حساب الضريبة", "Withholding tax payable"),
    ("2120", "21", L, False, "عربون ودفعات مقدمة من العملاء", "Customer deposits"),
    ("2130", "21", L, False, "مصروفات مستحقة", "Accrued expenses"),
    ("3", None, E, True, "حقوق الملكية", "Equity"),
    ("3101", "3", E, False, "رأس المال", "Capital"),
    ("3102", "3", E, False, "الأرباح المحتجزة", "Retained earnings"),
    ("3103", "3", E, False, "أرصدة افتتاحية", "Opening balances"),
    ("4", None, I, True, "الإيرادات", "Income"),
    ("4101", "4", I, False, "مبيعات المعرض", "Showroom sales"),
    ("4102", "4", I, False, "مبيعات أثاث حسب الطلب", "Made-to-order sales"),
    ("4103", "4", I, False, "إيرادات المشروعات", "Project income"),
    ("4104", "4", I, False, "إيرادات التصميم والتركيب", "Design and installation income"),
    ("5", None, X, True, "التكاليف والمصروفات", "Costs and expenses"),
    ("51", "5", X, True, "تكلفة المبيعات", "Cost of sales"),
    ("5101", "51", X, False, "تكلفة البضاعة المباعة", "Cost of goods sold"),
    ("5102", "51", X, False, "تكلفة المشروعات", "Project costs"),
    ("5103", "51", X, False, "هالك التصنيع", "Manufacturing scrap"),
    ("5104", "51", X, False, "فروقات الجرد", "Stock count differences"),
    ("5105", "51", X, False, "تسويات تكلفة المخزون", "Stock cost corrections"),
    ("5106", "51", X, False, "فروق أسعار المشتريات", "Purchase price differences"),
    ("52", "5", X, True, "تكاليف المصنع", "Factory costs"),
    ("5201", "52", X, False, "أجور المصنع", "Factory wages"),
    ("5202", "52", X, False, "مصروفات المصنع غير المباشرة", "Factory overheads"),
    ("5203", "52", X, False, "أجور محملة على الإنتاج", "Labour applied to production"),
    ("5204", "52", X, False, "مصروفات محملة على الإنتاج", "Overhead applied to production"),
    ("5205", "52", X, False, "خامات ومهمات استهلاكية للمصنع", "Factory supplies used"),
    ("53", "5", X, True, "المصروفات الإدارية", "Administrative expenses"),
    ("5301", "53", X, False, "رواتب إدارية", "Administrative salaries"),
    ("5302", "53", X, False, "إيجار", "Rent"),
    ("5303", "53", X, False, "كهرباء ومياه", "Utilities"),
    ("5304", "53", X, False, "مصروفات بنكية", "Bank charges"),
    ("5305", "53", X, False, "مهمات ومستلزمات مستهلكة", "Office and showroom supplies used"),
]

# Accounts that only documents may post to. A manual entry here would make the
# account disagree with the stock behind it.
DOCUMENTS_ONLY = {"1130", "1140", "1141", "1142", "1143", "2101", "2102"}


@transaction.atomic
def load_chart():
    created = 0
    by_code = {}
    for code, parent, typ, is_group, ar, en in CHART:
        account, was_created = Account.objects.get_or_create(
            code=code,
            defaults={"parent": by_code.get(parent), "type": typ, "is_group": is_group, "name_ar": ar, "name_en": en,
                      "documents_only": code in DOCUMENTS_ONLY},
        )
        by_code[code] = account
        created += was_created
    return created
