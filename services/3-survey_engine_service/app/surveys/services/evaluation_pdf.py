"""Printable Persian workspace evaluation with only already disclosed results."""
from io import BytesIO
from pathlib import Path

import arabic_reshaper
from bidi.algorithm import get_display
from django.http import HttpResponse
from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas


FONT = 'Vazirmatn'
NUMERALS = str.maketrans('0123456789', '۰۱۲۳۴۵۶۷۸۹')


def visual(text):
    return get_display(arabic_reshaper.reshape(str(text).translate(NUMERALS)), base_dir='R')


def evaluation_pdf(cycle, subject, results):
    if FONT not in pdfmetrics.getRegisteredFontNames():
        path = Path(__file__).resolve().parent.parent / 'assets' / 'Vazirmatn-Regular.ttf'
        pdfmetrics.registerFont(TTFont(FONT, str(path)))
    stream = BytesIO()
    page = Canvas(stream, pagesize=A4)
    page.setTitle('Individual evaluation')
    width, height = A4
    margin = 42
    right = width - margin
    y = height - margin

    def footer():
        page.setFont(FONT, 9)
        page.drawRightString(right, 28, visual(f'صفحه {page.getPageNumber()}'))

    def reserve(points):
        nonlocal y
        if y - points < 50:
            footer()
            page.showPage()
            y = height - margin

    def line(text, size):
        nonlocal y
        reserve(size + 7)
        page.setFont(FONT, size)
        page.drawRightString(right, y, visual(text))
        y -= size + 7

    def paragraph(text, size=11):
        for paragraph_text in str(text).splitlines():
            current = ''
            for word in paragraph_text.split():
                for char in (' ' if current else '') + word:
                    candidate = current + char
                    if current and pdfmetrics.stringWidth(visual(candidate), FONT, size) > right - margin:
                        line(current.strip(), size)
                        current = char.lstrip()
                    else:
                        current = candidate
            if current:
                line(current.strip(), size)

    def comparison(title, scores):
        nonlocal y
        paragraph(title, 14)
        for key, label in (('self_100', 'خودارزیابی'), ('others_100', 'سایر ارزیابان')):
            value = scores.get(key)
            reserve(36)
            paragraph(label + (' | نمایش داده نمی‌شود' if value is None else f' | {value} از ۱۰۰'))
            if value is not None:
                percent = max(0, min(100, float(value))) / 100
                page.setFillColorRGB(.88, .90, .93)
                page.rect(right - 180, y + 4, 180, 5, stroke=0, fill=1)
                page.setFillColorRGB(.34, .23, .57)
                page.rect(right - 180 * percent, y + 4, 180 * percent, 5, stroke=0, fill=1)
                page.setFillColorRGB(0, 0, 0)
                y -= 12
        gap = scores.get('gap_100')
        if gap is not None:
            paragraph(f'فاصلهٔ خودارزیابی و سایر ارزیابان | {gap}')

    paragraph('گزارش ارزیابی فردی', 19)
    paragraph(cycle.name, 15)
    paragraph(subject.name)
    paragraph(f'نسخهٔ {cycle.revision}')
    paragraph('امتیازها روی مقیاس صفر تا صد نمایش داده می‌شوند.')
    comparison('خلاصهٔ ارزیابی', results)
    for item in results.get('competencies', []):
        comparison(item['name'], item)
    feedback = results.get('reviewed_feedback')
    if feedback:
        paragraph('بازخورد بازبینی‌شده', 14)
        paragraph(feedback)
    footer()
    page.save()
    response = HttpResponse(stream.getvalue(), content_type='application/pdf')
    response['Content-Disposition'] = f'attachment; filename="evaluation-{cycle.pk}.pdf"'
    response['Cache-Control'] = 'private, no-store'
    return response
