from django_filters import ModelChoiceFilter
from django_filters import rest_framework as filters_drf
from rest_framework.generics import ListAPIView
from rest_framework.pagination import LimitOffsetPagination
from rest_framework.permissions import IsAuthenticated

from recoco.apps.projects.filters import request_hide_deleted_projects
from recoco.apps.projects.models import Project
from recoco.apps.survey.models import Answer, Question, Session
from recoco.apps.survey.serializers import (
    AnswerSerializer,
    QuestionSerializer,
    SessionSerializer,
)


# todo all_on_site and function should not be necessary after #2122
def my_projects_not_deleted_by_default(request):
    queryset = Project.all_on_site.for_user(request.user)
    if request_hide_deleted_projects(request):
        queryset = queryset.filter(deleted=None)
    return queryset


class SessionFilterSet(filters_drf.FilterSet):
    # todo projects_not_deleted_by_default should not be necessary after #2122
    project_id = ModelChoiceFilter(queryset=my_projects_not_deleted_by_default)

    class Meta:
        model = Session
        fields = ["project_id"]


class SessionView(ListAPIView):
    serializer_class = SessionSerializer
    permission_classes = [IsAuthenticated]
    filterset_class = SessionFilterSet
    pagination_class = LimitOffsetPagination
    queryset = Session.objects.none()

    def get_queryset(self):
        # todo projects_not_deleted_by_default should not be necessary after #2122
        project_ids = my_projects_not_deleted_by_default(self.request).values_list(
            "id", flat=True
        )
        return Session.objects.filter(project__in=project_ids)


class SessionAnswersView(ListAPIView):
    serializer_class = AnswerSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = LimitOffsetPagination
    queryset = Answer.objects.none()

    def get_queryset(self):
        # todo projects_not_deleted_by_default should not be necessary after #2122
        project_ids = my_projects_not_deleted_by_default(self.request).values_list(
            "id", flat=True
        )
        try:
            session = Session.objects.get(
                project__in=project_ids, id=self.kwargs["session_id"]
            )
            return session.answers.select_related("question").prefetch_related(
                "choices", "question__choices"
            )
        except Session.DoesNotExist:
            return Answer.objects.none()


class SurveyQuestionsView(ListAPIView):
    serializer_class = QuestionSerializer
    permission_classes = [IsAuthenticated]
    pagination_class = LimitOffsetPagination
    queryset = Question.objects.none()

    def get_queryset(self):
        return (
            Question.objects.filter(question_set__survey__site=self.request.site)
            .order_by("id")
            .distinct()
            .prefetch_related("choices")
        )
