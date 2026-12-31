from django.db import migrations


def close_to_manual_entries(apps, schema_editor):
    apps.get_model("ledger", "Account").objects.filter(code="1130").update(documents_only=True)


class Migration(migrations.Migration):
    dependencies = [("ledger", "0004_supplier_accounts_documents_only")]
    operations = [migrations.RunPython(close_to_manual_entries, migrations.RunPython.noop)]
