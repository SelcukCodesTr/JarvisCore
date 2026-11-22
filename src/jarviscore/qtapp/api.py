"""Qt tarafı için minimal REST istemcisi.

urllib tabanlı; çağrılar QThread worker'larından yapılır — GUI
tarafında asla bloklanmaz. JSON dışı yanıtları zarifçe karşılar.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:8765"


class ApiError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = status
        self.detail = detail


def _request(method: str, path: str, payload=None, timeout: float = 30.0):
    url = path if path.startswith("http") else f"{BASE}{path}"
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers,
                                 method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode("utf-8")
            return json.loads(raw) if raw.strip() else {}
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read().decode("utf-8")).get(
                "detail", str(e))
        except Exception:
            detail = str(e)
        raise ApiError(e.code, detail) from e


def get(path: str, timeout: float = 15.0):
    return _request("GET", path, timeout=timeout)


def post(path: str, payload=None, timeout: float = 30.0):
    return _request("POST", path, payload, timeout=timeout)


def delete(path: str, timeout: float = 15.0):
    return _request("DELETE", path, timeout=timeout)


def put(path: str, payload=None, timeout: float = 15.0):
    return _request("PUT", path, payload, timeout=timeout)
