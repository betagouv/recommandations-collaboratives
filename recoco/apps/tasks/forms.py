# encoding: utf-8

"""
Forms for tasks application

author  : raphael.marvie@beta.gouv.fr,guillaume.libersat@beta.gouv.fr
created : 2021-12-14 10:36:20 CEST
"""

from django import forms
from django.contrib.sites.models import Site
from django.db.models import Q
from markdownx.fields import MarkdownxFormField

from recoco.apps.addressbook.models import Contact
from recoco.apps.geomatics.forms import (
    AdministrativeUnit1CodesField,
    AdministrativeUnits1FormMixin,
)
from recoco.apps.projects import models as projects_models
from recoco.apps.resources import models as resources_models
from recoco.utils import is_staff_for_site

from . import models

##################################################
# Tasks
##################################################


class TaskRecommendationForm(AdministrativeUnits1FormMixin, forms.ModelForm):
    """Form new task recommendation creation"""

    admin_units_1 = AdministrativeUnit1CodesField(
        label="Départements concernés", required=False
    )

    class Meta:
        model = models.TaskRecommendation
        fields = ["condition_tags", "resource", "text", "admin_units_1"]


class TaskFollowupForm(forms.ModelForm):
    """Create a new followup for a task"""

    class Meta:
        model = models.TaskFollowup
        fields = ["comment"]


class UpdateTaskFollowupForm(forms.ModelForm):
    """Update a followup for a task"""

    class Meta:
        model = models.TaskFollowup
        fields = ["comment"]


class RsvpTaskFollowupForm(forms.Form):
    comment = forms.CharField(widget=forms.Textarea, required=False)


class ResourceTaskForm(forms.ModelForm):
    """Create and task for push resource"""

    notify_email = forms.BooleanField(initial=False, required=False)

    class Meta:
        model = models.Task
        fields = ["intent", "content", "contact", "notify_email"]


class PushTypeActionForm(forms.Form):
    """Determine which type of push it is"""

    def __init__(self, user, *args, **kwargs):
        super(PushTypeActionForm, self).__init__(*args, **kwargs)

        # Allow only projects on the current site with a usable status
        current_site = Site.objects.get_current()

        project_qs = projects_models.Project.objects.filter(
            sites=current_site,
        ).select_related("commune__admin_unit_1")

        if not is_staff_for_site(user, site=current_site):
            project_qs = project_qs.filter(switchtenders=user)

        project_qs = project_qs.exclude(
            Q(project_sites__status__in=["DRAFT", "REJECTED"]),
            ~Q(project_sites__site=current_site),
        ).distinct()

        self.fields["project"].queryset = project_qs

        self.fields["contact"].queryset = Contact.objects.filter(
            site=current_site,
        ).distinct()

    PUSH_TYPES = (
        ("single", "single"),
        ("external_resource", "external_resource"),
        ("noresource", "noresource"),
    )

    push_type = forms.ChoiceField(choices=PUSH_TYPES)
    project = forms.ModelChoiceField(
        queryset=projects_models.Project.objects.none(),
        empty_label="(Veuillez sélectionner un dossier)",
        required=True,
    )
    contact = forms.ModelChoiceField(
        queryset=Contact.objects.none(),
        empty_label="(Veuillez sélectionner un contact)",
        required=False,
    )


class CreateActionBaseForm(forms.ModelForm):
    """Base form for action creation"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["contact"].queryset = Contact.on_site

    topic_name = forms.CharField(required=False)


class CreateActionWithoutResourceForm(CreateActionBaseForm):
    """Create an action for a project, without attached resource"""

    class Meta:
        model = models.Task
        fields = ["intent", "content", "public", "contact"]


class CreateActionWithResourceForm(CreateActionBaseForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["resource"].queryset = resources_models.Resource.on_site.exclude(
            status=resources_models.Resource.DRAFT
        ).with_ds_annotations()

    class Meta:
        model = models.Task
        fields = ["intent", "content", "public", "resource", "contact"]

    resource = forms.ModelChoiceField(
        queryset=resources_models.Resource.on_site
    )  # resource is overriden in init


class UpdateTaskForm(forms.ModelForm):
    """Form for task update"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["resource"].queryset = resources_models.Resource.on_site.exclude(
            status=resources_models.Resource.DRAFT
        ).with_ds_annotations()
        self.fields["contact"].queryset = Contact.on_site

    content = MarkdownxFormField(required=False)
    topic_name = forms.CharField(required=False)

    class Meta:
        model = models.Task

        fields = [
            "intent",
            "content",
            "resource",
            "public",
            "contact",
        ]


class RemindTaskForm(forms.Form):
    """Remind task after X days"""

    days = forms.IntegerField(min_value=0, required=False, initial=42)


# eof
