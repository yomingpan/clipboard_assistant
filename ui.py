from __future__ import annotations
from typing import Dict, Optional
import sys
from pathlib import Path

from PySide6.QtCore import Qt, QEvent, QSettings, QTimer
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QTextEdit, QLineEdit,
    QPushButton, QButtonGroup, QRadioButton, QWidget, QMessageBox, QCheckBox,
    QSystemTrayIcon, QMenu, QComboBox
)
from PySide6.QtGui import QFont, QMovie, QIcon, QAction
from PySide6.QtWidgets import QApplication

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
        # use a relative resource path so the app is portable and works when packaged
        def _resource_path(filename: str) -> str:
            """Return an absolute path to a resource, working for dev and PyInstaller."""
            base = getattr(sys, '_MEIPASS', None)
            if base:
                return str(Path(base) / filename)
            return str(Path(__file__).resolve().parent / filename)

        self.setWindowIcon(QIcon(_resource_path("icon.png")))

        self.prompts = prompts
        self.api_client = api_client
        self.clipboard_mgr = clipboard_mgr
        self.original_text = original_text
        self.hotkey = hotkey

        # 新增：視窗最上層選項預設為True
        self.stay_on_top = True

        self._build_ui()

        # 啟動時自動隱藏主視窗，只顯示系統托盤
        self.hide()

        # 安裝事件過濾器，讓快捷鍵功能生效
        self.installEventFilter(self)

        # --- 新增：系統托盤（只建立一次）---
        if not hasattr(self, '_tray_icon_created'):
            self.tray_icon = QSystemTrayIcon(self)
            self.tray_icon.setIcon(QIcon(_resource_path("icon.png")))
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
        from PySide6.QtWidgets import QComboBox
        self.lang_combo = QComboBox(self)
        self.lang_combo.addItem("繁體中文")
        self.lang_combo.addItem("English")
        self.lang_combo.setCurrentIndex(0)
        lang_row.addWidget(self.lang_combo)
        lang_row.addStretch(1)
        layout.addLayout(lang_row)

        # 供應商設定檔（Profiles）
        prof_row = QHBoxLayout()
        prof_row.addWidget(QLabel("設定檔"))
        self.profile_combo = QComboBox(self)
        self.profile_combo.setEditable(False)
        self.btn_profiles_refresh = QPushButton("刷新", self)
        self.btn_profiles_apply = QPushButton("套用", self)
        self.btn_profiles_refresh.clicked.connect(self.on_profiles_refresh)
        self.btn_profiles_apply.clicked.connect(self.on_profiles_apply)
        # 初始化時嘗試載入 profiles
        try:
            self.on_profiles_refresh()
        except Exception:
            pass
        prof_row.addWidget(self.profile_combo)
        prof_row.addWidget(self.btn_profiles_refresh)
        prof_row.addWidget(self.btn_profiles_apply)
        layout.addLayout(prof_row)

        # 模型選擇（主視窗快捷切換）
        model_row = QHBoxLayout()
        model_row.addWidget(QLabel("模型"))
        self.model_combo_main = QComboBox(self)
        self.model_combo_main.setEditable(True)
        current_model = getattr(self.api_client, 'model', '') or 'gpt-4o-mini'
        self.model_combo_main.addItem(current_model)
        self.model_combo_main.setCurrentText(current_model)
        self.btn_models_refresh_main = QPushButton("刷新", self)
        self.btn_models_refresh_main.setToolTip("從目前供應商載入可用模型")
        self.btn_models_refresh_main.clicked.connect(self.on_refresh_models_main)
        self.model_combo_main.currentTextChanged.connect(self.on_model_changed)
        model_row.addWidget(self.model_combo_main)
        model_row.addWidget(self.btn_models_refresh_main)
        layout.addLayout(model_row)

        layout.addWidget(QLabel("選擇一個動作，或切換『自訂』來輸入 Prompt："))

        # prompt choices
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        btn_row = QHBoxLayout()
        self.radio_buttons = []
        for name in self.prompts.keys():
            rb = QRadioButton(name, self)
            self.group.addButton(rb)
            btn_row.addWidget(rb)
            self.radio_buttons.append(rb)
            # 範本提示預覽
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

        # default select first option
        if self.group.buttons():
            self.group.buttons()[0].setChecked(True)

        # custom prompt input
        self.custom_edit = QLineEdit(self)
        self.custom_edit.setPlaceholderText("輸入自訂 Prompt（選擇『自訂』時才會使用）")
        layout.addWidget(self.custom_edit)

        # original text
        layout.addWidget(QLabel("原始內容（自動檢測 JSON 並已美化顯示）："))
        self.input_view = QTextEdit(self)
        self.input_view.setReadOnly(False)  # allow minor edits if needed
        self.input_view.setPlainText(self.original_text)
        self.input_view.setMinimumHeight(140)
        # 設定等寬字體
        font = self.input_view.font()
        font.setFamily("Consolas")
        font.setStyleHint(QFont.Monospace)
        self.input_view.setFont(font)
        layout.addWidget(self.input_view)

        # --- 新增：自動複製結果選項 ---
        self.auto_copy_chk = QCheckBox("產生後自動複製結果", self)
        self.auto_copy_chk.setChecked(True)
        layout.addWidget(self.auto_copy_chk)

        # --- 新增：保持最上層選項 ---
        self.stay_on_top_chk = QCheckBox("視窗保持在最上層 (離開畫面時)", self)
        self.stay_on_top_chk.setChecked(True)
        self.stay_on_top_chk.stateChanged.connect(self._on_stay_on_top_changed)
        layout.addWidget(self.stay_on_top_chk)

        # --- 新增：狀態列 ---
        # status row: initialize from api_client if available
        prov = getattr(self.api_client, 'provider', 'local') or 'local'
        model = getattr(self.api_client, 'model', 'unknown-model') or 'unknown-model'
        self.status_label = QLabel(f"{prov}/{model} · 用時 0.00s · tokens ~0", self)
        self.status_label.setStyleSheet("color: #888; font-size: 11px; margin-bottom: 2px;")
        layout.addWidget(self.status_label)

        # --- 新增：spinner ---
        self.spinner_row = QHBoxLayout()
        self.spinner_label = QLabel(self)
        self.spinner_label.setVisible(False)
        self.spinner_movie = QMovie()
        self.spinner_label.setMovie(self.spinner_movie)
        self.spinner_row.addWidget(self.spinner_label)
        self.spinner_row.addStretch(1)
        layout.addLayout(self.spinner_row)

        # 模型選擇（主視窗快捷切換）
        model_row = QHBoxLayout()
        model_row.addWidget(QLabel("模型"))
        self.model_combo_main = QComboBox(self)
        self.model_combo_main.setEditable(True)
        current_model = getattr(self.api_client, 'model', '') or 'gpt-4o-mini'
        self.model_combo_main.addItem(current_model)
        self.model_combo_main.setCurrentText(current_model)
        self.btn_models_refresh_main = QPushButton("刷新", self)
        self.btn_models_refresh_main.setToolTip("從目前供應商載入可用模型")
        self.btn_models_refresh_main.clicked.connect(self.on_refresh_models_main)
        self.model_combo_main.currentTextChanged.connect(self.on_model_changed)
        model_row.addWidget(self.model_combo_main)
        model_row.addWidget(self.btn_models_refresh_main)
        layout.addLayout(model_row)

        # actions row (Generate / Pretty JSON / Clear)
        act_row = QHBoxLayout()
        self.btn_generate = QPushButton("產生結果", self)
        self.btn_generate.setDefault(True)
        self.btn_generate.setStyleSheet("QPushButton { background-color: #0078d4; color: white; font-weight: bold; } QPushButton:pressed { background-color: #005fa3; }")
        self.btn_pretty = QPushButton("Pretty JSON", self)
        self.btn_clear = QPushButton("清空輸入", self)
        act_row.addWidget(self.btn_generate)
        act_row.addWidget(self.btn_pretty)
        act_row.addWidget(self.btn_clear)
        layout.addLayout(act_row)

        # result
        # quick copy/paste buttons on the right
        header_actions = QHBoxLayout()
        header_actions.addStretch(1)
        self.btn_copy_hdr = QPushButton("複製", self)
        self.btn_paste_hdr = QPushButton("貼上", self)
        self.btn_copy_hdr.setFixedHeight(24)
        self.btn_paste_hdr.setFixedHeight(24)
        header_actions.addWidget(self.btn_copy_hdr)
        header_actions.addWidget(self.btn_paste_hdr)
        layout.addLayout(header_actions)
        layout.addWidget(QLabel("結果："))
        self.output_view = QTextEdit(self)
        self.output_view.setReadOnly(True)
        self.output_view.setMinimumHeight(140)
        # 設定等寬字體
        self.output_view.setFont(font)
        layout.addWidget(self.output_view)

        # bottom row
        bottom = QHBoxLayout()
        self.btn_copy = QPushButton("複製結果", self)
        self.btn_paste = QPushButton("直接貼上", self)
        self.btn_minimize = QPushButton("縮小", self)
        self.btn_close = QPushButton("關閉", self)
        bottom.addWidget(self.btn_copy)
        bottom.addWidget(self.btn_paste)
        bottom.addWidget(self.btn_minimize)
        # Settings button for configuring API
        self.btn_settings = QPushButton("Settings", self)
        bottom.addWidget(self.btn_settings)
        bottom.addStretch(1)
        bottom.addWidget(self.btn_close)
        layout.addLayout(bottom)

        # 快捷鍵提示
        try:
            hints = QLabel("Ctrl+Enter 產生 • Esc 最小化 • Ctrl+L 自訂 • Ctrl+, 設定", self)
            hints.setStyleSheet("color:#888; font-size:11px; margin-top:2px;")
            layout.addWidget(hints)
            self.hints_label = hints
        except Exception:
            pass

        # connections
        self.btn_generate.clicked.connect(self.on_generate)
        self.btn_pretty.clicked.connect(self.on_pretty_json)
        self.btn_clear.clicked.connect(lambda: self.input_view.clear())
        self.btn_copy.clicked.connect(self.on_copy)
        self.btn_paste.clicked.connect(self.on_paste)
        self.btn_minimize.clicked.connect(self.minimize_to_tray)
        self.btn_settings.clicked.connect(self.open_settings)
        self.btn_close.clicked.connect(self.accept)
        # header quick actions
        try:
            self.btn_copy_hdr.clicked.connect(self.on_copy)
            self.btn_paste_hdr.clicked.connect(self.on_paste)
        except Exception:
            pass

    def _on_stay_on_top_changed(self, state):
        self.stay_on_top = bool(state)
        self.setWindowFlag(Qt.WindowStaysOnTopHint, self.stay_on_top)
        self.show()  # 重新套用 flag 需呼叫 show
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
    # self.installEventFilter(self)  # 已於 _build_ui 設定
    # for rb in self.radio_buttons:  # 已於 _build_ui 設定
    #     rb.toggled.connect(self._on_prompt_radio_toggled)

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
            # F6 輸入/結果區切換
            if key == Qt.Key_F6:
                if self.input_view.hasFocus():
                    self.output_view.setFocus()
                else:
                    self.input_view.setFocus()
                return True
        # 離開畫面時根據選項設定最上層
        if event.type() == QEvent.Leave:
            if self.isVisible():
                self.setWindowFlag(Qt.WindowStaysOnTopHint, self.stay_on_top)
                self.show()
        return super().eventFilter(obj, event)

    def show_and_raise(self):
        # 每次顯示視窗時自動刷新剪貼簿內容
        self.refresh_clipboard_content()
        # 依照選項設定最上層 flag
        self.setWindowFlag(Qt.WindowStaysOnTopHint, self.stay_on_top)
        self.show()
        self.raise_()
        self.activateWindow()

    def refresh_clipboard_content(self):
        """將最新剪貼簿內容貼到原始內容欄位。"""
        if hasattr(self.clipboard_mgr, 'get_text'):
            text = self.clipboard_mgr.get_text()
            self.input_view.setPlainText(text)
            self.input_view.setFocus()
            self.input_view.selectAll()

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
            initial = {"provider": "dummy", "base_url": "", "api_key": "", "model": "", "timeout": 60, "max_retries": 2}

        dlg = SettingsDialog(initial=initial, parent=self)
        if dlg.exec() == QDialog.Accepted:
            cfg = dlg.result_config or {}
            try:
                from api import OpenAIClient
                self.api_client = OpenAIClient(cfg)
                QMessageBox.information(self, "設定", "API 設定已套用。")
            except Exception as e:
                QMessageBox.warning(self, "設定", f"套用失敗：{e}")

    def _on_prompt_radio_toggled(self, checked):
        # 若選到「自訂」自動聚焦自訂 Prompt
        if checked and self.current_prompt_name() == "自訂":
            self.custom_edit.setFocus()
            self.custom_edit.selectAll()

    def current_prompt_name(self) -> Optional[str]:
        for b in self.group.buttons():
            if b.isChecked():
                return b.text()
        return None

    def build_prompt(self, name: str, content: str) -> str:
        if name == "自訂":
            text = self.custom_edit.text().strip()
            if not text:
                return content
            # If user writes a free-form prompt, we append content after two newlines
            return f"{text}\n\n{content}"
        # otherwise use template
        template = self.prompts.get(name, "{content}")
        return template.format(content=content)

    # slots

    def on_generate(self) -> None:
        import time
        name = self.current_prompt_name()
        if not name:
            QMessageBox.warning(self, "提示", "請先選擇一個動作（或自訂）。")
            return
        content = self.input_view.toPlainText().strip()
        if not content:
            QMessageBox.information(self, "提示", "沒有可處理的內容。")
            return

        # 語言指示
        lang = self.lang_combo.currentText()
        if lang == "繁體中文":
            lang_prefix = "請用繁體中文回答："
        else:
            lang_prefix = "Please answer in English: "

        prompt = self.build_prompt(name, content)
        prompt = f"{lang_prefix}\n{prompt}"

        # --- spinner & 禁用按鈕 ---
        self.btn_generate.setEnabled(False)
        self.btn_pretty.setEnabled(False)
        self.btn_clear.setEnabled(False)
        self.spinner_label.setVisible(True)
        self.spinner_label.setText('產生中...')

        t0 = time.time()
        try:
            # call API client
            result = self.api_client.generate(prompt)
            elapsed = time.time() - t0
            tokens = len(prompt) // 4 + len(result) // 4  # dummy token estimate
            provider = getattr(self.api_client, 'provider', 'local') or 'local'
            model = getattr(self.api_client, 'model', 'unknown-model') or 'unknown-model'
        except Exception as e:
            result = f"[錯誤] 取得回應失敗：{e}"
            elapsed = 0.0
            tokens = 0
            provider = getattr(self.api_client, 'provider', 'local') or 'local'
            model = getattr(self.api_client, 'model', 'unknown-model') or 'unknown-model'

        self.output_view.setPlainText(result)

        # 狀態列更新
        self.status_label.setText(f"{provider}/{model} · 用時 {elapsed:.2f}s · tokens ~{tokens}")

        # --- 新增：自動複製 ---
        if hasattr(self, 'auto_copy_chk') and self.auto_copy_chk.isChecked():
            self.clipboard_mgr.set_text(result)

        # spinner 停止 & 啟用按鈕
        self.spinner_label.setVisible(False)
        self.btn_generate.setEnabled(True)
        self.btn_pretty.setEnabled(True)
        self.btn_clear.setEnabled(True)

    def on_pretty_json(self) -> None:
        txt = self.input_view.toPlainText()
        pretty = self.clipboard_mgr.pretty_json(txt)
        if pretty != txt:
            self.input_view.setPlainText(pretty)
        else:
            QMessageBox.information(self, "Pretty JSON", "內容不是有效的 JSON。")

    def on_copy(self) -> None:
        txt = self.output_view.toPlainText().strip()
        if not txt:
            return
        self.clipboard_mgr.set_text(txt)

    def on_paste(self) -> None:
        txt = self.output_view.toPlainText().strip()
        if not txt:
            return
        # copy to clipboard then simulate Ctrl+V
        self.clipboard_mgr.set_text(txt)
        # hide quickly so target window regains focus
        self.hide()
        try:
            import keyboard
            keyboard.press_and_release('ctrl+v')
        finally:
            self.accept()

    # 偏好設定：載入/保存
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
            from api import OpenAIClient
            cfg = {
                "provider": getattr(self.api_client, 'provider', 'dummy'),
                "base_url": getattr(self.api_client, 'base_url', ''),
                "api_key": getattr(self.api_client, 'api_key', ''),
                "model": getattr(self.api_client, 'model', 'gpt-4o-mini'),
                "timeout": float(getattr(self.api_client, 'timeout', 60)),
                "max_retries": int(getattr(self.api_client, 'max_retries', 2)),
                # TLS
                "ca_cert": getattr(self.api_client, 'ca_cert', None),
                "client_cert": getattr(self.api_client, 'client_cert', None),
                "client_key": getattr(self.api_client, 'client_key', None),
                "insecure_skip_verify": bool(getattr(self.api_client, 'insecure_skip_verify', False)),
            }
            client = OpenAIClient(cfg)
            models = client.list_models()
            if models:
                current = self.model_combo_main.currentText().strip()
                self.model_combo_main.clear()
                self.model_combo_main.addItems(models)
                if current and current in models:
                    self.model_combo_main.setCurrentText(current)
            else:
                QMessageBox.information(self, "模型", "未從供應商取得模型清單，可手動輸入模型名稱。")
        except Exception as e:
            QMessageBox.warning(self, "模型", f"無法載入模型清單：{e}")

    def on_model_changed(self, text: str):
        if hasattr(self.api_client, 'model'):
            new_model = text.strip()
            if new_model:
                self.api_client.model = new_model

    # --- Provider Profiles ---
    def on_profiles_refresh(self):
        try:
            import yaml
            from pathlib import Path
            path = Path("config.yaml")
            self.profile_combo.clear()
            if not path.exists():
                self.profile_combo.addItem("（找不到 config.yaml）")
                self.profile_combo.setEnabled(False)
                self.btn_profiles_apply.setEnabled(False)
                return
            with open(path, "r", encoding="utf-8") as f:
                data = yaml.safe_load(f) or {}
            profiles = data.get("profiles") or {}
            if isinstance(profiles, dict) and profiles:
                names = sorted(profiles.keys())
                self.profile_combo.addItems(names)
                self.profile_combo.setEnabled(True)
                self.btn_profiles_apply.setEnabled(True)
            else:
                self.profile_combo.addItem("（沒有可用的 Profiles）")
                self.profile_combo.setEnabled(False)
                self.btn_profiles_apply.setEnabled(False)
        except Exception as e:
            QMessageBox.warning(self, "設定檔", f"讀取設定檔失敗：{e}")

    def on_profiles_apply(self):
        name = self.profile_combo.currentText().strip()
        if not name:
            QMessageBox.information(self, "設定檔", "請先選擇一個設定檔（Profiles）。")
            return
        try:
            import yaml
            from pathlib import Path
            from api import OpenAIClient
            path = Path("config.yaml")
            if not path.exists():
                QMessageBox.warning(self, "設定檔", "找不到 config.yaml。")
                return
            with open(path, "r", encoding="utf-8") as f:
                data = yaml.safe_load(f) or {}
            profiles = data.get("profiles") or {}
            cfg = profiles.get(name)
            if not isinstance(cfg, dict):
                QMessageBox.warning(self, "設定檔", f"設定檔 '{name}' 無效或不存在。")
                return
            self.api_client = OpenAIClient(cfg)
            # 更新模型下拉與狀態列
            try:
                model = getattr(self.api_client, 'model', 'unknown-model')
                self.model_combo_main.setCurrentText(model)
            except Exception:
                pass
            try:
                prov = getattr(self.api_client, 'provider', 'local') or 'local'
                model = getattr(self.api_client, 'model', 'unknown-model') or 'unknown-model'
                self.status_label.setText(f"{prov}/{model} · 就緒")
            except Exception:
                pass
            QMessageBox.information(self, "設定檔", f"已套用設定檔：{name}")
        except Exception as e:
            QMessageBox.warning(self, "設定檔", f"套用失敗：{e}")


class SettingsDialog(QDialog):
    """Dialog to configure API provider and test connection before applying."""
    def __init__(self, initial: dict, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("API Settings")
        self.result_config: Optional[dict] = None

        from PySide6.QtWidgets import QFormLayout, QComboBox, QSpinBox, QDoubleSpinBox, QFileDialog

        layout = QVBoxLayout(self)
        form = QFormLayout()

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
        self.save_chk = QCheckBox("Save to config.yaml", self)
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
            from api import OpenAIClient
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
            from api import OpenAIClient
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
        if self.save_chk.isChecked():
            self._save_to_config_yaml(cfg)
        self.accept()

    def _save_to_config_yaml(self, cfg: dict):
        try:
            import yaml
            path = Path("config.yaml")
            data = {}
            if path.exists():
                with open(path, "r", encoding="utf-8") as f:
                    data = yaml.safe_load(f) or {}
            data["openai_api"] = {
                "provider": cfg.get("provider"),
                "base_url": cfg.get("base_url", ""),
                "api_key": cfg.get("api_key", ""),
                "model": cfg.get("model", "gpt-4o-mini"),
                "timeout": cfg.get("timeout", 60),
                "max_retries": cfg.get("max_retries", 2),
                "ca_cert": cfg.get("ca_cert") or "",
                "client_cert": cfg.get("client_cert") or "",
                "client_key": cfg.get("client_key") or "",
                "insecure_skip_verify": bool(cfg.get("insecure_skip_verify", False)),
            }
            with open(path, "w", encoding="utf-8") as f:
                yaml.safe_dump(data, f, allow_unicode=True, sort_keys=False)
        except Exception as e:
            QMessageBox.warning(self, "Save", f"Could not save config.yaml: {e}")

    def _run_live_validate(self):
        try:
            from api import OpenAIClient
            cfg = self._collect_config()
            # Keep validation quick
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
        # 模型選擇（主視窗快捷切換）
        model_row = QHBoxLayout()
        model_row.addWidget(QLabel("模型"))
        self.model_combo_main = QComboBox(self)
        self.model_combo_main.setEditable(True)
        current_model = getattr(self.api_client, 'model', '') or 'gpt-4o-mini'
        self.model_combo_main.addItem(current_model)
        self.model_combo_main.setCurrentText(current_model)
        self.btn_models_refresh_main = QPushButton("刷新", self)
        self.btn_models_refresh_main.setToolTip("從目前供應商載入可用模型")
        self.btn_models_refresh_main.clicked.connect(self.on_refresh_models_main)
        self.model_combo_main.currentTextChanged.connect(self.on_model_changed)
        model_row.addWidget(self.model_combo_main)
        model_row.addWidget(self.btn_models_refresh_main)
        layout.addLayout(model_row)
