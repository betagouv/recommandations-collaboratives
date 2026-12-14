import pytest
from model_bakery import baker

from recoco.apps.geomatics.models import AdministrativeUnit1


@pytest.fixture
def department_with_id_1(db):
    return baker.make(AdministrativeUnit1, id=1, code="99")


@pytest.fixture
def department_01(db):
    return baker.make(AdministrativeUnit1, id=2, code="01")
