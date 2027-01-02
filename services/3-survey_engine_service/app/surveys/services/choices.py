from uuid import UUID, uuid4

from rest_framework.exceptions import ValidationError

NONE_VALUE = "__porsnama_none__"
OTHER_PREFIX = "__porsnama_other__:"
CHOICE_TYPES = {"single_choice", "multiple_choice", "scale", "ranking"}


def option_ids(options, previous=None):
    existing = dict(zip(previous.options, previous.option_ids)) if previous else {}
    return [existing.get(label) or str(uuid4()) for label in options]


def validate_options(kind, rules, options):
    supports_extras = kind in {"single_choice", "multiple_choice", "scale"}
    for key in ("allow_other", "allow_none"):
        if key in rules and (type(rules[key]) is not bool or not supports_extras):
            raise ValidationError({key: "Invalid setting for this question type."})
    if "other_prompt" in rules:
        prompt = rules["other_prompt"]
        if not supports_extras or not isinstance(prompt, str) or len(prompt) > 160:
            raise ValidationError({"other_prompt": "Use a text prompt of up to 160 characters."})
    if kind in CHOICE_TYPES and any(
        value == NONE_VALUE or isinstance(value, str) and value.startswith(OTHER_PREFIX)
        for value in options
    ):
        raise ValidationError("Options may not use reserved answer values.")


def validate_ids(ids, options):
    try:
        valid = isinstance(ids, list) and all(str(UUID(value)) == value for value in ids)
    except (ValueError, AttributeError, TypeError):
        valid = False
    if not valid or len(ids) != len(options) or len(set(ids)) != len(ids):
        raise ValidationError({"option_ids": "Provide one unique UUID per option."})


def valid_choice(value, options, rules):
    if not isinstance(value, str):
        return False
    if value in options:
        return True
    if value == NONE_VALUE:
        return bool(rules.get("allow_none"))
    return bool(
        rules.get("allow_other")
        and value.startswith(OTHER_PREFIX)
        and 0 < len(value[len(OTHER_PREFIX):].strip()) <= 500
    )


def display_choice(value):
    if isinstance(value, list):
        return [display_choice(item) for item in value]
    if isinstance(value, str) and value == NONE_VALUE:
        return "None of the above"
    if isinstance(value, str) and value.startswith(OTHER_PREFIX):
        return f"Other: {value[len(OTHER_PREFIX):]}"
    return value


def selected_ids(question, value):
    by_label = dict(zip(question.options, question.option_ids))
    values = value if isinstance(value, list) else [value]
    return [by_label[item] for item in values if isinstance(item, str) and item in by_label]


def remap_option_translations(old_ids, new_ids, translations):
    mapping = dict(zip(old_ids, new_ids))
    return {
        mapping[old_id]: locales
        for old_id, locales in translations.items()
        if old_id in mapping
    }
