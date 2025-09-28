from __future__ import annotations
import sys
import threading
import time

import yaml

from PySide6.QtWidgets import QApplication, QSystemTrayIcon
from PySide6.QtGui import QIcon
from PySide6.QtCore import QObject, Signal

from .clipboard import ClipboardManager
from .api import OpenAIClient
from .ui import AssistantDialog
from .paths import config_path, resource_path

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
        # Lightweight tray for background notifications
        try:
            self.tray = QSystemTrayIcon(QIcon(str(resource_path("icon.png"))))
            self.tray.setToolTip("Clipboard Assistant")
            self.tray.show()
        except Exception:
            self.tray = None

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

        # Keep controller's api client in sync if user applies new settings in the UI
        try:
            dlg.api_client_changed.connect(self._on_api_client_changed)
        except Exception:
            pass

        # 當 dialog 完全關閉時，將 self.dialog 設為 None
        def on_dialog_closed():
            try:
                # carry over latest API client settings from the dialog
                if hasattr(dlg, 'api_client') and dlg.api_client is not None:
                    self.api_client = dlg.api_client
            finally:
                self.dialog = None
        dlg.finished.connect(on_dialog_closed)

        dlg.show()
        dlg.raise_()
        dlg.activateWindow()

    # --- Background processing (hotkey → copy selection → process → clipboard + notify) ---
    def trigger_background_process(self):
        try:
            import keyboard  # ensure available in this thread
        except Exception:
            keyboard = None  # type: ignore

        # Optionally send Ctrl+C to capture current selection
        if bool(self.config.get("background_auto_copy", True)) and keyboard:
            try:
                keyboard.send("ctrl+c")
                time.sleep(max(0.03, float(self.config.get("copy_delay_ms", 60)) / 1000.0))
            except Exception:
                pass

        src = self.clipboard.get_text()
        if not src:
            self._notify("沒有可處理的文字")
            return

        threading.Thread(target=self._process_and_update_clipboard, args=(src,), daemon=True).start()

    def _process_and_update_clipboard(self, text: str):
        try:
            prompt = self._build_background_prompt(text)
            client = self._active_api_client()
            result = client.generate(prompt)
            # Update clipboard
            self.clipboard.set_text(result)
            # Notify
            if bool(self.config.get("notify_on_complete", True)):
                self._notify("已完成，結果已在剪貼簿")
        except Exception as e:
            self._notify(f"處理失敗: {e}")

    def _background_prompt_template(self) -> str:
        # resolve from config: either a literal template or a key to prompt_templates
        cfg_val = self.config.get("background_prompt")
        if isinstance(cfg_val, str) and "{content}" in cfg_val:
            return cfg_val
        if isinstance(cfg_val, str) and cfg_val in self.prompts:
            tpl = self.prompts.get(cfg_val)
            if isinstance(tpl, str) and tpl:
                return tpl
        # default sensible action: rewrite/clean up text
        return "請改寫以下內容，使其更清晰易讀並保留重點：\n\n{content}"

    def _build_background_prompt(self, content: str) -> str:
        """Build a prompt for background processing, respecting UI language and mode if available."""
        # If dialog is open, use its current selections
        dlg = self.dialog
        if dlg is not None:
            try:
                # Determine language from UI
                lang = getattr(getattr(dlg, 'lang_combo', None), 'currentText', lambda: '')()
                if isinstance(lang, str) and ('English' in lang):
                    lang_prefix = "Please answer in English: "
                else:
                    lang_prefix = "請用繁體中文回答："

                # Determine mode/template from selected radio or custom
                name = None
                if hasattr(dlg, 'current_prompt_name'):
                    name = dlg.current_prompt_name()
                prompt_body = None
                if hasattr(dlg, 'build_prompt') and name is not None:
                    prompt_body = dlg.build_prompt(name, content)
                if not prompt_body:
                    # Fallback to background template
                    tpl = self._background_prompt_template()
                    prompt_body = tpl.format(content=content)
                return f"{lang_prefix}\n{prompt_body}"
            except Exception:
                pass

        # No dialog: use config-driven language and template
        lang_cfg = str(self.config.get('background_language', 'zh-TW')).lower()
        lang_prefix = "Please answer in English: " if lang_cfg.startswith('en') else "請用繁體中文回答："
        tpl = self._background_prompt_template()
        return f"{lang_prefix}\n{tpl.format(content=content)}"

    def _notify(self, message: str):
        if self.tray:
            try:
                self.tray.showMessage("Clipboard Assistant", message, QSystemTrayIcon.Information, 2500)
                return
            except Exception:
                pass
        # Fallback: print to stdout if tray not available
        print(f"[Notify] {message}")

    # --- Sync helpers ---
    def _on_api_client_changed(self, client):
        try:
            # replace controller-level client so background hotkey uses updated settings
            self.api_client = client
        except Exception:
            pass

    def _active_api_client(self) -> OpenAIClient:
        # Prefer the dialog's current client if dialog is open
        client = None
        try:
            if self.dialog is not None and getattr(self.dialog, 'api_client', None) is not None:
                client = self.dialog.api_client
        except Exception:
            client = None
        if client is None:
            client = self.api_client

        # If the client appears unusable (e.g., provider requires API key but none set),
        # fall back to a dummy provider to avoid runtime errors on background hotkey.
        if not self._is_client_usable(client):
            try:
                model = getattr(client, 'model', 'gpt-4o-mini')
            except Exception:
                model = 'gpt-4o-mini'
            fallback = OpenAIClient({
                'provider': 'dummy',
                'model': model,
            })
            self._notify("未設定 API 金鑰，已改用 Dummy 模式處理。")
            return fallback
        return client

    def _is_client_usable(self, client: OpenAIClient) -> bool:
        try:
            provider = (getattr(client, 'provider', '') or '').lower()
            # Providers that typically require a key
            needs_key = provider in { 'openai', 'openai_compatible', 'groq', 'together' }
            if not needs_key:
                return True
            # Attempt to resolve effective key (client has helper)
            key = ''
            try:
                key = client._resolve_api_key()  # type: ignore[attr-defined]
            except Exception:
                key = getattr(client, 'api_key', '') or ''
            return bool(key)
        except Exception:
            return False

def start_hotkey_listener(bridge: HotkeyBridge, hotkey: str):
    """Run keyboard hotkey listener in a background thread."""
    import keyboard
    keyboard.add_hotkey(hotkey, lambda: bridge.triggered.emit())
    # Keep this thread alive
    keyboard.wait()

def start_background_hotkey(controller: AppController, hotkey: str):
    """Global hotkey that runs background processing without showing UI."""
    import keyboard
    keyboard.add_hotkey(hotkey, controller.trigger_background_process)
    keyboard.wait()

def main():
    # load config
    with open(config_path(), "r", encoding="utf-8") as f:
        config = yaml.safe_load(f)

    app = QApplication(sys.argv)
    # Keep running when windows are hidden/closed (for system tray behavior)
    app.setQuitOnLastWindowClosed(False)

    controller = AppController(config)
    bridge = HotkeyBridge()
    bridge.triggered.connect(controller.show_dialog)

    # start UI hotkey listener
    t1 = threading.Thread(target=start_hotkey_listener, args=(bridge, config.get("hotkey", "ctrl+shift+v")), daemon=True)
    t1.start()

    # start background processing hotkey listener
    bg_hotkey = config.get("background_hotkey", "ctrl+alt+x")
    t2 = threading.Thread(target=start_background_hotkey, args=(controller, bg_hotkey), daemon=True)
    t2.start()

    # Enter Qt loop
    sys.exit(app.exec())

if __name__ == "__main__":
    main()
