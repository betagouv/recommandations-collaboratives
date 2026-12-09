import nh3
from actstream import action
from django.contrib.contenttypes.models import ContentType
from django.db import transaction
from drf_spectacular.utils import OpenApiTypes, extend_schema_field
from notifications import models as notifications_models
from rest_framework import serializers
from rest_framework.fields import SerializerMethodField
from taggit.serializers import TagListSerializerField, TaggitSerializer

from recoco import verbs
from recoco.apps.conversations import models as conversation_models
from recoco.apps.geomatics.models import Commune
from recoco.apps.geomatics.serializers import CommuneSerializer
from recoco.apps.home.serializers import UserSerializer
from recoco.apps.home.utils import (
    UnavailableAccountException,
    get_verified_human_for_site,
)
from recoco.apps.tasks import models as task_models
from recoco.rest_api.serializers import BaseSerializerMixin
from recoco.utils import get_group_for_site

from .models import Document, Note, Project, ProjectSite, Topic, UserProjectStatus
from .utils import assign_collaborator, assign_role, get_roles


class TopicSerializer(serializers.HyperlinkedModelSerializer):
    class Meta:
        model = Topic

        fields = ["name"]


@extend_schema_field(OpenApiTypes.STR)
class TopicListingField(serializers.RelatedField):
    def to_representation(self, value):
        return value.name


class DocumentSerializer(serializers.HyperlinkedModelSerializer):
    class Meta:
        model = Document
        fields = [
            "id",
            "the_file",
            "the_link",
            "filename",
            "description",
            "uploaded_by",
            "created_on",
            "pinned",
        ]

    uploaded_by = UserSerializer(read_only=True)


class NewDocumentSerializer(serializers.ModelSerializer):
    class Meta:
        model = Document
        fields = ["the_file", "the_link", "description", "id", "private"]


class InlineProjectSiteSerializer(serializers.ModelSerializer):
    class Meta:
        model = ProjectSite
        fields = ["id", "site", "is_origin", "status"]
        read_only_fields = ["id", "site", "is_origin"]


class ProjectSiteSerializer(serializers.ModelSerializer):
    class Meta:
        model = ProjectSite
        fields = ["id", "project", "site", "is_origin", "status"]
        read_only_fields = ["id", "project", "site", "is_origin"]


class ProjectSerializer(
    TaggitSerializer, BaseSerializerMixin, serializers.HyperlinkedModelSerializer
):
    class Meta:
        model = Project
        fields = [
            "id",
            "name",
            "description",
            "inactive_since",
            "status",
            "created_on",
            "updated_on",
            "org_name",
            "switchtenders",
            "commune",
            "location",
            "latitude",
            "longitude",
            "recommendation_count",
            "public_message_count",
            "private_message_count",
            "project_sites",
            "tags",
            "is_diagnostic_done",
            "advisors_note",
            "exclude_stats",
            "muted",
            "deleted",
            "topics",
            "orga_owner",
        ]

        read_only_fields = [
            "exclude_stats",
            "muted",
            "deleted",
        ]

    switchtenders = UserSerializer(read_only=True, many=True)
    tags = TagListSerializerField()
    project_sites = InlineProjectSiteSerializer(read_only=True, many=True)
    commune = CommuneSerializer(read_only=True)

    recommendation_count = serializers.SerializerMethodField()
    public_message_count = serializers.SerializerMethodField()
    private_message_count = serializers.SerializerMethodField()
    latitude = serializers.SerializerMethodField()
    longitude = serializers.SerializerMethodField()

    @extend_schema_field(serializers.IntegerField)
    def get_recommendation_count(self, obj) -> int:
        return task_models.Task.on_site.published().filter(project=obj).count()

    @extend_schema_field(serializers.IntegerField)
    def get_public_message_count(self, obj) -> int:
        return conversation_models.Message.not_deleted.filter(project=obj).count()

    @extend_schema_field(serializers.IntegerField)
    def get_private_message_count(self, obj) -> int:
        return Note.on_site.private().filter(project=obj).count()

    @extend_schema_field(serializers.FloatField)
    def get_latitude(self, obj) -> float | None:
        return obj.location_y

    @extend_schema_field(serializers.FloatField)
    def get_longitude(self, obj) -> float | None:
        return obj.location_x

    advisors_note = serializers.SerializerMethodField()

    def get_advisors_note(self, obj) -> str | None:
        if self.current_user and self.current_user.has_perm(
            "projects.use_private_notes", obj
        ):
            return obj.advisors_note

    topics = TopicListingField(read_only=True, many=True)

    orga_owner = SerializerMethodField()

    @extend_schema_field(serializers.CharField)
    def get_orga_owner(self, obj) -> str:
        return (
            obj.owner.profile.organization.name
            if obj.owner and obj.owner.profile.organization
            else ""
        )

    def validate_description(self, value):
        return nh3.clean(value)


class ProjectLocationSerializer(BaseSerializerMixin, serializers.ModelSerializer):
    """Restricted write serializer for the Project PATCH endpoint.

    Used for callers who only hold `projects.change_location` (any project
    collaborator, draft or not -> see `COLLABORATOR_DRAFT_PERMISSIONS`/
    `COLLABORATOR_PERMISSIONS`) so that only `location` is writable.
    `name`/`description`/`tags`/etc. stay reserved for advisors, who hold
    `projects.change_project`/`projects.use_project_tags`, matching the
    classic (non-REST) views.
    """

    class Meta:
        model = Project
        fields = ["id", "location"]
        read_only_fields = ["id"]


class ProjectNotificationsSerializer(serializers.Serializer):
    """Counters of the current user's unread notifications for a project"""

    count = serializers.IntegerField()
    has_collaborator_activity = serializers.BooleanField()
    unread_public_messages = serializers.IntegerField()
    unread_private_messages = serializers.IntegerField()
    new_recommendations = serializers.IntegerField()


class UserProjectSerializer(ProjectSerializer):
    class Meta(ProjectSerializer.Meta):
        fields = ProjectSerializer.Meta.fields + [
            "is_switchtender",
            "is_observer",
            "notifications",
        ]

    is_switchtender = serializers.SerializerMethodField()

    @extend_schema_field(serializers.BooleanField)
    def get_is_switchtender(self, obj) -> bool:
        # FIXME check that we should reduce switchteders to current site
        request = self.context.get("request")
        return request.user in obj.switchtenders.all()

    is_observer = serializers.SerializerMethodField()

    @extend_schema_field(serializers.BooleanField)
    def get_is_observer(self, obj) -> bool:
        request = self.context.get("request")
        return request.user.pk in obj.switchtender_sites.on_site().filter(
            is_observer=True
        ).values_list("switchtender__id", flat=True)

    notifications = serializers.SerializerMethodField()

    @extend_schema_field(ProjectNotificationsSerializer)
    def get_notifications(self, obj) -> dict:
        request = self.context.get("request")

        notifications = notifications_models.Notification.on_site.filter(
            recipient=request.user
        )

        project_ct = ContentType.objects.get_for_model(obj)

        advisor_group = get_group_for_site("advisor", request.site)
        advisors = [
            int(advisor)
            for advisor in advisor_group.user_set.values_list("id", flat=True)
        ]

        unread_notifications = notifications.filter(
            target_content_type=project_ct.pk, target_object_id=obj.pk
        ).unread()

        unread_public_messages = unread_notifications.filter(
            verb=verbs.Conversation.POST_MESSAGE
        )
        unread_private_messages = unread_notifications.filter(
            verb=verbs.Conversation.PRIVATE_MESSAGE
        )
        new_recommendations = unread_notifications.filter(
            verb=verbs.Recommendation.CREATED
        )

        return {
            "count": unread_notifications.count(),
            "has_collaborator_activity": unread_notifications.exclude(
                actor_object_id__in=advisors
            ).exists(),
            "unread_public_messages": unread_public_messages.count(),
            "unread_private_messages": unread_private_messages.count(),
            "new_recommendations": new_recommendations.count(),
        }


# a project created through the API skips moderation, so it cannot start in
# one of the moderation states
API_PROJECT_STATES = [
    (state, label)
    for state, label in ProjectSite.PROJECTSITE_STATES
    if state not in ("PRE_DRAFT", "DRAFT", "REJECTED")
]


def validate_and_get_human_for_site(email, site):
    """Return the user with given email, refusing an unknown or unusable account"""
    try:
        return get_verified_human_for_site(email, site)
    except UnavailableAccountException as exc:
        raise serializers.ValidationError(
            "Aucun compte utilisable ici ne correspond à cette adresse."
        ) from exc


class NewProjectSerializer(ProjectSerializer):
    """Create an already validated project, on the current site"""

    class Meta(ProjectSerializer.Meta):
        fields = ProjectSerializer.Meta.fields + ["insee", "postcode", "owner_email"]
        read_only_fields = ProjectSerializer.Meta.read_only_fields + [
            "created_on",
            "updated_on",
            "inactive_since",
            "is_diagnostic_done",
        ]

    # the same fields as the onboarding form asks, cf. onboarding.forms
    insee = serializers.CharField(max_length=5, write_only=True)
    postcode = serializers.CharField(max_length=5, write_only=True)
    owner_email = serializers.EmailField(max_length=150, write_only=True)

    # read only on the parent serializer
    latitude = serializers.FloatField(
        source="location_y", required=False, min_value=-90, max_value=90
    )
    longitude = serializers.FloatField(
        source="location_x", required=False, min_value=-180, max_value=180
    )

    description = serializers.CharField(required=True)
    tags = TagListSerializerField(required=False)

    # read only on the parent serializer, since it belongs to the project site
    status = serializers.ChoiceField(
        choices=API_PROJECT_STATES,
        required=False,
        default="TO_PROCESS",
    )

    def validate_owner_email(self, value):
        # converts email from string to user at this point
        return validate_and_get_human_for_site(value, self.current_site)

    def validate(self, data):
        if ("location_y" in data) != ("location_x" in data):
            raise serializers.ValidationError(
                "Latitude and longitude must be given together."
            )

        insee = data["insee"]
        postcode = data["postcode"]

        # an insee code can have several postcodes, each its own commune
        commune = Commune.objects.filter(insee=insee, postal=postcode).first()
        if commune is None:
            raise serializers.ValidationError(
                {
                    "insee": f"No commune found for insee code '{insee}' "
                    f"and postcode '{postcode}'."
                }
            )

        # commune is read only on the parent serializer, it is only writable
        # here, through the insee code
        data["commune"] = commune

        return data

    @transaction.atomic
    def create(self, validated_data):
        validated_data.pop("insee")
        validated_data.pop("postcode")
        owner = validated_data.pop("owner_email")  # validation converted email to user
        # status is not a field of the project, but of its site
        status = validated_data.pop("status")

        # the owner is recorded as the submitter, the bot only shows in the
        # history as the one who validated the project
        validated_data["submitted_by"] = owner

        project = super().create(validated_data)

        # the project skips moderation, it is created already validated
        project.project_sites.create(
            site=self.current_site, status=status, is_origin=True
        )

        assign_collaborator(owner, project, is_owner=True)

        # keep the project history as the moderation and the invitation would,
        # but without notifying anyone (no project_* signal is sent)
        action.send(
            self.current_user,
            verb=verbs.Project.VALIDATED_BY,
            action_object=project,
            target=project,
        )
        action.send(
            owner,
            verb=verbs.Project.JOINED_OWNER,
            action_object=project,
            target=project,
        )

        return project


class NewProjectInputSerializer(BaseSerializerMixin, serializers.Serializer):
    """OpenAPI request schema for POST /api/projects/, mirroring what
    NewProjectSerializer actually accepts (its full field set also carries
    the read-only response representation, unusable as a request schema).

    Keep in sync with NewProjectSerializer's writable fields.
    """

    name = serializers.CharField(max_length=128)
    description = serializers.CharField()
    insee = serializers.CharField(max_length=5)
    postcode = serializers.CharField(max_length=5)
    owner_email = serializers.EmailField(max_length=150)
    org_name = serializers.CharField(max_length=256, required=False)
    location = serializers.CharField(max_length=256, required=False, allow_null=True)
    latitude = serializers.FloatField(
        required=False, min_value=-90, max_value=90, allow_null=True
    )
    longitude = serializers.FloatField(
        required=False, min_value=-180, max_value=180, allow_null=True
    )
    tags = TagListSerializerField(required=False)
    status = serializers.ChoiceField(
        choices=API_PROJECT_STATES, required=False, default="TO_PROCESS"
    )


class ProjectParticipantSerializer(BaseSerializerMixin):
    """Someone attached to a project, with the invite roles they hold on it

    On creation, the person is given by `email` and attached with the `roles`
    given to the project of the view, without anyone being notified. Roles
    they already hold are kept. `created` tells afterwards whether the person
    just got at least one role.

    On a partial update, the participant comes from the url: `roles` replaces
    the roles they hold, and `is_owner` makes them the owner.
    """

    ROLES = ["COLLABORATOR", "ADVISOR"]

    JOINED_VERBS = {
        "COLLABORATOR": verbs.Project.JOINED_BY_INVITATION,
        "ADVISOR": verbs.Project.BECAME_ADVISOR,
    }

    email = serializers.EmailField()
    # required on creation, optional on a partial update, where no role at
    # all removes the participant
    roles = serializers.ListField(child=serializers.ChoiceField(choices=ROLES))
    is_owner = serializers.BooleanField(required=False)

    created = False

    @property
    def project(self) -> Project:
        return self.context["view"].project

    # override to have a clean swagger
    def get_fields(self):
        fields = super().get_fields()
        view = self.context.get("view")
        if getattr(view, "action", None) == "partial_update":
            # the participant comes from the url, the email is only given back
            fields["email"].read_only = True
        return fields

    def validate(self, data):
        if "email" not in data:
            # a partial update, the participant comes from the url
            return data

        if not data.get("roles"):
            raise serializers.ValidationError(
                {"roles": "At least one role must be given."}
            )

        try:
            data["user"] = validate_and_get_human_for_site(
                data["email"], self.current_site
            )
        except serializers.ValidationError as exc:
            raise serializers.ValidationError({"email": exc.detail}) from exc
        return data

    @transaction.atomic
    def create(self, validated_data):
        user = validated_data["user"]

        for role in dict.fromkeys(validated_data["roles"]):
            if assign_role(user, self.project, role, self.current_site):
                self.created = True
                # keep the project history, but without notifying anyone
                action.send(
                    user,
                    verb=self.JOINED_VERBS[role],
                    action_object=self.project,
                    target=self.project,
                )

        return {
            # the email is given back as it was sent
            "email": validated_data["email"],
            "roles": get_roles(user, self.project, self.current_site),
            "is_owner": self.project.owner == user,
        }


class ProjectForListSerializer(BaseSerializerMixin):
    class Meta:
        model = Project
        fields = []

    def to_representation(self, data):
        """Return a representation of data (optimized version)"""
        # uses our optimized queryset and not project serializer
        commune = data.commune
        commune_data = format_commune(commune)

        result = {
            "id": data.id,
            "name": data.name,
            "description": data.description,
            "org_name": data.org_name,
            "status": data.project_site_status,
            "inactive_since": data.inactive_since,
            "created_on": data.created_on,
            "updated_on": data.updated_on,
            "switchtenders": format_switchtenders(data),
            "is_switchtender": data.is_switchtender,
            "is_observer": data.is_observer,
            "commune": commune_data,
            "location": data.location,
            "latitude": data.location_y,
            "longitude": data.location_x,
            "notifications": data.notifications,
            "project_sites": format_sites(data),
            "tags": [tag.name for tag in data.tags.all()],
            "owner": format_owner(data),
            "muted": data.muted,
            "exclude_stats": data.exclude_stats,
            "advisors_note": data.advisors_note,
            "deleted": data.deleted,
            "topics": [t.name for t in data.topics.all()],
            "orga_owner": (
                data.owner.profile.organization.name
                if data.owner and data.owner.profile.organization
                else ""
            ),
        }

        for field_name in self.context.get("plugin_extra_fields", []):
            result[field_name] = getattr(data, field_name, None)

        return result


class UserProjectStatusSerializer(serializers.HyperlinkedModelSerializer):
    class Meta:
        model = UserProjectStatus
        fields = ["id", "project", "status"]

    project = UserProjectSerializer(read_only=True)


class UserProjectStatusForListSerializer(serializers.BaseSerializer):
    class Meta:
        model = UserProjectStatus
        fields = []

    def to_representation(self, data):
        """Return a representation of data (optimized version)"""
        # use our optimized queryset and not project serializer
        commune_data = format_commune(data.project.commune)

        return {
            "id": data.id,
            "status": data.status,
            "project": {
                "id": data.project.id,
                "name": data.project.name,
                "org_name": data.project.org_name,
                "status": data.project.project_sites.current().status,
                "created_on": data.project.created_on,
                "updated_on": data.project.updated_on,
                "switchtenders": format_switchtenders(data.project),
                "inactive_since": data.project.inactive_since,
                "is_switchtender": data.is_switchtender,
                "is_observer": data.is_observer,
                "commune": commune_data,
                "notifications": data.project.notifications,
                "recommendation_count": data.project.recommendation_count,
                "public_message_count": data.project.public_message_count,
                "private_message_count": data.project.private_message_count,
                "project_sites": format_sites(data.project),
            },
        }


class UserProjectStatusProjectResponseSerializer(serializers.Serializer):
    """Shape of the nested `project` dict of UserProjectStatusForListSerializer
    (schema-only declaration, not used for serialization)"""

    id = serializers.IntegerField()
    name = serializers.CharField()
    org_name = serializers.CharField()
    status = serializers.CharField()
    created_on = serializers.DateTimeField()
    updated_on = serializers.DateTimeField()
    switchtenders = serializers.ListField(child=serializers.DictField())
    inactive_since = serializers.DateTimeField(allow_null=True)
    is_switchtender = serializers.BooleanField()
    is_observer = serializers.BooleanField()
    commune = serializers.DictField()
    notifications = ProjectNotificationsSerializer()
    recommendation_count = serializers.IntegerField()
    public_message_count = serializers.IntegerField()
    private_message_count = serializers.IntegerField()
    project_sites = serializers.ListField(child=serializers.DictField())


class UserProjectStatusResponseSerializer(serializers.Serializer):
    """Shape of UserProjectStatusForListSerializer's representation
    (schema-only declaration, not used for serialization)"""

    id = serializers.IntegerField()
    status = serializers.CharField()
    project = UserProjectStatusProjectResponseSerializer()


def format_owner(project):
    owner = project.owner
    if not owner:
        return None
    return {
        "id": owner.id,
        "first_name": owner.first_name,
        "last_name": owner.last_name,
        "username": owner.username,
        "email": owner.email,
        "profile": {
            "organization": {
                "id": owner.profile.organization.id
                if owner.profile.organization
                else None,
                "name": (
                    owner.profile.organization.name
                    if owner.profile.organization
                    else ""
                ),
            }
        },
    }


def format_commune(commune):
    if not commune:
        return None
    return {
        "name": commune.name,
        "insee": commune.insee,
        "postal": commune.postal,
        "department": {
            "code": commune.department.code,
            "name": commune.department.name,
            "region": {
                "code": commune.department.region.code,
                "name": commune.department.region.name,
            },
        },
        "latitude": commune.latitude,
        "longitude": commune.longitude,
    }


def format_switchtenders(project):
    return [
        {
            "first_name": s.first_name,
            "last_name": s.last_name,
            "username": s.username,
            "email": s.email,
            "profile": {
                "organization": {
                    "name": (
                        s.profile.organization.name if s.profile.organization else ""
                    ),
                }
            },
        }
        for s in project.switchtenders.all()
    ]


def format_sites(project):
    return [
        {
            "id": ps.id,
            "site": ps.site_id,
            "is_origin": ps.is_origin,
            "status": ps.status,
        }
        for ps in project.project_sites.all()
    ]


# eof
