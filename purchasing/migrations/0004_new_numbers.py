"""Every existing supplier takes a number from its range; its old code stays as the old number."""

from django.db import migrations

from core.numbering import NumberRange, renumber, seed_ranges


def forwards(apps, schema_editor):
    ranges = apps.get_model("core", "NumberRange")
    seed_ranges(ranges, apps.get_model("core", "ItemGroup"))
    choose = NumberRange.choose.__func__
    renumber(apps.get_model("purchasing", "Supplier"), ranges, lambda s: choose(ranges, "supplier", s.kind))


def backwards(apps, schema_editor):
    for s in apps.get_model("purchasing", "Supplier").objects.exclude(old_code=""):
        s.code, s.old_code = s.old_code, ""
        s.save(update_fields=["code", "old_code"])


class Migration(migrations.Migration):
    dependencies = [("purchasing", "0003_supplier_kind_supplier_old_code_alter_supplier_code_and_more")]
    operations = [migrations.RunPython(forwards, backwards)]
