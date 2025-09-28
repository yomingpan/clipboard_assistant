from __future__ import annotations
from typing import Dict, Optional
from PySide6.QtCore import Qt, QEvent, QSettings, QTimer
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QTextEdit, QLineEdit,
    QPushButton, QButtonGroup, QRadioButton, QWidget, QMessageBox, QCheckBox,
    QSystemTrayIcon, QMenu, QComboBox
)
from PySide6.QtGui import QFont, QIcon, QAction, QShortcut, QKeySequence
from PySide6.QtWidgets import QApplication

from .paths import config_path, resource_path

class AssistantDialog(QDialog):
    def __init__(self,
                 original_text: str,
                 prompts: Dict[str, str],
                 api_client,
                 clipboard_mgr,
                 hotkey: str = "Ctrl+Shift+V",
                 parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Clipboard Assistant (熱鍵：{hotkey})")
        # Use packaged resource helper so the app is portable across dev/bundle runs
        icon_path = resource_path("icon.png")
        self.setWindowIcon(QIcon(str(icon_path)))

        self.prompts = prompts
        self.api_client = api_client
        self.clipboard_mgr = clipboard_mgr
        self.original_text = original_text
        self.hotkey = hotkey

        self.current_profile_name: Optional[str] = None
        self.profile_definitions: Dict[str, dict] = {}
        self.latest_input: str = (original_text or '').strip()
        self.last_generation_elapsed: float = 0.0
        self.last_token_estimate: int = 0

        # 視窗維持最上層
        self.stay_on_top = True

        self._build_ui()
        self.update_status('Ready')

        # 啟動時自動隱藏主視窗，只顯示系統托盤
        self.hide()

        # 安裝事件過濾器，讓快捷鍵功能生效
        self.installEventFilter(self)

        # --- 新增：系統托盤（只建立一次）---
        if not hasattr(self, '_tray_icon_created'):
            self.tray_icon = QSystemTrayIcon(self)
            self.tray_icon.setIcon(QIcon(str(icon_path)))
            self.tray_icon.setToolTip("Clipboard Assistant")
            tray_menu = QMenu(self)
            show_action = QAction("顯示主視窗", self)
            quit_action = QAction("退出程式", self)
            tray_menu.addAction(show_action)
            tray_menu.addAction(quit_action)
            self.tray_icon.setContextMenu(tray_menu)
            # Add Settings action into tray menu (before Quit) if possible
            try:
                settings_action = QAction("Settings", self)
                tray_menu.insertAction(quit_action, settings_action)
                settings_action.triggered.connect(self.open_settings)
            except Exception:
                pass
            show_action.triggered.connect(self.show_and_raise)
            quit_action.triggered.connect(self.quit_app)
            self.tray_icon.activated.connect(self.on_tray_activated)
            self.tray_icon.show()
            self._tray_icon_created = True

        # 載入偏好設定（語言/範本/模型/視窗幾何）
        try:
            self._settings = QSettings("ClipboardAssistant", "App")
            self._restore_prefs()
        except Exception:
            self._settings = None



    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)

        # 語言選擇
        lang_row = QHBoxLayout()
        lang_row.addWidget(QLabel("輸出語言："))
        self.lang_combo = QComboBox(self)
        self.lang_combo.addItem("自動")
        self.lang_combo.addItem("繁體中文")
        self.lang_combo.addItem("English")
        self.lang_combo.setCurrentIndex(0)
        self.lang_combo.currentTextChanged.connect(self.on_language_changed)
        lang_row.addWidget(self.lang_combo)
        lang_row.addStretch(1)
        layout.addLayout(lang_row)

        # 設定檔與模型於同一列
        profiles_models_row = QHBoxLayout()
        profiles_models_row.addWidget(QLabel("設定檔"))
        self.profile_combo = QComboBox(self)
        self.profile_combo.setEditable(False)
        self.profile_combo.currentIndexChanged.connect(self.on_profile_selected)
        profiles_models_row.addWidget(self.profile_combo)

        profiles_models_row.addSpacing(12)
        profiles_models_row.addWidget(QLabel("模型"))
        self.model_combo_main = QComboBox(self)
        self.model_combo_main.setEditable(True)
        current_model = getattr(self.api_client, 'model', '') or 'gpt-4o-mini'
        if current_model:
            self.model_combo_main.addItem(current_model)
            self.model_combo_main.setCurrentText(current_model)
        self.model_combo_main.currentTextChanged.connect(self.on_model_changed)
        profiles_models_row.addWidget(self.model_combo_main)
        profiles_models_row.addStretch(1)
        layout.addLayout(profiles_models_row)

        try:
            self.on_profiles_refresh()
        except Exception:
            pass

        layout.addWidget(QLabel("選擇一個動作，或切換『自訂』來輸入 Prompt："))

        # Prompt 選項
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        btn_row = QHBoxLayout()
        self.radio_buttons = []
        for name in self.prompts.keys():
            rb = QRadioButton(name, self)
            self.group.addButton(rb)
            btn_row.addWidget(rb)
            self.radio_buttons.append(rb)
            try:
                tpl = self.prompts.get(name, "{content}")
                if isinstance(tpl, str):
                    preview = tpl.strip().replace("\n", " ")
                    if len(preview) > 120:
                        preview = preview[:120] + " …"
                    rb.setToolTip(preview)
            except Exception:
                pass
        layout.addLayout(btn_row)

        if self.group.buttons():
            self.group.buttons()[0].setChecked(True)

        self.custom_edit = QLineEdit(self)
        self.custom_edit.setPlaceholderText("輸入自訂 Prompt（選擇『自訂』時才會使用）")
        layout.addWidget(self.custom_edit)

        # 結果視圖
        layout.addWidget(QLabel("結果："))
        font = QFont()
        font.setFamily("Consolas")
        font.setStyleHint(QFont.Monospace)
        self.output_view = QTextEdit(self)
        self.output_view.setReadOnly(True)
        self.output_view.setMinimumHeight(220)
        self.output_view.setFont(font)
        layout.addWidget(self.output_view)

        # 控制列
        controls_row = QHBoxLayout()
        self.btn_generate = QPushButton("產生結果", self)
        self.btn_generate.setDefault(True)
        self.btn_generate.setStyleSheet("QPushButton { background-color: #0078d4; color: white; font-weight: bold; } QPushButton:pressed { background-color: #005fa3; }")
        controls_row.addWidget(self.btn_generate)

        self.btn_load_clipboard = QPushButton("讀取剪貼簿", self)
        self.btn_load_clipboard.clicked.connect(self.on_reload_clipboard)
        controls_row.addWidget(self.btn_load_clipboard)

        controls_row.addStretch(1)
        self.btn_settings = QPushButton("Settings", self)
        controls_row.addWidget(self.btn_settings)
        self.btn_close = QPushButton("縮小", self)
        controls_row.addWidget(self.btn_close)
        layout.addLayout(controls_row)

        # 狀態面板
        self.status_label = QLabel('', self)
        self.status_label.setStyleSheet("color: #666; font-size: 11px; margin-top: 6px;")
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)

        try:
            hints = QLabel("Ctrl+Enter 產生 • Esc 最小化 • Ctrl+L 自訂 • Ctrl+Shift+R 讀取剪貼簿 • Ctrl+U 語言 • Ctrl+, 設定", self)
            hints.setStyleSheet("color:#888; font-size:11px; margin-top:4px;")
            layout.addWidget(hints)
            self.hints_label = hints
        except Exception:
            pass

        self.btn_generate.clicked.connect(self.on_generate)
        self.btn_settings.clicked.connect(self.open_settings)
        self.btn_close.clicked.connect(self.accept)

        self.shortcut_reload_clipboard = QShortcut(QKeySequence("Ctrl+Shift+R"), self)
        self.shortcut_reload_clipboard.activated.connect(self.on_reload_clipboard)
        self.shortcut_settings = QShortcut(QKeySequence("Ctrl+,"), self)
        self.shortcut_settings.activated.connect(self.open_settings)
        self.shortcut_language = QShortcut(QKeySequence("Ctrl+U"), self)
        self.shortcut_language.activated.connect(self._cycle_language)

    def update_status(self, detail: str, *, elapsed: float | None = None, tokens: int | None = None) -> None:
        try:
            lang = self.lang_combo.currentText()
        except Exception:
            lang = 'zh-TW'
        profile = self.current_profile_name or 'n/a'
        try:
            model_text = (self.model_combo_main.currentText() or '').strip()
        except Exception:
            model_text = getattr(self.api_client, 'model', 'unknown-model') or 'unknown-model'
        try:
            provider = (getattr(self.api_client, 'provider', '') or '').strip() or 'unknown'
        except Exception:
            provider = 'unknown'
        summary = f"語言：{lang} | 提供者：{provider} | 設定檔：{profile} | 模型：{model_text or 'unknown-model'}"
        detail_line = f"狀態：{detail}"
        metrics = []
        if elapsed is not None:
            metrics.append(f"用時 {elapsed:.2f}s")
        if tokens is not None:
            metrics.append(f"Tokens ~{tokens}")
        if metrics:
            detail_line = f"{detail_line} · {' · '.join(metrics)}"
        if hasattr(self, 'status_label') and self.status_label is not None:
            self.status_label.setText(f"{summary}\n{detail_line}")

    def _cycle_language(self) -> None:
        try:
            count = self.lang_combo.count()
        except Exception:
            return
        if not count:
            return
        next_index = (self.lang_combo.currentIndex() + 1) % count
        self.lang_combo.setCurrentIndex(next_index)

    def on_language_changed(self, text: str) -> None:
        self.update_status(f"Language switched to {text}")

    def on_profile_selected(self, index: int) -> None:
        if index < 0 or not hasattr(self, 'profile_combo'):
            return
        name = self.profile_combo.itemText(index).strip()
        if not name or name.startswith('（'):
            return
        if name == self.current_profile_name:
            self.update_status(f"設定檔維持 {name}")
            return
        self.on_profiles_apply(name)


    def on_reload_clipboard(self, quiet: bool = False) -> None:
        text = ''
        if hasattr(self.clipboard_mgr, 'get_text'):
            try:
                text = self.clipboard_mgr.get_text() or ''
            except Exception:
                text = ''
        self.latest_input = text
        trimmed = text.strip()
        if not trimmed:
            self.update_status("剪貼簿為空白，請再次嘗試")
            if not quiet:
                QMessageBox.information(self, "剪貼簿", "目前剪貼簿沒有可用的文字。")
            return
        preview_line = trimmed.splitlines()[0]
        if len(preview_line) > 60:
            preview_line = preview_line[:60] + '…'
        self.update_status(f"已讀取剪貼簿（{len(trimmed)} 字元）｜{preview_line}")

    def minimize_to_tray(self):
        self.hide()
        if hasattr(self, 'tray_icon'):
            self.tray_icon.showMessage(
                "Clipboard Assistant",
                "程式已縮小到系統托盤，點擊圖示可重新開啟。",
                QSystemTrayIcon.Information,
                2000
            )

    def changeEvent(self, event):
        from PySide6.QtCore import QEvent
        if event.type() == QEvent.WindowStateChange:
            if self.isMinimized():
                self.minimize_to_tray()
                event.ignore()
                return
        super().changeEvent(event)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.KeyPress:
            key = event.key()
            modifiers = event.modifiers()
            # Ctrl+Enter 產生
            if (key in (Qt.Key_Return, Qt.Key_Enter)) and (modifiers & Qt.ControlModifier):
                self.on_generate()
                return True
            # Esc 縮小到托盤（只 hide，不重建 dialog）
            if key == Qt.Key_Escape:
                self.hide()
                if hasattr(self, 'tray_icon'):
                    self.tray_icon.showMessage(
                        "Clipboard Assistant",
                        "程式已縮小到系統托盤，點擊圖示可重新開啟。",
                        QSystemTrayIcon.Information,
                        2000
                    )
                return True
            # Ctrl+L 選自訂並聚焦自訂 Prompt
            if (key == Qt.Key_L) and (modifiers & Qt.ControlModifier):
                for rb in self.radio_buttons:
                    if rb.text() == "自訂":
                        rb.setChecked(True)
                        break
                self.custom_edit.setFocus()
                self.custom_edit.selectAll()
                return True
            if (key == Qt.Key_U) and (modifiers & Qt.ControlModifier):
                self._cycle_language()
                return True
            # Ctrl+Shift+R 手動讀取剪貼簿
            if key == Qt.Key_R and (modifiers & Qt.ControlModifier) and (modifiers & Qt.ShiftModifier):
                self.on_reload_clipboard()
                return True
        # 離開畫面時根據選項設定最上層
        if event.type() == QEvent.Leave:
            if self.isVisible():
                self.setWindowFlag(Qt.WindowStaysOnTopHint, self.stay_on_top)
                self.show()
        return super().eventFilter(obj, event)

    def show_and_raise(self):
        # 顯示視窗並提醒使用者可透過快捷鍵讀取剪貼簿
        if not (self.latest_input or '').strip():
            self.update_status("按 Ctrl+Shift+R 讀取剪貼簿內容")
        self.setWindowFlag(Qt.WindowStaysOnTopHint, self.stay_on_top)
        self.show()
        self.raise_()
        self.activateWindow()

    def refresh_clipboard_content(self):
        """向後相容的剪貼簿讀取動作。"""
        self.on_reload_clipboard(quiet=True)


    def quit_app(self):
        self.tray_icon.hide()
        self.close()
        QApplication.instance().quit()

    def on_tray_activated(self, reason):
        if reason == QSystemTrayIcon.Trigger:
            self.show_and_raise()

    def open_settings(self):
        """Open the API Settings dialog, test and apply configuration."""
        try:
            initial = {
                "provider": getattr(self.api_client, 'provider', 'dummy'),
                "base_url": getattr(self.api_client, 'base_url', ''),
                "api_key": getattr(self.api_client, 'api_key', ''),
                "model": getattr(self.api_client, 'model', ''),
                "timeout": float(getattr(self.api_client, 'timeout', 60)),
                "max_retries": int(getattr(self.api_client, 'max_retries', 2)),
            }
        except Exception:
            initial = {
                "provider": "dummy",
                "base_url": "",
                "api_key": "",
                "model": "",
                "timeout": 60,
                "max_retries": 2,
            }

        initial["profile_name"] = self.current_profile_name or ""

        dlg = SettingsDialog(initial=initial, parent=self)
        if dlg.exec() == QDialog.Accepted:
            cfg = dlg.result_config or {}
            try:
                from .api import OpenAIClient
                self.api_client = OpenAIClient(cfg)
                model = (cfg.get('model') or getattr(self.api_client, 'model', '') or '').strip()
                if model:
                    try:
                        self.model_combo_main.setCurrentText(model)
                    except Exception:
                        pass
                provider = (cfg.get('provider') or getattr(self.api_client, 'provider', '') or 'unknown').strip() or 'unknown'
                base_url = cfg.get('base_url') or getattr(self.api_client, 'base_url', '') or 'default'
                try:
                    self.on_refresh_models_main()
                except Exception:
                    pass
                detail = f"API settings applied: provider={provider}, base={base_url}"
                self.update_status(detail)
                saved_profile = getattr(dlg, 'result_profile_name', None)
                if saved_profile:
                    self.current_profile_name = saved_profile
                    self.on_profiles_refresh()
                    self.update_status(detail)
                QMessageBox.information(self, "Settings", "API settings applied.")
            except Exception as e:
                self.update_status(f"API settings failed: {e}")
                QMessageBox.warning(self, "Settings", f"Failed to apply settings: {e}")

    def _on_prompt_radio_toggled(self, checked):
        if checked and self.current_prompt_name() == "自訂":
            self.custom_edit.setFocus()
            self.custom_edit.selectAll()

    def current_prompt_name(self) -> Optional[str]:
        for button in self.group.buttons():
            if button.isChecked():
                return button.text()
        return None

    def build_prompt(self, name: str, content: str) -> str:
        if name == "自訂":
            text = self.custom_edit.text().strip()
            if not text:
                return content
            return f"{text}\n\n{content}"
        template = self.prompts.get(name, "{content}")
        return template.format(content=content)

    def on_generate(self) -> None:
        import time

        name = self.current_prompt_name()
        if not name:
            QMessageBox.warning(self, "提示", "請先選擇一個動作（或自訂）。")
            return

        content = (self.latest_input or '').strip()
        if not content:
            QMessageBox.information(self, "提示", "請先讀取剪貼簿內容後再嘗試。")
            self.update_status("尚未讀取剪貼簿內容")
            return

        lang = self.lang_combo.currentText()
        if lang == "繁體中文":
            lang_prefix = "請用繁體中文回答："
        elif lang == "English":
            lang_prefix = "Please answer in English: "
        else:
            lang_prefix = ""

        prompt = self.build_prompt(name, self.latest_input or '')
        if lang_prefix:
            prompt = f"{lang_prefix}\n{prompt}"

        self.btn_generate.setEnabled(False)
        self.update_status("產生中，請稍候…")

        t0 = time.time()
        try:
            result = self.api_client.generate(prompt)
            elapsed = time.time() - t0
            tokens = len(prompt) // 4 + len(result) // 4
            provider = getattr(self.api_client, 'provider', 'local') or 'local'
            model = getattr(self.api_client, 'model', 'unknown-model') or 'unknown-model'
            self.output_view.setPlainText(result)
            try:
                self.clipboard_mgr.set_text(result)
            except Exception:
                pass
            self.last_generation_elapsed = elapsed
            self.last_token_estimate = tokens
            self.update_status(f"產生完成（{provider}/{model}）", elapsed=elapsed, tokens=tokens)
        except Exception as e:
            provider = getattr(self.api_client, 'provider', 'local') or 'local'
            model = getattr(self.api_client, 'model', 'unknown-model') or 'unknown-model'
            error_message = f"[錯誤] 取得回應失敗：{e}"
            self.output_view.setPlainText(error_message)
            self.update_status(f"產生失敗（{provider}/{model}）")
            QMessageBox.warning(self, "產生失敗", f"無法取得回應：{e}")
        finally:
            self.btn_generate.setEnabled(True)



    def _restore_prefs(self):
        if not isinstance(getattr(self, '_settings', None), QSettings):
            return
        try:
            st = self._settings
            if st.contains("geometry"):
                geom = st.value("geometry", None)
                if geom is not None:
                    self.restoreGeometry(geom)
            idx = st.value("lang_index", 0, type=int)
            if 0 <= idx < self.lang_combo.count():
                self.lang_combo.setCurrentIndex(idx)
            last_prompt = st.value("last_prompt", "", type=str)
            if last_prompt:
                for rb in self.radio_buttons:
                    if rb.text() == last_prompt:
                        rb.setChecked(True)
                        break
            last_model = st.value("last_model", "", type=str)
            if last_model:
                try:
                    self.model_combo_main.setCurrentText(last_model)
                except Exception:
                    pass
            last_profile = st.value("last_profile", "", type=str)
            if last_profile:
                self.current_profile_name = last_profile
                definitions = getattr(self, 'profile_definitions', {}) or {}
                if isinstance(definitions, dict) and last_profile in definitions:
                    try:
                        index = self.profile_combo.findText(last_profile)
                        if index >= 0:
                            try:
                                self.profile_combo.blockSignals(True)
                                self.profile_combo.setCurrentIndex(index)
                            finally:
                                try:
                                    self.profile_combo.blockSignals(False)
                                except Exception:
                                    pass
                        self.on_profiles_apply(last_profile, quiet=True)
                    except Exception:
                        pass
        except Exception:
            pass

    def _save_prefs(self):
        if not isinstance(getattr(self, '_settings', None), QSettings):
            return
        try:
            st = self._settings
            st.setValue("geometry", self.saveGeometry())
            st.setValue("lang_index", self.lang_combo.currentIndex())
            sel = self.current_prompt_name() or ""
            st.setValue("last_prompt", sel)
            st.setValue("last_model", self.model_combo_main.currentText().strip())
            st.setValue("last_profile", self.current_profile_name or "")
            st.sync()
        except Exception:
            pass

    def accept(self) -> None:
        try:
            self._save_prefs()
        finally:
            super().accept()


        # --- 模型選擇（主視窗） ---

    def on_refresh_models_main(self):
        try:
            from .api import OpenAIClient
            cfg = {
                "provider": getattr(self.api_client, 'provider', 'dummy'),
                "base_url": getattr(self.api_client, 'base_url', ''),
                "api_key": getattr(self.api_client, 'api_key', ''),
                "model": getattr(self.api_client, 'model', 'gpt-4o-mini'),
                "timeout": float(getattr(self.api_client, 'timeout', 60)),
                "max_retries": int(getattr(self.api_client, 'max_retries', 2)),
                "ca_cert": getattr(self.api_client, 'ca_cert', None),
                "client_cert": getattr(self.api_client, 'client_cert', None),
                "client_key": getattr(self.api_client, 'client_key', None),
                "insecure_skip_verify": bool(getattr(self.api_client, 'insecure_skip_verify', False)),
            }
            client = OpenAIClient(cfg)
            models = client.list_models() or []
            current = (self.model_combo_main.currentText() or '').strip()
            try:
                self.model_combo_main.blockSignals(True)
                self.model_combo_main.clear()
                if models:
                    self.model_combo_main.addItems(models)
                    if current and current in models:
                        self.model_combo_main.setCurrentText(current)
                    else:
                        self.model_combo_main.setCurrentIndex(0)
                    self.update_status(f"取得 {len(models)} 個模型清單")
                else:
                    if current:
                        self.model_combo_main.addItem(current)
                    self.update_status("供應商未回傳模型清單，可手動輸入")
            finally:
                try:
                    self.model_combo_main.blockSignals(False)
                except Exception:
                    pass
        except Exception as e:
            QMessageBox.warning(self, "模型", f"無法載入模型清單：{e}")
            self.update_status(f"載入模型失敗：{e}")

    def on_model_changed(self, text: str):
        if hasattr(self.api_client, 'model'):
            new_model = text.strip()
            if new_model:
                self.api_client.model = new_model
                self.update_status(f"模型切換為 {new_model}")

        # --- Provider Profiles ---



    def on_profiles_refresh(self) -> None:
        target = self.current_profile_name
        loaded = False
        try:
            import yaml
            path = config_path()
            self.profile_combo.blockSignals(True)
            self.profile_combo.clear()
            if not path.exists():
                self.profile_combo.addItem('(config.yaml not found)')
                self.profile_combo.setEnabled(False)
                self.profile_definitions = {}
                self.current_profile_name = None
                self.update_status('No config.yaml found')
                return
            with open(path, 'r', encoding='utf-8') as f:
                data = yaml.safe_load(f) or {}
            profiles = data.get('profiles') or {}
            if not isinstance(profiles, dict) or not profiles:
                self.profile_combo.addItem('(no profiles available)')
                self.profile_combo.setEnabled(False)
                self.profile_definitions = {}
                self.current_profile_name = None
                self.update_status('No saved profiles')
                return
            self.profile_definitions = profiles
            names = sorted(profiles.keys())
            target = target if target in names else names[0]
            self.profile_combo.addItems(names)
            self.profile_combo.setEnabled(True)
            self.profile_combo.setCurrentIndex(names.index(target))
            loaded = True
        except Exception as e:
            QMessageBox.warning(self, 'Profiles', f'Failed to load profiles: {e}')
            return
        finally:
            try:
                self.profile_combo.blockSignals(False)
            except Exception:
                pass
        if loaded:
            self.on_profiles_apply(target, quiet=True)
            self.update_status('Profiles refreshed')

    def on_profiles_apply(self, name: Optional[str] = None, *, quiet: bool = False) -> None:
        if name is None:
            name = (self.profile_combo.currentText() or '').strip()
        if not name or name.startswith('（'):
            return
        try:
            import yaml
            from .api import OpenAIClient
            cfg = None
            if hasattr(self, 'profile_definitions') and self.profile_definitions:
                cfg = self.profile_definitions.get(name)
            if cfg is None:
                path = config_path()
                if not path.exists():
                    QMessageBox.warning(self, "Profiles", "config.yaml not found.")
                    return
                with open(path, 'r', encoding='utf-8') as f:
                    data = yaml.safe_load(f) or {}
                profiles = data.get('profiles') or {}
                cfg = profiles.get(name)
            if not isinstance(cfg, dict):
                QMessageBox.warning(self, "Profiles", f"Profile '{name}' is invalid or missing.")
                return
            self.api_client = OpenAIClient(cfg)
            self.current_profile_name = name
            model = getattr(self.api_client, 'model', 'unknown-model') or 'unknown-model'
            try:
                self.model_combo_main.blockSignals(True)
                self.model_combo_main.clear()
                self.model_combo_main.addItem(model)
                self.model_combo_main.setCurrentText(model)
            finally:
                try:
                    self.model_combo_main.blockSignals(False)
                except Exception:
                    pass
            self.update_status(f"Profile applied: {name}")
            self.on_refresh_models_main()
            if not quiet:
                self.model_combo_main.setFocus()
        except Exception as e:
            QMessageBox.warning(self, "Profiles", f"Failed to apply profile: {e}")

class SettingsDialog(QDialog):

    """Dialog to configure API provider and test connection before applying."""
    def __init__(self, initial: dict, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("API Settings")
        self.result_config: Optional[dict] = None
        self.result_profile_name: Optional[str] = None

        from PySide6.QtWidgets import QFormLayout, QComboBox, QSpinBox, QDoubleSpinBox, QFileDialog

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.profile_name_edit = QLineEdit(self)
        self.profile_name_edit.setPlaceholderText("Profile name (for Save)")
        self.profile_name_edit.setText(str(initial.get("profile_name", "")))
        form.addRow("Profile Name", self.profile_name_edit)

        # Provider
        self.provider_combo = QComboBox(self)
        self.provider_combo.addItems(["dummy", "openai", "openai_compatible", "groq", "ollama", "together"])
        if initial.get("provider") in ["dummy", "openai", "openai_compatible", "groq", "ollama", "together"]:
            self.provider_combo.setCurrentText(initial.get("provider"))
        form.addRow("Provider", self.provider_combo)

        # Base URL auto-suggestions per provider
        self._provider_base_defaults = {
            "openai": "https://api.openai.com/v1",
            "openai_compatible": "https://your.gateway/v1",
            "groq": "https://api.groq.com/openai/v1",
            "ollama": "http://localhost:11434/v1",
            "together": "https://api.together.xyz/v1",
            "dummy": "",
        }

        # Base URL
        self.base_url_edit = QLineEdit(self)
        self.base_url_edit.setPlaceholderText("e.g. https://api.openai.com/v1")
        self.base_url_edit.setText(initial.get("base_url", ""))
        form.addRow("Base URL", self.base_url_edit)

        # Track last auto-filled value to avoid clobbering user-entered URLs
        self._last_auto_base_url = None
        try:
            prov = self.provider_combo.currentText()
            default_url = self._provider_base_defaults.get(prov, "")
            if not self.base_url_edit.text().strip() and default_url:
                self.base_url_edit.setText(default_url)
                self._last_auto_base_url = default_url
        except Exception:
            pass
        def _on_provider_changed(text: str):
            try:
                new_default = self._provider_base_defaults.get(text, "")
                current = self.base_url_edit.text().strip()
                # If current is empty or equals the previous auto-filled value, replace with new default
                if (not current) or (self._last_auto_base_url and current == self._last_auto_base_url):
                    self.base_url_edit.setText(new_default)
                    self._last_auto_base_url = new_default
                # Also update placeholder to hint expected base
                if new_default:
                    self.base_url_edit.setPlaceholderText(new_default)
                else:
                    self.base_url_edit.setPlaceholderText("Base URL (optional)")
            except Exception:
                pass
        self.provider_combo.currentTextChanged.connect(_on_provider_changed)

        # TLS: CA Certificate (custom root CA / bundle)
        ca_row = QHBoxLayout()
        self.ca_edit = QLineEdit(self)
        self.ca_edit.setPlaceholderText("Path to CA cert / bundle (.pem/.crt)")
        self.ca_edit.setText(str(initial.get("ca_cert", "")))
        self.btn_browse_ca = QPushButton("Browse", self)
        def _pick_ca():
            path, _ = QFileDialog.getOpenFileName(self, "Select CA Certificate", "", "Cert Files (*.pem *.crt *.cer *.cert);;All Files (*)")
            if path:
                self.ca_edit.setText(path)
        self.btn_browse_ca.clicked.connect(_pick_ca)
        ca_row.addWidget(self.ca_edit)
        ca_row.addWidget(self.btn_browse_ca)
        form.addRow("CA Cert", ca_row)

        # TLS: Client Certificate and Key (mTLS)
        ccert_row = QHBoxLayout()
        self.client_cert_edit = QLineEdit(self)
        self.client_cert_edit.setPlaceholderText("Client certificate (.pem/.crt)")
        self.client_cert_edit.setText(str(initial.get("client_cert", "")))
        self.btn_browse_client_cert = QPushButton("Browse", self)
        def _pick_client_cert():
            path, _ = QFileDialog.getOpenFileName(self, "Select Client Certificate", "", "Cert Files (*.pem *.crt *.cer *.cert);;All Files (*)")
            if path:
                self.client_cert_edit.setText(path)
        self.btn_browse_client_cert.clicked.connect(_pick_client_cert)
        ccert_row.addWidget(self.client_cert_edit)
        ccert_row.addWidget(self.btn_browse_client_cert)
        form.addRow("Client Cert", ccert_row)

        ckey_row = QHBoxLayout()
        self.client_key_edit = QLineEdit(self)
        self.client_key_edit.setPlaceholderText("Client private key (.key/.pem)")
        self.client_key_edit.setText(str(initial.get("client_key", "")))
        self.btn_browse_client_key = QPushButton("Browse", self)
        def _pick_client_key():
            path, _ = QFileDialog.getOpenFileName(self, "Select Client Private Key", "", "Key Files (*.key *.pem);;All Files (*)")
            if path:
                self.client_key_edit.setText(path)
        self.btn_browse_client_key.clicked.connect(_pick_client_key)
        ckey_row.addWidget(self.client_key_edit)
        ckey_row.addWidget(self.btn_browse_client_key)
        form.addRow("Client Key", ckey_row)

        # TLS hint label
        tls_hint = QLabel("PEM format recommended. For mTLS, provide both Client Cert and Client Key. ")
        tls_hint.setStyleSheet("color: gray; font-size: 11px;")
        form.addRow("", tls_hint)

        # TLS: Insecure (skip verification)
        self.skip_verify_chk = QCheckBox("Skip TLS verification (not recommended)", self)
        self.skip_verify_chk.setChecked(bool(initial.get("insecure_skip_verify", False)))
        form.addRow("TLS", self.skip_verify_chk)

        # API Key
        self.api_key_edit = QLineEdit(self)
        self.api_key_edit.setEchoMode(QLineEdit.Password)
        self.api_key_edit.setText(initial.get("api_key", ""))
        form.addRow("API Key", self.api_key_edit)

        # Model (editable dropdown with refresh)
        # QComboBox already imported above for this dialog; QHBoxLayout available module-wide
        model_row = QHBoxLayout()
        self.model_combo = QComboBox(self)
        self.model_combo.setEditable(True)
        init_model = initial.get("model", "") or "gpt-4o-mini"
        if init_model:
            self.model_combo.addItem(init_model)
            self.model_combo.setCurrentText(init_model)
        self.btn_models_refresh = QPushButton("Refresh", self)
        self.btn_models_refresh.setToolTip("Fetch models from provider")
        self.btn_models_refresh.clicked.connect(self.on_refresh_models)
        model_row.addWidget(self.model_combo)
        model_row.addWidget(self.btn_models_refresh)
        form.addRow("Model", model_row)

        # Timeout
        self.timeout_spin = QDoubleSpinBox(self)
        self.timeout_spin.setRange(5.0, 300.0)
        self.timeout_spin.setDecimals(0)
        self.timeout_spin.setSingleStep(5.0)
        try:
            self.timeout_spin.setValue(float(initial.get("timeout", 60)))
        except Exception:
            self.timeout_spin.setValue(60.0)
        form.addRow("Timeout (s)", self.timeout_spin)

        # Retries
        self.retries_spin = QSpinBox(self)
        self.retries_spin.setRange(0, 5)
        try:
            self.retries_spin.setValue(int(initial.get("max_retries", 2)))
        except Exception:
            self.retries_spin.setValue(2)
        form.addRow("Max Retries", self.retries_spin)

        layout.addLayout(form)

        # Save to file option
        self.save_chk = QCheckBox("Save profile to config.yaml", self)
        layout.addWidget(self.save_chk)

        # Live validation status
        self.live_status = QLabel("", self)
        self.live_status.setStyleSheet("color:#888; font-size:11px;")
        layout.addWidget(self.live_status)

        # Debounced live test when URL/API key/model changes
        self._val_timer = QTimer(self)
        self._val_timer.setSingleShot(True)
        self._val_timer.setInterval(700)
        def _schedule_validate(*_):
            self.live_status.setText("檢查設定中…")
            self._val_timer.start()
        self.base_url_edit.textChanged.connect(_schedule_validate)
        self.api_key_edit.textChanged.connect(_schedule_validate)
        self.model_combo.currentTextChanged.connect(_schedule_validate)
        self._val_timer.timeout.connect(self._run_live_validate)

        # Buttons
        btn_row = QHBoxLayout()
        self.btn_test = QPushButton("Test Connection", self)
        self.btn_apply = QPushButton("Apply", self)
        self.btn_cancel = QPushButton("Cancel", self)
        btn_row.addWidget(self.btn_test)
        btn_row.addStretch(1)
        btn_row.addWidget(self.btn_apply)
        btn_row.addWidget(self.btn_cancel)
        layout.addLayout(btn_row)

        self.btn_test.clicked.connect(self.on_test)
        self.btn_apply.clicked.connect(self.on_apply)
        self.btn_cancel.clicked.connect(self.reject)

    def _collect_config(self) -> dict:
        cfg = {
            "provider": self.provider_combo.currentText(),
            "base_url": self.base_url_edit.text().strip(),
            "api_key": self.api_key_edit.text(),
            "model": self.model_combo.currentText().strip() or "gpt-4o-mini",
            "timeout": float(self.timeout_spin.value()),
            "max_retries": int(self.retries_spin.value()),
            # TLS
            "ca_cert": self.ca_edit.text().strip() or None,
            "client_cert": self.client_cert_edit.text().strip() or None,
            "client_key": self.client_key_edit.text().strip() or None,
            "insecure_skip_verify": bool(self.skip_verify_chk.isChecked()),
        }
        return cfg

    def _collect_config_no_model(self) -> dict:
        # Helper for listing models using current fields except model
        return {
            "provider": self.provider_combo.currentText(),
            "base_url": self.base_url_edit.text().strip(),
            "api_key": self.api_key_edit.text(),
            "timeout": float(self.timeout_spin.value()),
            "max_retries": int(self.retries_spin.value()),
            "ca_cert": self.ca_edit.text().strip() or None,
            "client_cert": self.client_cert_edit.text().strip() or None,
            "client_key": self.client_key_edit.text().strip() or None,
            "insecure_skip_verify": bool(self.skip_verify_chk.isChecked()),
        }

    def on_test(self):
        cfg = self._collect_config()
        try:
            from .api import OpenAIClient
            client = OpenAIClient(cfg)
            ok, msg = client.test_connection()
            if ok:
                QMessageBox.information(self, "Test", f"Success: {msg}")
            else:
                QMessageBox.warning(self, "Test", f"Failed: {msg}")
        except Exception as e:
            QMessageBox.critical(self, "Test", f"Error: {e}")

    def on_refresh_models(self):
        try:
            from .api import OpenAIClient
            cfg = self._collect_config_no_model()
            # Provide a default model to avoid empty during construction
            cfg.setdefault("model", self.model_combo.currentText().strip() or "gpt-4o-mini")
            client = OpenAIClient(cfg)
            models = client.list_models()
            if models:
                current = self.model_combo.currentText().strip()
                self.model_combo.clear()
                self.model_combo.addItems(models)
                if current and current in models:
                    self.model_combo.setCurrentText(current)
            else:
                QMessageBox.information(self, "Models", "No models returned by provider.")
        except Exception as e:
            QMessageBox.warning(self, "Models", f"Could not load models: {e}")

    def on_apply(self):
        cfg = self._collect_config()
        self.result_config = cfg
        profile_name = self.profile_name_edit.text().strip()
        self.result_profile_name = None
        if self.save_chk.isChecked():
            if not profile_name:
                QMessageBox.warning(self, 'Profiles', 'Please provide a profile name before saving.')
                return
            try:
                self._save_to_config_yaml(cfg, profile_name)
                self.result_profile_name = profile_name
            except Exception:
                return
        self.accept()

    def _save_to_config_yaml(self, cfg: dict, profile_name: str) -> None:
        try:
            import yaml
            path = config_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            data = {}
            if path.exists():
                with open(path, 'r', encoding='utf-8') as f:
                    data = yaml.safe_load(f) or {}
            profile_entry = {
                'provider': cfg.get('provider'),
                'base_url': cfg.get('base_url', ''),
                'api_key': cfg.get('api_key', ''),
                'model': cfg.get('model', 'gpt-4o-mini'),
                'timeout': cfg.get('timeout', 60),
                'max_retries': cfg.get('max_retries', 2),
                'ca_cert': cfg.get('ca_cert') or '',
                'client_cert': cfg.get('client_cert') or '',
                'client_key': cfg.get('client_key') or '',
                'insecure_skip_verify': bool(cfg.get('insecure_skip_verify', False)),
            }
            data['openai_api'] = profile_entry.copy()
            profiles = data.get('profiles') or {}
            profiles[profile_name] = profile_entry
            data['profiles'] = profiles
            with open(path, 'w', encoding='utf-8') as f:
                yaml.safe_dump(data, f, allow_unicode=True, sort_keys=False)
        except Exception as e:
            QMessageBox.warning(self, 'Save', f'Could not save config.yaml: {e}')
            raise

    def _run_live_validate(self):
        try:
            from .api import OpenAIClient
            cfg = self._collect_config()
            cfg["timeout"] = min(float(cfg.get("timeout", 60)), 8.0)
            client = OpenAIClient(cfg)
            ok, msg = client.test_connection()
            if ok:
                self.live_status.setStyleSheet("color:#2e7d32; font-size:11px;")
                self.live_status.setText(f"✓ 連線正常：{msg}")
            else:
                self.live_status.setStyleSheet("color:#c62828; font-size:11px;")
                self.live_status.setText(f"✗ 驗證失敗：{msg}")
        except Exception as e:
            self.live_status.setStyleSheet("color:#c62828; font-size:11px;")
            self.live_status.setText(f"✗ 驗證錯誤：{e}")

# Backward compatibility alias for legacy typo
SettingDialog = SettingsDialog
