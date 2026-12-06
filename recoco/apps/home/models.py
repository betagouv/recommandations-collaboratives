# encoding: utf-8

"""
Models for home application

authors: guillaume.libersat@beta.gouv.fr, raphael.marvie@beta.gouv.fr
created: 2021-11-15 14:44:55 CET
"""

from actstream.managers import ActionManager
from allauth.account.models import EmailAddress
from django.contrib.auth import models as auth_models
from django.contrib.auth.models import Permission
from django.contrib.contenttypes.models import ContentType
from django.contrib.sites.managers import CurrentSiteManager
from django.contrib.sites.models import Site
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Exists, OuterRef
from django.db.models.query import QuerySet
from django.db.models.signals import post_migrate, post_save
from django.dispatch import receiver
from django.urls import reverse
from django.utils.encoding import force_str
from guardian.core import ObjectPermissionChecker
from guardian.ctypes import get_content_type
from guardian.managers import BaseObjectPermissionManager
from guardian.models import (
    BaseGenericObjectPermission,
    GroupObjectPermissionAbstract,
    GroupObjectPermissionBase,
    UserObjectPermissionAbstract,
    UserObjectPermissionBase,
)
from model_utils.models import TimeStampedModel
from phonenumber_field.modelfields import PhoneNumberField
from taggit.managers import TaggableManager

from recoco.apps.addressbook import models as addressbook_models
from recoco.apps.geomatics import models as geomatics
from recoco.utils import render_markdown

from . import apps

SITE_GROUP_PERMISSIONS = {
    "staff": (
        "sites.moderate_projects",
        "sites.list_projects",
        "sites.delete_projects",
        "sites.see_deleted_projects",
        "sites.manage_resources",
        "sites.use_crm",
        "sites.use_addressbook",
        "sites.change_addressbook",
    ),
    "admin": (
        "sites.manage_surveys",
        "sites.manage_configuration",
    ),
    "advisor": (
        "sites.list_projects",
        "sites.use_addressbook",
        "sites.change_addressbook",
        "sites.manage_resources",
    ),
    "trusted_bot": (),
}


# We need the permission to be associated to the site and not to the surveys
@receiver(post_migrate)
def create_site_permissions(sender, **kwargs):
    if sender.name != apps.HomeConfig.name:
        return

    site_ct = ContentType.objects.get(app_label="sites", model="site")
    auth_models.Permission.objects.get_or_create(
        codename="manage_configuration",
        name="Can manage the configuration",
        content_type=site_ct,
    )

    auth_models.Permission.objects.get_or_create(
        codename="manage_users",
        name="Can create other users",
        content_type=site_ct,
    )


class SiteActionManager(CurrentSiteManager, ActionManager):
    pass


class ManagerWithAddressValidationStatus(models.Manager):
    # annotates with email validation status
    def get_queryset(self):
        return (
            super()
            .get_queryset()
            .annotate(
                email_validated=Exists(
                    EmailAddress.objects.filter(
                        user_id=OuterRef("user_id"), verified=True
                    )
                )
            )
        )


class UserProfileManager(ManagerWithAddressValidationStatus):
    """Manager for active UserProfile"""

    use_in_migrations = True

    def get_queryset(self):
        return (
            super()
            .get_queryset()
            .filter(deleted=None, disabled=None)
            .exclude(user__username="AnonymousUser")
        )


class UserProfileOnSiteManager(CurrentSiteManager, ManagerWithAddressValidationStatus):
    """Manager for active UserProfile on the current site"""

    pass


class DeletedUserProfileManager(ManagerWithAddressValidationStatus):
    """Manager for deleted UserProfile"""

    def get_queryset(self):
        return super().get_queryset().exclude(deleted=None, disabled=None)


class UserProfile(models.Model):
    """Represents the profile of a user"""

    all = ManagerWithAddressValidationStatus()
    objects = UserProfileManager()
    on_site = UserProfileOnSiteManager()
    deleted_objects = DeletedUserProfileManager()

    user = models.OneToOneField(
        auth_models.User, on_delete=models.CASCADE, related_name="profile"
    )

    departments = models.ManyToManyField(
        geomatics.Department, related_name="user_profiles", blank=True
    )

    organization = models.ForeignKey(
        addressbook_models.Organization,
        blank=True,
        null=True,
        on_delete=models.SET_NULL,
        related_name="registered_profiles",
    )

    sites = models.ManyToManyField(Site)

    phone_no = PhoneNumberField(blank=True)

    organization_position = models.CharField(null=True, blank=True, max_length=200)

    previous_activity_at = models.DateTimeField(null=True, blank=True)

    previous_deletion_warning_at = models.DateTimeField(null=True, blank=True)

    previous_activity_site = models.ForeignKey(
        Site,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        verbose_name="Dernier site consulté",
        related_name="users_previous_activity",
    )

    nb_deletion_warnings = models.IntegerField(default=0)

    deleted = models.DateTimeField(null=True, blank=True)

    disabled = models.DateTimeField(null=True, blank=True)

    login_with_code = models.BooleanField(default=False)

    requires_2fa = models.BooleanField(default=False)

    is_bot = models.BooleanField(
        default=False,
        editable=False,
        verbose_name="compte de service (bot)",
        help_text="Compte technique utilisé pour les accès machine-à-machine",
    )

    class Meta:
        verbose_name = "profil utilisateur"
        verbose_name_plural = "profils utilisateurs"
        base_manager_name = "all"  # used for related fields querysets

    def __str__(self):
        return f"<UserProfile: {self.user.username}>"


class SiteConfiguration(models.Model):
    site = models.OneToOneField(
        Site, on_delete=models.CASCADE, related_name="configuration"
    )

    project_survey = models.ForeignKey(
        "survey.Survey", null=True, on_delete=models.SET_NULL
    )
    onboarding = models.ForeignKey(
        "onboarding.Onboarding", null=True, on_delete=models.SET_NULL
    )
    onboarding_questions = models.ManyToManyField(
        "survey.Question",
        blank=True,
        help_text="Question présentées lors de la saisine",
    )

    sender_name = models.CharField(
        verbose_name="Nom de l'expéditeur des e-mails automatiques",
        help_text="Nom du service affiché comme expéditeur des e-mails",
        max_length=30,
    )
    contact_form_recipient = models.EmailField(
        verbose_name="E-mail de contact affiché sur le site et dans les e-mails automatiques",
        help_text="Format attendu : nom@domaine.fr",
    )
    legal_address = models.CharField(
        verbose_name="Adresse postale complète",
        help_text="L'adresse postale est notamment affichée en bas des emails automatiques et dans les pages légales. Format attendu : numéro et libellé de rue, code postal et commune",
        null=True,
        blank=True,
        max_length=100,
    )
    legal_owner = models.CharField(
        verbose_name="Entité légalement responsable du service",
        help_text="Par exemple : Cerema",
        null=True,
        blank=True,
        max_length=100,
    )

    legal_owner_name = models.CharField(
        verbose_name="Représentant ou représentante légale",
        help_text="Prénom, NOM, fonction",
        null=True,
        blank=True,
        max_length=100,
    )

    legal_phone_no = PhoneNumberField(
        verbose_name="Numéro de téléphone de l'organisation",
        help_text="Format attendu : +33102030405",
        null=True,
        blank=True,
    )

    # FIXME: CMS should manage this field
    description = models.TextField(
        verbose_name="Description du service",
        help_text="Description de 1 à 3 phrases.\n"
        "Par exemple : UrbanVitaliz est un service gratuit du Cerema et du Ministère de la Transition Écologique. Il oriente les collectivités dans leurs projets de réhabilitation de fonciers à l’abandon (friches industrielles, ferroviaires, d'activité, d'habitation etc), en associant les acteurs publics locaux.",
        null=True,
        blank=True,
    )

    # FIXME: CMS should manage this field
    target_audience = models.CharField(
        verbose_name="Bénéficiaires du service",
        help_text="Exemple : agents et élus de collectivités, d'association ou d'entreprises porteuses d'une projet de réhabilitation de friche, agents de l'Etat et autres établissements publics",
        null=True,
        blank=True,
        max_length=150,
    )

    dpo_contact_email = models.EmailField(
        verbose_name="Adresse e-mail du DPO",
        help_text="Format attendu : nom@domaine.fr",
        null=True,
        blank=True,
    )

    # FIXME: CMS should manage this field
    gdpr_purposes = models.TextField(
        verbose_name="Finalités du traitement des données",
        help_text="Par exemple :\n"
        "- principalement, le suivi et l’accompagnement des demandeurs (essentiellement collectivités mais aussi associations, entreprises ou particuliers) dans leurs projets de réhabilitation de friche ;\n"
        "- l’orientation de ces demandeurs vers les bons dispositifs, interlocuteurs et financements en fonction de leur situation ;\n"
        "- la réalisation d’études quantitatives et d’analyses sur les demandes déposées et les recommandations émises, permettant d’évaluer les besoins des demandeurs, et d’améliorer les accompagnements dispensés.",
        null=True,
        blank=True,
    )

    def gdpr_purposes_rendered(self):
        """Return gdpr_purposes as markdown"""
        return render_markdown(self.gdpr_purposes)

    # FIXME: CMS should manage this field
    main_topic = models.CharField(
        verbose_name="Thématique principale",
        help_text="Décrivez le plus brièvement possible la thématique de ce portail. \n"
        "Par exemple: Revitalisation des friches",
        null=True,
        blank=True,
    )

    crisp_token = models.CharField(
        verbose_name="Clé pour activer CRISP", null=True, blank=True
    )

    def logo_email_upload_path(self, filename):
        return self._logo_upload_path(filename, prefix="email")

    def logo_large_upload_path(self, filename):
        return self._logo_upload_path(filename, prefix="large")

    def logo_small_upload_path(self, filename):
        return self._logo_upload_path(filename, prefix="small")

    def favicon_upload_path(self, filename):
        return self._logo_upload_path(filename, prefix="favicon")

    def _logo_upload_path(self, filename, prefix=None):
        if prefix:
            prefix = f"{prefix}-"

        return f"images/{self.site.pk}/logo/{prefix}{filename}"

    logo_large = models.ImageField(
        verbose_name="Logo complet",
        help_text="Format supporté : PNG avec fond transparent. Format recommandé : rectangulaire horizontal.",
        null=True,
        blank=True,
        upload_to=logo_large_upload_path,
    )

    logo_small = models.ImageField(
        verbose_name="Logo réduit",
        help_text="Format supporté : PNG avec fond transparent. Format recommandé : carré, sans texte.",
        null=True,
        blank=True,
        upload_to=logo_small_upload_path,
    )

    email_logo = models.ImageField(
        verbose_name="Logo dans les e-mails automatiques",
        help_text="Format supporté : PNG avec fond transparent. Format recommandé : rectangulaire horizontal.",
        null=True,
        blank=True,
        upload_to=logo_email_upload_path,
    )

    favicon = models.ImageField(
        verbose_name="Favicon",
        help_text="Format supporté : PNG avec fond transparent. Format recommandé : carré, sans texte. Taille maximum : 192 * 192 px.",
        null=True,
        blank=True,
        upload_to=favicon_upload_path,
    )

    crm_available_tags = TaggableManager(
        blank=True,
        verbose_name="Tags d'impact disponibles sur les dossiers dans le CRM",
        help_text=(
            "Liste de tags séparés par une virgule. Si le tag contient plusieurs mots les encadrer par des guillemets."
            "Attention, veillez à ne pas retirer un tag utilisé dans un dossier, "
            'celui-ci ne pourra plus être retiré depuis le CRM. ex: "signature convention", diagnostic, "lancement travaux"'
        ),
    )
    reminder_interval = models.IntegerField(
        default=6 * 7,
        verbose_name="Fréquence des emails de rappel",
        help_text="En jours",
    )

    accept_handover = models.BooleanField(
        default=True,
        verbose_name="Accepter des propositions de dossiers venant d'autres portails",
    )

    public_resources = models.BooleanField(
        default=True,
        verbose_name="Ressources publiques",
        help_text=(
            "Si cette option est activée, les ressources publiées sont visibles par "
            "tous les visiteurs, y compris non connectés, et peuvent être indexées "
            "par les moteurs de recherche. Sinon, seuls les utilisateurs connectés "
            "peuvent les consulter."
        ),
    )

    enabled_plugins = models.JSONField(
        default=list,
        blank=True,
        help_text="Liste des plugins activés sur ce portail",
    )

    embed_allowed_origins = models.JSONField(
        default=list,
        blank=True,
        help_text=(
            "Liste des origines (ex: https://exemple.gouv.fr) autorisées à "
            "intégrer ce portail dans une iframe (embed). Admin uniquement."
        ),
    )

    def __str__(self):
        return f"SiteConfiguration for '{self.site}'"

    def clean(self):
        super().clean()
        from recoco.apps.plugins.manager import get_plugin_manager

        installed = {name for name, _ in get_plugin_manager().list_name_plugin()}
        unknown = [name for name in self.enabled_plugins if name not in installed]
        if unknown:
            raise ValidationError(
                {
                    "enabled_plugins": (
                        f"Plugins inconnus : {', '.join(map(str, unknown))}. "
                        f"Plugins installés : {', '.join(sorted(installed)) or 'aucun'}."
                    )
                }
            )


@receiver(post_save, sender=auth_models.User)
def create_user_profile(sender, instance, created, **kwargs):
    """register user profile creation when a user is created"""
    if created:
        UserProfile.objects.get_or_create(user=instance)


#################################################################
# Django Guardian
#################################################################
class BaseObjectPermissionManagerOnSite(
    CurrentSiteManager, BaseObjectPermissionManager
):
    def get_or_create(self, defaults=None, **kwargs):
        if "site" not in kwargs.keys():
            kwargs["site"] = Site.objects.get_current()

        # XXX Not sure if needed -- better coverage needed to improve
        if defaults and "site" not in defaults.keys:
            kwargs["site"] = Site.objects.get_current()

        return super().get_or_create(defaults, **kwargs)

    def bulk_create(self, objs, batch_size=None, ignore_conflicts=False):
        for obj in objs:
            if not getattr(obj, "site", None):
                obj.site = Site.objects.get_current()

        return super().bulk_create(objs, batch_size, ignore_conflicts)


class UserObjectPermissionManagerOnSite(BaseObjectPermissionManagerOnSite):
    pass


class UserObjectPermissionOnSite(UserObjectPermissionBase, BaseGenericObjectPermission):
    """Override default model to take the current site into account"""

    site = models.ForeignKey(Site, on_delete=models.CASCADE)

    objects = UserObjectPermissionManagerOnSite()

    class Meta(UserObjectPermissionBase.Meta, BaseGenericObjectPermission.Meta):
        abstract = False
        indexes = [
            *UserObjectPermissionAbstract.Meta.indexes,
            models.Index(fields=["content_type", "object_pk", "user", "site"]),
        ]
        unique_together = ["user", "permission", "object_pk", "site"]


class GroupObjectPermissionManagerOnSite(BaseObjectPermissionManagerOnSite):
    pass


class GroupObjectPermissionOnSite(
    GroupObjectPermissionBase, BaseGenericObjectPermission
):
    """Override default model to take the current site into account"""

    site = models.ForeignKey(Site, on_delete=models.CASCADE)

    objects = GroupObjectPermissionManagerOnSite()

    class Meta(GroupObjectPermissionBase.Meta, BaseGenericObjectPermission.Meta):
        abstract = False
        indexes = [
            *GroupObjectPermissionAbstract.Meta.indexes,
            models.Index(fields=["content_type", "object_pk", "group", "site"]),
        ]
        unique_together = ["group", "permission", "object_pk", "site"]


### Monkey patch guardian behaviour so it returns current site permission
### and honours current site admins


# Users
def get_user_filters_with_sites(self, obj):
    """Monkey patched method to force filtering by current site.
    Should be removed as soon as guardian supports the site framework
    """
    filters = ObjectPermissionChecker.original_get_user_filters(self, obj)
    # Force filtering by current_site
    filters["userobjectpermissiononsite__site"] = Site.objects.get_current()
    return filters


ObjectPermissionChecker.original_get_user_filters = (
    ObjectPermissionChecker.get_user_filters
)
ObjectPermissionChecker.get_user_filters = get_user_filters_with_sites


# Groups
def get_group_filters_with_sites(self, obj):
    """Monkey patched method to force filtering by current site.
    Should be removed as soon as guardian supports the site framework
    """
    filters = ObjectPermissionChecker.original_get_group_filters(self, obj)
    # Force filtering by current_site
    filters["groupobjectpermissiononsite__site"] = Site.objects.get_current()
    return filters


ObjectPermissionChecker.original_get_group_filters = (
    ObjectPermissionChecker.get_group_filters
)
ObjectPermissionChecker.get_group_filters = get_group_filters_with_sites

# Permission getter, patched to honour staff group


def get_user_perms(self, obj):
    # XXX This introduces a security flaw where one can pass an object from another
    # site than the current one. This leads to a false positive and gives cross-site
    # privilege elevation.
    # For the sake of simplicity, we decided to keep it as is, given we're in control
    # of all calls.

    # FIXME Refactor to move that (circular import)
    from recoco import utils as uv_utils

    ctype = get_content_type(obj)

    # if we're admin of site, allow everything!
    if uv_utils.is_admin_for_site(self.user):
        return list(
            Permission.objects.filter(
                content_type=ctype,
            ).values_list("codename", flat=True)
        )

    # if we're staff, bypass only for project objects
    if uv_utils.is_staff_for_site(self.user):
        if ctype != get_content_type(Site):
            return list(
                Permission.objects.filter(
                    content_type=ctype,
                ).values_list("codename", flat=True)
            )

    return ObjectPermissionChecker.original_get_user_perms(self, obj)


ObjectPermissionChecker.original_get_user_perms = ObjectPermissionChecker.get_user_perms
ObjectPermissionChecker.get_user_perms = get_user_perms


# Override cache key identity using site
def get_local_cache_key_with_site(self, obj):
    ctype = get_content_type(obj)
    site = Site.objects.get_current()
    return (ctype.id, force_str(obj.pk), force_str(site.pk))


ObjectPermissionChecker.original_get_local_cache_key = (
    ObjectPermissionChecker.get_local_cache_key
)
ObjectPermissionChecker.get_local_cache_key = get_local_cache_key_with_site


class AdvisorAccessRequestQuerySet(QuerySet):
    def pending(self):
        return self.filter(status="PENDING")


class AdvisorAccessRequestManager(
    models.Manager.from_queryset(AdvisorAccessRequestQuerySet)
):
    use_in_migrations = False


class AdvisorAccessRequestSiteManager(
    CurrentSiteManager.from_queryset(AdvisorAccessRequestQuerySet)
):
    use_in_migrations = False


class AdvisorAccessRequest(TimeStampedModel):
    user = models.ForeignKey(
        auth_models.User,
        on_delete=models.CASCADE,
        related_name="advisor_access_requests",
    )

    site = models.ForeignKey(Site, on_delete=models.CASCADE)

    departments = models.ManyToManyField(
        geomatics.Department,
        blank=True,
        help_text="Départements pour lesquels le conseiller demande un accès",
    )

    status = models.CharField(
        max_length=20,
        choices=[
            ("PENDING", "En attente"),
            ("ACCEPTED", "Accepté"),
            ("REJECTED", "Rejeté"),
        ],
        default="PENDING",
    )

    handled_by = models.ForeignKey(
        auth_models.User,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="accepted_advisor_access_requests",
    )

    comment = models.TextField(
        null=True,
        blank=True,
        help_text="Commentaire laissé par le conseiller lors de la demande d'accès",
    )

    objects = AdvisorAccessRequestManager()
    on_site = AdvisorAccessRequestSiteManager()

    class Meta:
        verbose_name = "Demande d'accès conseiller"
        verbose_name_plural = "Demandes d'accès conseiller"
        ordering = ["-created"]
        unique_together = ["user", "site"]

    def accept(self, handled_by: auth_models.User = None):
        self.status = "ACCEPTED"
        self.handled_by = handled_by

    def reject(self, handled_by: auth_models.User = None):
        self.status = "REJECTED"
        self.handled_by = handled_by

    def modify(self, handled_by: auth_models.User = None):
        self.status = "PENDING"
        self.handled_by = handled_by

    @property
    def is_pending(self) -> bool:
        return self.status == "PENDING"

    @property
    def is_accepted(self) -> bool:
        return self.status == "ACCEPTED"

    @property
    def is_rejected(self) -> bool:
        return self.status == "REJECTED"

    def feed_label(self):
        department_str = ", ".join(
            [f"{dep.name} ({dep.code})" for dep in self.departments.all()]
        )
        return f'sur les départements {department_str} avec le commentaire : "{self.comment}"'

    def get_absolute_url(self):
        if self.is_pending:
            return (
                reverse("advisor-access-request-moderator", args=[self.id])
                + f"#action-{self.pk}"
            )
        return None


# eof
