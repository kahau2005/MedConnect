import json
import logging

from django.conf import settings

logger = logging.getLogger("medconnectapp")


class OAuthMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        is_token_post = request.path == "/o/token/" and request.method == "POST"
        if is_token_post:
            try:
                body = json.loads(request.body)
                body["client_id"] = settings.CLIENT_ID
                body["client_secret"] = settings.CLIENT_SECRET
                request._body = json.dumps(body).encode("utf-8")
            except json.JSONDecodeError:
                pass

        response = self.get_response(request)

        if is_token_post and response.status_code >= 400:
            err_code = "unknown"
            try:
                payload = json.loads(response.content)
                if isinstance(payload, dict) and payload.get("error"):
                    err_code = str(payload["error"])
            except (ValueError, TypeError):
                pass
            if (
                err_code in ("invalid_client", "unauthorized_client")
                or response.status_code >= 500
            ):
                logger.error(
                    "OAuth token error: status=%s error=%s",
                    response.status_code,
                    err_code,
                )
            else:
                logger.warning(
                    "OAuth token failed: status=%s error=%s",
                    response.status_code,
                    err_code,
                )

        return response
