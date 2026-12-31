from django.conf import settings
from django.core.mail import send_mail
from django.utils import timezone
from urllib.parse import urlencode, urlsplit
from ipaddress import ip_address
from django.core.validators import URLValidator
from django.core.exceptions import ValidationError as InvalidURL
from rest_framework.exceptions import ValidationError
from django.utils.html import escape, strip_tags
from .directory import graph_send
from .invite_codes import rotate_participant
from .rich_content import sanitize_question_html


def invitation_html(survey, body, link):
    clean = sanitize_question_html(body)
    return f'<div dir="auto">{clean}<p><a href="{escape(link)}">{escape(survey.title)}</a></p></div>'


def web_origin():
    raw = settings.SURVEY_WEB_URL
    try:
        URLValidator(schemes=['http', 'https'])(raw)
        url = urlsplit(raw)
        host = url.hostname.rstrip('.').lower()
        if (url.username is not None or url.query or url.fragment or url.path not in ('', '/')
                or url.port == 0 or '\\' in raw):
            raise ValueError
        try:
            address = ip_address(host)
        except ValueError:
            address = None
        local = host == 'localhost' or (address and address.is_loopback)
        if local and settings.DEBUG:
            return raw.rstrip('/')
        if (url.scheme != 'https' or local or host.endswith(('.localhost', '.local'))
                or (address and (not address.is_global or address.is_multicast))):
            raise ValueError
        return raw.rstrip('/')
    except (ValueError, InvalidURL, AttributeError, TypeError):
        raise ValidationError('Configure SURVEY_WEB_URL as a public HTTPS origin before distribution.')


class DistributionService:
    def generate_survey_link(self, participant, raw=None):
        """Build the personal link from a raw token.

        ``raw`` is supplied when the caller just issued or rotated the token.
        Without it, legacy rows still carry their raw token; a participant
        with no usable token (digest-only, raw lost at issuance) is rotated
        first so the message carries a fresh link — the raw token is used
        transiently and never persisted. Rotation is refused for
        participants who already started, never breaking an in-progress
        respondent.
        """
        if raw is None:
            raw = participant.token or rotate_participant(participant)
        return f"{web_origin()}/survey/{participant.survey_id}?{urlencode({'token':raw})}"

    def send(self, participant, body=None, provider="ad"):
        """Perform one transport send and return ``(delivery_status, link)``.

        Transport only: this never writes participant state, so the outbox
        worker (services/delivery_outbox.py) can own the delivery status
        update. Raises on failure so callers can classify the outcome.
        """
        link = self.generate_survey_link(participant)
        survey = participant.survey
        html = invitation_html(survey, body, link) if body else None
        if provider == "entra":
            graph_send(participant.email, survey.title, html)
            return "sent", link
        plain = strip_tags(body) if body else survey.description
        sent = send_mail(survey.title, f"{plain}\n\n{link}", settings.DEFAULT_FROM_EMAIL,
                         [participant.email], fail_silently=False, html_message=html)
        if sent != 1:
            raise RuntimeError("Email backend did not accept the message.")
        return ('sent' if 'smtp' in settings.EMAIL_BACKEND else 'test_transport'), link

    def invite(self, participant, body=None, provider="ad"):
        """Synchronous send that also updates participant delivery state.

        Kept for the paths where a synchronous response is part of the API
        contract (``send_invitation`` returns the link in the response) and
        for the explicit ``send_reminders`` command; queued invitations and
        the jobs-loop reminders go through the transactional outbox instead.
        """
        claim = participant.delivery_status
        link = None
        try:
            status, link = self.send(participant, body, provider)
            participant.delivery_status = status
            participant.delivery_error = ''
            participant.sent_at = timezone.now()
        except Exception as exc:
            participant.delivery_status = 'failed'
            # Never persist the raw token, only the exception class name.
            participant.delivery_error = type(exc).__name__
        type(participant).objects.filter(pk=participant.pk, delivery_status=claim).update(
            delivery_status=participant.delivery_status, delivery_error=participant.delivery_error,
            sent_at=participant.sent_at,
        )
        return link
