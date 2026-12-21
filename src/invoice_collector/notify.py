"""Messages à l'utilisateur : fenêtre Windows non bloquante et notification de fin."""
from __future__ import annotations

import logging
import os
import subprocess
import threading

log = logging.getLogger(__name__)


def message(title: str, text: str) -> None:
    """Affiche une boîte de dialogue sans bloquer la collecte."""
    log.info("%s : %s", title, text)
    if os.name != "nt":
        return

    def _show():
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, text, title, 0x40 | 0x40000)  # info + premier plan

    threading.Thread(target=_show, daemon=True).start()


def toast(title: str, text: str) -> None:
    """Notification Windows discrète (silencieuse en cas d'échec)."""
    log.info("%s : %s", title, text)
    if os.name != "nt":
        return
    t = title.replace("'", "''")
    b = text.replace("'", "''")
    ps = (
        "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType=WindowsRuntime] > $null;"
        "$x = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02);"
        f"$n = $x.GetElementsByTagName('text'); $n.Item(0).AppendChild($x.CreateTextNode('{t}')) > $null;"
        f"$n.Item(1).AppendChild($x.CreateTextNode('{b}')) > $null;"
        "$app = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe';"
        "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($app).Show([Windows.UI.Notifications.ToastNotification]::new($x))"
    )
    try:
        subprocess.run(["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps],
                       timeout=20, capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception as e:  # pragma: no cover
        log.debug("toast impossible : %s", e)
