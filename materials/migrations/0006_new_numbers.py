"""Every existing item takes a number from its range; its old code stays as the old number."""

from django.db import migrations

from core.numbering import NumberRange, renumber, seed_ranges


def forwards(apps, schema_editor):
    ranges, material = apps.get_model("core", "NumberRange"), apps.get_model("materials", "Material")
    seed_ranges(ranges, apps.get_model("core", "ItemGroup"))
    choose = NumberRange.choose.__func__
    renumber(material, ranges, lambda m: choose(ranges, "material", *(
        ("product", None) if m.kind == "product" else ("other", m.group))))


def backwards(apps, schema_editor):
    for m in apps.get_model("materials", "Material").objects.exclude(old_code=""):
        m.code, m.old_code = m.old_code, ""
        m.save(update_fields=["code", "old_code"])


class Migration(migrations.Migration):
    dependencies = [("materials", "0005_material_old_code_alter_material_code_and_more")]
    operations = [migrations.RunPython(forwards, backwards)]
