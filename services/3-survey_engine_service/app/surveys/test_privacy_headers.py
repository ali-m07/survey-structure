from django.test import SimpleTestCase


class SurveyPrivacy(SimpleTestCase):
    def test_unknown_token_route_is_not_cached(self):
        result = self.client.get("/api/v1/survey/unknown/?token=fixture")
        self.assertEqual(result.status_code, 404)
        self.assertIn("no-store", result["Cache-Control"])
        self.assertEqual(result["Referrer-Policy"], "no-referrer")

    def test_unrelated_routes_unaffected(self):
        result = self.client.get("/non-api-path/")
        self.assertNotIn("Cache-Control", result)
