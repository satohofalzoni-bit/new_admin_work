import contextvars


_coze_http_request: contextvars.ContextVar = contextvars.ContextVar('coze_http_request', default=None)


def set_coze_http_request(request):
    return _coze_http_request.set(request)


def reset_coze_http_request(token):
    _coze_http_request.reset(token)


def get_coze_http_request():
    return _coze_http_request.get()
