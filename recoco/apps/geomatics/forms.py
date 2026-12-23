from django import forms

from .models import AdministrativeUnit1


class AdministrativeUnit1CodesField(forms.ModelMultipleChoiceField):
    """Accepts and renders codes, resolved in the current site's country"""

    def __init__(self, **kwargs):
        super().__init__(
            queryset=AdministrativeUnit1.objects.none(), to_field_name="code", **kwargs
        )

    def prepare_value(self, value):
        # another country's unit would show up as the local one with the same code
        if isinstance(value, list):
            site_units = set(self.queryset)
            value = [
                unit
                for unit in value
                if not isinstance(unit, AdministrativeUnit1) or unit in site_units
            ]
        return super().prepare_value(value)


class AdministrativeUnits1FormMixin:
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["admin_units_1"].queryset = AdministrativeUnit1.on_site.all()


def in_site_country(units):
    return units.filter(pk__in=AdministrativeUnit1.on_site.values("pk"))


def keep_other_countries(selected, instance):
    """Selected units, plus the instance's units outside the current site's country"""
    selected = list(selected)
    if instance is None or instance.pk is None:
        return selected
    others = instance.admin_units_1.exclude(
        pk__in=AdministrativeUnit1.on_site.values("pk")
    )
    return selected + list(others)


class AdministrativeUnits1ModelFormMixin(AdministrativeUnits1FormMixin):
    """Saving on one site keeps the units of other countries"""

    def clean_admin_units_1(self):
        return keep_other_countries(self.cleaned_data["admin_units_1"], self.instance)
