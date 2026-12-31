"""Individual evaluation report as a Persian A4 PDF (D-2).

Builds on the already-disclosed report bodies: every value rendered here comes
from ``_report_body`` (token cycles) or a ``score_subject`` run (workspace
cycles), both of which pass through the central disclosure service. Suppressed
groups render the localized hidden marker, never a number, and every reported
number carries its sample size.

The story builder is pure and unit-testable: ``build_story`` returns the exact
lines the renderer draws, so tests can assert a suppressed value never reaches
the page. The renderer reuses the embedded Vazirmatn font and the reshaping
helper of the existing survey PDF export.
"""
from io import BytesIO
from pathlib import Path

from django.http import HttpResponse
from django.utils import timezone

from .evaluation_pdf import FONT, NUMERALS, visual


HIDDEN = 'نمایش داده نمی‌شود'
KIND_LABELS = {
    'self': 'خودارزیابی',
    'manager': 'مدیر',
    'peer': 'همکاران',
    'direct_report': 'زیرمجموعه‌ها',
    'customer': 'مشتریان',
    'custom': 'سایر',
}
METHOD_NOTE = (
    'روش: امتیاز هر ارزیاب میانگین وزنی رفتارهای پاسخ‌داده است؛ آیتم‌های معکوس با '
    '«کمینه + بیشینه − پاسخ» حساب می‌شوند. پوشش حداقل {coverage} است و گروه‌های '
    'کمتر از حداقل نمونه نمایش داده نمی‌شوند. هر عدد همراه با تعداد نمونهٔ خود '
    'گزارش می‌شود و این گزارش برچسب شخصیتی نمی‌دهد.'
)


def _kind_label(kind):
    return KIND_LABELS.get(kind, kind or 'سایر')


def _number(value):
    if value is None:
        return None
    text = str(value).translate(NUMERALS)
    return text


def sections_from_report_body(body):
    """Normalize a ``_report_body`` payload into renderable competency sections."""
    sections = []
    for item in body.get('competencies') or []:
        groups = []
        for group in item.get('groups') or []:
            groups.append({
                'kind': group.get('kind'),
                'value': None if group.get('suppressed') else _number(group.get('score')),
                'raters': None if group.get('suppressed') else group.get('raters'),
                'suppressed': bool(group.get('suppressed')),
            })
        others = item.get('others') or {}
        sections.append({
            'name': item.get('code'),
            'self': _number((item.get('self') or {}).get('raw')),
            'groups': groups,
            'others': None if others.get('suppressed') else _number(others.get('raw')),
            'gap': _number((item.get('self_gap') or {}).get('raw')),
        })
    composite = body.get('composite') or {}
    return sections, {
        'composite': None if composite.get('suppressed') else _number(composite.get('normalized')),
        'composite_suppressed': bool(composite.get('suppressed')),
        'coverage': (body.get('meta') or {}).get('coverage_threshold'),
        'min_group_size': (body.get('meta') or {}).get('min_group_size'),
        'version': body.get('version'),
    }


def sections_from_subject_results(results):
    """Normalize a ``score_subject`` run into the same renderable sections."""
    results = results if isinstance(results, dict) else {}
    sections = []
    for item in results.get('competencies') or []:
        groups = [
            {'kind': kind, 'value': _number(value), 'raters': None, 'suppressed': value is None}
            for kind, value in (item.get('groups') or {}).items()
            if kind != 'self'
        ]
        sections.append({
            'name': item.get('name') or item.get('code'),
            'self': _number(item.get('self')),
            'groups': groups,
            'others': _number(item.get('others')),
            'gap': _number(item.get('gap')),
        })
    others_100 = results.get('others_100')
    return sections, {
        'composite': _number(others_100),
        'composite_suppressed': others_100 is None,
        'coverage': None,
        'min_group_size': None,
        'version': None,
    }


def build_story(cycle, subject, sections, meta, goals=(), generated_at=None):
    """Return the ``(style, text)`` lines the PDF renders — pure and testable."""
    generated_at = generated_at or timezone.now()
    story = []
    add = lambda style, text: story.append((style, str(text)))  # noqa: E731
    add('title', 'گزارش ارزیابی فردی')
    add('heading', cycle.name)
    add('text', subject.name)
    add('text', f'الگوی ارزیابی: {cycle.pattern}')
    coverage = meta.get('coverage')
    note = METHOD_NOTE.format(coverage=_number(coverage) or '—')
    if meta.get('min_group_size'):
        note += f' حداقل نمونهٔ گروهی: {_number(meta["min_group_size"])}.'
    add('note', note)
    for section in sections:
        add('heading', section.get('name') or 'شایستگی')
        if section.get('self') is not None:
            add('text', f'خودارزیابی | {section["self"]} (تعداد ارزیاب: ۱)')
        for group in section.get('groups') or []:
            label = _kind_label(group.get('kind'))
            if group.get('suppressed') or group.get('value') is None:
                add('text', f'{label} | {HIDDEN}')
            else:
                sample = f' (تعداد ارزیاب: {_number(group["raters"])})' if group.get('raters') is not None else ''
                add('text', f'{label} | {group["value"]}{sample}')
        others = section.get('others')
        add('text', f'سایر ارزیابان | {HIDDEN if others is None else others}')
        gap = section.get('gap')
        if gap is not None:
            add('text', f'فاصلهٔ خودارزیابی و سایر ارزیابان | {gap}')
    if meta.get('composite_suppressed'):
        add('text', f'میانگین کل | {HIDDEN}')
    elif meta.get('composite') is not None:
        add('text', f'میانگین کل | {meta["composite"]} از ۱۰۰')
    goals = list(goals or [])[:3]
    if goals:
        add('heading', 'اهداف توسعه‌ای')
        for goal in goals:
            line = goal if isinstance(goal, str) else goal.get('title', '')
            target = '' if isinstance(goal, str) else goal.get('target') or ''
            add('goal', line + (f' — {target}' if target else ''))
    version = meta.get('version')
    add('footer', 'نسخهٔ گزارش: {} | تاریخ تولید: {}'.format(
        _number(version) or '—', generated_at.strftime('%Y-%m-%d').translate(NUMERALS)))
    return story


def render_story(story, title='گزارش ارزیابی فردی'):
    """Draw the story on A4 pages with the embedded Vazirmatn font."""
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.pdfgen.canvas import Canvas

    if FONT not in pdfmetrics.getRegisteredFontNames():
        path = Path(__file__).resolve().parent.parent / 'assets' / 'Vazirmatn-Regular.ttf'
        pdfmetrics.registerFont(TTFont(FONT, str(path)))
    stream = BytesIO()
    page = Canvas(stream, pagesize=A4)
    page.setTitle(title)
    width, height = A4
    margin = 42
    right = width - margin
    y = height - margin
    sizes = {'title': 19, 'heading': 14, 'text': 11, 'note': 10, 'goal': 11, 'footer': 9}

    def footer():
        page.setFont(FONT, 9)
        page.drawRightString(right, 28, visual(f'صفحه {page.getPageNumber()}'))

    def line(style, text):
        nonlocal y
        size = sizes.get(style, 11)
        gap = 14 if style in ('title', 'heading') else 7
        if y - size < 50:
            footer()
            page.showPage()
            y = height - margin
        page.setFont(FONT, size)
        page.drawRightString(right, y, visual(text))
        y -= size + gap

    def paragraph(style, text):
        size = sizes.get(style, 11)
        current = ''
        for word in str(text).split():
            candidate = (current + ' ' + word).strip()
            if current and pdfmetrics.stringWidth(visual(candidate), FONT, size) > right - margin:
                line(style, current)
                current = word
            else:
                current = candidate
        if current:
            line(style, current)

    for style, text in story:
        paragraph(style, text)
    footer()
    page.save()
    return stream.getvalue()


def _pdf_response(pdf_bytes, subject):
    response = HttpResponse(pdf_bytes, content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="evaluation-report-{subject.pk}.pdf"'
    response['Cache-Control'] = 'private, no-store'
    return response


def report_pdf(cycle, subject, body):
    """PDF for a token-cycle subject report body (already disclosure-checked)."""
    sections, meta = sections_from_report_body(body)
    goals = [
        {'title': action.title, 'target': action.target}
        for action in subject.actions.order_by('id')[:3]
    ]
    story = build_story(cycle, subject, sections, meta, goals)
    return _pdf_response(render_story(story), subject)


def report_pdf_from_results(cycle, subject, results):
    """PDF for a workspace-cycle ``score_subject`` run (already suppressed)."""
    sections, meta = sections_from_subject_results(results)
    goals = [
        {'title': action.title, 'target': action.target}
        for action in subject.actions.order_by('id')[:3]
    ]
    story = build_story(cycle, subject, sections, meta, goals)
    return _pdf_response(render_story(story), subject)
