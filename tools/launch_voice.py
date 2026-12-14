"""Native Windows window for the two-dimensional voice assistant."""

from __future__ import annotations

import queue
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, ttk

from voice_avatar import VoiceAvatar
from voice_service import VoiceService
from voice_theme import Surface, button_style, dark_titlebar, load_font, rounded_image

PAPER = "#0b0b0b"
PANEL = "#151515"
INK = "#f5f5f5"
MUTED = "#ababab"
LINE = "#383838"
PALE = "#242424"
TRANSCRIPT = "#101010"
ACCENT = "#e8e8e8"
DEFAULT_DEVICE = "По умолчанию в Windows"
ASR_NAMES = {"sherpa": "sherpa-onnx · быстрый", "whisper": "Whisper"}
JOURNAL_PAGE_SIZE = 20
STATES = {
    "idle": "Готов к разговору",
    "standing_up": "Начинаю разговор",
    "listening": "Слушаю вас",
    "transcribing": "Распознаю вопрос",
    "thinking": "Готовлю ответ",
    "speaking": "Отвечаю",
    "sitting_down": "Завершаю разговор",
}


class VoiceWindow:
    def __init__(self, window: tk.Tk, service: VoiceService, art: Path, *, kiosk: bool = False) -> None:
        self.window = window
        self.service = service
        self.kiosk = kiosk
        self.health = {}
        self.admin = False
        self.provider_settings = None
        self.audio_settings = None
        self.journal_page = None
        self.busy = False
        self.online = False
        self.state = "idle"
        self.session_id = None
        self.evidence = []
        self.sources_popup = None
        self.warning_seconds = 0
        self.settings = None
        self.hint = "Запускаю голосовой сервис…"
        self.art = art
        self.font = load_font(window, art.parent / "fonts")

        window.title("AI-деканат")
        window.geometry("1140x682")
        window.minsize(975, 650)
        window.configure(bg=PAPER)
        if kiosk:
            window.attributes("-fullscreen", True)
            window.protocol("WM_DELETE_WINDOW", lambda: None)
            window.bind("<Control-Alt-a>", self.open_staff_keyboard)
            window.bind("<Control-Alt-A>", self.open_staff_keyboard)
            window.bind("<Control-Alt-F10>", self.open_staff_keyboard)
        else:
            window.protocol("WM_DELETE_WINDOW", window.destroy)
        self.style_controls()
        self.build()
        icon = rounded_image(window, PALE, "#606060")
        for x, height in zip((10, 15, 20, 25, 30), (8, 14, 22, 14, 8), strict=True):
            icon.put(ACCENT, to=(x, 22 - height // 2, x + 3, 22 + height // 2))
        window.iconphoto(True, icon)
        dark_titlebar(window)
        window.bind("<Destroy>", self.stop_poll, add="+")
        self.poll_job = window.after(20, self.poll)

    def label(self, parent, text="", *, size=11, color=INK, bg=PANEL, bold=False, **options):
        return tk.Label(parent, text=text, font=(self.font, size, "bold" if bold else "normal"),
                        bg=bg, fg=color, anchor="w", justify="left", **options)

    def button(self, parent, text, command, *, primary=False, large=False):
        style = "Primary.Voice.TButton" if primary else "Secondary.Voice.TButton"
        return ttk.Button(parent, text=text, command=command, cursor="hand2",
                          style=f"Large.{style}" if large else style)

    def style_controls(self):
        style = ttk.Style(self.window)
        style.theme_use("clam")
        style.configure(".", background=PANEL, foreground=INK)
        button_font = (self.font, 10, "bold")
        secondary = {
            "normal": (PALE, LINE, INK),
            "hover": ("#353535", "#bcbcbc", INK),
            "pressed": (TRANSCRIPT, LINE, INK),
            "focus": (PALE, ACCENT, INK),
            "disabled": (PANEL, LINE, MUTED),
        }
        self.button_images = [
            *button_style(
                style, self.window, "Primary.Voice.TButton", button_font, background=PANEL,
                normal=("#ededed", "#ededed", PAPER),
                hover=("#ffffff", "#ffffff", PAPER),
                pressed=("#cfcfcf", "#cfcfcf", PAPER),
                focus=("#ededed", "#a0a0a0", PAPER),
                disabled=(PALE, LINE, MUTED),
            ),
            *button_style(
                style, self.window, "Secondary.Voice.TButton", button_font, background=PANEL, **secondary,
            ),
            *button_style(
                style, self.window, "Header.Voice.TButton", button_font, background=PAPER, **secondary,
            ),
        ]
        for variant in ("Primary", "Secondary"):
            style.configure(f"Large.{variant}.Voice.TButton", font=(self.font, 12, "bold"),
                            padding=(22, 16))
        style.configure("TNotebook", background=PANEL, borderwidth=0)
        style.configure("TNotebook.Tab", font=button_font, foreground=MUTED,
                        background=PAPER, padding=(12, 8), borderwidth=0)
        style.map("TNotebook.Tab", background=[("selected", PALE), ("active", PALE)],
                  foreground=[("selected", ACCENT)])
        style.configure("TCombobox", padding=6, arrowcolor=ACCENT, bordercolor=LINE,
                        background=PALE, fieldbackground=PAPER, foreground=INK)
        style.map("TCombobox", fieldbackground=[("readonly", PAPER)], foreground=[("readonly", INK)])
        self.window.option_add("*TCombobox*Listbox.background", PALE)
        self.window.option_add("*TCombobox*Listbox.foreground", INK)
        self.window.option_add("*TCombobox*Listbox.selectBackground", ACCENT)
        self.window.option_add("*TCombobox*Listbox.selectForeground", PAPER)
        style.configure("Treeview", background=PANEL, fieldbackground=PANEL,
                        foreground=INK, rowheight=30, font=(self.font, 10), borderwidth=0)
        style.configure("Treeview.Heading", foreground=ACCENT, background=PALE, relief="flat",
                        font=button_font, padding=(7, 6))
        style.map("Treeview", background=[("selected", PALE)], foreground=[("selected", INK)])
        style.configure("Vertical.TScrollbar", background=LINE, troughcolor=PANEL,
                        borderwidth=0, arrowsize=11)

    def entry(self, parent, **options):
        return tk.Entry(parent, bg=PAPER, fg=INK, insertbackground=INK, font=(self.font, 11),
                        relief="flat", borderwidth=7, highlightthickness=1, highlightcolor=ACCENT,
                        highlightbackground=LINE, **options)

    @staticmethod
    def signal(canvas, *, center_x, center_y, step, heights, color, width):
        bars = []
        x = center_x - (len(heights) - 1) * step / 2
        for height in heights:
            bars.append(canvas.create_line(x, center_y - height / 2, x, center_y + height / 2,
                                           width=width, capstyle="round", fill=color))
            x += step
        return bars

    def build(self):
        header = tk.Frame(self.window, bg=PAPER, padx=29, pady=12)
        header.pack(fill="x")
        logo = tk.Canvas(header, width=43, height=43, bg=PAPER, highlightthickness=0)
        logo.create_oval(1, 1, 42, 42, fill=PALE, outline="#606060")
        self.signal(logo, center_x=21, center_y=21, step=4, heights=(10, 17, 24, 17, 10),
                    color=ACCENT, width=2)
        logo.pack(side="left", padx=(0, 12))
        self.label(header, "AI-деканат", size=17, bg=PAPER, bold=True).pack(side="left")
        self.settings_button = self.button(header, "Настройки", self.open_settings)
        self.settings_button.configure(style="Header.Voice.TButton")
        if not self.kiosk:
            self.settings_button.pack(side="right")
        self.mode = self.label(header, size=10, bg=PAPER, color=MUTED)
        self.mode.pack(side="right", padx=16)

        body = tk.Frame(self.window, bg=PAPER)
        body.pack(fill="both", expand=True, padx=27, pady=(6, 24))
        body.columnconfigure(1, weight=1)
        body.rowconfigure(0, weight=1)
        stage = Surface(body, outside=PAPER, inside=PANEL, border=LINE, padding=15)
        stage.grid(row=0, column=0, sticky="nsew", padx=(0, 16))
        visual = tk.Frame(stage.content, bg=PANEL)
        visual.pack(expand=True)
        self.avatar = VoiceAvatar(visual, self.art, corner_color=PANEL)
        self.avatar.pack(pady=(0, 8))
        state_line = tk.Frame(visual, bg=PANEL)
        state_line.pack(fill="x", padx=11, pady=(13, 1))
        self.state_light = tk.Canvas(state_line, width=19, height=19, bg=PANEL, highlightthickness=0)
        self.state_light.create_oval(1, 1, 18, 18, fill=PALE, outline="")
        self.state_light.create_oval(6, 6, 13, 13, fill=INK, outline="", tags="dot")
        self.state_light.pack(side="left", padx=(0, 8))
        self.status = self.label(state_line, size=13, bold=True)
        self.status.pack(side="left", fill="x", expand=True)
        self.detail = self.label(visual, size=10, color=MUTED, wraplength=376)
        self.detail.pack(fill="x", padx=38, pady=(1, 4))

        answer = Surface(body, outside=PAPER, inside=PANEL, border=LINE, padding=24)
        answer.grid(row=0, column=1, sticky="nsew")
        inside = answer.content
        self.label(inside, "Чем помочь?", size=31, bold=True).pack(fill="x", pady=(3, 17))
        self.question_block = tk.Frame(inside, bg=PALE, padx=13, pady=8)
        self.label(self.question_block, "Ваш вопрос", size=9, color=ACCENT, bg=PALE,
                   bold=True).pack(fill="x", pady=(0, 3))
        self.question = self.label(self.question_block, size=11, bg=PALE, width=1, wraplength=330)
        self.question.pack(fill="x")
        self.question.bind("<Configure>", lambda event: self.question.configure(
            wraplength=max(120, event.width)))

        self.transcript = Surface(inside, outside=PANEL, inside=TRANSCRIPT, border=LINE,
                                  padding=10, radius=15)
        self.transcript.pack(fill="both", expand=True, pady=(0, 17))
        self.reply_title = self.label(self.transcript.content, "Ответ", size=10, color=ACCENT,
                                      bg=TRANSCRIPT, bold=True)
        transcript_body = tk.Frame(self.transcript.content, bg=TRANSCRIPT)
        transcript_body.pack(fill="both", expand=True)
        self.answer = tk.Text(
            transcript_body, wrap="word", height=4, width=15, font=(self.font, 15),
            spacing1=1, spacing3=10, bg=TRANSCRIPT, fg=INK, borderwidth=0,
            highlightthickness=0, padx=16, pady=3, selectbackground=PALE, selectforeground=INK,
        )
        scrollbar = ttk.Scrollbar(transcript_body, command=self.answer.yview)
        self.answer.pack(side="left", fill="both", expand=True)

        def update_scroll(first, last):
            scrollbar.set(first, last)
            needs_scroll = float(first) > 0 or float(last) < 1
            if needs_scroll and not scrollbar.winfo_manager():
                scrollbar.pack(side="right", fill="y", pady=6, before=self.answer)
            elif not needs_scroll:
                scrollbar.pack_forget()

        self.answer.configure(yscrollcommand=update_scroll)
        self.empty_conversation = tk.Frame(transcript_body, bg=TRANSCRIPT)
        signal = tk.Canvas(self.empty_conversation, width=94, height=94, bg=TRANSCRIPT,
                           highlightthickness=0)
        signal.create_oval(3, 3, 91, 91, outline="#333333", width=1)
        signal.create_oval(12, 12, 82, 82, fill="#1e1e1e", outline="#555555")
        self.signal(signal, center_x=47, center_y=47, step=7, heights=(10, 20, 33, 24, 13),
                    color=ACCENT, width=3)
        signal.pack()
        self.empty_hint = self.label(self.empty_conversation, size=11, color=MUTED, bg=TRANSCRIPT)
        self.empty_hint.pack(pady=(9, 0))
        self.set_answer("")

        buttons = tk.Frame(inside, bg=PANEL)
        buttons.pack(fill="x")
        buttons.columnconfigure(0, weight=1)
        self.start_button = self.button(buttons, "Начать разговор", self.start, primary=True, large=True)
        self.start_button.grid(row=0, column=0, sticky="ew")
        self.finish_button = self.button(buttons, "Завершить разговор", lambda: self.send("finish"), large=True)
        self.finish_button.grid(row=0, column=0, sticky="ew")
        self.sources_button = self.button(buttons, "Источники", self.show_sources)
        self.sources_button.grid(row=0, column=1, sticky="ns", padx=(9, 0))
        self.update_controls()

    def set_question(self, text):
        if text:
            self.question.configure(text=text)
            self.question_block.pack(fill="x", pady=(0, 10), before=self.transcript)
        else:
            self.question_block.pack_forget()

    def set_answer(self, text):
        self.answer.config(state="normal")
        self.answer.delete("1.0", "end")
        self.answer.insert("1.0", text)
        self.answer.config(state="disabled")
        if text:
            self.empty_conversation.place_forget()
            self.reply_title.pack(fill="x", padx=16, pady=(12, 6), before=self.answer.master)
        else:
            self.reply_title.pack_forget()
            self.empty_conversation.place(relx=.5, rely=.5, anchor="center")

    def update_controls(self):
        idle = self.state == "idle"
        ready = self.health.get("setup_step") == "ready" and self.online
        self.mode.config(text="Демонстрационная база" if self.health.get("demo_knowledge") else "")
        self.status.config(text=STATES[self.state] if ready else
                           "Требуется настройка" if self.online else "Голосовой сервис")
        activity = "#808080" if not ready else INK if idle or self.warning_seconds else ACCENT
        self.state_light.itemconfigure("dot", fill=activity)
        empty_hint = ("Спросите о справке или часах приёма" if idle else
                      "Можно задавать вопрос" if self.state == "listening" else "")
        self.empty_hint.configure(text=empty_hint)
        detail = (f"Разговор завершится через {self.warning_seconds} с." if self.warning_seconds
                  else self.hint or self.health.get("setup_issue") or "")
        self.detail.config(text=detail, fg=INK if self.warning_seconds else MUTED)
        self.start_button.config(state="normal" if idle and ready and not self.busy else "disabled")
        self.finish_button.config(state="normal" if not idle and self.online else "disabled")
        self.sources_button.config(state="normal" if self.evidence else "disabled")
        if idle:
            self.finish_button.grid_remove()
            self.start_button.grid()
        else:
            self.start_button.grid_remove()
            self.finish_button.grid()
        if self.evidence:
            self.sources_button.grid()
        else:
            self.sources_button.grid_remove()
        self.settings_button.config(state="normal" if self.online and idle and not self.busy else "disabled")

    def start(self):
        self.hint = ""
        self.set_question("")
        self.set_answer("")
        self.evidence = []
        self.start_button.config(state="disabled")
        self.service.send({"type": "start", "avatar_configured": True})

    def send(self, name):
        self.service.send({"type": name, "session_id": self.session_id})

    def poll(self):
        self.poll_job = None
        try:
            while True:
                self.handle(*self.service.events.get_nowait())
        except queue.Empty:
            pass
        self.poll_job = self.window.after(20, self.poll)

    def stop_poll(self, event):
        if event.widget is self.window and self.poll_job is not None:
            self.window.after_cancel(self.poll_job)
            self.poll_job = None

    def handle(self, name, event):
        if name == "health":
            signed_in = self.admin
            self.health, self.admin = event
            if not self.admin:
                self.provider_settings = None
                self.audio_settings = None
                self.journal_page = None
            if not self.online:
                self.hint = ""
            self.online, self.busy = True, False
            if self.settings and self.admin != signed_in:
                self.render_settings()
            if self.settings and self.admin:
                self.update_audio_controls()
                self.update_journal_controls()
        elif name == "provider_settings":
            self.provider_settings = event
            if self.settings and self.admin:
                self.render_settings()
        elif name == "audio_settings":
            if self.settings and self.admin:
                self.audio_settings = event
                self.render_audio()
        elif name == "journal_page":
            if self.settings and self.admin:
                self.journal_page = event
                self.render_journal_page()
        elif name == "notice":
            self.hint = event
            if self.settings:
                self.settings_status.config(text=event)
        elif name == "offline":
            self.online, self.busy = False, False
            self.warning_seconds = 0
            self.hint = event
            self.avatar.reset()
            if self.settings:
                self.close_settings()
            if self.kiosk:
                self.window.after(3000, self.window.destroy)
        else:
            data = event["payload"]
            if name in {"state", "snapshot"}:
                self.state = data["state"]
                self.session_id = event["session_id"]
                if name == "snapshot" or self.state != "listening":
                    self.warning_seconds = data.get("warning_seconds", 0)
                if self.state == "idle":
                    self.avatar.reset()
                elif self.state in {"listening", "sitting_down"}:
                    self.avatar.stop_speech()
                self.avatar.set_engagement(self.state)
            elif name == "avatar":
                session = event["session_id"]
                self.avatar.move(data["action"] == "stand", lambda: self.service.send(
                    {"type": "avatar_ready", "session_id": session},
                ))
            elif name == "mouth_track":
                self.avatar.prepare_speech(event["turn_id"], data["shapes"], data["step"])
            elif name == "mouth_refine":
                self.avatar.refine_speech(event["turn_id"], data["shapes"], data["step"])
            elif name == "playback_clock":
                self.avatar.start_speech(event["turn_id"], data["starts_at"])
            elif name == "playback_stop":
                self.avatar.stop_speech()
            elif name == "transcript":
                self.set_question(data["text"])
                self.set_answer("")
                self.evidence = []
                self.close_sources()
            elif name == "answer":
                self.set_answer(data["answer"]["answer_text"])
                self.evidence = data["sources"]
            elif name in {"error", "command_error", "clarify"}:
                self.hint = data.get("message", data.get("text", ""))
            elif name == "cleared":
                self.warning_seconds = 0
                self.set_question("")
                self.set_answer("")
                self.evidence = []
                self.close_sources()
            elif name == "idle_warning":
                self.warning_seconds = data["seconds"] if data["visible"] else 0
        self.update_controls()

    def show_sources(self):
        if self.sources_popup:
            self.sources_popup.lift()
            return
        popup = tk.Toplevel(self.window, bg=PAPER)
        self.sources_popup = popup
        popup.title("Источники ответа")
        popup.geometry("610x400")
        popup.protocol("WM_DELETE_WINDOW", self.close_sources)
        content = tk.Frame(popup, bg=PANEL)
        content.pack(fill="both", expand=True, padx=14, pady=14)
        scrollbar = ttk.Scrollbar(content)
        scrollbar.pack(side="right", fill="y")
        description = tk.Text(content, wrap="word", padx=20, pady=17, bg=PANEL, fg=INK,
                              font=(self.font, 11), relief="flat", spacing3=7, yscrollcommand=scrollbar.set)
        description.pack(side="left", fill="both", expand=True)
        scrollbar.config(command=description.yview)
        description.tag_configure("title", foreground=ACCENT, font=(self.font, 12, "bold"))
        description.tag_configure("label", foreground=MUTED, font=(self.font, 10))
        for source in self.evidence:
            description.insert("end", f"{source['document_title']} · {source['locator']}\n", "title")
            description.insert("end", f"{source['source_label']}\n", "label")
            description.insert("end", f"{source['text']}\n\n")
        description.config(state="disabled")
        dark_titlebar(popup)

    def close_sources(self):
        if self.sources_popup:
            self.sources_popup.destroy()
            self.sources_popup = None

    def open_settings(self):
        if self.settings:
            self.settings.lift()
            return
        self.settings = tk.Toplevel(self.window, bg=PAPER)
        self.settings.title("Настройки сотрудника")
        self.settings_layout = None
        self.settings.transient(self.window)
        self.settings.protocol("WM_DELETE_WINDOW", self.close_settings)
        self.settings_content = tk.Frame(self.settings, bg=PANEL, padx=17, pady=15)
        self.settings_content.pack(fill="both", expand=True, padx=16, pady=16)
        self.settings_status = self.label(self.settings, bg=PAPER, color=MUTED, wraplength=500)
        self.settings_status.pack(fill="x", padx=23, pady=(0, 18))
        self.render_settings()
        dark_titlebar(self.settings)

    def open_staff_keyboard(self, _event):
        if self.online and self.state == "idle" and not self.busy:
            self.open_settings()
        return "break"

    def close_settings(self):
        should_logout = self.admin or self.busy
        self.settings.destroy()
        self.settings = None
        self.audio_settings = None
        self.journal_page = None
        if should_logout:
            self.admin = False
            self.provider_settings = None
            self.busy = True
            self.update_controls()
            self.service.setup("logout")

    def render_settings(self):
        if self.settings_layout != self.admin:
            width, height = (660, 650) if self.admin else (
                500, 324 if self.health.get("setup_step") == "password" else 270
            )
            x = self.window.winfo_rootx() + (self.window.winfo_width() - width) // 2
            y = self.window.winfo_rooty() + (self.window.winfo_height() - height) // 2
            geometry = f"{width}x{height}"
            if x >= 0 and y >= 0:
                geometry += f"+{x}+{y}"
            minimum = (560, 610) if self.admin else (440, height)
            self.settings.minsize(*minimum)
            self.settings.geometry(geometry)
            self.settings_status.configure(wraplength=500 if self.admin else 410)
            self.settings_layout = self.admin
        for child in self.settings_content.winfo_children():
            child.destroy()
        panel = self.settings_content
        self.label(panel, "Настройки сотрудника", size=20, bold=True).pack(fill="x", pady=(0, 15))
        if not self.admin:
            creating = self.health.get("setup_step") == "password"
            if self.kiosk and creating:
                self.label(panel, "Администратор Windows должен подготовить пароль сотрудника.",
                           color=MUTED, wraplength=420).pack(fill="x")
                return
            self.label(panel, "Придумайте пароль от 10 символов." if creating else
                       "Введите пароль сотрудника.", color=MUTED).pack(fill="x", pady=(0, 6))
            password = self.entry(panel, show="•")
            password.pack(fill="x", pady=5)
            password.focus_set()
            confirmation = self.entry(panel, show="•")
            if creating:
                confirmation.pack(fill="x", pady=5)

            def submit():
                value = password.get()
                if creating and (len(value) < 10 or value != confirmation.get()):
                    self.settings_status.config(text="Введите одинаковый пароль из 10 или более символов.")
                    return
                if value:
                    self.run_setup("create" if creating else "login", value)
                    password.delete(0, "end")
                    confirmation.delete(0, "end")

            self.button(panel, "Создать пароль и войти" if creating else "Войти", submit,
                        primary=True).pack(anchor="w", pady=8)
            password.bind("<Return>", lambda _event: submit())
            confirmation.bind("<Return>", lambda _event: submit())
            return

        tabs = ttk.Notebook(panel)
        tabs.pack(fill="both", expand=True)
        provider = tk.Frame(tabs, bg=PANEL, padx=14, pady=12)
        knowledge = tk.Frame(tabs, bg=PANEL, padx=14, pady=12)
        self.audio_panel = tk.Frame(tabs, bg=PANEL, padx=14, pady=12)
        journal = tk.Frame(tabs, bg=PANEL, padx=14, pady=12)
        tabs.add(provider, text="Сервис ответов")
        tabs.add(knowledge, text="База знаний")
        tabs.add(self.audio_panel, text="Звук")
        tabs.add(journal, text="Журнал")
        self.render_provider(provider)
        self.button(knowledge, "Установить демонстрационную базу",
                    lambda: self.run_setup("demo")).pack(anchor="w", pady=3)
        self.button(knowledge, "Загрузить ZIP с базой", self.choose_knowledge).pack(anchor="w", pady=3)
        self.render_audio()
        self.build_journal(journal)

        def load_tab(_event):
            if tabs.select() == str(self.audio_panel) and self.audio_settings is None:
                self.run_setup("load_audio")
            elif tabs.select() == str(journal) and self.journal_page is None:
                self.run_setup("journal", 0)

        tabs.bind("<<NotebookTabChanged>>", load_tab)

    def render_audio(self):
        panel = self.audio_panel
        for child in panel.winfo_children():
            child.destroy()
        self.audio_values = {}
        self.audio_buttons = []
        if self.audio_settings is None:
            self.button(panel, "Загрузить устройства",
                        lambda: self.run_setup("load_audio")).pack(anchor="w")
            return
        for kind, title in (("input", "Микрофон"), ("output", "Динамики")):
            field = f"{kind}_device"
            labels = {DEFAULT_DEVICE: ""}
            for device in sorted(self.audio_settings["devices"], key=lambda row: (
                row["host_api"] != "Windows WASAPI", row["name"].casefold(),
            )):
                if device[f"selectable_{kind}"]:
                    labels[device["selection"]] = device["selection"]
            saved = self.audio_settings[field]
            selected = saved or DEFAULT_DEVICE
            if saved and saved not in labels:
                selected = f"{saved} (недоступно)"
                labels[selected] = saved
            self.label(panel, title, bold=True).pack(fill="x", pady=(0, 4))
            combo = ttk.Combobox(panel, state="readonly", values=list(labels), font=(self.font, 10))
            combo.set(selected)
            combo.pack(fill="x", pady=(0, 12))
            combo.bind("<<ComboboxSelected>>", lambda _event: self.update_audio_controls())
            self.audio_values[field] = (combo, labels)
        engine = self.audio_settings["asr_engine"]
        engines = {ASR_NAMES["whisper"]: "whisper"}
        if self.audio_settings["sherpa_available"] or engine == "sherpa":
            engines[ASR_NAMES["sherpa"]] = "sherpa"
        self.label(panel, "Распознавание речи", bold=True).pack(fill="x", pady=(0, 4))
        recognizer = ttk.Combobox(panel, state="readonly", values=list(engines), font=(self.font, 10))
        recognizer.set(ASR_NAMES[engine])
        recognizer.pack(fill="x", pady=(0, 12))
        recognizer.bind("<<ComboboxSelected>>", lambda _event: self.update_audio_controls())
        self.audio_values["asr_engine"] = (recognizer, engines)
        self.audio_hint = self.label(panel, color=MUTED, wraplength=430)
        self.audio_hint.pack(fill="x", pady=(0, 9))
        actions = tk.Frame(panel, bg=PANEL)
        actions.pack(fill="x", pady=(0, 8))
        self.audio_save = self.button(actions, "Сохранить выбор",
                                      lambda: self.run_setup("save_audio", self.selected_audio()), primary=True)
        self.audio_save.pack(side="left", padx=(0, 7))
        self.button(actions, "Обновить список", lambda: self.run_setup("load_audio")).pack(side="left")
        tests = tk.Frame(panel, bg=PANEL)
        tests.pack(fill="x")
        for title, action in (("Проверить микрофон", "microphone"), ("Проверить динамики", "speaker")):
            button = self.button(tests, title, lambda action=action: self.run_setup(action))
            button.pack(side="left", padx=(0, 7))
            self.audio_buttons.append(button)
        self.update_audio_controls()

    def selected_audio(self):
        return {field: labels[combo.get()] for field, (combo, labels) in self.audio_values.items()}

    def update_audio_controls(self):
        if not self.audio_values:
            return
        saved = {field: self.audio_settings[field] for field in self.audio_values}
        changed = self.selected_audio() != saved
        restart = self.health.get("restart_required", False)
        if restart:
            message = "Перезапустите приложение, чтобы применить сохранённый выбор."
        elif changed:
            message = "Сохраните настройки звука."
        elif self.audio_settings["active_asr_engine"] != self.audio_settings["asr_engine"]:
            message = "sherpa-onnx недоступен. Сейчас работает Whisper."
        else:
            message = self.audio_settings["message"] or self.health.get("audio_error", "")
        self.audio_hint.config(text=message)
        self.audio_save.config(state="normal" if changed and not self.busy else "disabled")
        for button in self.audio_buttons:
            button.config(state="normal" if not (changed or restart or self.busy)
                          and self.health.get("audio_device_ready") else "disabled")

    def build_journal(self, panel):
        toolbar = tk.Frame(panel, bg=PANEL)
        toolbar.pack(fill="x", pady=(0, 7))
        self.journal_previous = self.button(toolbar, "Назад", lambda: self.run_setup(
            "journal", max(0, self.journal_page["offset"] - JOURNAL_PAGE_SIZE)))
        self.journal_previous.pack(side="left")
        self.journal_next = self.button(toolbar, "Далее", lambda: self.run_setup(
            "journal", self.journal_page["offset"] + JOURNAL_PAGE_SIZE))
        self.journal_next.pack(side="left", padx=6)
        self.button(toolbar, "Обновить", lambda: self.run_setup("journal", 0)).pack(side="right")
        self.journal_position = self.label(toolbar, color=MUTED)
        self.journal_position.pack(side="left", padx=5)
        listing = tk.Frame(panel, bg=PANEL)
        listing.pack(fill="x")
        self.journal_rows = ttk.Treeview(listing, columns=("time", "question"), show="headings",
                                         height=6, selectmode="browse")
        self.journal_rows.heading("time", text="Время")
        self.journal_rows.heading("question", text="Вопрос")
        self.journal_rows.column("time", width=150, stretch=False)
        self.journal_rows.column("question", width=255)
        self.journal_rows.pack(side="left", fill="x", expand=True)
        rows_scroll = ttk.Scrollbar(listing, command=self.journal_rows.yview)
        rows_scroll.pack(side="right", fill="y")
        self.journal_rows.config(yscrollcommand=rows_scroll.set)
        self.journal_rows.bind("<<TreeviewSelect>>", self.show_journal_entry)
        details = tk.Frame(panel, bg=PANEL)
        details.pack(fill="both", expand=True, pady=(8, 0))
        self.journal_details = tk.Text(details, height=6, wrap="word", bg=TRANSCRIPT, fg=INK,
                                       font=(self.font, 10), padx=10, pady=8, state="disabled",
                                       relief="flat", highlightthickness=1, highlightbackground=LINE)
        self.journal_details.pack(side="left", fill="both", expand=True)
        detail_scroll = ttk.Scrollbar(details, command=self.journal_details.yview)
        detail_scroll.pack(side="right", fill="y")
        self.journal_details.config(yscrollcommand=detail_scroll.set)
        self.render_journal_page()

    def update_journal_controls(self):
        page = self.journal_page
        self.journal_previous.config(state="normal" if page and page["offset"] and not self.busy else "disabled")
        self.journal_next.config(state="normal" if page and page["has_more"] and not self.busy else "disabled")
        self.journal_position.config(text=f"Страница {page['offset'] // JOURNAL_PAGE_SIZE + 1}" if page else "")

    def render_journal_page(self):
        self.journal_rows.delete(*self.journal_rows.get_children())
        rows = self.journal_page["items"] if self.journal_page else []
        for index, entry in enumerate(rows):
            try:
                stamp = datetime.fromisoformat(entry["created_at"]).astimezone().strftime("%d.%m.%Y %H:%M")
            except ValueError:
                stamp = entry["created_at"]
            question = " ".join(entry["question"].split()) or "Речь не распознана"
            self.journal_rows.insert("", "end", iid=str(index), values=(stamp, question))
        self.update_journal_controls()
        if rows:
            self.journal_rows.selection_set("0")
            self.show_journal_entry()
        else:
            self.set_journal_details("Записей за последние 30 дней пока нет." if self.journal_page
                                     else "Журнал загрузится при открытии вкладки.")

    def set_journal_details(self, text):
        self.journal_details.config(state="normal")
        self.journal_details.delete("1.0", "end")
        self.journal_details.insert("1.0", text)
        self.journal_details.config(state="disabled")

    def show_journal_entry(self, _event=None):
        selection = self.journal_rows.selection()
        if not self.journal_page or not selection:
            return
        entry = self.journal_page["items"][int(selection[0])]
        details = [
            f"Вопрос\n{entry['question'] or 'Речь не распознана'}",
            f"Ответ\n{entry['answer'] or 'Ответа нет'}",
            f"Озвученный текст\n{entry['spoken_text'] or 'Воспроизведение не зарегистрировано'}",
            f"Сервис · {entry['provider']}   Результат · {entry['status']}"
            + ("   Ответ прерван" if entry["interrupted"] else ""),
        ]
        for source in entry["sources"]:
            details.append(f"{source['document_title']} · {source['locator']}\n"
                           f"{source['source_label']}\n{source['text']}")
        self.set_journal_details("\n\n".join(details))

    def render_provider(self, panel):
        config = self.provider_settings
        if config is None:
            self.label(panel, "Загрузка настроек сервиса…", color=MUTED).pack(anchor="w")
            return
        selection = tk.StringVar(panel, config["provider"])
        model = tk.StringVar(panel, config["api_model"])
        fallback = tk.BooleanVar(panel, config["api_fallback"])
        row = tk.Frame(panel, bg=PANEL)
        row.pack(fill="x")
        for value, label in (("codex", "Codex"), ("api", "OpenAI API")):
            tk.Radiobutton(row, text=label, variable=selection, value=value, bg=PANEL,
                           activebackground=PALE, activeforeground=INK, fg=INK, selectcolor=PALE,
                           font=(self.font, 11)).pack(side="left", padx=(0, 14))

        self.label(panel, "Название модели API", bold=True).pack(fill="x", pady=(8, 3))
        self.entry(panel, textvariable=model).pack(fill="x")
        fallback_checkbox = tk.Checkbutton(
            panel, text="Разрешить платный API при недоступности Codex", variable=fallback,
            bg=PANEL, activebackground=PALE, activeforeground=INK, fg=INK, selectcolor=PALE,
            font=(self.font, 10),
        )
        fallback_checkbox.pack(anchor="w", pady=(5, 4))

        def update_fallback(*_args):
            fallback_checkbox.config(state="normal" if selection.get() == "codex" else "disabled")

        selection.trace_add("write", update_fallback)
        update_fallback()

        def save():
            if (selection.get() == "api" or fallback.get()) and not model.get().strip():
                self.settings_status.config(text="Укажите имя модели, доступной вашему API-проекту.")
                return
            self.run_setup("save_provider", {
                "provider": selection.get(), "api_model": model.get().strip(), "api_fallback": fallback.get(),
            })

        self.button(panel, "Сохранить выбор", save, primary=True).pack(anchor="w", pady=(4, 10))
        self.label(panel, "Новый API-ключ", bold=True).pack(fill="x", pady=(4, 3))
        key_row = tk.Frame(panel, bg=PANEL)
        key_row.pack(fill="x")
        key = self.entry(key_row, show="•")
        key.pack(side="left", fill="x", expand=True)

        def save_key():
            value = key.get().strip()
            if self.busy:
                return
            if not value or len(value.encode("utf-8")) > 1024:
                self.settings_status.config(text="Введите действительный API-ключ.")
                return
            key.delete(0, "end")
            self.run_setup("api_key", value)

        self.button(key_row, "Сохранить ключ", save_key).pack(side="right", padx=(8, 0))
        tk.Frame(panel, bg=LINE, height=1).pack(fill="x", pady=12)
        actions = tk.Frame(panel, bg=PANEL)
        actions.pack(fill="x")
        self.button(actions, "Проверить сохранённый сервис",
                    lambda: self.run_setup("probe")).pack(side="left")
        self.button(actions, "Войти в Codex",
                    lambda: self.run_setup("codex")).pack(side="left", padx=(7, 0))

    def choose_knowledge(self):
        file = filedialog.askopenfilename(parent=self.settings, filetypes=[("База знаний ZIP", "*.zip")])
        if file:
            self.run_setup("import", Path(file))

    def run_setup(self, action, value=None):
        if not self.busy:
            self.busy = True
            self.update_controls()
            self.settings_status.config(text="Говорите в микрофон ближайшие три секунды…"
                                        if action == "microphone" else "Подождите…")
            if self.admin:
                self.update_audio_controls()
                self.update_journal_controls()
            self.service.setup(action, value)


def main(data: Path, install: Path, *, kiosk: bool = False) -> None:
    window = tk.Tk()
    service = VoiceService(data, install / "examples/knowledge")
    try:
        VoiceWindow(window, service, install / "desktop/voice/avatar-atlas.png", kiosk=kiosk)
        window.mainloop()
    finally:
        service.close()
