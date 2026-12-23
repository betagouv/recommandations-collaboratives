import json

from django.db import migrations


def convert_versions(apps, old_name, new_name, mapping):
    Version = apps.get_model("reversion", "Version")
    versions = Version.objects.filter(
        content_type__app_label="resources",
        content_type__model="resource",
        format="json",
        serialized_data__contains=f'"{old_name}"',
    )

    for version in versions.iterator():
        data = json.loads(version.serialized_data)
        fields = data[0]["fields"]
        if old_name not in fields:
            continue
        # Units that no longer exist are left out: restoring them would fail
        fields[new_name] = [
            mapping[value] for value in fields.pop(old_name) if value in mapping
        ]
        version.serialized_data = json.dumps(data, ensure_ascii=False)
        version.save(update_fields=["serialized_data"])


def codes_to_ids(apps, schema_editor):
    """Saved versions predate multi-country support: their codes are French."""
    AdministrativeUnit1 = apps.get_model("geomatics", "AdministrativeUnit1")
    units = AdministrativeUnit1.objects.filter(admin_unit_0__country="FR")
    mapping = {code: str(pk) for pk, code in units.values_list("pk", "code")}
    convert_versions(apps, "departments", "admin_units_1", mapping)


def ids_to_codes(apps, schema_editor):
    AdministrativeUnit1 = apps.get_model("geomatics", "AdministrativeUnit1")
    units = AdministrativeUnit1.objects.values_list("pk", "code")
    mapping = {str(pk): code for pk, code in units}
    convert_versions(apps, "admin_units_1", "departments", mapping)


class Migration(migrations.Migration):
    """Let resource versions saved before the rename restore their departments."""

    dependencies = [
        ("contenttypes", "0002_remove_content_type_name"),
        ("geomatics", "0010_rename_models_and_fields"),
        ("resources", "0034_rename_departments_admin_units_1"),
        ("reversion", "0002_add_index_on_version_for_content_type_and_db"),
    ]

    operations = [migrations.RunPython(codes_to_ids, ids_to_codes)]
