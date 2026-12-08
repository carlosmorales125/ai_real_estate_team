"""Error text that is safe to put in notes, the email and the workbook.

httpx error messages include the full request URL, and FRED takes its key as an
`api_key` query parameter, so raw `str(exc)` would leak the key into the report.
"""

import re

import httpx

_SECRET_PARAM = re.compile(r"(api_key|apikey|key|token)=[^&\s'\"]+", re.IGNORECASE)


def safe_error(exc: BaseException) -> str:
    if isinstance(exc, httpx.HTTPStatusError):
        url = exc.request.url
        return f"HTTP {exc.response.status_code} from {url.host}{url.path}"
    return _SECRET_PARAM.sub(r"\1=REDACTED", f"{type(exc).__name__}: {exc}")
