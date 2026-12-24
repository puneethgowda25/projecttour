"""One place that creates the Gemini client (Vertex AI, authenticated by ADC: no API keys)."""

from google import genai

from app.config import Settings


def make_client(settings: Settings) -> genai.Client:
    return genai.Client(vertexai=True, project=settings.host_project, location=settings.location)
