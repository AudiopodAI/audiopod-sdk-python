"""
Speaker Service - Speaker diarization and extraction
"""

from typing import Optional, Dict, Any, List, Literal
from .base import BaseService

OverlapMode = Literal["separate", "duplicate", "exclusive"]


class SpeakerService(BaseService):
    """Service for speaker diarization and extraction."""

    def diarize(
        self,
        audio_file: Optional[str] = None,
        url: Optional[str] = None,
        num_speakers: Optional[int] = None,
        wait_for_completion: bool = False,
        timeout: int = 600,
    ) -> Dict[str, Any]:
        """
        Find who spoke when. Returns a timeline, no audio files; use
        :meth:`extract` for one audio file per speaker.

        Args:
            audio_file: Path to local audio file
            url: URL of audio file
            num_speakers: Expected number of speakers (auto-detected if not provided)
            wait_for_completion: Wait for completion
            timeout: Max wait time in seconds

        Returns:
            Job dict with speaker segments when completed
        """
        data = {}
        if url:
            data["url"] = url
        # The API reads num_speakers from the query string, not the form body;
        # sent as a form field it was silently dropped (PLAT-3976).
        params = {"num_speakers": num_speakers} if num_speakers else None

        files = self._prepare_file_upload(audio_file, "file") if audio_file else None

        if self.async_mode:
            return self._async_diarize(data, files, params, wait_for_completion, timeout)

        response = self.client.request(
            "POST", "/api/v1/speaker/diarize", data=data, files=files, params=params
        )

        if wait_for_completion:
            return self._wait_for_completion(response["id"], timeout)
        return response

    async def _async_diarize(
        self,
        data: Dict,
        files: Optional[Dict],
        params: Optional[Dict],
        wait_for_completion: bool,
        timeout: int,
    ) -> Dict[str, Any]:
        response = await self.client.request(
            "POST", "/api/v1/speaker/diarize", data=data, files=files, params=params
        )
        if wait_for_completion:
            return await self._async_wait_for_completion(response["id"], timeout)
        return response

    def extract(
        self,
        audio_file: Optional[str] = None,
        url: Optional[str] = None,
        wait_for_completion: bool = False,
        timeout: int = 600,
        num_speakers: Optional[int] = None,
        min_speakers: Optional[int] = None,
        max_speakers: Optional[int] = None,
        overlap_mode: Optional[OverlapMode] = None,
    ) -> Dict[str, Any]:
        """
        Split a recording into one audio file per speaker.

        Args:
            audio_file: Path to local audio file
            url: URL of audio file
            wait_for_completion: Wait for completion
            timeout: Max wait time in seconds
            num_speakers: Exact number of speakers, if you know it
                (auto-detected if not provided)
            min_speakers: Fewest speakers to expect; ignored when
                ``num_speakers`` is set
            max_speakers: Most speakers to expect; ignored when
                ``num_speakers`` is set
            overlap_mode: What to do where people talk at once: "separate"
                isolates each voice, "duplicate" leaves the overlap in every
                track it belongs to, "exclusive" keeps it only in the main
                speaker's track. Leave it unset for the server default.

        Returns:
            Job dict. When completed, ``job["result"]["speakers"]`` has one
            entry per speaker with its ``label`` and ``download_url``.
        """
        data = {}
        if url:
            data["url"] = url
        # Query parameters, like num_speakers on diarize: the API does not
        # read the speaker counts from the form body.
        options = {
            "num_speakers": num_speakers,
            "min_speakers": min_speakers,
            "max_speakers": max_speakers,
            "overlap_mode": overlap_mode,
        }
        params = {k: v for k, v in options.items() if v is not None} or None

        files = self._prepare_file_upload(audio_file, "file") if audio_file else None

        if self.async_mode:
            return self._async_extract(data, files, params, wait_for_completion, timeout)

        response = self.client.request(
            "POST", "/api/v1/speaker/extract", data=data, files=files, params=params
        )

        if wait_for_completion:
            return self._wait_for_completion(response["id"], timeout)
        return response

    async def _async_extract(
        self,
        data: Dict,
        files: Optional[Dict],
        params: Optional[Dict],
        wait_for_completion: bool,
        timeout: int,
    ) -> Dict[str, Any]:
        response = await self.client.request(
            "POST", "/api/v1/speaker/extract", data=data, files=files, params=params
        )
        if wait_for_completion:
            return await self._async_wait_for_completion(response["id"], timeout)
        return response

    def get_job(self, job_id: int) -> Dict[str, Any]:
        """Get speaker job details and status."""
        if self.async_mode:
            return self._async_get_job(job_id)
        return self.client.request("GET", f"/api/v1/speaker/jobs/{job_id}")

    async def _async_get_job(self, job_id: int) -> Dict[str, Any]:
        return await self.client.request("GET", f"/api/v1/speaker/jobs/{job_id}")

    def list_jobs(self, skip: int = 0, limit: int = 50) -> List[Dict[str, Any]]:
        """List speaker jobs."""
        if self.async_mode:
            return self._async_list_jobs(skip, limit)
        return self.client.request(
            "GET", "/api/v1/speaker/jobs", params={"skip": skip, "limit": limit}
        )

    async def _async_list_jobs(self, skip: int, limit: int) -> List[Dict[str, Any]]:
        return await self.client.request(
            "GET", "/api/v1/speaker/jobs", params={"skip": skip, "limit": limit}
        )

    def delete_job(self, job_id: int) -> Dict[str, str]:
        """Delete a speaker job."""
        if self.async_mode:
            return self._async_delete_job(job_id)
        return self.client.request("DELETE", f"/api/v1/speaker/jobs/{job_id}")

    async def _async_delete_job(self, job_id: int) -> Dict[str, str]:
        return await self.client.request("DELETE", f"/api/v1/speaker/jobs/{job_id}")

