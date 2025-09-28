import json
import pyperclip

class ClipboardManager:
    """Simple clipboard text IO and JSON pretty-print helper."""
    def get_text(self) -> str:
        try:
            text = pyperclip.paste()
            return text if text is not None else ""
        except Exception:
            return ""

    def set_text(self, text: str) -> None:
        try:
            pyperclip.copy(text)
        except Exception:
            pass

    def looks_like_json(self, text: str) -> bool:
        if not text:
            return False
        s = text.strip()
        return s.startswith("{") or s.startswith("[")

    def pretty_json(self, text: str) -> str:
        try:
            obj = json.loads(text)
            return json.dumps(obj, indent=4, ensure_ascii=False)
        except Exception:
            return text
