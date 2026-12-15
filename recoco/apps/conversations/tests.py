import json
from unittest.mock import Mock, patch
from urllib.parse import urlparse

import pytest
from actstream import action
from actstream.models import action_object_stream
from django.contrib.auth import models as auth_models
from django.contrib.sites.shortcuts import get_current_site
from django.urls import reverse
from guardian.shortcuts import assign_perm
from model_bakery import baker
from notifications.models import Notification

from recoco import verbs
from recoco.apps.projects import models as projects_models
from recoco.apps.tasks import models as tasks_models
from recoco.apps.tasks import signals as tasks_signals
from recoco.utils import login

from ..projects.utils import assign_collaborator
from . import signals
from .models import DocumentNode, Message
from .utils import (
    gather_annotations_for_message_notification,
    post_public_message_with_recommendation,
)


@pytest.fixture()
def random_user():
    user = baker.make(auth_models.User)
    return user


@pytest.fixture()
def ex_node_dict():
    return {"text": "toto", "type": "MarkdownNode", "position": 1}


@pytest.fixture()
def msg_and_sender(project_ready):
    user = baker.make(auth_models.User)
    assign_perm("projects.use_public_notes", user, project_ready)
    message = baker.make(Message, project=project_ready, posted_by=user)
    message.save()
    return message, user


@pytest.fixture()
def sender(msg_and_sender):
    return msg_and_sender[1]


@pytest.fixture()
def message(msg_and_sender):
    return msg_and_sender[0]


#####--- Views ---#####
#####--- permissions ---#####


@pytest.mark.django_db
@pytest.mark.parametrize(
    "msg_reader,res_code",
    [
        ("project_editor", 200),
        ("project_reader", 200),
        ("random_user", 403),
    ],
)
def test_who_can_read_messages(
    msg_reader, res_code, project_ready, msg_and_sender, request, client
):
    user = request.getfixturevalue(msg_reader)
    url = reverse("projects-conversations-messages-list", args=[project_ready.pk])
    with login(client, user=user):
        response = client.get(url)
        assert response.status_code == res_code


@pytest.mark.parametrize(
    "msg_reader,res_code",
    [
        ("project_editor", 201),
        ("project_reader", 403),
        ("random_user", 403),
    ],
)
@pytest.mark.django_db
def test_who_can_send_messages(
    msg_reader, res_code, ex_node_dict, project_ready, request, client
):
    user = request.getfixturevalue(msg_reader)
    url = reverse("projects-conversations-messages-list", args=[project_ready.pk])
    data = {"nodes": [ex_node_dict]}
    # when given directly, nested dict is not parsed correctly
    with login(client, user=user):
        response = client.post(url, json.dumps(data), content_type="application/json")
        assert response.status_code == res_code


@pytest.mark.parametrize(
    "msg_reader,res_code",
    [
        ("sender", 200),
        ("project_editor", 403),
        ("project_reader", 403),
        ("random_user", 403),
    ],
)
@pytest.mark.django_db
def test_who_can_edit_messages(
    msg_reader, res_code, ex_node_dict, project_ready, message, request, client
):
    user = request.getfixturevalue(msg_reader)
    url = reverse(
        "projects-conversations-messages-detail", args=[project_ready.pk, message.pk]
    )
    data = {"nodes": [ex_node_dict]}
    with login(client, user=user):
        response = client.patch(url, json.dumps(data), content_type="application/json")
        assert response.status_code == res_code


@pytest.mark.parametrize(
    "msg_reader,res_code",
    [
        ("sender", 204),
        ("project_editor", 403),
        ("project_reader", 403),
        ("random_user", 403),
    ],
)
@pytest.mark.django_db
def test_who_can_delete_messages(
    msg_reader, res_code, project_ready, message, request, client
):
    user = request.getfixturevalue(msg_reader)
    url = reverse(
        "projects-conversations-messages-detail", args=[project_ready.pk, message.pk]
    )
    with login(client, user=user):
        response = client.delete(url)
        assert response.status_code == res_code


@pytest.mark.parametrize(
    "msg_reader,res_code",
    [
        ("project_editor", 200),
        ("project_reader", 200),
        ("random_user", 403),
    ],
)
@pytest.mark.django_db
def test_who_can_see_activity(msg_reader, res_code, project_ready, request, client):
    user = request.getfixturevalue(msg_reader)
    url = reverse("projects-conversations-activities-list", args=[project_ready.pk])
    with login(client, user=user):
        response = client.get(url)
        assert response.status_code == res_code


@pytest.mark.parametrize(
    "msg_reader,res_code",
    [
        ("project_editor", 200),
        ("project_reader", 200),
        ("random_user", 403),
    ],
)
@pytest.mark.django_db
def test_who_can_see_participants(
    msg_reader, project_editor, project_reader, res_code, project_ready, request, client
):
    user = request.getfixturevalue(msg_reader)
    baker.make(auth_models.User)
    project_ready.members.set(
        (
            project_editor,
            project_reader,
            baker.make(auth_models.User),
            baker.make(auth_models.User),
        )
    )
    url = reverse("projects-conversations-participants-list", args=[project_ready.pk])
    with login(client, user=user):
        response = client.get(url)
        assert response.status_code == res_code


@pytest.mark.parametrize("project_id", ["999999", "not-an-id"])
@pytest.mark.parametrize(
    "url_name,method",
    [
        ("projects-conversations-messages-list", "get"),
        ("projects-conversations-activities-list", "get"),
        ("projects-conversations-participants-list", "get"),
        ("projects-documents-list", "post"),
    ],
)
@pytest.mark.django_db
def test_conversations_answer_404_on_unknown_project(
    url_name, method, project_id, random_user, client
):
    url = reverse(url_name, args=[project_id])
    with login(client, user=random_user):
        response = getattr(client, method)(url)
        assert response.status_code == 404


#####--- actions ---#####


@pytest.mark.django_db
def test_cannot_send_empty_message(sender, project_ready, request, client):
    user = sender
    url = reverse("projects-conversations-messages-list", args=[project_ready.pk])
    data = {"nodes": []}
    # when given directly, nested dict is not parsed correctly
    with login(client, user=user):
        response = client.post(url, json.dumps(data), content_type="application/json")
        assert response.status_code == 400
        assert (
            str(response.data["nodes"][0]) == "A message must have at least one node."
        )


@pytest.mark.django_db
def test_cannot_edit_empty_message(sender, project_ready, message, request, client):
    url = reverse(
        "projects-conversations-messages-detail", args=[project_ready.pk, message.pk]
    )
    data = {"nodes": []}
    with login(client, user=sender):
        response = client.patch(url, json.dumps(data), content_type="application/json")
        assert response.status_code == 400
        assert (
            str(response.data["nodes"][0]) == "A message must have at least one node."
        )


@pytest.mark.django_db
def test_delete_message(message, sender, project_ready, client):
    url = reverse(
        "projects-conversations-messages-detail", args=[project_ready.pk, message.pk]
    )
    with login(client, user=sender):
        client.delete(url)

    msg = Message.objects.filter(pk=message.pk).first()
    msg_not_deleted = Message.not_deleted.filter(pk=message.pk).first()
    assert msg.deleted is not None
    assert msg_not_deleted is None


@pytest.mark.django_db
def test_delete_message_deletes_notifications(sender, project_ready, client):
    sender = baker.make(auth_models.User)
    reader = baker.make(auth_models.User)
    assign_perm("projects.use_public_notes", sender, project_ready)
    assign_collaborator(reader, project_ready)

    message_deleted = baker.make(Message, project=project_ready, posted_by=sender)
    message_normal = baker.make(Message, project=project_ready, posted_by=sender)
    signals.message_posted.send(
        sender=test_delete_message_deletes_notifications, message=message_deleted
    )
    signals.message_posted.send(
        sender=test_delete_message_deletes_notifications, message=message_normal
    )

    assert message_deleted.notifications.exists()
    assert message_normal.notifications.exists()

    url = reverse(
        "projects-conversations-messages-detail",
        args=[project_ready.pk, message_deleted.pk],
    )
    with login(client, user=sender):
        client.delete(url)

    assert not message_deleted.notifications.exists()
    assert message_normal.notifications.exists()


@pytest.mark.django_db
def test_post_message_with_document(project_ready, request, client, project_editor):
    current_site = get_current_site(request)

    doc = baker.make(
        projects_models.Document,
        site=current_site,
        project=project_ready,
        uploaded_by=project_editor,
        the_link="http://un.site.fr",
    )

    assert Message.objects.count() == 0

    url = reverse("projects-conversations-messages-list", args=[project_ready.pk])
    data = {
        "nodes": [{"position": 1, "type": "DocumentNode", "document_id": doc.id}],
    }
    # when given directly, nested dict is not parsed correctly

    with login(client, user=project_editor):
        client.post(url, json.dumps(data), content_type="application/json")

    assert Message.objects.count() == 1
    message = Message.objects.first()
    doc.refresh_from_db()
    assert doc.attached_object == message

    parsed_url = urlparse(doc.attached_object.get_absolute_url())
    assert parsed_url.path == reverse(
        "projects-project-detail-conversations", args=[project_ready.pk]
    )
    assert f"message-id={message.pk}" in parsed_url.query


@pytest.mark.django_db
def test_delete_message_with_doc_soft_deletes_doc(
    project_ready, message, sender, request, client
):
    current_site = get_current_site(request)

    doc = baker.make(
        projects_models.Document,
        site=current_site,
        project=project_ready,
        uploaded_by=sender,
        the_link="http://un.site.fr",
    )
    baker.make(DocumentNode, document=doc, position=1, message=message)

    url = reverse(
        "projects-conversations-messages-detail", args=[project_ready.pk, message.pk]
    )
    with login(client, user=sender):
        client.delete(url)

    doc.refresh_from_db()
    assert doc.deleted is not None
    assert not message.nodes.exists()


@pytest.mark.django_db
def test_edit_message_removes_doc_soft_deletes_doc(
    project_ready, message, sender, ex_node_dict, request, client, current_site
):
    doc = baker.make(
        projects_models.Document,
        site=current_site,
        project=project_ready,
        uploaded_by=sender,
        the_link="http://un.site.fr",
    )
    baker.make(DocumentNode, document=doc, position=1, message=message)
    data = {"nodes": [ex_node_dict]}

    url = reverse(
        "projects-conversations-messages-detail", args=[project_ready.pk, message.pk]
    )
    with login(client, user=sender):
        client.patch(url, json.dumps(data), content_type="application/json")

    doc.refresh_from_db()
    assert doc.deleted is not None
    assert message.nodes.exists()


@pytest.mark.django_db
def test_edit_message_keeps_doc_restores_it(
    project_ready, message, sender, request, client, current_site
):
    doc = baker.make(
        projects_models.Document,
        site=current_site,
        project=project_ready,
        uploaded_by=sender,
        the_link="http://un.site.fr",
    )
    baker.make(DocumentNode, document=doc, position=1, message=message)
    data = {
        "nodes": [
            {"position": 1, "type": "DocumentNode", "document_id": doc.id},
            {"position": 2, "type": "MarkdownNode", "text": "I changed that msg"},
        ]
    }

    url = reverse(
        "projects-conversations-messages-detail", args=[project_ready.pk, message.pk]
    )
    with login(client, user=sender):
        client.patch(url, json.dumps(data), content_type="application/json")

    doc.refresh_from_db()
    assert doc.deleted is None
    assert doc.attached_object == message
    assert message.nodes.count() == 2


#####--- "unread" attribute ---#####
@pytest.mark.django_db
def test_unread_is_zero_if_no_notifications(
    message, project_ready, project_reader, api_client
):
    url = reverse("projects-conversations-messages-list", args=[project_ready.pk])

    with login(api_client, user=project_reader):
        response = api_client.get(url)
        assert response.status_code == 200
        assert response.json()[0]["unread"] == 0


@pytest.mark.django_db
def test_unread_counts_unread_notifications(
    message, sender, project_ready, project_reader, api_client
):
    url = reverse("projects-conversations-messages-list", args=[project_ready.pk])

    baker.make(
        Notification,
        actor=sender,
        verb=verbs.Conversation.POST_MESSAGE,
        action_object=message,
        recipient=project_reader,
        public=True,
        unread=True,
    )

    with login(api_client, user=project_reader):
        response = api_client.get(url)
        assert response.status_code == 200
        assert response.json()[0]["unread"] == 1


@pytest.mark.django_db
def test_unread_does_not_count_read_notifications(
    message, project_ready, sender, project_reader, api_client
):
    url = reverse("projects-conversations-messages-list", args=[project_ready.pk])

    baker.make(
        Notification,
        actor=sender,
        verb=verbs.Conversation.POST_MESSAGE,
        action_object=message,
        recipient=project_reader,
        public=True,
        unread=False,
    )

    with login(api_client, user=project_reader):
        response = api_client.get(url)
        assert response.status_code == 200
        assert response.json()[0]["unread"] == 0


@pytest.mark.django_db
def test_unread_considers_only_requesting_user_notifications(
    message, project_ready, sender, project_reader, api_client
):
    url = reverse("projects-conversations-messages-list", args=[project_ready.pk])

    # For sender
    baker.make(
        Notification,
        actor=sender,
        verb=verbs.Conversation.POST_MESSAGE,
        action_object=message,
        recipient=sender,
        public=True,
        unread=True,
    )

    # For reader
    baker.make(
        Notification,
        actor=sender,
        verb=verbs.Conversation.POST_MESSAGE,
        action_object=message,
        recipient=project_reader,
        public=True,
        unread=True,
    )

    with login(api_client, user=project_reader):
        response = api_client.get(url)
        assert response.status_code == 200
        assert response.json()[0]["unread"] == 1


@pytest.mark.django_db
def test_mark_message_as_read(
    sender, message, project_reader, project_ready, api_client
):
    url = reverse(
        "projects-conversations-messages-mark-as-read",
        args=[project_ready.pk, message.pk],
    )

    # For reader
    baker.make(
        Notification,
        actor=sender,
        verb=verbs.Conversation.POST_MESSAGE,
        action_object=message,
        recipient=project_reader,
        public=True,
        unread=True,
    )

    with login(api_client, user=project_reader):
        response = api_client.post(url)
        assert response.status_code == 202
        assert Notification.objects.unread().count() == 0


@pytest.mark.django_db
def test_mark_message_as_read_honors_current_user(
    sender, message, project_reader, project_ready, api_client
):
    url = reverse(
        "projects-conversations-messages-mark-as-read",
        args=[project_ready.pk, message.pk],
    )

    # For sender
    baker.make(
        Notification,
        actor=sender,
        verb=verbs.Conversation.POST_MESSAGE,
        action_object=message,
        recipient=sender,
        public=True,
        unread=True,
    )

    # For reader
    baker.make(
        Notification,
        actor=sender,
        verb=verbs.Conversation.POST_MESSAGE,
        action_object=message,
        recipient=project_reader,
        public=True,
        unread=True,
    )

    with login(api_client, user=project_reader):
        response = api_client.post(url)
        assert response.status_code == 202
        assert Notification.objects.unread().count() == 1


#####--- Notifications ---###
@pytest.mark.django_db
def test_post_message_notify_others_and_creates_trace(
    sender, project_ready, request, client
):
    url = reverse("projects-conversations-messages-list", args=[project_ready.pk])

    membership = baker.make(projects_models.ProjectMember, member__is_staff=False)
    project_ready.projectmember_set.add(membership)

    with login(client, user=sender):
        data = {
            "nodes": [
                {
                    "position": 1,
                    "type": "MarkdownNode",
                    "text": "One two this is a test",
                }
            ],
        }

        # when given directly, nested dict is not parsed correctly
        response = client.post(url, json.dumps(data), content_type="application/json")
        assert response.status_code == 201

    # stream and notifications
    message = Message.objects.last()
    actions = action_object_stream(message)
    assert actions.count() == 1
    assert actions[0].verb == verbs.Conversation.POST_MESSAGE

    assert membership.member.notifications.count() == 1


@pytest.mark.django_db
def test_post_message_does_not_notify_poster(sender, project_ready, request, client):
    url = reverse("projects-conversations-messages-list", args=[project_ready.pk])

    with login(client, user=sender):
        data = {
            "nodes": [
                {
                    "position": 1,
                    "type": "MarkdownNode",
                    "text": "One two this is a test",
                }
            ],
        }

        # when given directly, nested dict is not parsed correctly
        response = client.post(url, json.dumps(data), content_type="application/json")
        assert response.status_code == 201

    # stream and notifications
    assert sender.notifications.count() == 0


#####--- Utils ---#####
@pytest.mark.django_db
def test_post_message_with_recommendation(project_ready, request):
    current_site = get_current_site(request)
    user = baker.make(auth_models.User)

    task = baker.make(
        tasks_models.Task,
        public=True,
        project=project_ready,
        site=current_site,
        created_by=user,
    )

    assert Message.objects.count() == 0

    post_public_message_with_recommendation(task, "message")

    assert Message.objects.count() == 1


@pytest.mark.django_db
def test_gather_notifications_for_message(message):
    annotations = gather_annotations_for_message_notification(message)

    assert annotations["documents"]["count"] == 0
    assert annotations["contacts"]["count"] == 0
    assert annotations["recommendations"]["count"] == 0


#####--- Signals ---#####
@pytest.mark.django_db
def test_message_is_posted_upon_reco_creation(project_ready, request):
    current_site = get_current_site(request)
    user = baker.make(auth_models.User)

    assert Message.objects.count() == 0

    tasks_signals.action_created.send(
        sender=test_message_is_posted_upon_reco_creation,
        task=baker.make(
            tasks_models.Task,
            public=True,
            project=project_ready,
            contact__first_name="bob",
            document__name="my doc",
            site=current_site,
            created_by=user,
        ),
        project=project_ready,
        user=user,
    )

    assert Message.objects.count() == 1


@pytest.mark.django_db
def test_message_notification_is_filled_with_metadata_upon_creation(
    project_ready, sender, request, message
):
    membership = baker.make(projects_models.ProjectMember, member__is_staff=False)
    project_ready.projectmember_set.add(membership)

    signals.message_posted.send(
        sender=test_message_notification_is_filled_with_metadata_upon_creation,
        message=message,
    )

    notification = Notification.objects.last()
    assert notification

    assert "annotations" in notification.data.keys()


@pytest.mark.django_db
def test_notification_annotation_updated_on_message_edit(
    project_ready, project_editor, request, client
):
    current_site = get_current_site(request)

    # Add a member to receive notifications
    member = baker.make(auth_models.User)
    assign_collaborator(member, project_ready)
    client.force_login(project_editor)

    # Create a message with only a text node (no documents)
    url = reverse("projects-conversations-messages-list", args=[project_ready.pk])
    data = {"nodes": [{"position": 1, "type": "MarkdownNode", "text": "Hello"}]}
    response = client.post(url, json.dumps(data), content_type="application/json")
    assert response.status_code == 201

    message = Message.objects.last()

    # Assert notification with POST_MESSAGE verb was created, with 0 documents
    notification = Notification.objects.filter(
        verb=verbs.Conversation.POST_MESSAGE,
        recipient=member,
    ).last()
    assert notification is not None
    assert notification.data["annotations"]["documents"]["count"] == 0

    # Create a document and edit the message to include it
    doc = baker.make(
        projects_models.Document,
        site=current_site,
        project=project_ready,
        uploaded_by=project_editor,
        the_link="http://un.site.fr",
    )
    edit_url = reverse(
        "projects-conversations-messages-detail", args=[project_ready.pk, message.pk]
    )
    edit_data = {
        "nodes": [
            {"position": 1, "type": "DocumentNode", "document_id": doc.id},
        ]
    }
    response = client.patch(
        edit_url, json.dumps(edit_data), content_type="application/json"
    )
    assert response.status_code == 200

    # Assert the action stream annotation was updated to reflect the new document count
    notification.refresh_from_db()
    assert notification.data["annotations"]["documents"]["count"] == 1


@pytest.mark.django_db
def test_activities_include_verbs_from_plugin_hook(
    project_ready, project_editor, client
):
    plugin_verb = "plugin verb"
    other_verb = "other verb"
    for verb in (plugin_verb, other_verb):
        action.send(project_editor, verb=verb, target=project_ready, public=True)

    url = reverse("projects-conversations-activities-list", args=[project_ready.pk])
    plugin_manager = Mock()
    plugin_manager.hook.conversation_activity_verbs.return_value = [[plugin_verb]]

    with (
        patch(
            "recoco.apps.conversations.rest.get_site_plugin_manager",
            return_value=plugin_manager,
        ),
        login(client, user=project_editor),
    ):
        response = client.get(url)

    assert response.status_code == 200
    assert [a["verb"] for a in response.json()] == [plugin_verb]


@pytest.mark.django_db
def test_activities_exclude_verbs_from_disabled_plugin(
    project_ready, project_editor, client
):
    plugin_verb = "plugin verb"
    action.send(project_editor, verb=plugin_verb, target=project_ready, public=True)

    url = reverse("projects-conversations-activities-list", args=[project_ready.pk])
    plugin_manager = Mock()
    plugin_manager.hook.conversation_activity_verbs.return_value = []

    with (
        patch(
            "recoco.apps.conversations.rest.get_site_plugin_manager",
            return_value=plugin_manager,
        ),
        login(client, user=project_editor),
    ):
        response = client.get(url)

    assert response.status_code == 200
    assert plugin_verb not in [a["verb"] for a in response.json()]


@pytest.mark.django_db
def test_activities_plugin_verbs_do_not_leak_to_next_request(
    project_ready, project_editor, client
):
    plugin_verb = "plugin verb"
    action.send(project_editor, verb=plugin_verb, target=project_ready, public=True)

    url = reverse("projects-conversations-activities-list", args=[project_ready.pk])
    enabled_plugin_manager = Mock()
    enabled_plugin_manager.hook.conversation_activity_verbs.return_value = [
        [plugin_verb]
    ]
    disabled_plugin_manager = Mock()
    disabled_plugin_manager.hook.conversation_activity_verbs.return_value = []

    with (
        patch(
            "recoco.apps.conversations.rest.get_site_plugin_manager",
            side_effect=[enabled_plugin_manager, disabled_plugin_manager],
        ),
        login(client, user=project_editor),
    ):
        client.get(url)
        response = client.get(url)

    assert response.status_code == 200
    assert plugin_verb not in [a["verb"] for a in response.json()]


@pytest.mark.django_db
def test_document_node_digest_recap_uses_the_file_name():
    node = baker.make(DocumentNode, document__the_file="a/b.pdf")
    assert node.get_digest_recap() == {"type": "document", "name": "b.pdf"}
