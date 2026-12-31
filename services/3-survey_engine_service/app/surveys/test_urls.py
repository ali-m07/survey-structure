"""Test-only URL configuration for endpoints not yet wired in ``apis/urls.py``.

The production route lines for these views are reported separately for
``app/surveys/apis/urls.py``; tests mount the exact same public paths here so
the real URLs are exercised end to end.
"""
from django.urls import path

from app.urls import urlpatterns as base_urlpatterns

from .apis.ai_insights import cluster, summarize, translate
from .apis.org_policy import org_policy

urlpatterns = base_urlpatterns + [
    path('api/v1/survey/evaluation/org-policy/', org_policy),
    path('api/v1/survey/surveys/<int:pk>/ai/translate/', translate),
    path('api/v1/survey/surveys/<int:pk>/ai/cluster/', cluster),
    path('api/v1/survey/surveys/<int:pk>/ai/summarize/', summarize),
]
