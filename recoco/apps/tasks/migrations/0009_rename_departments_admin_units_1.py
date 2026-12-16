from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("geomatics", "0010_rename_models_and_fields"),
        (
            "tasks",
            "0008_rename_condition_tags_taggit_taskrecommendation_condition_tags",
        ),
    ]

    operations = [
        migrations.RenameField(
            model_name="taskrecommendation",
            old_name="departments",
            new_name="admin_units_1",
        ),
    ]
