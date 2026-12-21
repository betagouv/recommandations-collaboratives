from django.db import migrations


class Migration(migrations.Migration):
    """Drop the users metrics views before renaming the relation they read.

    Run `update_materialized_views` after migrating to rebuild them.
    """

    dependencies = [
        ("geomatics", "0010_rename_models_and_fields"),
        ("home", "0055_userprofile_is_bot"),
    ]

    operations = [
        migrations.RunPython(
            code=lambda apps, schema_editor: _drop_users_views(schema_editor),
            reverse_code=migrations.RunPython.noop,
        ),
    ]


def _drop_users_views(schema_editor):
    with schema_editor.connection.cursor() as cursor:
        cursor.execute(
            "SELECT schemaname, matviewname FROM pg_matviews "
            "WHERE matviewname = 'users'"
        )
        for schema, view in cursor.fetchall():
            cursor.execute(f"DROP MATERIALIZED VIEW IF EXISTS {schema}.{view} CASCADE")
