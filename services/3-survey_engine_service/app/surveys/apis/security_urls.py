"""URL routes for admin MFA and retention.

Wire into ``app/surveys/apis/urls.py`` (inside ``urlpatterns``, e.g. before
``path('', include(router.urls))``):

    from django.urls import include
    path('', include('app.surveys.apis.security_urls')),
"""
from django.urls import path

from .mfa import mfa_root, mfa_enroll, mfa_confirm, mfa_verify, mfa_recovery
from .retention import retention

urlpatterns = [
    path('auth/mfa/', mfa_root),
    path('auth/mfa/enroll/', mfa_enroll),
    path('auth/mfa/confirm/', mfa_confirm),
    path('auth/mfa/verify/', mfa_verify),
    path('auth/mfa/recovery/', mfa_recovery),
    path('retention/', retention),
]
