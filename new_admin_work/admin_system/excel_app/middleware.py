from excel_app.request_context import reset_coze_http_request, set_coze_http_request


class RequestContextMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        token = set_coze_http_request(request)
        try:
            return self.get_response(request)
        finally:
            reset_coze_http_request(token)
