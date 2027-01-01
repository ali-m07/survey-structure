"""Default browser and proxy policy for credentials and tenant responses."""


def survey_privacy(get_response):
    def middleware(request):
        response = get_response(request)
        if request.path_info.startswith("/api/v1/survey/"):
            if "no-store" not in response.get("Cache-Control", "").lower():
                response["Cache-Control"] = "private, no-store"
            response["Referrer-Policy"] = "no-referrer"
        return response
    return middleware
