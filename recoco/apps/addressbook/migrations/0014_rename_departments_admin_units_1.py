from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("geomatics", "0010_rename_models_and_fields"),
        ("addressbook", "0013_alter_organization_name"),
    ]

    operations = [
        migrations.RenameField(
            model_name="organization",
            old_name="departments",
            new_name="admin_units_1",
        ),
    ]
