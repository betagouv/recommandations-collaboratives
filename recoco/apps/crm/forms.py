import nh3
from django import forms
from django.contrib.sites import models as sites_models
from django.utils.safestring import mark_safe
from markdownx.fields import MarkdownxFormField
from taggit.forms import TagField, TagWidget

from recoco.apps.addressbook import models as addressbook_models
from recoco.apps.geomatics.forms import (
    AdministrativeUnit1CodesField,
    keep_other_countries,
)
from recoco.apps.home import models as home_models

from . import models


class FixDisabledTagField(TagField):
    def clean(self, value):
        if self.disabled:
            return value
        return super().clean(value)


class SiteConfigurationForm(forms.ModelForm):
    crm_available_tags = FixDisabledTagField(
        required=False,
        disabled=True,
        widget=TagWidget(
            attrs={
                "class": "form-control",
                "id": "crm_available_tags",
                "placeholder": "Ajouter des tags",
                "data-role": "tagsinput",
                "data_role": "tagsinput",
                "readonly": True,
            }
        ),
        label="Tags d'impact disponibles sur les projets dans le CRM",
        help_text=mark_safe(  # noqa: S308
            "<a href='/crm/site_config/tags' target='_blank' class='fr-link'>Editer les tags</a>"
        ),
    )

    required_fields = [
        "main_topic",
        "description",
    ]

    # fields that are legally required but we don't want them to be bocking
    fake_required_fields = [
        "legal_owner",
        "legal_owner_name",
        "legal_address",
        "legal_phone_no",
        "dpo_contact_email",
        "gdpr_purposes",
        "target_audience",
    ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in self.required_fields:
            self.fields[name].required = True
        for name in self.fake_required_fields:
            self.fields[name].hide_optional_mention = True

    class Meta:
        model = home_models.SiteConfiguration

        fields = [
            "sender_name",
            "contact_form_recipient",
            "legal_address",
            "legal_owner",
            "legal_owner_name",
            "legal_phone_no",
            "description",
            "target_audience",
            "dpo_contact_email",
            "gdpr_purposes",
            "main_topic",
            "logo_large",
            "logo_small",
            "email_logo",
            "favicon",
            "crm_available_tags",
            "reminder_interval",
            "accept_handover",
            "public_resources",
            "crisp_token",
        ]

    def clean_gdpr_purposes(self):
        com = self.cleaned_data["gdpr_purposes"]
        return nh3.clean(com)


class CRMProfileForm(forms.ModelForm):
    """Update a user and her profile information"""

    first_name = forms.CharField(max_length=64, required=True)
    last_name = forms.CharField(max_length=64, required=True)
    username = forms.EmailField(
        required=True,
        help_text="En cas de modification, un email sera envoyé pour vérifier la nouvelle adresse.",
    )

    class Meta:
        model = home_models.UserProfile
        fields = [
            "organization",
            "organization_position",
            "phone_no",
        ]


class CRMOrganizationForm(forms.ModelForm):
    """Update an organization"""

    admin_units_1 = AdministrativeUnit1CodesField(required=False)

    class Meta:
        model = addressbook_models.Organization
        fields = ["name", "admin_units_1"]

    def clean_admin_units_1(self):
        return keep_other_countries(self.cleaned_data["admin_units_1"], self.instance)


class CRMOrganizationMergeForm(forms.Form):
    """Merge multiple organizations"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.fields["org_ids"].choices = [
            (t.id, t.name) for t in addressbook_models.Organization.objects.all()
        ]

    name = forms.CharField(max_length=200, required=True)
    org_ids = forms.MultipleChoiceField()


class CRMAdvisorForm(forms.ModelForm):
    """Update an advisor profile department list"""

    admin_units_1 = AdministrativeUnit1CodesField(required=False)

    class Meta:
        model = home_models.UserProfile
        fields = ["admin_units_1"]

    def clean_admin_units_1(self):
        return keep_other_countries(self.cleaned_data["admin_units_1"], self.instance)


class CRMSearchForm(forms.Form):
    query = forms.CharField(
        max_length=200,
        required=True,
        widget=forms.TextInput(attrs={"placeholder": "Rechercher dans le CRM"}),
    )


class CRMNoteForm(forms.ModelForm):
    """Generic Note creation/edition"""

    class Meta:
        model = models.Note
        fields = ["kind", "title", "content", "tags", "sticky"]

    content = MarkdownxFormField()


class CRMProjectForm(forms.Form):
    """Update project properties"""

    notifications = forms.BooleanField(required=False)
    statistics = forms.BooleanField(required=False)


class ProjectAnnotationForm(forms.Form):
    tag = forms.CharField(required=True)


class ProjectHandover(forms.Form):
    """Hand over a project to another Site"""

    site = forms.ModelChoiceField(
        queryset=sites_models.Site.objects.filter(configuration__accept_handover=True)
    )


# eof
