from django.contrib.sites.models import Site
from django.db import migrations

from recoco.apps.metrics.processor import MaterializedView


def _users_materialized_view():
    from django.conf import settings

    for spec in settings.METRICS_MATERIALIZED_VIEWS_SPEC:
        if spec.get("name") == "users":
            return MaterializedView.from_spec(spec=spec)
    raise RuntimeError("No 'users' materialized view spec found")


def recreate_users_views(apps, schema_editor):
    mv = _users_materialized_view()
    with schema_editor.connection.cursor() as cursor:
        mv.set_cursor(cursor)
        mv.create()
        mv.refresh()
        for site in Site.objects.order_by("id"):
            mv.create_for_site(site=site)
            mv.refresh_for_site(site=site)


class Migration(migrations.Migration):
    """Rebuild the users views now that the M2M through table is renamed."""

    dependencies = [
        ("home", "0057_rename_departments_admin_units_1"),
    ]

    operations = [
        migrations.RunPython(
            code=recreate_users_views,
            reverse_code=migrations.RunPython.noop,
        ),
    ]
