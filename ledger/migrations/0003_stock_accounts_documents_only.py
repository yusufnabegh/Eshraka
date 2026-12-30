from django.db import migrations

STOCK_ACCOUNTS = ["1140", "1141", "1142", "1143"]


def close_to_manual_entries(apps, schema_editor):
    apps.get_model("ledger", "Account").objects.filter(code__in=STOCK_ACCOUNTS).update(documents_only=True)


class Migration(migrations.Migration):
    dependencies = [("ledger", "0002_account_documents_only")]
    operations = [migrations.RunPython(close_to_manual_entries, migrations.RunPython.noop)]
