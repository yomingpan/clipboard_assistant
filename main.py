from __future__ import annotations
import sys
import threading
import yaml

from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QObject, Signal

from clipboard import ClipboardManager
from api import OpenAIClient
from ui import AssistantDialog

class HotkeyBridge(QObject):
    triggered = Signal()

class AppController(QObject):
    def __init__(self, config: dict) -> None:
        super().__init__()
        self.config = config
        self.clipboard = ClipboardManager()
        self.api_client = OpenAIClient(config.get("openai_api", {}))
        self.prompts = config.get("prompt_templates", {})
        self.dialog = None

    def show_dialog(self):
        # 若已有對話框，則刷新內容並 show/raise
        if self.dialog is not None:
            if hasattr(self.dialog, 'refresh_clipboard_content'):
                self.dialog.refresh_clipboard_content()
            if self.dialog.isVisible():
                self.dialog.raise_()
                self.dialog.activateWindow()
            else:
                self.dialog.show()
                self.dialog.raise_()
                self.dialog.activateWindow()
            return
        # fetch clipboard text and pretty print JSON if looks like JSON
        text = self.clipboard.get_text()
        if self.clipboard.looks_like_json(text):
            text = self.clipboard.pretty_json(text)

        dlg = AssistantDialog(
            original_text=text,
            prompts=self.prompts,
            api_client=self.api_client,
            clipboard_mgr=self.clipboard,
            hotkey=self.config.get("hotkey", "Ctrl+Shift+V"),
        )
        self.dialog = dlg

        # 當 dialog 完全關閉時，將 self.dialog 設為 None
        def on_dialog_closed():
            self.dialog = None
        dlg.finished.connect(on_dialog_closed)

        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

def start_hotkey_listener(bridge: HotkeyBridge, hotkey: str):
    """Run keyboard hotkey listener in a background thread."""
    import keyboard
    keyboard.add_hotkey(hotkey, lambda: bridge.triggered.emit())
    # Keep this thread alive
    keyboard.wait()

def main():
    # load config
    with open("config.yaml", "r", encoding="utf-8") as f:
        config = yaml.safe_load(f)

    app = QApplication(sys.argv)
    # Keep running when windows are hidden/closed (for system tray behavior)
    app.setQuitOnLastWindowClosed(False)

    controller = AppController(config)
    bridge = HotkeyBridge()
    bridge.triggered.connect(controller.show_dialog)

    # start keyboard listener in a daemon thread
    t = threading.Thread(target=start_hotkey_listener, args=(bridge, config.get("hotkey", "ctrl+shift+v")), daemon=True)
    t.start()

    # Enter Qt loop
    sys.exit(app.exec())

if __name__ == "__main__":
    main()
