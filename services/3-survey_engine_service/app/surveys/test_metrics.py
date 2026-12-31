import csv
import io
import uuid
from datetime import timedelta

from django.core.cache import cache
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from .models import Answer, Submission
from .services import metrics as metric_rules
from .test_authoring import AuthoringFixture


class MetricValidationTests(AuthoringFixture, TestCase):
    def make_question(self, payload):
        return self.client.post(
            "/api/v1/survey/questions/",
            {"section": self.section.pk, **payload},
            format="json",
        )

    def test_accepts_valid_metric_configurations(self):
        cases = [
            ({"question_type": "nps", "validation_rules": {"metric": {"kind": "nps"}}}, 201),
            ({"question_type": "rating", "validation_rules": {"min": 1, "max": 5, "metric": {"kind": "csat"}}}, 201),
            ({"question_type": "rating", "validation_rules": {"min": 1, "max": 5, "metric": {"kind": "ces", "direction": "lower_better"}}}, 201),
            ({"question_type": "rating", "validation_rules": {"min": 0, "max": 10, "metric": {"kind": "csat", "direction": "lower_better"}}}, 201),
            ({"question_type": "scale", "options": ["A", "B", "C", "D", "E"], "validation_rules": {"metric": {"kind": "csat"}}}, 201),
        ]
        for payload, expected in cases:
            with self.subTest(payload=payload):
                payload.setdefault("question_text", "Metric question")
                response = self.make_question(payload)
                self.assertEqual(response.status_code, expected, response.data)

    def test_rejects_invalid_metric_configurations(self):
        cases = [
            {"question_type": "nps", "validation_rules": {"metric": {"kind": "csat"}}},
            {"question_type": "nps", "validation_rules": {"metric": {"kind": "nps", "direction": "higher_better"}}},
            {"question_type": "nps", "validation_rules": {"metric": {"kind": "nps", "max": 10}}},
            {"question_type": "rating", "validation_rules": {"metric": {"kind": "nps"}}},
            {"question_type": "rating", "validation_rules": {"metric": {"kind": "unknown"}}},
            {"question_type": "rating", "validation_rules": {"metric": {"kind": "csat", "extra": 1}}},
            {"question_type": "rating", "validation_rules": {"min": 1, "max": 3, "metric": {"kind": "csat"}}},
            {"question_type": "rating", "validation_rules": {"metric": {"kind": "ces"}}},
            {"question_type": "rating", "validation_rules": {"metric": {"kind": "ces", "direction": "sideways"}}},
            {"question_type": "rating", "validation_rules": {"metric": {"kind": "csat", "direction": "sideways"}}},
            {"question_type": "scale", "options": ["A", "B", "C", "D", "E"], "validation_rules": {"metric": {"kind": "ces", "direction": "higher_better"}}},
            {"question_type": "single_choice", "options": ["A", "B"], "validation_rules": {"metric": {"kind": "csat"}}},
            {"question_type": "text", "validation_rules": {"metric": {"kind": "csat"}}},
            {"question_type": "rating", "validation_rules": {"metric": "nps"}},
        ]
        for payload in cases:
            with self.subTest(payload=payload):
                payload = {"question_text": "Bad metric", **payload}
                response = self.make_question(payload)
                self.assertEqual(response.status_code, 400, response.data)

    def test_bulk_path_rejects_invalid_metric(self):
        response = self.append({
            "question_text": "Rate",
            "question_type": "rating",
            "validation_rules": {"metric": {"kind": "ces"}},
        })
        self.assertEqual(response.status_code, 400, response.data)


class MetricFormulaTests(TestCase):
    def test_nps_fixture(self):
        result = metric_rules.nps_breakdown([0, 6, 7, 8, 9, 10, 10])
        self.assertEqual(result["promoters"], 3)
        self.assertEqual(result["detractors"], 2)
        self.assertEqual(result["passives"], 2)
        self.assertEqual(result["n"], 7)
        self.assertEqual(result["score"], 14.29)
        self.assertEqual(result["promoter_pct"], 42.86)
        self.assertEqual(result["detractor_pct"], 28.57)
        self.assertFalse(result["insufficient"])

    def test_nps_empty_is_insufficient(self):
        result = metric_rules.nps_breakdown([])
        self.assertIsNone(result["score"])
        self.assertEqual(result["n"], 0)
        self.assertTrue(result["insufficient"])

    def test_csat_fixture(self):
        result = metric_rules.csat_score([4, 5, 5, 3, 2])
        self.assertEqual(result["top_box"], 60.0)
        self.assertEqual(result["score"], 60.0)
        self.assertEqual(result["n"], 5)
        self.assertFalse(result["insufficient"])

    def test_csat_empty_is_insufficient(self):
        result = metric_rules.csat_score([])
        self.assertIsNone(result["score"])
        self.assertEqual(result["n"], 0)
        self.assertTrue(result["insufficient"])

    def test_ces_mean_records_direction(self):
        result = metric_rules.ces_score([2, 4, 6], "lower_better")
        self.assertEqual(result["mean"], 4.0)
        self.assertEqual(result["n"], 3)
        self.assertEqual(result["direction"], "lower_better")
        self.assertTrue(result["insufficient"])
        self.assertIsNone(metric_rules.ces_score([], "higher_better")["mean"])

    def test_trend_buckets_day_and_week(self):
        now = timezone.now().replace(hour=12, minute=0, second=0, microsecond=0)
        monday = now - timedelta(days=now.weekday())
        submissions = [
            (monday, [9]),
            (monday, [10]),
            (monday + timedelta(days=2), [0]),
            (monday + timedelta(days=2), [6]),
        ]
        daily = metric_rules.trend(submissions, None, "nps", "day")
        self.assertEqual(len(daily), 2)
        self.assertEqual(daily[0]["bucket"], monday.date().isoformat())
        self.assertEqual(daily[0]["value"], 100.0)
        self.assertEqual(daily[0]["n"], 2)
        self.assertEqual(daily[1]["value"], -100.0)
        weekly = metric_rules.trend(submissions, None, "nps", "week")
        self.assertEqual(len(weekly), 1)
        self.assertEqual(weekly[0]["bucket"], monday.date().isoformat())
        self.assertEqual(weekly[0]["n"], 4)
        self.assertEqual(weekly[0]["value"], 0.0)

    def test_suppression_threshold(self):
        self.assertTrue(metric_rules.suppression(4)["insufficient"])
        self.assertFalse(metric_rules.suppression(5)["insufficient"])


class MetricAnalyticsTests(AuthoringFixture, TestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.public = APIClient()
        self.score.validation_rules = {"metric": {"kind": "nps"}}
        self.score.save(update_fields=["validation_rules"])
        self.satisfaction = self.make_question(
            "rating", "How satisfied?", {"min": 1, "max": 5, "metric": {"kind": "csat"}},
        )
        self.effort = self.make_question(
            "rating", "How easy?",
            {"min": 1, "max": 7, "metric": {"kind": "ces", "direction": "lower_better"}},
        )
        self.segment = self.make_question(
            "single_choice", "Region", {}, options=["North", "South"],
        )
        self.publish()

    def make_question(self, kind, text, rules, options=None):
        payload = {
            "section": self.section.pk,
            "question_text": text,
            "question_type": kind,
            "validation_rules": rules,
        }
        if options is not None:
            payload["options"] = options
        response = self.client.post("/api/v1/survey/questions/", payload, format="json")
        self.assertEqual(response.status_code, 201, response.data)
        return response.data

    def publish(self):
        response = self.client.post(self.url + "publish/")
        self.assertEqual(response.status_code, 200, response.data)

    def submit(self, answers):
        response = self.public.post(
            f"/api/v1/survey/public/surveys/{self.survey.pk}/submit/",
            {"response_id": str(uuid.uuid4()), "answers": answers},
            format="json",
        )
        self.assertEqual(response.status_code, 201, response.data)
        return response

    def seed(self):
        for nps, csat, ces, region in [
            (0, 2, 7, "North"), (6, 3, 6, "North"), (7, 4, 5, "North"),
            (8, 4, 4, "South"), (9, 5, 3, "South"), (10, 5, 2, "South"),
            (10, 5, 1, "South"),
        ]:
            self.submit([
                {"question": self.score.pk, "value": nps},
                {"question": self.satisfaction["id"], "value": csat},
                {"question": self.effort["id"], "value": ces},
                {"question": self.segment["id"], "value": region},
            ])

    def test_analytics_includes_metric_trend_and_summary(self):
        self.seed()
        response = self.client.get(self.url + "analytics/")
        self.assertEqual(response.status_code, 200, response.data)
        data = response.data
        self.assertEqual(data["total_responses"], 7)
        self.assertIn("metrics", data)
        self.assertEqual({item["kind"] for item in data["metrics"]}, {"nps", "csat", "ces"})

        nps_item = next(item for item in data["questions"] if item["id"] == self.score.pk)
        self.assertEqual(nps_item["metric"]["kind"], "nps")
        self.assertEqual(nps_item["metric"]["formula"], "nps_promoter_minus_detractor")
        self.assertEqual(nps_item["metric"]["score"], 14.29)
        self.assertEqual(nps_item["metric"]["promoters"], 3)
        self.assertEqual(nps_item["metric"]["passives"], 2)
        self.assertEqual(nps_item["metric"]["detractors"], 2)
        self.assertEqual(nps_item["metric"]["sample_size"], 7)
        self.assertFalse(nps_item["metric"]["insufficient"])
        self.assertIn("trend", nps_item)
        self.assertEqual(len(nps_item["trend"]), 1)
        self.assertEqual(nps_item["trend"][0]["n"], 7)
        self.assertAlmostEqual(nps_item["trend"][0]["value"], 14.29, places=2)
        # Legacy keys stay intact.
        self.assertIn("nps", nps_item)
        self.assertIn("distribution", nps_item)

        csat_item = next(item for item in data["questions"] if item["id"] == self.satisfaction["id"])
        self.assertEqual(csat_item["metric"]["score"], 71.43)
        self.assertEqual(csat_item["metric"]["top_box"], 71.43)
        self.assertEqual(csat_item["metric"]["direction"], "higher_better")
        self.assertEqual(csat_item["metric"]["formula"], "csat_top_box")

        ces_item = next(item for item in data["questions"] if item["id"] == self.effort["id"])
        self.assertEqual(ces_item["metric"]["mean"], 4.0)
        self.assertEqual(ces_item["metric"]["direction"], "lower_better")
        self.assertEqual(ces_item["metric"]["formula"], "ces_mean")
        self.assertEqual(ces_item["metric"]["scale_min"], 1)
        self.assertEqual(ces_item["metric"]["scale_max"], 7)

    def test_empty_answers_report_insufficient(self):
        response = self.client.get(self.url + "analytics/")
        self.assertEqual(response.status_code, 200, response.data)
        nps_item = next(item for item in response.data["questions"] if item["id"] == self.score.pk)
        self.assertTrue(nps_item["metric"]["insufficient"])
        self.assertIsNone(nps_item["metric"]["score"])
        self.assertEqual(nps_item["metric"]["sample_size"], 0)
        self.assertEqual(nps_item["trend"], [])

    def test_segment_grouping_by_single_choice_question(self):
        self.seed()
        response = self.client.get(self.url + "analytics/", {"segment": self.segment["id"]})
        self.assertEqual(response.status_code, 200, response.data)
        segments = response.data["segments"]
        self.assertEqual(segments["question_id"], self.segment["id"])
        nps_segments = next(item for item in segments["questions"] if item["question_id"] == self.score.pk)
        self.assertEqual(nps_segments["kind"], "nps")
        by_label = {item["label"]: item for item in nps_segments["items"]}
        # Central disclosure service (C-8): segments below the reporting
        # minimum keep their sample size but never carry a number.
        self.assertEqual(by_label["North"]["n"], 3)
        self.assertIsNone(by_label["North"]["score"])
        self.assertTrue(by_label["North"]["insufficient"])
        self.assertEqual(by_label["South"]["n"], 4)
        self.assertIsNone(by_label["South"]["score"])
        self.assertTrue(by_label["South"]["insufficient"])
        self.assertEqual(nps_segments["overall"]["score"], 14.29)
        self.assertFalse(nps_segments["overall"]["insufficient"])
        # Drill-down: the union of segment counts equals the card's sample size.
        self.assertEqual(sum(item["n"] for item in nps_segments["items"]), nps_segments["overall"]["sample_size"])
        self.assertIn("segments", next(item for item in response.data["questions"] if item["id"] == self.score.pk))

    def test_invalid_segment_returns_400(self):
        for segment in ("abc", "999999", str(self.satisfaction["id"])):
            with self.subTest(segment=segment):
                response = self.client.get(self.url + "analytics/", {"segment": segment})
                self.assertEqual(response.status_code, 400, response.data)

    def test_scale_choice_maps_option_index_to_position(self):
        # Publish is immutable, so create the scale question on a fresh draft survey.
        draft = self.survey
        draft.status = "draft"
        draft.save(update_fields=["status"])
        scale = self.make_question(
            "scale", "Rate the experience", {"metric": {"kind": "csat"}},
            options=["Poor", "Fair", "Good", "Very good", "Excellent"],
        )
        submission = Submission.objects.create(survey=draft)
        Answer.objects.create(submission=submission, question_id=scale["id"], answer_value="Excellent")
        Answer.objects.create(submission=submission, question=self.score, answer_value=10)
        response = self.client.get(self.url + "analytics/")
        self.assertEqual(response.status_code, 200, response.data)
        item = next(row for row in response.data["questions"] if row["id"] == scale["id"])
        self.assertEqual(item["metric"]["score"], 100.0)
        self.assertEqual(item["metric"]["sample_size"], 1)
        self.assertEqual(item["metric"]["scale_min"], 1)
        self.assertEqual(item["metric"]["scale_max"], 5)

    def test_metrics_export_csv(self):
        self.seed()
        response = self.client.get(self.url + "metrics/export/?format=csv")
        self.assertEqual(response.status_code, 200)
        self.assertIn("text/csv", response["Content-Type"])
        text = response.content.decode("utf-8-sig")
        rows = list(csv.reader(io.StringIO(text)))
        header = rows[0]
        self.assertEqual(header, [
            "question_id", "question_text", "kind", "direction", "scale_min",
            "scale_max", "formula", "sample_size", "value", "insufficient",
        ])
        blank = rows.index([])
        kinds = {row[2] for row in rows[1:blank] if row}
        self.assertEqual(kinds, {"nps", "csat", "ces"})
        trend_header = rows[blank + 1]
        self.assertEqual(trend_header, ["question_id", "bucket", "value", "n"])
        self.assertTrue(any(row[3] == "7" for row in rows[blank + 2:]))

    def test_week_trend_bucketing_for_long_range(self):
        self.seed()
        old = Submission.objects.filter(survey=self.survey).order_by("pk").first()
        Submission.objects.filter(pk=old.pk).update(submitted_at=timezone.now() - timedelta(days=90))
        response = self.client.get(self.url + "analytics/")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["trend_bucket"], "week")
        nps_item = next(item for item in response.data["questions"] if item["id"] == self.score.pk)
        self.assertEqual(len(nps_item["trend"]), 2)
        self.assertTrue(all(len(row["bucket"]) == 10 for row in nps_item["trend"]))
