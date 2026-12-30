"""Which projects can the agent read? Fills the project dropdown.

Resource Manager's projects:search returns the projects the caller has
resourcemanager.projects.get on, so a newly granted project appears without a redeploy.
This only finds project ids. Everything about a project still comes from Cloud Asset
Inventory, and the web app still applies the organization rule to every id returned here.
"""

import google.auth
from google.auth.transport.requests import AuthorizedSession

SEARCH_URL = "https://cloudresourcemanager.googleapis.com/v3/projects:search"
MAX_PROJECTS = 200      # each one costs an organization lookup, so keep the list bounded


def readable_projects(session=None) -> list[str]:
    """Ids of the active projects visible to this identity (read-only GET, paginated)."""
    if session is None:
        credentials, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
        session = AuthorizedSession(credentials)
    ids: list[str] = []
    params = {"pageSize": 100}
    while True:
        response = session.get(SEARCH_URL, params=params, timeout=20)
        response.raise_for_status()
        data = response.json()
        ids += [p["projectId"] for p in data.get("projects", []) if p.get("state", "ACTIVE") == "ACTIVE"]
        if len(ids) >= MAX_PROJECTS or not data.get("nextPageToken"):
            return sorted(ids)[:MAX_PROJECTS]
        params = {**params, "pageToken": data["nextPageToken"]}
