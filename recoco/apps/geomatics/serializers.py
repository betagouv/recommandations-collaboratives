from rest_framework import serializers

from .forms import in_site_country
from .models import AdministrativeUnit0, AdministrativeUnit1, Commune


class AdministrativeUnit0NestedSerializer(serializers.ModelSerializer):
    class Meta:
        model = AdministrativeUnit0
        fields = ["name", "code"]


class AdministrativeUnit1Serializer(serializers.ModelSerializer):
    class Meta:
        model = AdministrativeUnit1
        fields = ["name", "code", "admin_unit_0"]

    admin_unit_0 = AdministrativeUnit0NestedSerializer(read_only=True)


class AdministrativeUnit1CodesField(serializers.ManyRelatedField):
    """Reads and writes codes of the current site's country"""

    def __init__(self, **kwargs):
        super().__init__(
            child_relation=serializers.SlugRelatedField(
                slug_field="code", queryset=AdministrativeUnit1.on_site
            ),
            **kwargs,
        )

    def get_attribute(self, instance):
        return in_site_country(instance.admin_units_1)


class AdministrativeUnit1NestedSerializer(serializers.ModelSerializer):
    class Meta:
        model = AdministrativeUnit1
        fields = ["name", "code"]


class CommuneSerializer(serializers.ModelSerializer):
    class Meta:
        model = Commune
        fields = [
            "name",
            "insee",
            "postal",
            "admin_unit_1",
            "latitude",
            "longitude",
        ]

    admin_unit_1 = AdministrativeUnit1Serializer(read_only=True)


class AdministrativeUnit0Serializer(serializers.ModelSerializer):
    class Meta:
        model = AdministrativeUnit0
        fields = ["name", "code", "admin_units_1"]

    admin_units_1 = AdministrativeUnit1NestedSerializer(read_only=True, many=True)
