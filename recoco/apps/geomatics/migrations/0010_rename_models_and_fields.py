from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [
        ("geomatics", "0009_department_id_region_id_alter_department_code_and_more"),
    ]

    operations = [
        migrations.RenameModel(old_name="Region", new_name="AdministrativeUnit0"),
        migrations.RenameModel(old_name="Department", new_name="AdministrativeUnit1"),
        migrations.RenameField(
            model_name="administrativeunit1",
            old_name="region",
            new_name="admin_unit_0",
        ),
        migrations.RenameField(
            model_name="commune",
            old_name="department",
            new_name="admin_unit_1",
        ),
        migrations.AlterField(
            model_name="administrativeunit0",
            name="country",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.PROTECT,
                related_name="admin_units_0",
                to="geomatics.country",
            ),
        ),
        migrations.AlterField(
            model_name="administrativeunit1",
            name="admin_unit_0",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="admin_units_1",
                to="geomatics.administrativeunit0",
            ),
        ),
        migrations.AlterModelOptions(
            name="administrativeunit0",
            options={
                "verbose_name": "unité administrative de niveau 0",
                "verbose_name_plural": "unités administratives de niveau 0",
            },
        ),
        migrations.AlterModelOptions(
            name="administrativeunit1",
            options={
                "verbose_name": "unité administrative de niveau 1",
                "verbose_name_plural": "unités administratives de niveau 1",
            },
        ),
    ]
