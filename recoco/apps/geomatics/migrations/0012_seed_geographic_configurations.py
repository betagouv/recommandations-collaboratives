from django.db import migrations

COUNTRIES = {"FR": "France", "BE": "Belgique"}

CONFIGURATIONS = [
    {
        "code": "FR",
        "name": "France",
        "country_id": "FR",
        "locale": "fr_FR",
        "admin_unit_0_label": "Région",
        "admin_unit_1_label": "Département",
        "admin_unit_1_all_label": "Tous les départements",
        "admin_unit_1_mine_label": "Mes départements",
        "admin_unit_1_none_label": "Aucun département",
        "commune_label": "Commune",
        "commune_code_label": "Code INSEE",
        "postcode_label": "Code postal",
        "postcode_length": 5,
        "geocoder": "ban",
        "map_latitude": 46.5,
        "map_longitude": 1.2,
    },
    {
        "code": "WA",
        "name": "Wallonie",
        "country_id": "BE",
        "locale": "fr_BE",
        "admin_unit_0_label": "Région",
        "admin_unit_1_label": "Province",
        "admin_unit_1_all_label": "Toutes les provinces",
        "admin_unit_1_mine_label": "Mes provinces",
        "admin_unit_1_none_label": "Aucune province",
        "commune_label": "Commune",
        "commune_code_label": "Code INS",
        "postcode_label": "Code postal",
        "postcode_length": 4,
        "geocoder": "icar",
        "map_latitude": 50.3149,
        "map_longitude": 5.0085,
    },
]


def seed_geographic_configurations(apps, schema_editor):
    Country = apps.get_model("geomatics", "Country")
    GeographicConfiguration = apps.get_model("geomatics", "GeographicConfiguration")

    for code, name in COUNTRIES.items():
        Country.objects.get_or_create(code=code, defaults={"name": name})
    for values in CONFIGURATIONS:
        defaults = {k: v for k, v in values.items() if k != "code"}
        GeographicConfiguration.objects.get_or_create(
            code=values["code"], defaults=defaults
        )


class Migration(migrations.Migration):
    dependencies = [
        ("geomatics", "0011_geographicconfiguration"),
    ]

    operations = [
        migrations.RunPython(seed_geographic_configurations, migrations.RunPython.noop),
    ]
