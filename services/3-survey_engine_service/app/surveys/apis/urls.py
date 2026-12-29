from django.urls import path, include
from rest_framework.routers import DefaultRouter
from app.surveys.apis.views import (
    SpaceViewSet, SurveyViewSet, SectionViewSet, QuestionViewSet,
    ParticipantViewSet, SubmissionViewSet, AnswerViewSet,
    RealTimeResponseViewSet, DEIQuestionSetViewSet
)

router = DefaultRouter()
router.register(r'spaces', SpaceViewSet)
router.register(r'surveys', SurveyViewSet)
router.register(r'sections', SectionViewSet)
router.register(r'questions', QuestionViewSet)
router.register(r'participants', ParticipantViewSet)
router.register(r'submissions', SubmissionViewSet)
router.register(r'answers', AnswerViewSet)
router.register(r'realtime-responses', RealTimeResponseViewSet)
router.register(r'dei-question-sets', DEIQuestionSetViewSet)

from .views import login, me, logout
from .extras import templates, use_template, members, member_detail, webhooks, webhook_detail
from .public import public_survey, submit, record_open

from .bulk import import_participants, export_participants
from .directory import invitations
from .translations import translations
from .space_members import space_members, remove_space_member

urlpatterns = [
    path('surveys/<int:pk>/invitations/', invitations),
    path('surveys/<int:pk>/translations/<str:locale>/', translations),
    path('surveys/<int:pk>/participants/import/', import_participants),
    path('surveys/<int:pk>/participants/export/', export_participants),
    path('spaces/<int:pk>/members/', space_members),
    path('spaces/<int:pk>/members/remove/', remove_space_member),
    path('templates/', templates),
    path('templates/<int:pk>/use/', use_template),
    path('members/', members),
    path('members/<int:pk>/', member_detail),
    path('surveys/<int:pk>/webhooks/', webhooks),
    path('webhooks/<int:pk>/', webhook_detail),
    path('public/surveys/<int:pk>/', public_survey),
    path('public/surveys/<int:pk>/open/', record_open),
    path('public/surveys/<int:pk>/submit/', submit),
    path('auth/login/', login),
    path('auth/me/', me),
    path('auth/logout/', logout),
    path('', include(router.urls)),
]

