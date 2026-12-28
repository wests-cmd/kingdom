import httpx
from typing import Any, Dict, List, Optional
from urllib.parse import quote, urlsplit


class KingdomSDK:

    def __init__(self, base_url: str = "http://localhost:8000", *, owner_token: str | None = None):
        self.base_url = base_url.rstrip('/')
        parts = urlsplit(self.base_url)
        if parts.scheme not in {"http", "https"} or not parts.hostname or parts.username or parts.password or parts.query or parts.fragment:
            raise ValueError("Use a plain Kingdom HTTP or HTTPS server address")
        if owner_token and not (parts.scheme == "https" or (parts.scheme == "http" and parts.hostname in {"localhost", "127.0.0.1", "::1"})):
            raise ValueError("Owner authentication requires HTTPS or loopback HTTP")
        headers = {"X-Kingdom-Request": "1"}
        if owner_token:
            headers["Authorization"] = "Bearer " + owner_token
        self.client = httpx.Client(base_url=self.base_url, timeout=10.0, headers=headers, follow_redirects=False)

    def __enter__(self) -> "KingdomSDK":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def close(self):
        self.client.close()

    def preview_skillmap(self, filename: str, content: str):
        response = self.client.post("/skillmaps/preview", json={"filename": filename, "content": content})
        response.raise_for_status()
        return response.json()

    def confirm_skillmap(self, preview_id: str, checksum: str):
        response = self.client.post("/skillmaps/confirm", json={"preview_id": preview_id, "checksum": checksum})
        response.raise_for_status()
        return response.json()

    def export_skillmap(self, map_id: str):
        response = self.client.get(f"/skillmaps/{quote(map_id, safe='')}/export")
        response.raise_for_status()
        return response.json()

    def test_skillmap(self, map_id: str):
        response = self.client.post(f"/skillmaps/{quote(map_id, safe='')}/test")
        response.raise_for_status()
        return response.json()

    def get_status(self) -> Dict[str, Any]:
        res = self.client.get("/status")
        res.raise_for_status()
        return res.json()

    def submit_task(self, prompt: str, metadata: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        payload = {"prompt": prompt, "metadata": metadata or {}}
        res = self.client.post("/tasks", json=payload)
        res.raise_for_status()
        return res.json()

    def get_task(self, task_id: str) -> Dict[str, Any]:
        res = self.client.get(f"/tasks/{quote(task_id, safe='')}")
        res.raise_for_status()
        return res.json()

    def list_skills(self) -> List[Dict[str, Any]]:
        res = self.client.get("/skills")
        res.raise_for_status()
        return res.json()

    def check_skill_readiness(self, skill_id: str) -> Dict[str, Any]:
        res = self.client.get(f"/skills/{quote(skill_id, safe='')}/readiness")
        res.raise_for_status()
        return res.json()

    def record_memory(self, content: str, metadata: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        payload = {"content": content, "metadata": metadata or {}}
        res = self.client.post("/memory", json=payload)
        res.raise_for_status()
        return res.json()

    def get_learning_activity(self) -> Dict[str, Any]:
        res = self.client.get("/learning/activity")
        res.raise_for_status()
        return res.json()
