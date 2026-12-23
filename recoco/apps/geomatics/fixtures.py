import pytest
from model_bakery import baker

from recoco.apps.geomatics.models import Department


@pytest.fixture
def department_with_id_1(db):
    return baker.make(Department, id=1, code="99")


@pytest.fixture
def department_01(db):
    return baker.make(Department, id=2, code="01")
