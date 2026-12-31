import json
from decimal import Decimal
from uuid import uuid4

from django.test import TestCase

from .models import (
    Behavior, Competency, CompetencyFramework, CycleAssignment, CycleGroup,
    CycleSubject, EvaluationCycle, EvaluationResponse,
)
from .services.evaluation_scoring import score_subject


class EvaluationScoringTests(TestCase):
    def setUp(self):
        framework = CompetencyFramework.objects.create(tenant_id="a", name="Leadership")
        self.competency = Competency.objects.create(framework=framework, code="clarity", name="Clarity")
        self.behavior = Behavior.objects.create(
            competency=self.competency, code="priorities",
            self_text="I explain priorities.", other_text="Explains priorities.",
        )
        self.cycle = EvaluationCycle.objects.create(tenant_id="a", name="Annual", framework=framework)
        self.subject = CycleSubject.objects.create(cycle=self.cycle, email="self@example.org", name="Example")

    def group(self, kind, weight, ratings):
        group = CycleGroup.objects.create(cycle=self.cycle, kind=kind, name=kind, weight=weight)
        for index, value in enumerate(ratings):
            assignment = CycleAssignment.objects.create(
                cycle=self.cycle, subject=self.subject, group=group, status="submitted",
                rater_email=f"{kind}{index}@example.org", token=uuid4().hex,
            )
            EvaluationResponse.objects.create(
                assignment=assignment, subject=self.subject, group=group,
                answers=value if isinstance(value, dict) else {"priorities": value},
            )
        return group

    def full_review(self):
        self.cycle.pattern = "360"
        self.group("self", 0, [4])
        self.group("manager", 40, [3])
        self.group("peer", 30, [4, 5, 3])
        self.group("direct_report", 30, [3, 3, 3])

    def test_360_golden(self):
        self.full_review()
        result = score_subject(self.subject)
        self.assertNotIn("@example.org", json.dumps(result))
        expected = {"self": 4, "others": 3.30, "gap": .70, "self_100": 75, "others_100": 57.5, "gap_100": 17.5}
        cell = result["competencies"][0]
        self.assertEqual(cell["groups"], {"self": 4, "manager": 3, "peer": 4, "direct_report": 3})
        for row in (cell, result):
            self.assertEqual({key: row[key] for key in expected}, expected)

    def test_180_reverse_and_gap(self):
        self.behavior.reverse = True
        self.behavior.save()
        self.group("self", 0, [2])
        self.group("manager", 100, [3])
        result = score_subject(self.subject)
        self.assertEqual([result[k] for k in ("self", "others", "gap", "gap_100")], [4, 3, 1, 25])

    def test_missing_answer_suppresses_cell_and_cross_competency_total(self):
        self.full_review()
        second = Competency.objects.create(framework=self.cycle.framework, code="help", name="Support")
        Behavior.objects.create(competency=second, code="support", self_text="I help", other_text="Helps")
        for row in self.subject.responses.exclude(assignment__rater_email="peer0@example.org"):
            row.answers["support"] = 4
            row.save()
        result = score_subject(self.subject)
        visible, masked = result["competencies"]
        self.assertEqual(visible["others"], 3.3)
        self.assertIsNone(masked["groups"]["peer"])
        self.assertEqual(masked["groups"]["direct_report"], 4)
        for item in (masked, result):
            for field in ("others", "gap", "others_100", "gap_100"):
                self.assertIsNone(item[field])

    def test_duplicate_identity_does_not_meet_privacy_threshold(self):
        self.full_review()
        self.subject.assignments.filter(rater_email="peer2@example.org").update(rater_email="PEER1@example.org")
        result = score_subject(self.subject)
        self.assertIsNone(result["others"])
        self.assertIsNone(result["competencies"][0]["groups"]["peer"])

    def test_weighted_coverage_boundary_and_invalid_values(self):
        self.behavior.weight = Decimal("3")
        self.behavior.save()
        Behavior.objects.create(competency=self.competency, code="support", self_text="I help", other_text="Helps", weight=2)
        self.group("self", 0, [{"priorities": 4, "support": None}])
        self.group("manager", 100, [{"priorities": True, "support": 5}])
        result = score_subject(self.subject)
        self.assertEqual(result["self"], 4)
        self.assertIsNone(result["others"])
        self.assertIsNone(result["gap"])

    def test_invalid_configuration(self):
        self.group("self", 0, [4])
        self.group("manager", 90, [3])
        with self.assertRaisesRegex(ValueError, "sum"):
            score_subject(self.subject)
        self.cycle.scale_min = self.cycle.scale_max
        with self.assertRaisesRegex(ValueError, "scale"):
            score_subject(self.subject)

    def test_reopened_cycle_ignores_previous_round(self):
        self.full_review()
        self.cycle.revision += 1
        result = score_subject(self.subject)
        self.assertIsNone(result["self"])
        self.assertIsNone(result["others"])


# --- Pure reference scoring golden fixtures (no DB) -------------------------

from decimal import Decimal as D  # noqa: E402
from django.test import SimpleTestCase  # noqa: E402

from .services.evaluation_scoring import (  # noqa: E402
    normalize, rater_competency_score, score_cycle,
)


def _behavior(bid, code, reverse=False, weight=1):
    return {"id": bid, "code": code, "reverse": reverse, "weight": weight}


def _one_competency(behaviors, cid=1, code="clarity", weight=1):
    return [{"id": cid, "code": code, "weight": weight, "behaviors": behaviors}]


def _answers(value, behavior_id=1):
    return {str(behavior_id): value}


class PureScoringTests(SimpleTestCase):
    def base_cycle(self, groups, behaviors=None, **overrides):
        behaviors = behaviors or [_behavior(1, "b1")]
        data = {
            "scale_min": 1, "scale_max": 5, "coverage_threshold": "0.600",
            "min_group_size": 3, "self_included_in_others": False,
            "groups": groups,
            "competencies": _one_competency(behaviors),
            "subjects": [{"id": 1, "name": "Subject"}],
        }
        data.update(overrides)
        return data

    def groups_180(self):
        return [
            {"id": 10, "kind": "self", "weight": 40, "min_raters": 1, "required": False},
            {"id": 20, "kind": "manager", "weight": 100, "min_raters": 1, "required": True},
        ]

    def test_anonymous_manager_group_cannot_disclose_one_rater(self):
        data = self.base_cycle(self.groups_180())
        data['identity_mode'] = 'anonymous'
        result = score_cycle(data, [
            {'subject_id': 1, 'group_id': 20, 'rater_key': 'anonymous', 'answers': _answers(3)},
        ])
        cell = result['subjects']['1']['competencies'][0]
        group = next(group for group in cell['groups'] if group['kind'] == 'manager')
        self.assertIsNone(group['raters'])
        self.assertIsNone(group['normalized'])
        self.assertTrue(group['suppressed'])
        self.assertTrue(result['subjects']['1']['composite']['suppressed'])

    def groups_360(self):
        return [
            {"id": 10, "kind": "self", "weight": 0, "min_raters": 1, "required": False},
            {"id": 20, "kind": "manager", "weight": 40, "min_raters": 1, "required": True},
            {"id": 30, "kind": "peer", "weight": 30, "min_raters": 1, "required": True},
            {"id": 40, "kind": "direct_report", "weight": 30, "min_raters": 1, "required": True},
        ]

    def responses_360(self, peer_values=(4, 5, 3), report_values=(3, 3, 3), self_value=4):
        rows = [
            {"subject_id": 1, "group_id": 10, "rater_key": "self", "answers": _answers(self_value)},
            {"subject_id": 1, "group_id": 20, "rater_key": "manager", "answers": _answers(3)},
        ]
        for index, value in enumerate(peer_values):
            rows.append({"subject_id": 1, "group_id": 30, "rater_key": f"peer{index}", "answers": _answers(value)})
        for index, value in enumerate(report_values):
            rows.append({"subject_id": 1, "group_id": 40, "rater_key": f"report{index}", "answers": _answers(value)})
        return rows

    def test_normalize_and_reverse(self):
        self.assertEqual(normalize(4, 1, 5), D("75"))
        self.assertEqual(normalize(2, 1, 5, reverse=True), D("75"))
        with self.assertRaises(ValueError):
            normalize(6, 1, 5)
        with self.assertRaises(ValueError):
            normalize(2, 3, 3)
        with self.assertRaises(ValueError):
            normalize(True, 1, 5)

    def test_reverse_item_raw_is_four(self):
        result = rater_competency_score(_answers(2), [_behavior(1, "b1", reverse=True)], 1, 5, "0.6")
        self.assertEqual(result["raw"], D("4"))
        self.assertEqual(result["normalized"], D("75"))

    def test_180_golden(self):
        data = self.base_cycle(self.groups_180())
        responses = [
            {"subject_id": 1, "group_id": 10, "rater_key": "self", "answers": _answers(4)},
            {"subject_id": 1, "group_id": 20, "rater_key": "manager", "answers": _answers(3)},
        ]
        result = score_cycle(data, responses)
        cell = result["subjects"]["1"]["competencies"][0]
        self.assertEqual(D(cell["self"]["raw"]), D("4"))
        self.assertEqual(D(cell["self"]["normalized"]), D("75"))
        self.assertEqual(D(cell["others"]["raw"]), D("3"))
        self.assertEqual(D(cell["others"]["normalized"]), D("50"))
        self.assertEqual(D(cell["self_gap"]["raw"]), D("1"))
        self.assertEqual(D(cell["self_gap"]["normalized"]), D("25"))
        self.assertFalse(cell["others"]["suppressed"])

    def test_360_golden(self):
        data = self.base_cycle(self.groups_360())
        result = score_cycle(data, self.responses_360())
        cell = result["subjects"]["1"]["competencies"][0]
        self.assertEqual(D(cell["others"]["raw"]), D("3.30"))
        self.assertEqual(D(cell["others"]["normalized"]), D("57.50"))
        self.assertEqual(D(cell["self_gap"]["raw"]), D("0.70"))
        self.assertEqual(D(cell["self_gap"]["normalized"]), D("17.50"))
        self.assertEqual(D(result["subjects"]["1"]["composite"]["raw"]), D("3.30"))
        groups = {g["kind"]: g for g in cell["groups"]}
        self.assertEqual(groups["peer"]["raters"], 3)
        self.assertEqual(D(groups["peer"]["score"]), D("4"))
        self.assertEqual(groups["direct_report"]["raters"], 3)

    def test_required_suppressed_group_hides_others(self):
        data = self.base_cycle(self.groups_360())
        responses = self.responses_360(peer_values=(4, 5))
        result = score_cycle(data, responses)
        cell = result["subjects"]["1"]["competencies"][0]
        peers = [g for g in cell["groups"] if g["kind"] == "peer"][0]
        self.assertTrue(peers["suppressed"])
        self.assertEqual(peers["reason"], "insufficient_raters")
        self.assertIsNone(peers["score"])
        self.assertTrue(cell["others"]["suppressed"])
        self.assertEqual(cell["others"]["reason"], "required_group_missing")
        self.assertIsNone(cell["others"]["raw"])
        self.assertIsNone(cell["others"]["normalized"])
        self.assertTrue(result["subjects"]["1"]["composite"]["suppressed"])

    def test_optional_suppressed_group_renormalizes_weights(self):
        groups = self.groups_360()
        groups[2]["required"] = False
        data = self.base_cycle(groups)
        responses = self.responses_360(peer_values=(4, 5), report_values=(5, 5, 5))
        cell = score_cycle(data, responses)["subjects"]["1"]["competencies"][0]
        self.assertTrue([g for g in cell["groups"] if g["kind"] == "peer"][0]["suppressed"])
        # manager 40 + reports 30 = 70 -> renormalized over those two groups.
        expected_raw = (D("3") * 40 + D("5") * 30) / D("70")
        expected_norm = (D("50") * 40 + D("100") * 30) / D("70")
        self.assertFalse(cell["others"]["suppressed"])
        self.assertEqual(D(cell["others"]["raw"]), expected_raw.quantize(D("0.0001")))
        self.assertEqual(D(cell["others"]["normalized"]), expected_norm.quantize(D("0.01")))

    def test_coverage_threshold(self):
        behaviors = [_behavior(1, "half", weight=50), _behavior(2, "other", weight=50)]
        missing_half = rater_competency_score({"1": 4}, behaviors, 1, 5, "0.6")
        self.assertIsNone(missing_half["raw"])
        self.assertIsNone(missing_half["normalized"])
        self.assertEqual(missing_half["reason"], "coverage")
        self.assertEqual(missing_half["coverage"], D("0.5"))
        self.assertEqual(missing_half["missing"], ["other"])

        behaviors = [_behavior(1, "main", weight=70), _behavior(2, "tail", weight=30)]
        missing_tail = rater_competency_score({"1": 4}, behaviors, 1, 5, "0.6")
        self.assertEqual(missing_tail["reason"], None)
        self.assertEqual(missing_tail["coverage"], D("0.7"))
        self.assertEqual(missing_tail["raw"], D("4"))

    def test_each_rater_counted_once(self):
        behaviors = [
            _behavior(1, "a", weight=70), _behavior(2, "b", weight=20), _behavior(3, "c", weight=10),
        ]
        groups = [{"id": 20, "kind": "manager", "weight": 100, "min_raters": 1, "required": True}]
        data = self.base_cycle(groups, behaviors=behaviors)
        responses = [
            {"subject_id": 1, "group_id": 20, "rater_key": "r1",
             "answers": {"1": 5, "2": 5, "3": 5}},
            {"subject_id": 1, "group_id": 20, "rater_key": "r2", "answers": {"1": 1}},
        ]
        cell = score_cycle(data, responses)["subjects"]["1"]["competencies"][0]
        group = cell["groups"][0]
        self.assertEqual(group["raters"], 2)
        # mean of two rater scores (5 and 1), not mean of four answers.
        self.assertEqual(D(group["score"]), D("3"))
        self.assertEqual(D(group["normalized"]), D("50"))
