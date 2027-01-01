"""Authenticated analyst sandbox. No respondent records are read or persisted."""
import os

from django.http import Http404
from django.shortcuts import get_object_or_404
from django.urls import path
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from app.surveys.services.studies import METHODS, evaluate
from .access import allowed_surveys, require_permission


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def evaluate_study(request, pk, method):
    # Each method is opt-in after external specialist validation.
    if method not in METHODS or os.getenv('STUDY_' + method.upper() + '_ENABLED') != '1':
        raise Http404
    survey = get_object_or_404(allowed_surveys(request, True), pk=pk)
    require_permission(request, 'edit_surveys', survey)
    return Response(evaluate(method, request.data, survey.pk), headers={'Cache-Control': 'no-store'})


urlpatterns = [path('<int:pk>/<str:method>/', evaluate_study, name='evaluate-study')]
