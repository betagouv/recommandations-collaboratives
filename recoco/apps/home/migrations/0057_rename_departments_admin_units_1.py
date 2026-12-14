from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("home", "0056_drop_users_materialized_view"),
    ]

    operations = [
        migrations.RenameField(
            model_name="userprofile",
            old_name="departments",
            new_name="admin_units_1",
        ),
        migrations.RenameField(
            model_name="advisoraccessrequest",
            old_name="departments",
            new_name="admin_units_1",
        ),
    ]
