"""Mirror the respondent renderer. Seeds contain only canonical UUIDs and integer IDs."""
from itertools import groupby


def shuffled(items, seed):
    result = list(items)
    state = 2166136261
    for char in seed:
        state = ((state ^ ord(char)) * 16777619) & 0xffffffff
    for i in range(len(result) - 1, 0, -1):
        state = (state * 1664525 + 1013904223) & 0xffffffff
        j = state % (i + 1)
        result[i], result[j] = result[j], result[i]
    return result


def independent(questions):
    for q in questions:
        if any(q.validation_rules.get(key) for key in ("routes", "jump_to", "display_if", "page_if")):
            return False
        if "{{" in q.question_text or "{{" in q.question_html or "{{" in str(q.translations):
            return False
    return True


def display_order(questions, settings, seed, all_questions):
    pages = [list(group) for _, group in groupby(questions, key=lambda q: q.section_id)]
    if settings.get("randomize_questions") and independent(all_questions):
        pages = [shuffled(page, f"{seed}:section:{page[0].section_id}") for page in pages]
    options = {}
    for q in questions:
        if q.question_type in ("single_choice", "multiple_choice"):
            ids = q.option_ids if len(q.option_ids) == len(q.options) else list(range(len(q.options)))
            options[str(q.id)] = shuffled(ids, f"{seed}:{q.id}") if settings.get("randomize_options") else ids
    return {"questions": [q.id for page in pages for q in page], "options": options}
