import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("geomatics", "0010_rename_models_and_fields"),
        ("home", "0058_recreate_users_materialized_view"),
    ]

    operations = [
        migrations.AddField(
            model_name="siteconfiguration",
            name="country",
            field=models.ForeignKey(
                default="FR",
                on_delete=django.db.models.deletion.PROTECT,
                related_name="site_configurations",
                to="geomatics.country",
                verbose_name="Pays",
            ),
        ),
    ]
