import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("geomatics", "0012_seed_geographic_configurations"),
        ("home", "0057_rename_departments_admin_units_1"),
    ]

    operations = [
        migrations.AddField(
            model_name="siteconfiguration",
            name="geographic_configuration",
            field=models.ForeignKey(
                default="FR",
                on_delete=django.db.models.deletion.PROTECT,
                related_name="site_configurations",
                to="geomatics.geographicconfiguration",
                verbose_name="Configuration géographique",
            ),
        ),
    ]
