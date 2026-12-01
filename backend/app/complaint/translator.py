import os
import requests

TRANSLATION_API_URL = os.getenv(
    "TRANSLATION_API_URL",
    "https://script.google.com/macros/s/AKfycbzrSmTvwwDnr1Z0bmFRCb6T20Rfoci-Am-LqTylb1OpAByp1ZyBnuF2zZmQBqLF2ztgJA/exec"
)

def translate_to_english(text: str) -> str:
    if not text or not text.strip():
        raise ValueError("Complaint text cannot be empty")

    response = requests.post(
        TRANSLATION_API_URL,
        json={"text": text},
        timeout=30
    )
    response.raise_for_status()

    data = response.json()

    if "error" in data:
        raise RuntimeError(f"Translation failed: {data['error']}")

    translated = data.get("translatedText", "").strip()

    if not translated:
        raise RuntimeError("Translation API returned empty text")

    return translated
