"""Project discovery: paging and filtering, with a fake HTTP session."""

from types import SimpleNamespace as NS

from app.projects import readable_projects


class FakeSession:
    def __init__(self, pages):
        self.pages, self.calls = list(pages), []

    def get(self, url, params, timeout):
        self.calls.append(params)
        page = self.pages.pop(0)
        return NS(raise_for_status=lambda: None, json=lambda: page)


def test_reads_every_page_and_skips_deleted_projects():
    session = FakeSession([
        {"projects": [{"projectId": "zeta-proj", "state": "ACTIVE"}], "nextPageToken": "t"},
        {"projects": [{"projectId": "alpha-proj", "state": "ACTIVE"},
                      {"projectId": "gone-proj", "state": "DELETE_REQUESTED"}]},
    ])
    assert readable_projects(session) == ["alpha-proj", "zeta-proj"]
    assert session.calls[1]["pageToken"] == "t"


def test_nothing_visible():
    assert readable_projects(FakeSession([{}])) == []
