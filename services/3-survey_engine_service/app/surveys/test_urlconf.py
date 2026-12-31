"""Test-only URL configuration: the production urlconf plus the security
routes (MFA + retention) that are wired through
``app.surveys.apis.security_urls``. Tests override ROOT_URLCONF to this module
so they run before/after the routes are added to ``apis/urls.py``."""
from django.urls import include, path

urlpatterns = [
    path('', include('app.urls')),
    path('api/v1/survey/', include('app.surveys.apis.security_urls')),
]
