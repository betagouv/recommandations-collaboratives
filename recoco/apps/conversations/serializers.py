# serializers.py
from actstream.models import Action
from django.contrib.auth.models import User
from django.db import models, transaction
from drf_spectacular.utils import OpenApiTypes, extend_schema_field
from rest_framework import serializers
from rest_polymorphic.serializers import PolymorphicSerializer

from recoco.apps.home.serializers import UserSerializer
from recoco.apps.plugins.utils import is_disabled_plugin_model
from recoco.apps.projects.models import Document, Project
from recoco.apps.tasks.models import Task

from ..addressbook.models import Contact
from .models import (
    ContactNode,
    DocumentNode,
    MarkdownNode,
    Message,
    Node,
    RecommendationNode,
)


class NodeSerializer(serializers.ModelSerializer):
    class Meta:
        model = Node
        fields = ("position",)


class MarkdownNodeSerializer(serializers.ModelSerializer):
    class Meta:
        model = MarkdownNode
        fields = (
            "position",
            "text",
        )


class RecommendationNodeSerializer(serializers.ModelSerializer):
    class Meta:
        model = RecommendationNode
        fields = ("position", "text", "recommendation_id")

    recommendation_id = serializers.PrimaryKeyRelatedField(
        source="recommendation", queryset=Task.on_site
    )


class ContactNodeSerializer(serializers.ModelSerializer):
    class Meta:
        model = ContactNode
        fields = (
            "position",
            "contact_id",
        )

    contact_id = serializers.PrimaryKeyRelatedField(
        source="contact", queryset=Contact.on_site
    )


class DocumentNodeSerializer(serializers.ModelSerializer):
    class Meta:
        model = DocumentNode
        fields = (
            "position",
            "document_id",
        )

    document_id = serializers.PrimaryKeyRelatedField(
        source="document", queryset=Document.on_site
    )


class NodeListSerializer(serializers.ListSerializer):
    def to_representation(self, data):
        # Plugins add their own node types (model_serializer_mapping is
        # extended at startup, for every tenant): hide the nodes of plugins
        # the current tenant has not enabled.
        nodes = data.all() if isinstance(data, models.manager.BaseManager) else data
        return super().to_representation(
            [node for node in nodes if not is_disabled_plugin_model(type(node))]
        )


class NodePolymorphicSerializer(PolymorphicSerializer):
    resource_type_field_name = "type"

    class Meta:
        list_serializer_class = NodeListSerializer

    model_serializer_mapping = {
        Node: NodeSerializer,
        MarkdownNode: MarkdownNodeSerializer,
        RecommendationNode: RecommendationNodeSerializer,
        ContactNode: ContactNodeSerializer,
        DocumentNode: DocumentNodeSerializer,
    }

    def _get_serializer_from_resource_type(self, resource_type):
        # Node types of plugins the current tenant has not enabled can't be
        # posted
        model = self.resource_type_model_mapping.get(resource_type)
        if model is not None and is_disabled_plugin_model(model):
            raise serializers.ValidationError(
                {
                    self.resource_type_field_name: f"Invalid {self.resource_type_field_name}"
                }
            )
        return super()._get_serializer_from_resource_type(resource_type)


class MessageSerializer(serializers.ModelSerializer):
    class Meta:
        model = Message
        fields = (
            "in_reply_to",
            "nodes",
            "id",
            "posted_by",
            "created",
            "modified",
            "unread",
            "deleted",
        )
        read_only_fields = (
            "id",
            "posted_by",
            "created",
            "modified",
            "unread",
            "deleted",
        )

    unread = serializers.IntegerField(read_only=True)

    nodes = NodePolymorphicSerializer(many=True)

    def validate_nodes(self, node_list):
        if len(node_list) == 0:
            raise serializers.ValidationError("A message must have at least one node.")
        return node_list

    def create(self, validated_data):
        nodes_data = validated_data.pop("nodes")
        message = Message(**validated_data)
        with transaction.atomic():
            message.save()
            for node_data in nodes_data:
                node_data["message_id"] = message.id
                NodePolymorphicSerializer().create(node_data)
        return message

    def validate(self, attrs):
        # Updating replaces every node: it would drop the nodes of plugins
        # the current tenant has not enabled, which it can't see
        if self.instance and any(
            is_disabled_plugin_model(type(node)) for node in self.instance.nodes.all()
        ):
            raise serializers.ValidationError(
                "This message can't be edited from this site."
            )
        return attrs

    def update(self, instance, validated_data):
        nodes_data = validated_data.pop("nodes")

        with transaction.atomic():
            super().update(instance, validated_data)
            old_nodes = [*instance.nodes.all()]

            for node in old_nodes:
                node.delete()
                # cannot do queryset.delete directly otherwise polymorphism delete.CASCADE is not applied
                # and it fails

            # order of loops is important for document nodes side effects

            for node_data in nodes_data:
                node_data["message_id"] = instance.id
                NodePolymorphicSerializer().create(node_data)

        return instance


class ActivityUserSerializer(serializers.ModelSerializer):
    class Meta:
        model = User
        fields = (
            "model",
            "id",
        )

    model = serializers.ReadOnlyField(default="User")


class ActivityProjectSerializer(serializers.ModelSerializer):
    class Meta:
        model = Project
        fields = ("model", "id", "name", "feed_label")

    model = serializers.ReadOnlyField(default="Project")
    feed_label = serializers.ReadOnlyField()


class ActivityTaskSerializer(serializers.ModelSerializer):
    class Meta:
        model = Task
        fields = ("model", "id", "intent", "feed_label")

    model = serializers.ReadOnlyField(default="Task")
    feed_label = serializers.ReadOnlyField()


@extend_schema_field(OpenApiTypes.OBJECT)
class GenericRelatedField(serializers.Field):
    """Serializer field mapping generic relations of various models (users,
    projects, tasks, plugin models) to their respective serializer payload"""

    # Plugins register their own models here (see plugin AppConfig.ready())
    model_serializer_mapping = {
        User: ActivityUserSerializer,
        Project: ActivityProjectSerializer,
        Task: ActivityTaskSerializer,
    }

    def to_representation(self, value):
        for model, serializer in self.model_serializer_mapping.items():
            if isinstance(value, model):
                return serializer(value).data

        # Not found - return string.
        return str(value)


class ActivitySerializer(serializers.ModelSerializer):
    class Meta:
        model = Action
        fields = ("id", "timestamp", "actor", "action_object", "verb")

    actor = GenericRelatedField(read_only=True)
    action_object = GenericRelatedField(read_only=True)


class ParticipantSerializer(UserSerializer):
    class Meta(UserSerializer.Meta):
        fields = UserSerializer.Meta.fields + ["last_login", "id"]
