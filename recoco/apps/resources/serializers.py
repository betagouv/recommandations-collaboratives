from django.contrib.auth import models as auth_models
from rest_framework import serializers
from rest_framework.relations import PrimaryKeyRelatedField
from taggit.serializers import TagListSerializerField, TaggitSerializer

from recoco.rest_api.serializers import BaseSerializerMixin

from ..addressbook.models import Contact
from ..geomatics.forms import keep_other_countries
from ..geomatics.serializers import AdministrativeUnit1CodesField
from .models import Category, Resource, ResourceAddon


class ResourceCreatorSerializer(serializers.HyperlinkedModelSerializer):
    class Meta:
        model = auth_models.User

        fields = [
            "first_name",
            "last_name",
        ]


class CategorySerializer(serializers.HyperlinkedModelSerializer):
    class Meta:
        model = Category

        fields = [
            "id",
            "name",
        ]


class ResourceSerializer(
    BaseSerializerMixin, TaggitSerializer, serializers.HyperlinkedModelSerializer
):
    class Meta:
        model = Resource
        fields = [
            "id",
            "title",
            "subtitle",
            "tags",
            "status",
            "web_url",
            "embeded_url",
            "has_dsresource",
            "category",
            "support_orga",
            "admin_units_1",
            "created_by",
            "expires_on",
            "nb_uses",
        ]
        read_only_fields = [
            "created_by",
            "nb_uses",
        ]

    web_url = serializers.URLField(source="get_absolute_url", read_only=True)
    embeded_url = serializers.URLField(source="get_embeded_url", read_only=True)
    tags = TagListSerializerField()
    created_by = ResourceCreatorSerializer(read_only=True, many=False)
    category = CategorySerializer(read_only=True)
    has_dsresource = serializers.BooleanField(read_only=True, default=False)
    # SlugRelatedField(slug_field="code") rather than PrimaryKeyRelatedField:
    # keeps the API accepting/returning department codes (e.g. "01") instead
    # of the internal surrogate id, unaffected by AdministrativeUnit1.code no longer
    # being the primary key (caused by the geomatics i18n migration).
    admin_units_1 = AdministrativeUnit1CodesField()
    nb_uses = serializers.IntegerField(required=False)

    def validate_admin_units_1(self, value):
        return keep_other_countries(value, self.instance)


class ResourceDetailSerializer(ResourceSerializer):
    class Meta(ResourceSerializer.Meta):
        fields = ResourceSerializer.Meta.fields + [
            "summary",
            "content",
            "created_on",
            "updated_on",
            "nb_uses",
            "contacts",
            "expires_on",
            "expired",
        ]
        read_only_fields = ResourceSerializer.Meta.read_only_fields + [
            "created_on",
            "updated_on",
            "created_by",
            "nb_uses",
        ]

    contacts = serializers.PrimaryKeyRelatedField(queryset=Contact.objects, many=True)
    nb_uses = serializers.IntegerField(required=False)


class ResourceWritableSerializer(ResourceDetailSerializer):
    class Meta(ResourceDetailSerializer.Meta):
        read_only_fields = []

    category = PrimaryKeyRelatedField(queryset=Category.objects)

    def save(self, **kwargs):
        return super().save(
            created_by=self.current_user, sites=[self.current_site], **kwargs
        )


class ResourceURIImportSerializer(serializers.Serializer):
    uri = serializers.URLField()


class ResourceWebhookSerializer(
    BaseSerializerMixin, TaggitSerializer, serializers.HyperlinkedModelSerializer
):
    class Meta:
        model = Resource
        fields = (
            "id",
            "title",
            "subtitle",
            "tags",
            "status",
        )

    tags = TagListSerializerField()


class ResourceAddonSerializer(BaseSerializerMixin, serializers.ModelSerializer):
    class Meta:
        model = ResourceAddon
        fields = [
            "id",
            "nature",
            "recommendation",
            "data",
            "enabled",
        ]

    def save(self, **kwargs):
        if recommendation := self.validated_data.get("recommendation"):
            if not recommendation.resource:
                raise serializers.ValidationError(
                    "Recommendation must be linked to a resource."
                )
            if recommendation.site != self.current_site:
                raise serializers.ValidationError(
                    "Recommendation must be linked to the current site."
                )

        return super().save(**kwargs)
