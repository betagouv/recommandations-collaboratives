from csvexport.actions import csvexport
from django.contrib import admin
from django.contrib.admin import RelatedFieldListFilter
from django.contrib.auth import models as auth_models
from django.contrib.auth.admin import UserAdmin
from django.contrib.auth.forms import UserChangeForm
from django.core.exceptions import ValidationError
from django.db.models import Count

from . import models
from .bots import BOT_PRIVILEGE_ERROR, human_role_groups, is_bot


@admin.register(models.SiteConfiguration)
class SiteConfigurationAdmin(admin.ModelAdmin):
    list_display = ("site", "project_survey")


class ProfileInline(admin.StackedInline):
    model = models.UserProfile
    can_delete = False
    verbose_name_plural = "Profile"
    fk_name = "user"
    readonly_fields = ("is_bot",)


class IsMultipleSiteFilter(admin.SimpleListFilter):
    title = "Muti-site"
    parameter_name = "multisite"

    def lookups(self, request, model_admin):
        return (("yes", "Yes"), ("no", "No"))

    def queryset(self, request, queryset):
        queryset = queryset.annotate(sites_count=Count("profile__sites"))
        if self.value() == "yes":
            return queryset.filter(sites_count__gt=1)
        if self.value() == "no":
            return queryset.filter(sites_count=1)


class MysteriousOrgaFieldFilter(RelatedFieldListFilter):
    def field_choices(self, field, request, model_admin):
        return [(781, "Mairie")]


class BotAwareUserChangeForm(UserChangeForm):
    """Shows a form error, rather than a crash from the model signals, when
    someone tries to give human privileges to a bot."""

    def clean(self):
        cleaned_data = super().clean()
        if not is_bot(self.instance.pk):
            return cleaned_data

        groups = cleaned_data.get("groups")
        permissions = cleaned_data.get("user_permissions")
        if (
            cleaned_data.get("is_staff")
            or cleaned_data.get("is_superuser")
            or (permissions is not None and permissions.exists())
            or (groups is not None and human_role_groups(groups).exists())
        ):
            raise ValidationError(BOT_PRIVILEGE_ERROR)
        return cleaned_data


class CustomUserAdmin(UserAdmin):
    form = BotAwareUserChangeForm
    inlines = (ProfileInline,)
    list_display = (
        "username",
        "email",
        "first_name",
        "last_name",
        "is_staff",
        "is_bot",
        "organization",
        "sites",
    )

    actions = [csvexport]

    list_filter = (
        ("profile__organization", MysteriousOrgaFieldFilter),
        "profile__deleted",
        "date_joined",
        "is_staff",
        "is_superuser",
        "is_active",
        "profile__is_bot",
        IsMultipleSiteFilter,
        "groups",
        "profile__sites",
    )

    list_per_page = 50

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .select_related("profile")
            .prefetch_related("profile__sites")
            .select_related("profile__organization")
        )

    @admin.display(description="Bot", boolean=True)
    def is_bot(self, instance):
        return instance.profile.is_bot

    @admin.display(description="Organization")
    def organization(self, instance):
        return instance.profile.organization

    @admin.display(description="Sites")
    def sites(self, instance):
        return ",".join([site.name for site in instance.profile.sites.all()])

    def get_inline_instances(self, request, obj=None):
        if not obj:
            return list()

        return super().get_inline_instances(request, obj)


admin.site.unregister(auth_models.User)
admin.site.register(auth_models.User, CustomUserAdmin)


@admin.register(models.AdvisorAccessRequest)
class AdvisorAccessRequestAdmin(admin.ModelAdmin):
    list_display = (
        "user",
        "status",
    )
    list_filter = (
        "site",
        "status",
    )
    ordering = ("-created",)
    readonly_fields = ("handled_by",)

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .select_related("user", "handled_by")
            .prefetch_related("admin_units_1")
        )
