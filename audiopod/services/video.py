"""
Video Service - deprecated.

The ``/api/v2/video`` routes these methods called are not served by the API, so
every call failed with a 404 (PLAT-4805). The methods now raise a clear error
instead.
"""

from typing import Any, Literal, NoReturn

from .base import BaseService
from ..exceptions import AudioPodError


VideoType = Literal["karaoke", "music_video", "lyric_video"]
AspectRatio = Literal["16:9", "9:16", "1:1"]
SceneGeneration = Literal["flux", "veo3", "static"]
AnimationStyle = Literal["typewriter", "fade-word", "slide-up", "bounce", "wave", "zoom"]

_GONE = "client.video is deprecated: the API does not serve /api/v2/video."


class VideoService(BaseService):
    """Deprecated: every method raises :class:`AudioPodError`."""

    def create_karaoke(self, *args: Any, **kwargs: Any) -> NoReturn:
        raise AudioPodError(_GONE)

    def create_music_video(self, *args: Any, **kwargs: Any) -> NoReturn:
        raise AudioPodError(_GONE)

    def create_lyric_video(self, *args: Any, **kwargs: Any) -> NoReturn:
        raise AudioPodError(_GONE)

    def get_job(self, *args: Any, **kwargs: Any) -> NoReturn:
        raise AudioPodError(_GONE)

    def get_download_urls(self, *args: Any, **kwargs: Any) -> NoReturn:
        raise AudioPodError(_GONE)

    def delete_job(self, *args: Any, **kwargs: Any) -> NoReturn:
        raise AudioPodError(_GONE)

    def list_jobs(self, *args: Any, **kwargs: Any) -> NoReturn:
        raise AudioPodError(_GONE)
