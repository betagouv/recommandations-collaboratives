# encoding: utf-8

"""
Models for home application

authors: guillaume.libersat@beta.gouv.fr, raphael.marvie@beta.gouv.fr
created: 2022-05-16 17:44:55 CET
"""

from django.contrib.auth import models as auth_models
from django.contrib.sites import models as sites_models
from django.db import transaction
from django.db.models import Q
from phonenumber_field.serializerfields import PhoneNumberField
from rest_framework import serializers

from recoco.apps.addressbook.serializers import NestedOrganizationSerializer
from recoco.apps.addressbook.utils import get_or_create_organization

from .models import SiteConfiguration, UserProfile


class UserProfileSerializer(serializers.HyperlinkedModelSerializer):
    class Meta:
        model = UserProfile

        fields = ["organization", "organization_position"]

    organization = NestedOrganizationSerializer(read_only=True, many=False)


class UserSerializer(serializers.HyperlinkedModelSerializer):
    class Meta:
        model = auth_models.User

        fields = [
            "username",
            "first_name",
            "last_name",
            "email",
            "profile",
            "is_active",
        ]

    profile = UserProfileSerializer(read_only=True, many=False)


# todo should not be necessary when orga is duplicated to project (#2124)
class UserWebhookSerializer(serializers.ModelSerializer):
    class Meta:
        model = auth_models.User

        fields = ["id", "email", "projects"]

    projects = serializers.SerializerMethodField()

    def get_projects(self, instance):
        return list(
            instance.projectmember_set.filter(is_owner=True).values_list(
                "project", flat=True
            )
        )


class UserCreationSerializer(serializers.ModelSerializer):
    organization_name = serializers.CharField(write_only=True, max_length=90)
    organization_position = serializers.CharField(write_only=True, max_length=200)
    phone_no = PhoneNumberField(write_only=True)

    class Meta:
        model = auth_models.User
        fields = [
            "id",
            "last_name",
            "first_name",
            "email",
            "phone_no",
            "organization_name",
            "organization_position",
        ]
        extra_kwargs = {
            "email": {"required": True, "allow_blank": False},
            "first_name": {"required": True, "allow_blank": False},
            "last_name": {"required": True, "allow_blank": False},
        }

    def validate_email(self, value):
        if auth_models.User.objects.filter(
            Q(username__iexact=value) | Q(email__iexact=value)
        ).exists():
            raise serializers.ValidationError(
                "Un utilisateur avec cette adresse email existe déjà."
            )
        return value

    @transaction.atomic
    def create(self, validated_data):
        site = self.context["site"]
        phone_no = validated_data.pop("phone_no")
        org_name = validated_data.pop("organization_name")
        organization_position = validated_data.pop("organization_position")

        user = auth_models.User.objects.create_user(
            username=validated_data["email"], **validated_data
        )

        # profile is created by the post_save receiver in home.models
        profile = user.profile
        profile.phone_no = phone_no
        profile.organization = get_or_create_organization(site, org_name)
        profile.organization_position = organization_position
        profile.save()
        profile.sites.add(site)
        return user


class SiteConfigurationSerializer(serializers.ModelSerializer):
    class Meta:
        model = SiteConfiguration

        fields = [
            "legal_owner",
            "legal_address",
            "description",
            "logo_large",
            "logo_small",
        ]


class SiteSerializer(serializers.HyperlinkedModelSerializer):
    class Meta:
        model = sites_models.Site

        fields = [
            "id",
            "name",
            "domain",
            "configuration",
        ]

    configuration = SiteConfigurationSerializer(read_only=True, many=False)
