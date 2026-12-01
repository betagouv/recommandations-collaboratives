Service API
###########

Service API endpoints let another program, rather than a person, act on a
portal. The caller is a *bot*: an account that authenticates with a service API
key and nothing else.

This page is for developers adding such an endpoint: what is already available,
and the pattern to follow.

.. contents:: Table of Contents
   :local:
   :depth: 2


Overview
========

- **A key belongs to one bot and one site.** It is refused on any other site.
- **A view has to opt in.** Keys are not part of
  ``DEFAULT_AUTHENTICATION_CLASSES``, so a view refuses them unless it says
  otherwise.
- **A key gives no right by itself.** Rights are permissions granted to the bot
  on a site.

.. list-table::
   :header-rows: 1
   :widths: 40 60

   * - Building block
     - Use it to
   * - ``api_keys.authentication.WITH_SERVICE_API_KEY``
     - let keys reach a view, on top of the usual login methods
   * - ``api_keys.permissions.IsServiceAPIKey``
     - reserve a view to bots
   * - ``home.utils.find_verified_human_for_site``
     - find the person behind an email, refusing bots, disabled accounts and
       accounts of other sites, without creating anything
   * - ``home.utils.get_or_create_user_for_site``
     - same, creating the account if there is none
   * - ``home.utils.UnavailableAccountException``
     - know that an account exists but cannot be used here
   * - ``home.validators.validate_email_for_site``
     - refuse such an account in a serializer or a form
   * - ``bot_key``, ``bot_client``, ``service_account`` (``conftest.py``)
     - test as a bot

All of these live under ``recoco.apps``, unless stated otherwise.


Bots and keys
=============

Bots are managed with the ``bot`` command. The admin only lists keys.

.. code-block:: bash

    # a new bot, or another site for an existing bot
    python manage.py bot create --name my-bot --site portal.example.com

    # replace the key of a site, the previous one is revoked
    python manage.py bot renew --name my-bot --site portal.example.com

    # deactivate the bot and revoke all its keys
    python manage.py bot disable --name my-bot

    # bring it back, with a new key for one site
    python manage.py bot enable --name my-bot --site portal.example.com

The key is printed once and cannot be read again. The client sends it in the
``Authorization`` header, and can check it on ``auth-check``:

.. code-block:: bash

    curl -H "Authorization: Api-Key $KEY" https://portal.example.com/api/auth/check/

A key skips 2FA, so a bot never holds human privileges: no password, email,
ProConnect link, staff or superuser flag, global permission, nor staff, admin or
advisor group. See ``recoco/apps/home/bots.py`` for the rules.

Granting a right
----------------

Give the bot an object permission on the site:

.. code-block:: python

    from guardian.shortcuts import assign_perm

    assign_perm("sites.manage_project_members", bot, site)

A global permission would apply to every site, so it is refused for bots. The
key and the permission are both per site: a bot working on two sites needs both
of them twice.


Adding an endpoint
==================

The example below lets a bot add a member, given by email, to a project. It is
simplified, to show the pattern.

1. The permission
-----------------

Declare one permission per action in ``create_site_permissions``, in
``recoco/apps/projects/models.py``:

.. code-block:: python

    auth_models.Permission.objects.get_or_create(
        codename="manage_project_members",
        name="Can add members to projects for site",
        content_type=site_ct,
    )

If only bots may do it, leave it out of ``SITE_GROUP_PERMISSIONS``: no human
group should hold it.

Then write one plain permission class, next to the views:

.. code-block:: python

    class CanManageProjectMembers(permissions.BasePermission):
        def has_permission(self, request, view):
            return has_perm(
                request.user, "sites.manage_project_members", request.site
            )

Always check against ``request.site``. ``has_perm`` trusts the object it is
given, and passing an object of another site can wrongly grant access.

2. The view
-----------

.. code-block:: python

    class ProjectMemberCreate(CreateAPIView):
        """Add a member to a project of the current site"""

        authentication_classes = WITH_SERVICE_API_KEY
        permission_classes = [IsServiceAPIKey, CanManageProjectMembers]
        serializer_class = ProjectMemberSerializer

        def perform_create(self, serializer):
            project = get_object_or_404(
                models.Project.on_site, pk=self.kwargs["project_id"]
            )
            serializer.save(project=project)

``authentication_classes``
    Who can *log in* here. Without ``WITH_SERVICE_API_KEY``, a key is ignored.
    It adds keys to the usual methods and does not exclude people.

``IsServiceAPIKey``
    Who may *go through*: bots only. ``has_perm`` cannot tell a bot from a
    person, as site admins hold every permission of their site and superusers
    hold them all.

``CanManageProjectMembers``
    What the bot is *allowed to do*. ``IsServiceAPIKey`` is not enough: any key
    of the site would go through.

Read objects through ``on_site``, so that those of another site answer ``404``.

For an endpoint open to both people and bots, drop ``IsServiceAPIKey`` and keep
the other two. Site admins and superusers then go through as well.

For a function view:

.. code-block:: python

    @api_view(["POST"])
    @authentication_classes(WITH_SERVICE_API_KEY)
    @permission_classes([IsServiceAPIKey, CanManageProjectMembers])
    def project_member_create(request, project_id): ...

3. The serializer
-----------------

.. code-block:: python

    class ProjectMemberSerializer(BaseSerializerMixin, serializers.Serializer):
        email = serializers.EmailField(max_length=150)

        def validate_email(self, value):
            return validate_email_for_site(value, self.current_site)

        @transaction.atomic
        def create(self, validated_data):
            user = get_or_create_user_for_site(
                validated_data["email"], self.current_site
            )
            assign_collaborator(user, validated_data["project"])
            return validated_data

``BaseSerializerMixin`` provides ``current_site`` and ``current_user``, the
latter being the bot. ``validate_email_for_site`` turns a refusal into a
``400`` on the ``email`` field; the account is only created once all the data is
valid. It is a ``400`` and not a ``403``: the bot is allowed to make the call,
it is the email it sent that cannot be used.

4. The route
------------

In ``recoco/rest_api/urls.py``:

.. code-block:: python

    path(
        "projects/<int:project_id>/members/",
        projects_rest.ProjectMemberCreate.as_view(),
        name="projects-members-create",
    ),


Accounts given by email
=======================

Use the two helpers instead of querying ``User`` by email.

.. list-table::
   :header-rows: 1
   :widths: 50 25 25

   * - The email matches
     - ``find_verified_...``
     - ``get_or_create_...``
   * - nobody
     - ``None``
     - new account
   * - an account of the site
     - the account
     - the account
   * - an account of another site
     - exception
     - exception
   * - a bot or a disabled account
     - exception
     - exception

The exception is ``UnavailableAccountException``. It is raised as soon as one of
the matching accounts cannot be used.

The username and main email are matched regardless of case. Accounts are now
limited to one address (``ACCOUNT_MAX_EMAIL_ADDRESSES``), but older ones may
still hold others: those only count once verified, since anyone could add the
address of someone else to their account.

.. note::

    The username and main email are trusted as is: "verified" is about those
    other addresses. Finding an account does not prove that its owner confirmed
    the main email.

A new account has a lowercased email, no usable password, and access to the
site. Nobody is notified by the helpers.

``get_or_create_user_for_site`` creates the account and gives it the site in one
transaction. Two calls for the same new email at the same time still collide on
the unique username: the second one raises ``IntegrityError``.


Responses
=========

.. list-table::
   :header-rows: 1
   :widths: 15 85

   * - Status
     - When
   * - ``201``
     - the object was created
   * - ``400``
     - invalid data, or an account that cannot be used here
   * - ``403``
     - missing, invalid, expired or revoked key, key of another site, caller
       who is not a bot, or missing permission
   * - ``404``
     - unknown object, or object of another site
   * - ``429``
     - too many requests

Bots follow the ``user_but_exception`` rate, except those in a
``<site>_trusted_bot`` group. That group only lifts the rate limit, it gives no
permission.


Testing
=======

``recoco/apps/api_keys/tests/test_opted_in_views.py`` finds every view that
accepts keys, and checks that a key without any right gets a ``403``. A new view
is covered without changing that file, provided its permissions are checked
before objects are looked up. Do not add it to ``OPEN_TO_ANY_KEY`` to make the
test pass.

Use the shared fixtures: ``bot_client`` is an API client using ``bot_key``, the
key of ``service_account`` on ``current_site``. The bot holds no right until the
test grants one.

.. code-block:: python

    @pytest.mark.django_db
    def test_bot_adds_member(
        bot_client, service_account, current_site, make_project
    ):
        project = make_project(site=current_site)
        assign_perm("sites.manage_project_members", service_account, current_site)

        response = bot_client.post(
            reverse("projects-members-create", args=[project.pk]),
            data={"email": "jane@example.com"},
        )

        assert response.status_code == 201
        assert project.members.filter(username="jane@example.com").exists()

Each endpoint should test that:

- a bot with the permission succeeds;
- a bot without it, or holding it on another site only, gets a ``403``;
- anonymous, staff, site admins and superusers get a ``403`` (bot-only views);
- an object of another site gets a ``404``;
- an account that cannot be used gets a ``400``, and nothing is created.

Assert the exact status code.


Checklist
=========

- ``authentication_classes = WITH_SERVICE_API_KEY``
- ``IsServiceAPIKey`` first, if reserved to bots
- one permission class, checked against ``request.site``
- objects read through ``on_site``
- people found with the helpers, and emails checked with
  ``validate_email_for_site``
- several writes wrapped in ``transaction.atomic``
- a docstring on the view: it is shown in the OpenAPI schema
- tests for each refusal
