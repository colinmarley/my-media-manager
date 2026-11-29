"""The name-check scan route: the folder comes from the settings unless one is given."""
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from api import library_compliance as api
from services import storage_paths


class FakeService:
    def __init__(self):
        self.calls = []

    async def start_scan(self, library_path, triggered_by=None, media_type="movie"):
        self.calls.append((library_path, media_type))
        return "scan-1"


def request_with(service):
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(library_compliance_service=service)))


@pytest.mark.parametrize("media_type, folder_type", [
    ("movie", "movie"), ("series", "episode"), ("documentary", "documentary"), ("live_performance", "live_performance"),
])
async def test_scan_uses_the_configured_library_folder_of_the_media_type(media_type, folder_type):
    service = FakeService()
    body = api.StartComplianceScanRequest(mediaType=media_type)
    response = await api.start_scan(body, request_with(service))
    expected = storage_paths.category_root(folder_type)
    assert expected and service.calls == [(expected, media_type)]
    assert response.data == {"scanId": "scan-1", "libraryPath": expected, "status": "started"}


async def test_scan_keeps_a_folder_that_is_given():
    service = FakeService()
    await api.start_scan(api.StartComplianceScanRequest(libraryPath=" /somewhere/else ", mediaType="movie"), request_with(service))
    assert service.calls == [("/somewhere/else", "movie")]


async def test_scan_refuses_a_media_type_without_a_library_folder():
    service = FakeService()
    with pytest.raises(HTTPException) as raised:
        await api.start_scan(api.StartComplianceScanRequest(mediaType="podcast"), request_with(service))
    assert raised.value.status_code == 400 and service.calls == []
