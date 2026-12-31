from django.db import migrations


def close_to_manual_entries(apps, schema_editor):
    apps.get_model("ledger", "Account").objects.filter(code__in=["2101", "2102"]).update(documents_only=True)


class Migration(migrations.Migration):
    dependencies = [("ledger", "0003_stock_accounts_documents_only")]
    operations = [migrations.RunPython(close_to_manual_entries, migrations.RunPython.noop)]
