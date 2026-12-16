from django.db import migrations


class Migration(migrations.Migration):
    """Drop the users materialized views before renaming its source M2M.

    geomatics.0009 already drops them before repointing the through
    table's column; this IF EXISTS drop remains a harmless safety net.
    Postgres refuses to alter a column they depend on, and 0058 rebuilds
    them with the final field names.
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
