"""The JARVIS window: typed requests and typed confirmations while running in the background.

It is another way to type the same commands. A confirmation goes through the same
`/confirm <id>` command and AutomationController as the terminal. Nothing is filled in or
sent for the owner, and the window is not reachable from a network.
"""

from __future__ import annotations

import queue
import threading
from collections import deque
from collections.abc import Callable
from typing import Any

from jarvis.core.logging_config import get_logger
from jarvis.interfaces.cli import _CliSessionState, handle_typed, is_immediate
from jarvis.interfaces.tray import LOOKS

logger = get_logger("interfaces.window")

_BG, _PANEL, _TEXT, _GOLD, _DIM = "#12141a", "#1c1f28", "#ececf0", "#e0b248", "#a0a3ad"
_CONSOLE_ONLY = {"/mic-test", "/clear"}
_WS_EX_NOACTIVATE = 0x08000000


class WindowModel:
    """Everything the window shows and does, without any drawing, so it can be tested."""

    def __init__(self, session: _CliSessionState, on_exit: Callable[[], None]) -> None:
        self.session = session
        self._on_exit = on_exit
        self.out: queue.Queue[str] = queue.Queue(maxsize=2000)
        self.history: deque[str] = deque(maxlen=400)  # RAM only; gone when JARVIS closes.

    def write(self, text: str) -> None:
        self.history.append(text)
        try:
            self.out.put_nowait(text)
        except queue.Full:
            logger.info("The window text queue is full.")

    def clear_history(self) -> None:
        self.history.clear()
        while not self.out.empty():
            self.out.get_nowait()

    def approval(self) -> tuple[int, str, float] | None:
        """(id, what it will do, seconds left) for the waiting action."""
        auto = self.session._automation
        plan = auto.pending_plan if auto is not None else None
        if plan is None:
            return None
        left = plan.expires_at_mono - auto._clock()
        return (plan.request_id, plan.preview_text, left) if left > 0 else None

    def submit(self, text: str) -> None:
        text = text.strip()
        if not text:
            return
        self.write(f"You: {text}\n")
        command = text.split()[0].lower()
        if command in {"/exit", "/quit"} or text.lower() == "/wake off":
            self._on_exit()
        elif command in _CONSOLE_ONLY:
            self.write("JARVIS: That one works only in a terminal.\n")
        elif is_immediate(text, self.session):
            self._run(text)
        else:  # The window keeps responding while an answer is being written.
            threading.Thread(target=self._run, args=(text,), daemon=True).start()

    def _run(self, text: str) -> None:
        try:
            handle_typed(text, self.session, self.write)
        except Exception as exc:
            logger.exception("A typed request failed.")
            self.write(f"JARVIS: That failed ({type(exc).__name__}).\n")


class ControlWindow:
    """Drawn on demand on the main thread and destroyed when closed."""

    def __init__(self, model: WindowModel, *, visible: bool = True) -> None:
        import tkinter as tk
        from tkinter import ttk

        self.model = model
        self.closed = False
        root = self.root = tk.Tk()
        root.withdraw()
        root.title("JARVIS")
        root.configure(bg=_BG)
        root.geometry("560x460")
        root.minsize(420, 320)
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.bind("<Escape>", lambda _e: self.close())

        self.status = tk.Label(root, bg=_BG, fg=_GOLD, anchor="w", font=("Segoe UI", 11))
        self.status.pack(fill="x", padx=12, pady=(10, 4))
        self.approval = tk.Label(
            root, bg=_PANEL, fg=_TEXT, anchor="w", justify="left", wraplength=520,
            font=("Segoe UI", 11), padx=10, pady=8,
        )

        buttons = tk.Frame(root, bg=_BG)
        buttons.pack(side="bottom", fill="x", padx=12, pady=(4, 10))
        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure("J.TButton", background=_PANEL, foreground=_TEXT, borderwidth=0, padding=6)
        style.map("J.TButton", background=[("active", "#2c3040"), ("focus", "#2c3040")])
        for label, command in (
            ("Cancel waiting action", "/cancel"), ("Stop everything", "/stop"),
        ):
            ttk.Button(
                buttons, text=label, style="J.TButton",
                command=lambda c=command: self.model.submit(c),
            ).pack(side="left", padx=(0, 8))
        self.mic = ttk.Button(buttons, style="J.TButton", command=self._toggle_mic)
        self.mic.pack(side="left")

        entry_row = tk.Frame(root, bg=_BG)
        entry_row.pack(side="bottom", fill="x", padx=12, pady=4)
        tk.Label(entry_row, text="Type here:", bg=_BG, fg=_DIM, font=("Segoe UI", 10)).pack(
            side="left", padx=(0, 6)
        )
        self.entry = tk.Entry(
            entry_row, bg=_PANEL, fg=_TEXT, insertbackground=_GOLD, relief="flat",
            font=("Segoe UI", 12), highlightthickness=1, highlightcolor=_GOLD,
            highlightbackground=_PANEL,
        )
        self.entry.pack(side="left", fill="x", expand=True, ipady=5)
        self.entry.bind("<Return>", self._enter)

        self.log = tk.Text(
            root, bg=_BG, fg=_TEXT, relief="flat", wrap="word", state="disabled",
            font=("Segoe UI", 11), highlightthickness=0,
        )
        self.log.pack(fill="both", expand=True, padx=12, pady=4)
        while not model.out.empty():
            model.out.get_nowait()
        self._append("".join(model.history))
        self.refresh()
        if visible:
            self._show_quietly()

    def _show_quietly(self) -> None:
        """Appear on top without taking the keyboard from the program you are using."""
        import win32con
        import win32gui

        self.root.update_idletasks()
        self.root.attributes("-topmost", True)
        frame = win32gui.GetParent(self.root.winfo_id()) or self.root.winfo_id()
        style = win32gui.GetWindowLong(frame, win32con.GWL_EXSTYLE)
        win32gui.SetWindowLong(frame, win32con.GWL_EXSTYLE, style | _WS_EX_NOACTIVATE)
        self.root.deiconify()
        self.root.after(400, lambda: win32gui.SetWindowLong(frame, win32con.GWL_EXSTYLE, style))

    def _enter(self, _event: Any) -> str:
        text = self.entry.get()
        self.entry.delete(0, "end")
        self.model.submit(text)
        return "break"

    def _toggle_mic(self) -> None:
        runtime = self.model.session.runtime
        if runtime is not None:
            self.model.submit("/mic unmute" if not runtime.stream.is_open else "/mic mute")

    def _append(self, text: str) -> None:
        if text:
            self.log.configure(state="normal")
            self.log.insert("end", text)
            self.log.configure(state="disabled")
            self.log.see("end")

    def refresh(self) -> None:
        parts = []
        while not self.model.out.empty():
            parts.append(self.model.out.get_nowait())
        self._append("".join(parts))
        runtime = self.model.session.runtime
        if runtime is not None:
            self.status.configure(text=LOOKS[runtime.state][0])
            self.mic.configure(
                text="Mute microphone" if runtime.stream.is_open else "Unmute microphone"
            )
        waiting = self.model.approval()
        if waiting is None:
            self.approval.pack_forget()
        else:
            number, preview, left = waiting
            self.approval.configure(
                text=f"Waiting for you: {preview}\n"
                f"Type  /confirm {number}  and press Enter. {left:.0f} seconds left."
            )
            self.approval.pack(fill="x", padx=12, pady=4, after=self.status)

    def pump(self) -> None:
        """Handle clicks and keys, then redraw changed text."""
        self.refresh()
        self.root.update()

    def close(self) -> None:
        if not self.closed:
            self.closed = True
            self.root.destroy()
