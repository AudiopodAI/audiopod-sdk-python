"""
Translation Service - deprecated.

The ``/api/v1/translation`` routes these methods called are not served by the
API, so every call failed with a 404 (PLAT-4805). The methods now raise a clear
error instead. For speech translation use the OpenAI-compatible
``/api/v1/audio/translations`` endpoint.
"""

from typing import Any, NoReturn

from .base import BaseService
from ..exceptions import AudioPodError

_GONE = (
    "client.translation is deprecated: the API does not serve /api/v1/translation. "
    "Use the OpenAI-compatible /api/v1/audio/translations endpoint (speech to English text) instead."
)


class TranslationService(BaseService):
    """Deprecated: every method raises :class:`AudioPodError`."""

    def translate(self, *args: Any, **kwargs: Any) -> NoReturn:
        raise AudioPodError(_GONE)

    def get_job(self, *args: Any, **kwargs: Any) -> NoReturn:
        raise AudioPodError(_GONE)

    def list_jobs(self, *args: Any, **kwargs: Any) -> NoReturn:
        raise AudioPodError(_GONE)

    def delete_job(self, *args: Any, **kwargs: Any) -> NoReturn:
        raise AudioPodError(_GONE)
