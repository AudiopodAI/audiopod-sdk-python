"""
Media Converter Service - convert audio and video between formats

API Routes:
- POST /api/v1/media-converter/convert    - Convert a file or URL
- GET  /api/v1/media-converter/jobs/{id}  - Get job details
"""

from typing import Any, Dict, Optional

from ..exceptions import ValidationError
from .base import BaseService


class MediaConverterService(BaseService):
    """Service for audio and video format conversion."""

    def convert(
        self,
        output_format: str,
        file: Optional[str] = None,
        url: Optional[str] = None,
        audio_quality: Optional[str] = None,
        video_quality: Optional[str] = None,
        start_time: Optional[float] = None,
        end_time: Optional[float] = None,
        wait_for_completion: bool = True,
        timeout: int = 900,
    ) -> Dict[str, Any]:
        """
        Convert an audio or video file to another format.

        Args:
            output_format: Target format, e.g. "mp3", "wav", "flac", "mp4".
                An audio format extracts the sound from a video.
            file: Path to local audio or video file
            url: URL of audio or video file
            audio_quality: "low", "medium", "high" or "very_high"
            video_quality: Output height, e.g. "720p" or "1080p"
            start_time: Keep only the part from this second on
            end_time: Keep only the part up to this second
            wait_for_completion: Wait for completion (default: True)
            timeout: Max wait time in seconds

        Returns:
            Job dict with ``download_url`` when completed
        """
        if bool(file) == bool(url):
            raise ValidationError("Provide either file or url")

        fields = {
            "output_format": output_format,
            "input_url": url,
            "audio_quality": audio_quality,
            "video_quality": video_quality,
            "start_time": start_time,
            "end_time": end_time,
        }
        data = {k: v for k, v in fields.items() if v is not None}
        files = self._prepare_file_upload(file, "file") if file else None

        if self.async_mode:
            return self._async_convert(data, files, wait_for_completion, timeout)  # type: ignore[return-value]

        response = self.client.request(
            "POST", "/api/v1/media-converter/convert", data=data, files=files
        )
        if wait_for_completion:
            return self._wait_for_completion(response["id"], timeout)
        return response

    async def _async_convert(
        self, data: Dict, files: Optional[Dict], wait_for_completion: bool, timeout: int
    ) -> Dict[str, Any]:
        response = await self.client.request(
            "POST", "/api/v1/media-converter/convert", data=data, files=files
        )
        if wait_for_completion:
            return await self._async_wait_for_completion(response["id"], timeout)
        return response

    def get_job(self, job_id: int) -> Dict[str, Any]:
        """Get conversion job details and status (awaitable on AsyncClient)."""
        return self.client.request("GET", f"/api/v1/media-converter/jobs/{job_id}")
