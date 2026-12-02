import shutil

from PySide6.QtCore import QThread, Signal


def ansible_playbook_cmd():
    """sudo prefix + absolute ansible-playbook path.

    sudo resets PATH to its secure_path, so an ansible-playbook installed in
    ~/.local/bin (pipx, pip --user) is found by the user but not by root.
    Resolve it in the user's PATH first and hand sudo the absolute path.
    """
    path = shutil.which('ansible-playbook')
    if path is None:
        raise FileNotFoundError(
            "ansible-playbook not found in PATH. Install it "
            "(sudo apt install ansible, or pipx install ansible)."
        )
    return ['sudo', path]


class BaseWorker(QThread):
    output_line = Signal(str)
    finished_signal = Signal(int, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._cancelled = False

    def cancel(self):
        self._cancelled = True
