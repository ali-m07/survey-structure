"""Built-in starter question sets for the curated template gallery.

Each set is a truthful, editable starting point written by survey authors, not
a validated psychometric instrument. Question text is in Persian (``fa``) and
every question carries ``translations`` maps for ``en`` and ``fr``. Internal
question references use local placeholder ids (1..N) which the insert endpoint
remaps to the newly created question ids.
"""

from .employee_templates import EMPLOYEE_TEMPLATES


def _q(text, kind, *, required=False, options=None, rules=None, en="", fr="", html=""):
    return {
        "question_text": text,
        "question_type": kind,
        "is_required": required,
        "options": options or [],
        "validation_rules": rules or {},
        "question_html": html,
        "translations": {
            "en": {"question_text": en or text},
            "fr": {"question_text": fr or text},
        },
        "option_translations": {},
    }


GALLERY = {
    "feedback": {
        "id": "gallery-feedback",
        "title": "بازخورد تجربه کاربر",
        "description": "یک مجموعه کوتاه برای سنجش رضایت از یک تجربه یا محصول. قابل ویرایش است و نقطه شروع محسوب می‌شود.",
        "category": "feedback",
        "language": "fa",
        "languages": ["fa", "en", "fr"],
        "questions": [
            _q(
                "چقدر از تجربه‌ات راضی بودی؟",
                "rating",
                required=True,
                rules={"min": 1, "max": 5},
                en="How satisfied were you with your experience?",
                fr="À quel point avez-vous été satisfait de votre expérience ?",
            ),
            _q(
                "چه چیزی در این تجربه برایت ارزشمندتر بود؟",
                "text",
                en="What was most valuable about this experience?",
                fr="Qu'est-ce qui a été le plus utile dans cette expérience ?",
            ),
            _q(
                "چه چیزی را می‌شد بهتر کرد؟",
                "text",
                en="What could be improved?",
                fr="Qu'est-ce qui pourrait être amélioré ?",
            ),
            _q(
                "آیا این تجربه را به دیگران توصیه می‌کنی؟",
                "boolean",
                required=True,
                en="Would you recommend this experience to others?",
                fr="Recommanderiez-vous cette expérience à d'autres ?",
            ),
        ],
    },
    "satisfaction": {
        "id": "gallery-satisfaction",
        "title": "سنجش رضایت و وفاداری (NPS)",
        "description": "پرسش کلیدی توصیه‌پذیری به همراه دلیل آن. معیار NPS یک شاخص رایج است و این مجموعه نقطه شروع قابل ویرایش است.",
        "category": "satisfaction",
        "language": "fa",
        "languages": ["fa", "en", "fr"],
        "questions": [
            _q(
                "چقدر احتمال دارد ما را به دوستان یا همکارانت معرفی کنی؟",
                "nps",
                required=True,
                rules={"min": 0, "max": 10},
                en="How likely are you to recommend us to a friend or colleague?",
                fr="Quelle est la probabilité que vous nous recommandiez à un ami ou un collègue ?",
            ),
            _q(
                "دلیل اصلی نمره‌ات چه بود؟",
                "text",
                en="What was the main reason for your score?",
                fr="Quelle est la raison principale de votre note ?",
            ),
            _q(
                "چقدر با این جمله موافقی: «محصول به انتظار من پاسخ داد»؟",
                "scale",
                required=True,
                options=["کاملاً مخالفم", "مخالفم", "نظری ندارم", "موافقم", "کاملاً موافقم"],
                en="How much do you agree: “The product met my expectations”?",
                fr="Dans quelle mesure êtes-vous d'accord : « Le produit a répondu à mes attentes » ?",
            ),
        ],
    },
    "events": {
        "id": "gallery-events",
        "title": "بازخورد رویداد",
        "description": "برای ارزیابی یک رویداد، کارگاه یا جلسه. امتیازدهی به جنبه‌های کلیدی و ثبت پیشنهادها.",
        "category": "events",
        "language": "fa",
        "languages": ["fa", "en", "fr"],
        "questions": [
            _q(
                "به‌طور کلی رویداد را چگونه ارزیابی می‌کنی؟",
                "rating",
                required=True,
                rules={"min": 1, "max": 5},
                en="Overall, how would you rate the event?",
                fr="Globalement, comment évaluez-vous l'événement ?",
            ),
            _q(
                "محتوای رویداد چقدر برایت مفید بود؟",
                "rating",
                rules={"min": 1, "max": 5},
                en="How useful was the event content for you?",
                fr="Le contenu de l'événement vous a-t-il été utile ?",
            ),
            _q(
                "کدام بخش رویداد بیشترین ارزش را داشت؟",
                "single_choice",
                options=["سخنرانی اصلی", "کارگاه عملی", "شبکه‌سازی", "پرسش و پاسخ"],
                en="Which part of the event was most valuable?",
                fr="Quelle partie de l'événement a été la plus utile ?",
            ),
            _q(
                "برای رویدادهای بعدی چه پیشنهادی داری؟",
                "text",
                en="What suggestions do you have for future events?",
                fr="Quelles suggestions avez-vous pour les prochains événements ?",
            ),
        ],
    },
    "research": {
        "id": "gallery-research",
        "title": "پرسش‌های پژوهش کیفی",
        "description": "ترکیبی از پرسش باز و ماتریس ارزیابی برای پژوهش‌های اکتشافی. این مجموعه یک نقطه شروع قابل ویرایش است.",
        "category": "research",
        "language": "fa",
        "languages": ["fa", "en", "fr"],
        "questions": [
            _q(
                "در حال حاضر بزرگ‌ترین چالش تو در این حوزه چیست؟",
                "text",
                required=True,
                en="What is your biggest challenge in this area right now?",
                fr="Quel est votre principal défi dans ce domaine actuellement ?",
            ),
            _q(
                "میزان اهمیت هر یک از موارد زیر را مشخص کن.",
                "matrix",
                rules={
                    "rows": ["سرعت", "دقت", "سهولت استفاده"],
                    "columns": ["کم", "متوسط", "زیاد"],
                },
                en="Rate the importance of each item below.",
                fr="Évaluez l'importance de chaque élément ci-dessous.",
            ),
            _q(
                "اگر یک ویژگی جدید می‌توانست مشکل تو را حل کند، آن چیست؟",
                "text",
                en="If one new feature could solve your problem, what would it be?",
                fr="Si une nouvelle fonctionnalité pouvait résoudre votre problème, laquelle serait-elle ?",
            ),
        ],
    },
}


for key, spec in EMPLOYEE_TEMPLATES.items():
    title, purpose, audience, report, action, first, second, follow_up = spec
    questions = [
        _q(fa, "rating", rules={"min": 1, "max": 5}, en=en, fr=fr)
        for fa, en, fr in (first, second)
    ]
    questions.append(_q(
        follow_up[0], "text", en=follow_up[1], fr=follow_up[2],
        rules={"display_if": {"any": [
            {"question": ref, "operator": "less_than", "value": 4} for ref in (1, 2)
        ]}},
    ))
    GALLERY[key] = {
        "id": f"gallery-{key}",
        "title": title,
        "description": (
            f"هدف: {purpose}. مخاطب: {audience}. مقیاس از ۱ (خیلی کم) تا ۵ (خیلی زیاد). "
            "اگر حداقل یکی از دو امتیاز کمتر از ۴ باشد، سؤال توضیحی نشان داده می‌شود. "
            f"گزارش: {report}. اقدام: {action}."
        ),
        "category": "events" if key == "event-review" else "feedback",
        "language": "fa",
        "languages": ["fa", "en", "fr"],
        "questions": questions,
    }


def _with_meta(key, item):
    result = dict(item)
    result["key"] = key
    result["builtin"] = True
    result["editable_starting_point"] = True
    result["version"] = 1
    return result


def gallery_sets():
    """Return the built-in gallery as a list of serialisable dicts."""
    return [_with_meta(key, item) for key, item in GALLERY.items()]


def get_gallery(key):
    if not isinstance(key, str):
        return None
    normalized = key[len("gallery-"):] if key.startswith("gallery-") else key
    item = GALLERY.get(normalized)
    if item is None:
        return None
    return _with_meta(normalized, item)
