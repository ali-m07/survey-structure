from django.urls import path, include
from . import assignment_states
from rest_framework.routers import DefaultRouter
from app.surveys.apis.views import (
    SpaceViewSet, SurveyViewSet, SectionViewSet, QuestionViewSet,
    ParticipantViewSet, SubmissionViewSet, AnswerViewSet,
    RealTimeResponseViewSet, DEIQuestionSetViewSet, SavedReportViewViewSet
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
router.register(r'views', SavedReportViewViewSet)

from .views import login, me, logout
from .extras import templates, use_template, members, member_detail, member_permissions, webhooks, webhook_detail
from .webhooks import rotate_secret, deliveries, replay_delivery, test_webhook
from .question_bank import (
    question_bank, question_bank_detail, question_bank_favorite,
    templates_gallery, insert_bank,
)
from .public import public_survey, submit, record_open, create_response_session, response_session_detail, decline_invitation

from .bulk import preview_participants, import_participants, export_participants
from .directory import invitations
from .org_directory import organization_directory
from .translations import translations
from .report_share import report_links, shared_report
from .ai_policy import ai_policy
from .space_members import space_members, remove_space_member
from .comments import comments, comment_detail, survey_activity, survey_review

from . import evaluations
from . import evaluation
from .bounces import delivery_events, participant_delivery_events, reconcile_uncertain_events
from .org_policy import org_policy
from . import ai_insights
from .member_invites import member_invites, member_invite_revoke, accept_invite
from .ownership import unowned_list, candidates, preview, commit
from . import exams
from . import workflows
from . import panel
from . import billing

urlpatterns = [
    # Audited owner assignment (A1-3)
    path('surveys/unowned/', unowned_list),
    path('surveys/<int:pk>/owner-candidates/', candidates),
    path('surveys/<int:pk>/ownership/preview/', preview),
    path('surveys/<int:pk>/ownership/commit/', commit),
    # Exam module (X-9)
    path('exams/surveys/<int:pk>/config/', exams.exam_config),
    path('exams/surveys/<int:pk>/items/', exams.exam_items),
    path('exams/items/<int:pk>/', exams.exam_item_detail),
    path('exams/surveys/<int:pk>/attempts/start/', exams.exam_attempt_start),
    path('exams/surveys/<int:pk>/attempts/', exams.exam_attempts),
    path('exams/surveys/<int:pk>/release/', exams.exam_release),
    path('exams/surveys/<int:pk>/unrelease/', exams.exam_unrelease),
    path('exams/attempts/<int:pk>/grade/', exams.exam_attempt_grade),
    path('exams/attempts/<int:pk>/certificate/', exams.exam_certificate_issue),
    path('exams/attempts/<str:token>/submit/', exams.exam_attempt_submit),
    path('exams/attempts/<str:token>/result/', exams.exam_result),
    path('exams/attempts/<str:token>/', exams.exam_attempt_view),
    path('exams/certificates/<str:code>/', exams.exam_certificate_verify),
    path('exams/certificates/<str:code>/revoke/', exams.exam_certificate_revoke),
    path('ai-policy/', ai_policy),
    path('evaluation/org-policy/', org_policy),
    path('surveys/<int:pk>/ai/translate/', ai_insights.translate),
    path('surveys/<int:pk>/ai/cluster/', ai_insights.cluster),
    path('surveys/<int:pk>/ai/summarize/', ai_insights.summarize),
    path('delivery/events/', delivery_events),
    path('delivery/reconcile/', reconcile_uncertain_events),
    path('surveys/<int:pk>/participants/delivery-events/', participant_delivery_events),
    path('surveys/<int:pk>/report-shares/', report_links),
    path('surveys/<int:pk>/report-shares/<int:link>/', report_links),
    path('shared-report/', shared_report),
    path('organization/directory/', organization_directory),
    path('surveys/<int:pk>/participants/import/preview/', preview_participants),
    path('surveys/<int:pk>/participants/preview/', preview_participants),
    path('evaluations/', evaluations.index),
    path('evaluations/tasks/<int:pk>/', evaluations.submit),
    path('evaluations/<int:pk>/report/', evaluations.report),
    path('evaluations/<int:pk>/<str:operation>/', evaluations.transition),
    # 180/360 evaluation (C-2..C-7, D-3, D-4)
    path('evaluation/frameworks/', evaluation.frameworks),
    path('evaluation/frameworks/<int:pk>/', evaluation.framework_detail),
    path('evaluation/cycles/', evaluation.cycles),
    path('evaluation/cycles/<int:pk>/', evaluation.cycle_detail),
    path('evaluation/cycles/<int:pk>/subjects/', evaluation.cycle_subjects),
    path('evaluation/cycles/<int:pk>/assignments/', evaluation.cycle_assignments),
    path('evaluation/cycles/<int:pk>/assignments/<int:assignment_id>/revoke/', assignment_states.assignment_revoke),
    path('evaluation/cycles/<int:pk>/launch/', evaluation.cycle_launch),
    path('evaluation/cycles/<int:pk>/lifecycle/<str:operation>/', evaluation.cycle_lifecycle),
    path('evaluation/cycles/<int:pk>/close/', evaluation.cycle_close),
    path('evaluation/cycles/<int:pk>/score/', evaluation.cycle_score),
    path('evaluation/cycles/<int:pk>/results/', evaluation.cycle_results),
    path('evaluation/cycles/<int:pk>/approve/', evaluation.cycle_approve),
    path('evaluation/cycles/<int:pk>/reopen/', evaluation.cycle_reopen),
    path('evaluation/cycles/<int:pk>/subjects/<int:subject_id>/release/', evaluation.subject_release),
    path('evaluation/cycles/<int:pk>/subjects/<int:subject_id>/revoke/', evaluation.subject_revoke),
    path('evaluation/tasks/<str:token>/', evaluation.task_detail),
    path('evaluation/tasks/<str:token>/start/', assignment_states.task_start),
    path('evaluation/tasks/<str:token>/submit/', evaluation.task_submit),
    path('evaluation/tasks/<str:token>/decline/', evaluation.task_decline),
    path('evaluation/my-tasks/', evaluation.my_tasks),
    path('evaluation/reports/<int:subject_id>/', evaluation.subject_report),
    path('evaluation/reports/<int:subject_id>/pdf/', evaluation.subject_report_pdf),
    path('evaluation/subjects/<int:subject_id>/actions/', evaluation.subject_actions),
    path('evaluation/actions/<int:pk>/', evaluation.action_detail),
    path('surveys/<int:pk>/comments/', comments),
    path('surveys/<int:pk>/activity/', survey_activity),
    path('surveys/<int:pk>/review/', survey_review),
    path('comments/<int:pk>/', comment_detail),
    path('surveys/<int:pk>/invitations/', invitations),
    path('surveys/<int:pk>/translations/<str:locale>/', translations),
    path('surveys/<int:pk>/participants/import/', import_participants),
    path('surveys/<int:pk>/participants/export/', export_participants),
    path('spaces/<int:pk>/members/', space_members),
    path('spaces/<int:pk>/members/remove/', remove_space_member),
    path('templates/', templates),
    path('templates/gallery/', templates_gallery),
    path('templates/<int:pk>/use/', use_template),
    path('question-bank/', question_bank),
    path('question-bank/<int:pk>/', question_bank_detail),
    path('question-bank/<int:pk>/favorite/', question_bank_favorite),
    path('surveys/<int:pk>/insert-bank/', insert_bank),
    path('members/', members),
    path('members/<int:pk>/', member_detail),
    path('members/<int:pk>/permissions/', member_permissions),
    path('members/invites/', member_invites),
    path('members/invites/<int:pk>/revoke/', member_invite_revoke),
    path('auth/accept-invite/', accept_invite),
    path('surveys/<int:pk>/webhooks/', webhooks),
    path('webhooks/<int:pk>/', webhook_detail),
    path('webhooks/<int:pk>/rotate-secret/', rotate_secret),
    path('webhooks/<int:pk>/deliveries/', deliveries),
    path('webhooks/<int:pk>/deliveries/<int:delivery_id>/replay/', replay_delivery),
    path('webhooks/<int:pk>/test/', test_webhook),
    path('public/surveys/<int:pk>/', public_survey),
    path('public/surveys/<int:pk>/open/', record_open),
    path('public/surveys/<int:pk>/decline/', decline_invitation),
    path('public/surveys/<int:pk>/submit/', submit),
    path('public/surveys/<int:pk>/sessions/', create_response_session),
    path('public/surveys/<int:pk>/sessions/<uuid:response_id>/', response_session_detail),
    path('auth/login/', login),
    path('auth/me/', me),
    path('auth/logout/', logout),
    path('', include('app.surveys.apis.security_urls')),
    path('', include(router.urls)),
    # Operations workflow engine (X-10) — appended routes
    path('workflows/templates/', workflows.templates),
    path('workflows/templates/<int:pk>/', workflows.template_detail),
    path('workflows/cases/', workflows.cases),
    path('workflows/cases/<int:pk>/', workflows.case_detail),
    path('workflows/cases/<int:pk>/submit/', workflows.case_submit),
    path('workflows/cases/<int:pk>/vote/', workflows.case_vote),
    path('workflows/cases/<int:pk>/resubmit/', workflows.case_resubmit),
    path('workflows/cases/<int:pk>/cancel/', workflows.case_cancel),
    path('workflows/cases/<int:pk>/escalate/', workflows.case_escalate),
    path('workflows/cases/<int:pk>/export/', workflows.case_export),
    path('workflows/cases/<int:pk>/attachments/', workflows.case_attachment),
    path('workflows/track/<str:tracking_code>/', workflows.case_track),
    # Research panel (X-11) — appended routes
    path('panel/members/', panel.members),
    path('panel/members/import/preview/', panel.members_import_preview),
    path('panel/members/import/', panel.members_import),
    path('panel/members/<int:pk>/', panel.member_detail),
    path('panel/members/<int:pk>/consent/', panel.member_consent),
    path('panel/members/<int:pk>/optout/', panel.member_optout),
    path('panel/members/<int:pk>/invite/', panel.member_invite),
    path('panel/members/<int:pk>/points/', panel.member_points),
    path('panel/members/<int:pk>/points/reverse/', panel.member_points_reverse),
    path('panel/members/<int:pk>/contact-caps/', panel.contact_caps),
    path('panel/segments/', panel.segments),
    path('panel/segments/<int:pk>/', panel.segment_detail),
    path('panel/segments/<int:pk>/sample/', panel.segment_sample),
    path('panel/invitations/', panel.invitation_logs),
    path('panel/fraud-flags/', panel.fraud_flags),
    path('panel/fraud-flags/<int:pk>/resolve/', panel.fraud_flag_resolve),
    # Billing and subscription (X-13) — appended routes
    path('billing/plans/', billing.plans),
    path('billing/subscription/', billing.subscription),
    path('billing/subscription/change/', billing.subscription_change),
    path('billing/subscription/cancel/', billing.subscription_cancel),
    path('billing/subscription/admin/', billing.subscription_admin),
    path('billing/usage/', billing.usage),
    path('billing/usage/events/', billing.usage_events),
    path('billing/invoices/', billing.invoices),
    path('billing/invoices/<int:pk>/pay/', billing.invoice_pay),
    path('billing/invoices/<int:pk>/refund/', billing.invoice_refund),
    path('billing/alerts/', billing.alerts),
]

urlpatterns += [path('studies/', include('app.surveys.apis.studies'))]
urlpatterns += [path('operations/', include('app.surveys.apis.operations'))]
urlpatterns += [path('panel/', include('app.surveys.apis.panel'))]

urlpatterns += [path('billing/', include('app.surveys.apis.billing'))]
urlpatterns += [
    path('public/surveys/<int:pk>/offline/', public_survey, {'offline': True}),
    path('public/surveys/<int:pk>/sync/', submit, {'offline': True}),
]
urlpatterns += [path('uploads/', include('app.surveys.apis.uploads'))]
