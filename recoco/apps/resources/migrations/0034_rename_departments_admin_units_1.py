from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("geomatics", "0010_rename_models_and_fields"),
        ("resources", "0033_resource_support_orga"),
    ]

    operations = [
        migrations.RenameField(
            model_name="resource",
            old_name="departments",
            new_name="admin_units_1",
        ),
    ]
