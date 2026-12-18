"""
Base Service Class
"""

import time
from typing import Any, Dict, Optional, Tuple, BinaryIO

from .._http import is_transient, poll_delay


class BaseService:
    """Base class for all services"""

    def __init__(self, client: Any, async_mode: bool = False):
        self.client = client
        self.async_mode = async_mode

    def _prepare_file_upload(
        self, file_path: str, field_name: str = "file"
    ) -> Dict[str, Tuple[str, BinaryIO, str]]:
        """Prepare file for upload."""
        import mimetypes

        mime_type, _ = mimetypes.guess_type(file_path)
        mime_type = mime_type or "application/octet-stream"

        file_handle = open(file_path, "rb")
        filename = file_path.split("/")[-1]

        return {field_name: (filename, file_handle, mime_type)}

    def _wait_for_completion(
        self, job_id: int, timeout: int = 900, poll_interval: int = 5
    ) -> Dict[str, Any]:
        """Poll this service's ``get_job`` until the job finishes.

        It used to poll ``/api/v1/jobs/{id}``, which the API does not serve
        (PLAT-4692). A network blip or 502/503/504 on one poll is retried.
        """
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                response = self.get_job(job_id)  # type: ignore[attr-defined]
            except Exception as exc:
                if not is_transient(exc):
                    raise
                time.sleep(poll_interval)
                continue

            status = response.get("status", "").upper()
            if status == "COMPLETED":
                return response
            elif status in ["FAILED", "ERROR"]:
                # Speaker jobs carry the reason in ``error``, the others in ``error_message``.
                reason = response.get("error_message") or response.get("error") or "Unknown error"
                raise Exception(f"Job failed: {reason}")

            time.sleep(poll_delay(response, poll_interval))

        raise TimeoutError(f"Job {job_id} did not complete within {timeout} seconds")

    async def _async_wait_for_completion(
        self, job_id: int, timeout: int = 900, poll_interval: int = 5
    ) -> Dict[str, Any]:
        """Async :meth:`_wait_for_completion`."""
        import asyncio

        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                response = await self.get_job(job_id)  # type: ignore[attr-defined]
            except Exception as exc:
                if not is_transient(exc):
                    raise
                await asyncio.sleep(poll_interval)
                continue

            status = response.get("status", "").upper()
            if status == "COMPLETED":
                return response
            elif status in ["FAILED", "ERROR"]:
                # Speaker jobs carry the reason in ``error``, the others in ``error_message``.
                reason = response.get("error_message") or response.get("error") or "Unknown error"
                raise Exception(f"Job failed: {reason}")

            await asyncio.sleep(poll_delay(response, poll_interval))

        raise TimeoutError(f"Job {job_id} did not complete within {timeout} seconds")
