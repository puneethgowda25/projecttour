"""Phase 1 setup check.

Verifies, one by one, that everything ProjectTour depends on is reachable:
credentials (ADC), Cloud Asset Inventory, and Gemini.

Every call here is read-only. Run from the projecttour folder:
    .venv/bin/python scripts/check_setup.py
"""

import itertools
import os
import sys

from dotenv import load_dotenv

load_dotenv()  # read settings from .env into environment variables

HOST_PROJECT = os.getenv("GOOGLE_CLOUD_PROJECT")
TARGET_PROJECT = os.getenv("TARGET_PROJECT_ID", HOST_PROJECT)
LOCATION = os.getenv("GOOGLE_CLOUD_LOCATION", "global")
MODEL = os.getenv("GEMINI_MODEL", "gemini-3.8-flash")


def check_credentials() -> str:
    """ADC: can our Python code find a logged-in identity?"""
    import google.auth

    _, default_project = google.auth.default()
    return f"credentials found (ADC default project: {default_project})"


def check_asset_inventory() -> str:
    """Cloud Asset Inventory: can we list resources in the target project?"""
    from google.cloud import asset_v1

    client = asset_v1.AssetServiceClient()
    pager = client.search_all_resources(
        request={"scope": f"projects/{TARGET_PROJECT}", "page_size": 5}
    )
    # islice stops after 5 items so we don't page through the whole project.
    sample = [r.asset_type for r in itertools.islice(pager, 5)]
    return f"reachable, sample resource types: {sample or 'none found'}"


def check_gemini() -> str:
    """Gemini on Vertex AI: can we get a reply from the model?"""
    from google import genai

    client = genai.Client(vertexai=True, project=HOST_PROJECT, location=LOCATION)
    response = client.models.generate_content(
        model=MODEL, contents="Reply with exactly: ProjectTour ready"
    )
    return f"model {MODEL} replied: {response.text.strip()!r}"


CHECKS = [
    ("Credentials (ADC)", check_credentials),
    ("Cloud Asset Inventory", check_asset_inventory),
    ("Gemini (Vertex AI)", check_gemini),
]


def main() -> int:
    if not HOST_PROJECT:
        print("GOOGLE_CLOUD_PROJECT is not set. Copy .env.example to .env first.")
        return 1

    print(f"Host project:   {HOST_PROJECT}")
    print(f"Target project: {TARGET_PROJECT}\n")

    failures = 0
    for name, check in CHECKS:
        try:
            print(f"PASS  {name}: {check()}")
        except Exception as exc:  # report every failure, keep checking the rest
            failures += 1
            print(f"FAIL  {name}: {type(exc).__name__}: {str(exc).splitlines()[0]}")

    print(f"\n{len(CHECKS) - failures}/{len(CHECKS)} checks passed.")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
