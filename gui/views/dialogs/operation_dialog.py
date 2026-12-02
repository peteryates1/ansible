from PySide6.QtCore import Qt, QTimer, Slot
from PySide6.QtWidgets import (
    QDialog, QVBoxLayout, QHBoxLayout,
    QTextEdit, QPushButton, QLabel,
)
from PySide6.QtGui import QFont, QTextCursor


# Seconds a successful operation's dialog stays up before closing itself.
AUTO_CLOSE_SECONDS = 2


class OperationDialog(QDialog):
    def __init__(self, title, worker, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(700, 450)
        self.setModal(True)

        self._worker = worker
        self._success = False

        layout = QVBoxLayout(self)

        self._status_label = QLabel("Running...")
        self._status_label.setStyleSheet("font-weight: bold; font-size: 14px;")
        layout.addWidget(self._status_label)

        self._log = QTextEdit()
        self._log.setReadOnly(True)
        self._log.setFont(QFont("monospace", 12))
        layout.addWidget(self._log)

        btn_layout = QHBoxLayout()
        btn_layout.addStretch()

        self._keep_open_btn = QPushButton("Keep open")
        self._keep_open_btn.setVisible(False)
        self._keep_open_btn.clicked.connect(self._stop_auto_close)
        btn_layout.addWidget(self._keep_open_btn)

        self._cancel_btn = QPushButton("Cancel")
        self._cancel_btn.clicked.connect(self._on_cancel)
        btn_layout.addWidget(self._cancel_btn)

        self._close_btn = QPushButton("Close")
        self._close_btn.setEnabled(False)
        self._close_btn.clicked.connect(self.accept)
        btn_layout.addWidget(self._close_btn)

        layout.addLayout(btn_layout)

        # Successful runs close themselves after a short countdown
        self._auto_close_remaining = 0
        self._auto_close_timer = QTimer(self)
        self._auto_close_timer.setInterval(1000)
        self._auto_close_timer.timeout.connect(self._on_auto_close_tick)

        # Connect worker signals
        self._worker.output_line.connect(self._on_output)
        self._worker.finished_signal.connect(self._on_finished)
        self._worker.start()

    @property
    def success(self):
        return self._success

    @Slot(str)
    def _on_output(self, line):
        self._log.moveCursor(QTextCursor.End)
        self._log.insertPlainText(line)
        self._log.moveCursor(QTextCursor.End)

    @Slot(int, str)
    def _on_finished(self, return_code, message):
        self._success = return_code == 0
        if return_code == 0:
            self._status_label.setText(f"Completed: {message}")
            self._status_label.setStyleSheet(
                "font-weight: bold; font-size: 14px; color: #4CAF50;"
            )
        else:
            self._status_label.setText(f"Failed: {message}")
            self._status_label.setStyleSheet(
                "font-weight: bold; font-size: 14px; color: #F44336;"
            )
        self._cancel_btn.setEnabled(False)
        self._close_btn.setEnabled(True)
        self._close_btn.setFocus()

        if self._success:
            self._completed_text = self._status_label.text()
            self._auto_close_remaining = AUTO_CLOSE_SECONDS
            self._show_auto_close_countdown()
            self._keep_open_btn.setVisible(True)
            self._auto_close_timer.start()

    def _show_auto_close_countdown(self):
        self._status_label.setText(
            f"{self._completed_text} \u2014 closing in {self._auto_close_remaining}s"
        )

    @Slot()
    def _on_auto_close_tick(self):
        self._auto_close_remaining -= 1
        if self._auto_close_remaining <= 0:
            self._auto_close_timer.stop()
            self.accept()
            return
        self._show_auto_close_countdown()

    @Slot()
    def _stop_auto_close(self):
        self._auto_close_timer.stop()
        self._status_label.setText(self._completed_text)
        self._keep_open_btn.setVisible(False)

    @Slot()
    def _on_cancel(self):
        self._worker.cancel()

    def closeEvent(self, event):
        if self._worker.isRunning():
            self._worker.cancel()
            self._worker.wait(3000)
        super().closeEvent(event)
