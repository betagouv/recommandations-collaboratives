from django.contrib.auth.models import User
from django.contrib.postgres.aggregates import ArrayAgg
from django.db import connection
from django.db.models import BooleanField, Case, F, QuerySet, TextField, Value, When
from django.db.models.expressions import RawSQL
from django.db.models.functions import Concat, Lower, Replace

from ..utils import hash_field


def get_queryset() -> QuerySet:
    # geomatics.0009 recreates this view mid-migration, before home.0056 has
    # renamed the M2M through table: use placeholder columns until it exists.
    if "home_userprofile_admin_units_1" in connection.introspection.table_names():
        advising = ArrayAgg("profile__admin_units_1__code", distinct=True)
        advisor_scope = Case(
            When(
                is_advisor=True,
                profile__admin_units_1__isnull=True,
                then=Value("NATIO"),
            ),
            When(
                is_advisor=True,
                profile__admin_units_1__isnull=False,
                then=Value("REGIO"),
            ),
            default=None,
            output_field=TextField(),
        )
    else:
        advising = RawSQL("ARRAY[]::varchar[]", [])
        advisor_scope = Value(None, output_field=TextField())

    return (
        User.objects.order_by("date_joined")
        .annotate(
            hash=hash_field("id", salt="user"),
            site_domain=F("profile__sites__domain"),
            site_slug=Lower(
                Replace(
                    Replace(
                        "site_domain",
                        Value("-"),
                        Value("_"),
                    ),
                    Value("."),
                    Value("_"),
                )
            ),
            advisor_group_name=Concat("site_slug", Value("_advisor")),
            staff_group_name=Concat("site_slug", Value("_staff")),
        )
        .annotate(
            is_advisor=Case(
                When(groups__name=F("advisor_group_name"), then=True),
                default=False,
                output_field=BooleanField(),
            ),
            advising_departments=advising,
        )
        .annotate(
            is_site_staff=Case(
                When(groups__name=F("staff_group_name"), then=True),
                default=False,
                output_field=BooleanField(),
            )
        )
        .annotate(advisor_scope=advisor_scope)
        .values(
            "hash",
            "site_domain",
            "date_joined",
            "last_login",
            "is_advisor",
            "advising_departments",
            "advisor_scope",
            "is_site_staff",
        )
        .order_by("hash")
        .distinct()
    )
