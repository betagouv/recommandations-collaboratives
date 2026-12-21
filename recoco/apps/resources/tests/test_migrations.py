import json
from importlib import import_module

import pytest
import reversion
from django.apps import apps
from model_bakery import baker
from reversion.models import Version

from recoco.apps.geomatics.models import AdministrativeUnit1, Country
from recoco.apps.resources.models import Resource

migration = import_module(
    "recoco.apps.resources.migrations.0035_convert_saved_versions_admin_units_1"
)


@pytest.fixture
def ain(db):
    france = Country.objects.get(code="FR")
    return baker.make(AdministrativeUnit1, code="01", admin_unit_0__country=france)


@pytest.fixture
def old_version(ain):
    """A version saved before the rename, with a department that is now gone."""
    baker.make(AdministrativeUnit1, code="01", admin_unit_0__country__code="BE")
    with reversion.create_revision():
        baker.make(Resource, title="Été").save()
    version = Version.objects.get()
    data = json.loads(version.serialized_data)
    del data[0]["fields"]["admin_units_1"]
    data[0]["fields"]["departments"] = ["01", "999"]
    version.serialized_data = json.dumps(data, ensure_ascii=False)
    version.save()
    return version


def test_old_version_restores_its_departments(old_version, ain):
    migration.codes_to_ids(apps, None)

    Version.objects.get().revert()

    resource = Resource.objects.get()
    assert resource.title == "Été"
    assert list(resource.admin_units_1.all()) == [ain]


def test_reverse_puts_the_department_codes_back(old_version):
    migration.codes_to_ids(apps, None)
    migration.ids_to_codes(apps, None)

    fields = json.loads(Version.objects.get().serialized_data)[0]["fields"]
    assert fields["departments"] == ["01"]
    assert "admin_units_1" not in fields
