from watson.search import SearchAdapter

from recoco.utils import strip_accents


class OrganizationSearchAdapter(SearchAdapter):
    fields = (
        "name",
        "admin_units_1__name",
        "admin_units_1__code",
    )

    def prepare_content(self, content):
        content = super().prepare_content(content)
        return strip_accents(content)


class ContactSearchAdapter(SearchAdapter):
    fields = (
        "last_name",
        "first_name",
        "email",
        "division",
        "organization__name",
        "organization__group__name",
        "organization__admin_units_1__name",
        "organization__admin_units_1__code",
        "organization__admin_units_1__admin_unit_0__name",
        "organization__admin_units_1__admin_unit_0__code",
    )

    def prepare_content(self, content):
        content = super().prepare_content(content)
        return strip_accents(content)
