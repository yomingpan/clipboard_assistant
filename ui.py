from __future__ import annotations
from typing import Dict, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout, QLabel, QTextEdit, QLineEdit,
    QPushButton, QButtonGroup, QRadioButton, QWidget, QMessageBox
)

class AssistantDialog(QDialog):
    """Popup dialog to choose prompt and generate result from clipboard text."""

    def __init__(self,
                 original_text: str,
                 prompts: Dict[str, str],
                 api_client,
                 clipboard_mgr,
                 parent: Optional[Widget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Clipboard Assistant (MVP)")
        self.setWindowFlag(Qt.WindowStaysOnTopHint, True)

        self.prompts = prompts
        self.api_client = api_client
        self.clipboard_mgr = clipboard_mgr
        self.original_text = original_text

        self._build_ui()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)

        layout.addWidget(QLabel("選擇一個動作，或切換『自訂』來輸入 Prompt："))

        # prompt choices
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        btn_row = QHBoxLayout()
        for name in self.prompts.keys():
            rb = QRadioButton(name, self)
            self.group.addButton(rb)
            btn_row.addWidget(rb)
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
        layout.addWidget(self.input_view)

        # actions row (Generate / Pretty JSON / Clear)
        act_row = QHBoxLayout()
        self.btn_generate = QPushButton("產生結果", self)
        self.btn_pretty = QPushButton("Pretty JSON", self)
        self.btn_clear = QPushButton("清空輸入", self)
        act_row.addWidget(self.btn_generate)
        act_row.addWidget(self.btn_pretty)
        act_row.addWidget(self.btn_clear)
        layout.addLayout(act_row)

        # result
        layout.addWidget(QLabel("結果："))
        self.output_view = QTextEdit(self)
        self.output_view.setReadOnly(True)
        self.output_view.setMinimumHeight(140)
        layout.addWidget(self.output_view)

        # bottom row
        bottom = QHBoxLayout()
        self.btn_copy = QPushButton("複製結果", self)
        self.btn_paste = QPushButton("直接貼上", self)
        self.btn_close = QPushButton("關閉", self)
        bottom.addWidget(self.btn_copy)
        bottom.addWidget(self.btn_paste)
        bottom.addStretch(1)
        bottom.addWidget(self.btn_close)
        layout.addLayout(bottom)

        # connections
        self.btn_generate.clicked.connect(self.on_generate)
        self.btn_pretty.clicked.connect(self.on_pretty_json)
        self.btn_clear.clicked.connect(lambda: self.input_view.clear())
        self.btn_copy.clicked.connect(self.on_copy)
        self.btn_paste.clicked.connect(self.on_paste)
        self.btn_close.clicked.connect(self.accept)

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
        name = self.current_prompt_name()
        if not name:
            QMessageBox.warning(self, "提示", "請先選擇一個動作（或自訂）。")
            return
        content = self.input_view.toPlainText().strip()
        if not content:
            QMessageBox.information(self, "提示", "沒有可處理的內容。")
            return

        prompt = self.build_prompt(name, content)

        try:
            result = self.api_client.generate(prompt)
        except Exception as e:
            result = f"[錯誤] 取得回應失敗：{e}"

        self.output_view.setPlainText(result)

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
