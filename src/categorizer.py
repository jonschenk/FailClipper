import json
import logging
import subprocess
from typing import Optional
import requests
from .categories import COMPILATION_THEMES, THEME_KEYWORDS

logger = logging.getLogger(__name__)

OLLAMA_URL = "http://host.docker.internal:11434"  # Docker -> host Ollama
OLLAMA_MODEL = "llama3.2"  # Fast, good for categorization


class ClipCategorizer:
    """Uses Ollama to categorize clips into compilation themes."""

    def __init__(self, ollama_url: str = OLLAMA_URL, model: str = OLLAMA_MODEL):
        self.ollama_url = ollama_url
        self.model = model
        self.themes = COMPILATION_THEMES
        self.keywords = THEME_KEYWORDS

    def is_ollama_available(self) -> bool:
        """Check if Ollama is running."""
        try:
            response = requests.get(f"{self.ollama_url}/api/tags", timeout=5)
            return response.status_code == 200
        except Exception:
            return False

    def categorize_with_ollama(self, titles: list[dict]) -> dict[str, list[str]]:
        """
        Use Ollama to categorize clips by their titles.
        Returns {theme_id: [clip_ids]}
        """
        if not titles:
            return {}

        # Build prompt with available themes
        theme_list = "\n".join([f"- {k}: {v}" for k, v in self.themes.items()])

        titles_text = "\n".join([
            f"ID:{t['id']} | {t['title']}"
            for t in titles[:50]  # Batch limit
        ])

        prompt = f"""You are a video categorizer for fail compilations. Analyze these video titles and assign each to the BEST matching theme category.

AVAILABLE THEMES:
{theme_list}

VIDEO TITLES:
{titles_text}

Return ONLY a JSON object mapping theme_id to list of video IDs. Only include videos that clearly match a theme. Example format:
{{"instant_karma": ["abc123", "def456"], "cake_fail": ["ghi789"]}}

JSON response:"""

        try:
            response = requests.post(
                f"{self.ollama_url}/api/generate",
                json={
                    "model": self.model,
                    "prompt": prompt,
                    "stream": False,
                    "options": {"temperature": 0.1}
                },
                timeout=120
            )

            if response.status_code == 200:
                result = response.json().get("response", "")
                # Extract JSON from response
                try:
                    # Find JSON in response
                    start = result.find("{")
                    end = result.rfind("}") + 1
                    if start >= 0 and end > start:
                        return json.loads(result[start:end])
                except json.JSONDecodeError:
                    logger.warning("Failed to parse Ollama response as JSON")

        except Exception as e:
            logger.error(f"Ollama request failed: {e}")

        return {}

    def categorize_with_keywords(self, titles: list[dict]) -> dict[str, list[str]]:
        """
        Fallback: categorize using keyword matching.
        Returns {theme_id: [clip_ids]}
        """
        categories = {}

        for item in titles:
            title_lower = item["title"].lower()
            clip_id = item["id"]

            for theme_id, keywords in self.keywords.items():
                for keyword in keywords:
                    if keyword.lower() in title_lower:
                        if theme_id not in categories:
                            categories[theme_id] = []
                        if clip_id not in categories[theme_id]:
                            categories[theme_id].append(clip_id)
                        break

        return categories

    def categorize_clips(self, clips: list[dict], use_ollama: bool = True) -> dict[str, list[dict]]:
        """
        Categorize clips into themes.

        Args:
            clips: List of clip dicts with 'id', 'title', 'path', etc.
            use_ollama: Whether to use Ollama (falls back to keywords if unavailable)

        Returns:
            {theme_id: [clip_dicts]}
        """
        if not clips:
            return {}

        titles = [{"id": c["id"], "title": c["title"]} for c in clips]
        clip_lookup = {c["id"]: c for c in clips}

        # Try Ollama first
        categorized_ids = {}
        if use_ollama and self.is_ollama_available():
            logger.info(f"Using Ollama ({self.model}) for categorization...")
            categorized_ids = self.categorize_with_ollama(titles)

        # Fall back to keywords if Ollama failed or not available
        if not categorized_ids:
            logger.info("Using keyword matching for categorization...")
            categorized_ids = self.categorize_with_keywords(titles)

        # Convert IDs back to full clip dicts
        result = {}
        for theme_id, ids in categorized_ids.items():
            if theme_id in self.themes:  # Valid theme
                result[theme_id] = [clip_lookup[cid] for cid in ids if cid in clip_lookup]

        return result

    def get_theme_title(self, theme_id: str) -> str:
        """Get the display title for a theme."""
        return self.themes.get(theme_id, theme_id.replace("_", " ").title())

    def list_themes(self) -> list[tuple[str, str]]:
        """List all available themes."""
        return list(self.themes.items())
