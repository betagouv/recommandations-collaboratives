import json
from importlib import import_module

import pytest
from django.apps import apps
from django.contrib.contenttypes.models import ContentType
from django.urls import reverse
from model_bakery import baker
from reversion.models import Version

from recoco.apps.geomatics.models import AdministrativeUnit1
from recoco.apps.resources.models import Resource
from recoco.utils import login

migration = import_module(
    "recoco.apps.resources.migrations.0035_convert_saved_versions_admin_units_1"
)


def make_version(resource, **fields):
    data = [{"model": "resources.resource", "pk": resource.pk, "fields": fields}]
    return baker.make(
        Version,
        content_type=ContentType.objects.get_for_model(Resource),
        object_id=resource.pk,
        db="default",
        format="json",
        serialized_data=json.dumps(data),
    )


def saved_fields(version):
    version.refresh_from_db()
    return json.loads(version.serialized_data)[0]["fields"]


@pytest.mark.django_db
def test_version_saved_before_the_rename_restores_departments(
    client, current_site, department_01
):
    resource = baker.make(Resource, sites=[current_site])
    version = make_version(resource, title="Été", departments=["01"])

    migration.codes_to_ids(apps, None)

    url = reverse("resources-resource-history-restore", args=[resource.id, version.pk])
    with login(client, groups=["example_com_staff"]):
        response = client.post(url)

    assert response.status_code == 302
    resource.refresh_from_db()
    assert resource.title == "Été"
    assert list(resource.admin_units_1.all()) == [department_01]


@pytest.mark.django_db
def test_version_codes_are_read_as_french_departments(department_01):
    baker.make(AdministrativeUnit1, id=3, code="01", admin_unit_0__country__code="BE")
    version = make_version(baker.make(Resource), departments=["01"])

    migration.codes_to_ids(apps, None)

    assert saved_fields(version) == {"admin_units_1": [str(department_01.pk)]}


@pytest.mark.django_db
def test_version_departments_that_no_longer_exist_are_dropped(department_01):
    version = make_version(baker.make(Resource), departments=["01", "999"])

    migration.codes_to_ids(apps, None)

    assert saved_fields(version) == {"admin_units_1": [str(department_01.pk)]}


@pytest.mark.django_db
def test_reverse_migration_puts_department_codes_back(department_01):
    version = make_version(baker.make(Resource), admin_units_1=[str(department_01.pk)])

    migration.ids_to_codes(apps, None)

    assert saved_fields(version) == {"departments": ["01"]}
