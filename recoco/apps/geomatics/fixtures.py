import pytest
from model_bakery import baker

from recoco.apps.geomatics.models import AdministrativeUnit1, Country


@pytest.fixture
def department_with_id_1(db):
    return baker.make(AdministrativeUnit1, id=1, code="99")


@pytest.fixture
def department_01(db):
    france = Country.objects.get(code="FR")
    return baker.make(
        AdministrativeUnit1, id=2, code="01", admin_unit_0__country=france
    )
