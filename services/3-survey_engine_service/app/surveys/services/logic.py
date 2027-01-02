"""Forward-only branching for authored question schemas (v1 leaves, v2 groups)."""
from itertools import product
from math import isfinite, prod

from rest_framework.exceptions import ValidationError

from .choices import NONE_VALUE


def matches(condition, values):
    if "all" in condition:
        return all(matches(child, values) for child in condition["all"])
    if "any" in condition:
        return any(matches(child, values) for child in condition["any"])
    actual = values.get(condition["question"])
    if actual in (None, "", [], {}):
        return False
    expected = condition.get("value")
    op = condition["operator"]
    if op == "answered":
        return True
    if op == "equals":
        return actual == expected
    if op == "not_equals":
        return actual != expected
    if op == "contains":
        return isinstance(actual, (list, str)) and isinstance(expected, str) and expected in actual
    try:
        return float(actual) > float(expected) if op == "greater_than" else float(actual) < float(expected)
    except (TypeError, ValueError, OverflowError):
        return False


def path(questions, values):
    active = {}
    section = None
    target = None
    for q in questions:
        rules = q.validation_rules
        if section != q.section_id:
            section = q.section_id
            page = rules.get("page_if")
            show_page = not page or matches(page, active)
        if target is not None and q.id != target:
            continue
        target = None
        if not show_page or (rules.get("display_if") and not matches(rules["display_if"], active)):
            continue
        yield q
        value = values.get(q.id)
        active[q.id] = value
        for route in rules.get("routes", []):
            if matches(route["when"], active):
                target = route["target"]
                break
        else:
            if value not in (None, "", [], {}):
                key = str(value).lower() if isinstance(value, bool) else str(value)
                target = rules.get("jump_to", {}).get(key)
        if target == "end":
            return


def validate_tree(tree, available):
    count = 0

    def visit(node, depth):
        nonlocal count
        count += 1
        if count > 64 or depth > 5 or not isinstance(node, dict):
            raise ValidationError("Conditions allow up to five group levels and 64 nodes.")
        if "all" in node or "any" in node:
            children = node.get("all", node.get("any"))
            if len(node) != 1 or not isinstance(children, list) or not children:
                raise ValidationError("Use one nonempty ALL or ANY group.")
            for child in children:
                yield from visit(child, depth + 1)
            return
        ref = node.get("question")
        if type(ref) is not int or ref not in available:
            raise ValidationError("Invalid source question or forward reference.")
        yield ref
        source = available[ref]
        kind = source.question_type
        op = node.get("operator")
        value = node.get("value")
        if op == "answered":
            return
        valid = op in ("equals", "not_equals")
        if kind in ("nps", "rating", "number"):
            valid = (valid or op in ("greater_than", "less_than")) and (
                type(value) in (int, float) and abs(value) <= 1e308 and isfinite(value)
            )
        elif kind == "boolean":
            valid = valid and type(value) is bool
        elif kind in ("single_choice", "scale", "multiple_choice"):
            valid = (op == "contains" if kind == "multiple_choice" else valid) and value in source.options
        elif kind in ("text", "date", "email"):
            valid = (valid or (op == "contains" and kind != "date")) and isinstance(value, str) and value.strip()
        else:
            valid = False
        if not valid:
            raise ValidationError(f"Invalid condition operator or value for question {ref}.")

    return set(visit(tree, 0))


def validate_flow(questions):
    previous = {}
    refs = set()
    first = None
    positions = {q.id: i for i, q in enumerate(questions)}
    for q in questions:
        rules = q.validation_rules
        if rules.get("logic_version", 2) != 2 and rules.get("logic_version") != 1:
            raise ValidationError("Unknown logic version.")
        if "page_if" in rules:
            if first == q.section_id:
                raise ValidationError("Page visibility belongs on the first question of a page.")
            refs.update(validate_tree(rules["page_if"], previous))
        first = q.section_id
        if rules.get("display_if"):
            refs.update(validate_tree(rules["display_if"], previous))
        previous[q.id] = q
        routes = rules.get("routes", [])
        if not isinstance(routes, list) or len(routes) > 32:
            raise ValidationError("Use a list of up to 32 routes.")
        for route in routes:
            if not isinstance(route, dict) or set(route) != {"target", "when"}:
                raise ValidationError("Each route requires a condition and destination.")
            target = route["target"]
            if target != "end" and (type(target) is not int or positions.get(target, -1) <= positions[q.id]):
                raise ValidationError("A route must end the survey or target a later question.")
            refs.update(validate_tree(route["when"], previous))
        if rules.get("jump_to"):
            refs.add(q.id)
    check_reachability(questions, previous, refs)


def check_reachability(questions, by_id, refs):
    # Only reject provably unreachable questions. Never sample free-form values.
    required = {q.id for q in questions if q.is_required}
    if not required or not refs:
        return
    domains = {}
    for ref in refs:
        q = by_id[ref]
        if q.validation_rules.get("allow_other"):
            return
        if q.question_type == "boolean":
            options = [True, False]
        elif q.question_type == "nps":
            options = list(range(11))
        elif q.question_type in ("single_choice", "scale"):
            options = list(q.options)
            if q.validation_rules.get("allow_none"):
                options.append(NONE_VALUE)
        else:
            return
        if not q.is_required:
            options.append(None)
        domains[ref] = options
        if prod(map(len, domains.values())) * len(questions) > 100000:
            return
    for row in product(*domains.values()):
        required.difference_update(q.id for q in path(questions, dict(zip(domains, row))))
        if not required:
            return
    raise ValidationError(f"Unreachable required questions: {sorted(required)}")


def remap_logic(rules, mapping):
    """Keep external references when duplicating one section within a survey."""
    def update(node):
        if not isinstance(node, dict):
            raise ValidationError("Invalid condition.")
        if "question" in node and type(node["question"]) is int:
            node["question"] = mapping.get(node["question"], node["question"])
        for group in ("all", "any"):
            if group in node:
                if not isinstance(node[group], list):
                    raise ValidationError("Invalid condition group.")
                for child in node[group]:
                    update(child)

    for key in ("display_if", "page_if"):
        if rules.get(key):
            update(rules[key])
    routes = rules.get("routes", [])
    if not isinstance(routes, list):
        raise ValidationError("Invalid routes.")
    for route in routes:
        if not isinstance(route, dict):
            raise ValidationError("Invalid route.")
        update(route.get("when"))
        if type(route.get("target")) is int:
            route["target"] = mapping.get(route["target"], route["target"])
    if rules.get("jump_to"):
        if not isinstance(rules["jump_to"], dict):
            raise ValidationError("Invalid jump destinations.")
        for key, target in rules["jump_to"].items():
            if type(target) is int:
                rules["jump_to"][key] = mapping.get(target, target)
