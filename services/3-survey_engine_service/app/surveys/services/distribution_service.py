from django.conf import settings
from django.core.mail import send_mail
from django.utils import timezone
from urllib.parse import urlencode
from django.utils.html import escape, strip_tags
from .directory import graph_send
from .rich_content import sanitize_question_html


def invitation_html(survey, body, link):
    clean = sanitize_question_html(body)
    return f'<div dir="auto">{clean}<p><a href="{escape(link)}">{escape(survey.title)}</a></p></div>'

class DistributionService:
    def generate_survey_link(self, participant):
        return f"{settings.SURVEY_WEB_URL.rstrip('/')}/survey/{participant.survey_id}?{urlencode({'token':participant.token})}"
    def invite(self, participant, body=None, provider="ad"):
        link = self.generate_survey_link(participant)
        try:
            survey = participant.survey
            html = invitation_html(survey, body, link) if body else None
            if provider == "entra":
                graph_send(participant.email, survey.title, html)
                participant.delivery_status = "sent"
            else:
                plain = strip_tags(body) if body else survey.description
                sent = send_mail(survey.title, f"{plain}\n\n{link}", settings.DEFAULT_FROM_EMAIL,
                                 [participant.email], fail_silently=False, html_message=html)
                if sent != 1:
                    raise RuntimeError("Email backend did not accept the message.")
                participant.delivery_status = 'sent' if 'smtp' in settings.EMAIL_BACKEND else 'test_transport'
            participant.delivery_error = ''
            participant.sent_at = timezone.now()
        except Exception as exc:
            participant.delivery_status = 'failed'
            participant.delivery_error = type(exc).__name__
        participant.save(update_fields=['delivery_status','delivery_error','sent_at'])
        return link
