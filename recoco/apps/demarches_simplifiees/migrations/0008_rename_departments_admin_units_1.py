from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("geomatics", "0010_rename_models_and_fields"),
        ("demarches_simplifiees", "0007_alter_dsresource_name"),
    ]

    operations = [
        migrations.RenameField(
            model_name="dsresource",
            old_name="departments",
            new_name="admin_units_1",
        ),
    ]
