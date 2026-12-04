import tkinter as tk
import webbrowser
from ctypes import WinDLL, wintypes
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Thread
from time import monotonic
from tkinter import filedialog, messagebox, ttk
from urllib.request import urlopen

from .db import DatabaseSetupError, Profile, check_database, database_engine
from .local_runtime import InstanceBusy, RUN_DIR, instance_lock, recent_log, record_event
from .runtime import RuntimeFailure, address, check_build, make_server, run_server

TITLE = "EnvMonitor · 运行控制台"
BG = "#f5f7fa"
CARD = "#ffffff"
TEXT = "#183247"
MUTED = "#526579"
TEAL = "#0f766e"
AMBER = "#9a5519"
FONT = "Microsoft YaHei UI"

STATUS = {
    "stopped": ("已停止", MUTED),
    "starting": ("启动中…", AMBER),
    "running": ("运行中", TEAL),
    "stopping": ("停止中…", AMBER),
    "restarting": ("重启中…", AMBER),
}


def theme(root: tk.Tk) -> None:
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure("TFrame", background=BG)
    style.configure("Card.TFrame", background=CARD, relief="flat", borderwidth=0)
    style.configure("TLabel", background=BG, foreground=TEXT, font=(FONT, 10))
    style.configure("Card.TLabel", background=CARD)
    style.configure("CardMuted.TLabel", background=CARD, foreground=MUTED)
    style.configure("Section.TLabel", background=CARD, foreground=TEXT, font=(FONT, 11, "bold"))
    style.configure("Brand.TLabel", foreground=TEXT, font=("Segoe UI", 20, "bold"))
    style.configure("Subtitle.TLabel", foreground=MUTED, font=(FONT, 10))
    style.configure("TButton", font=(FONT, 10), padding=(12, 7), background="#edf3f6",
                    foreground=TEXT, borderwidth=1, bordercolor="#d7e3e9")
    style.map("TButton", background=[("disabled", "#f3f6f8"), ("active", "#e0eaef")],
              foreground=[("disabled", "#748394")])
    style.configure("Primary.TButton", background=TEAL, foreground=CARD, bordercolor=TEAL)
    style.map("Primary.TButton", background=[("disabled", "#e8eeef"), ("active", "#115e59")],
              foreground=[("disabled", "#708485"), ("!disabled", CARD)])


class Console:
    def __init__(self, root: tk.Tk, profile: Profile, port: int):
        self.root = root
        self.profile = profile
        self.port = port
        self.url = address(port)
        self.events: SimpleQueue[tuple[str, str, str]] = SimpleQueue()
        self.worker = None
        self.server = None
        self.deadline = 0.0
        self.next_probe = 0.0
        self.phase = "stopped"
        self.restart_pending = False
        self.open_on_ready = True
        self.closing = False
        self.log_open = False
        self.notice = tk.StringVar()
        self.build_window()
        self.set_phase("stopped")
        self.check_db()
        root.after(120, self.poll)
        record_event(f"运行控制台已打开 [{profile}]。")

    def build_window(self):
        root = self.root
        root.title(TITLE)
        root.configure(background=BG)
        root.protocol("WM_DELETE_WINDOW", self.close)
        theme(root)

        panel = ttk.Frame(root, padding=(22, 18, 22, 16))
        panel.pack(fill="both", expand=True)
        panel.columnconfigure(0, weight=1)
        brand = ttk.Frame(panel)
        brand.grid(row=0, column=0, sticky="ew", pady=(0, 15))
        mark = tk.Label(brand, text="E", font=("Segoe UI", 18, "bold"), padx=12, pady=3,
                        background=TEAL, foreground=CARD)
        mark.pack(side="left", padx=(0, 11))
        names = ttk.Frame(brand)
        names.pack(side="left")
        ttk.Label(names, text="EnvMonitor", style="Brand.TLabel").pack(anchor="w")
        ttk.Label(names, text="环境监测实验管理系统", style="Subtitle.TLabel").pack(anchor="w")
        ttk.Label(brand, text="测试库" if self.profile == "test" else "开发库",
                  style="Subtitle.TLabel").pack(side="right", anchor="n", pady=5)

        service = ttk.Frame(panel, padding=(16, 12), style="Card.TFrame")
        service.grid(row=1, column=0, sticky="ew", pady=(0, 9))
        service.columnconfigure(0, weight=1)
        ttk.Label(service, text="Web 服务", style="Section.TLabel").grid(row=0, column=0, sticky="w")
        self.status = tk.Label(service, background=CARD, font=(FONT, 10, "bold"))
        self.status.grid(row=0, column=1, sticky="e")
        actions = ttk.Frame(service, style="Card.TFrame")
        actions.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(11, 0))
        self.start_button = ttk.Button(actions, text="启动服务", command=self.start, style="Primary.TButton")
        self.stop_button = ttk.Button(actions, text="停止服务", command=self.stop)
        self.restart_button = ttk.Button(actions, text="重启服务", command=self.restart)
        self.browser_button = ttk.Button(actions, text="打开实验工作台", command=self.open_browser)
        for button in (self.start_button, self.stop_button, self.restart_button):
            button.pack(side="left", padx=(0, 6))
        self.browser_button.pack(side="right", padx=(8, 0))

        details = ttk.Frame(panel, padding=(16, 12), style="Card.TFrame")
        details.grid(row=2, column=0, sticky="ew", pady=(0, 9))
        details.columnconfigure(1, weight=1)
        ttk.Label(details, text="本机地址", style="CardMuted.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(details, text=self.url, style="Card.TLabel").grid(row=0, column=1, padx=12, sticky="w")
        ttk.Button(details, text="复制地址", command=lambda: self.copy(self.url, "地址已复制。")).grid(row=0, column=2)
        ttk.Label(details, text="数据库", style="CardMuted.TLabel").grid(row=1, column=0, pady=(7, 0), sticky="w")
        self.database = tk.Label(details, text="待检查", background=CARD, foreground=MUTED, font=(FONT, 10))
        self.database.grid(row=1, column=1, padx=12, pady=(7, 0), sticky="w")
        self.database_button = ttk.Button(details, text="检查数据库", command=self.check_db)
        self.database_button.grid(row=1, column=2, pady=(7, 0), sticky="ew")

        ttk.Label(panel, textvariable=self.notice, foreground=AMBER, wraplength=490).grid(
            row=3, column=0, sticky="w", pady=(0, 7))
        self.log_toggle = ttk.Button(panel, text="查看运行日志", command=self.toggle_log)
        self.log_toggle.grid(row=4, column=0, sticky="w")
        self.log_panel = ttk.Frame(panel, padding=(12, 10), style="Card.TFrame")
        self.log_panel.columnconfigure(0, weight=1)
        self.log_panel.rowconfigure(0, weight=1)
        self.log_text = tk.Text(self.log_panel, width=54, height=7, wrap="word", relief="flat",
                                font=(FONT, 9), bg=CARD, fg=TEXT, state="disabled", padx=3)
        scroll = ttk.Scrollbar(self.log_panel, orient="vertical", command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=scroll.set)
        self.log_text.grid(row=0, column=0, sticky="nsew")
        scroll.grid(row=0, column=1, sticky="ns")
        tools = ttk.Frame(self.log_panel, style="Card.TFrame")
        tools.grid(row=1, column=0, columnspan=2, sticky="w", pady=(8, 0))
        ttk.Button(tools, text="刷新日志", command=self.refresh_log).pack(side="left")
        ttk.Button(tools, text="复制日志", command=self.copy_log).pack(side="left", padx=5)
        ttk.Button(tools, text="导出日志", command=self.export_log).pack(side="left")
        root.update_idletasks()
        root.minsize(root.winfo_reqwidth(), root.winfo_reqheight())

    def set_phase(self, phase):
        self.phase = phase
        text, color = STATUS[phase]
        self.status.configure(text=f"●  {text}", foreground=color)
        self.start_button.configure(state="normal" if phase == "stopped" and not self.closing else "disabled")
        self.stop_button.configure(state="normal" if phase in ("starting", "running", "restarting") and not self.closing else "disabled")
        for button in (self.restart_button, self.browser_button):
            button.configure(state="normal" if phase == "running" else "disabled")

    def copy(self, text, notice):
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.notice.set(notice)

    def read_log(self):
        try:
            return recent_log()
        except (OSError, InstanceBusy):
            self.notice.set("无法读取运行日志，请检查本机文件权限。")
            return None

    def toggle_log(self):
        self.log_open = not self.log_open
        if self.log_open:
            self.log_panel.grid(row=5, column=0, sticky="nsew", pady=(8, 0))
            self.log_panel.master.rowconfigure(5, weight=1)
            self.log_toggle.configure(text="收起运行日志")
            self.refresh_log()
        else:
            self.log_panel.grid_remove()
            self.log_panel.master.rowconfigure(5, weight=0)
            self.log_toggle.configure(text="查看运行日志")

    def refresh_log(self):
        content = self.read_log()
        if content is None:
            return
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.insert("1.0", content or "暂无运行日志。")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def copy_log(self):
        content = self.read_log()
        if content:
            self.copy(content, "日志已复制。")

    def export_log(self):
        content = self.read_log()
        if not content:
            return
        path = filedialog.asksaveasfilename(parent=self.root, title="导出近期运行日志", defaultextension=".txt",
                                            initialdir=RUN_DIR, initialfile="EnvMonitor-运行日志.txt",
                                            filetypes=(("文本文件", "*.txt"),))
        if path:
            try:
                Path(path).write_text(content + "\n", encoding="utf-8-sig")
                self.notice.set("日志已导出。")
            except OSError:
                self.notice.set("日志导出失败，请检查目标位置。")

    def check_db(self):
        self.database_button.configure(state="disabled")
        self.database.configure(text="检查中…", foreground=MUTED)
        self.notice.set("")

        def check():
            try:
                engine = database_engine(self.profile)
                try:
                    check_database(engine, self.profile, require_migration=True)
                finally:
                    engine.dispose()
            except DatabaseSetupError as exc:
                record_event(f"数据库检查 [{self.profile}]：{exc}")
                labels = {
                    "unconfigured": "未配置", "connection_failed": "连接失败", "wrong_target": "身份异常",
                    "uninitialized": "尚未初始化", "version_mismatch": "迁移版本不匹配",
                }
                self.events.put(("database", labels[exc.code], str(exc)))
            else:
                record_event(f"数据库检查 [{self.profile}]：连接正常。")
                self.events.put(("database", "连接正常", ""))

        Thread(target=check, daemon=True).start()

    def start(self, *, restarted=False):
        if self.worker is not None or self.closing:
            return
        self.notice.set("")
        try:
            check_build()
            self.server = make_server(self.profile)
        except RuntimeFailure as exc:
            self.notice.set(str(exc))
            self.set_phase("stopped")
            return
        server = self.server

        def run():
            try:
                run_server(server, self.profile, self.port)
            except RuntimeFailure as exc:
                self.events.put(("error", str(exc), ""))
            except (Exception, SystemExit) as exc:
                record_event(f"运行服务失败（{type(exc).__name__}）。")
                self.events.put(("error", "Web 服务启动或运行失败，请查看日志。", ""))

        self.set_phase("restarting" if restarted else "starting")
        self.open_on_ready = not restarted
        self.deadline = monotonic() + 12
        self.worker = Thread(target=run, daemon=True)
        self.worker.start()

    def restart(self):
        if self.phase != "running":
            return
        record_event(f"请求重启 Web 服务 [{self.profile}]。")
        self.restart_pending = True
        self.set_phase("restarting")
        self.server.should_exit = True

    def stop(self):
        self.restart_pending = False
        if self.server is not None:
            self.set_phase("stopping")
            self.server.should_exit = True

    def open_browser(self):
        if not webbrowser.open(self.url):
            self.notice.set("浏览器未能自动打开，请复制本机地址访问。")

    def close(self):
        self.closing = True
        self.stop()
        self.start_button.configure(state="disabled")

    def poll(self):
        changed = False
        while True:
            try:
                kind, message, detail = self.events.get_nowait()
            except Empty:
                break
            changed = True
            if kind == "database":
                self.database.configure(text=message, foreground=TEAL if not detail else AMBER)
                self.database_button.configure(state="normal")
                if detail:
                    self.notice.set(detail)
            else:
                self.notice.set(message)

        if self.worker is not None and not self.worker.is_alive():
            self.worker = None
            self.server = None
            changed = True
            if self.restart_pending and not self.closing:
                self.restart_pending = False
                self.start(restarted=True)
            else:
                self.set_phase("stopped")
        if self.closing and self.worker is None:
            record_event(f"运行控制台已关闭 [{self.profile}]。")
            self.root.destroy()
            return

        if self.server is not None and self.phase in ("starting", "restarting") and not self.restart_pending:
            if self.server.started and self.healthy():
                self.set_phase("running")
                self.next_probe = monotonic() + 2
                changed = True
                if self.open_on_ready:
                    self.open_browser()
            elif monotonic() >= self.deadline:
                message = "Web 服务健康检查超时，正在停止。"
                self.notice.set(message)
                record_event(message)
                self.stop()
        elif self.phase == "running" and monotonic() >= self.next_probe:
            healthy = self.healthy()
            self.status.configure(text="●  运行中" if healthy else "●  暂无响应", foreground=TEAL if healthy else AMBER)
            self.next_probe = monotonic() + 2

        if self.log_open and changed:
            self.refresh_log()
        self.root.after(120, self.poll)

    def healthy(self) -> bool:
        try:
            with urlopen(f"{self.url}/api/v1/health", timeout=0.3) as response:
                return response.status == 200
        except OSError:
            return False


def activate_existing() -> bool:
    user32 = WinDLL("user32")
    find = user32.FindWindowW
    find.argtypes = (wintypes.LPCWSTR, wintypes.LPCWSTR)
    find.restype = wintypes.HWND
    window = find(None, TITLE)
    if not window:
        return False
    show = user32.ShowWindowAsync
    show.argtypes = (wintypes.HWND, wintypes.INT)
    foreground = user32.SetForegroundWindow
    foreground.argtypes = (wintypes.HWND,)
    show(window, 9)  # SW_RESTORE also restores a minimized console.
    return bool(foreground(window))


def launch(profile: Profile, port: int):
    try:
        with instance_lock("console"):
            root = tk.Tk()
            Console(root, profile, port)
            root.mainloop()
    except InstanceBusy:
        record_event("已阻止重复打开运行控制台。")
        if not activate_existing():
            prompt = tk.Tk()
            prompt.withdraw()
            try:
                messagebox.showinfo("EnvMonitor", "运行控制台已打开，请从任务栏切回现有窗口。", parent=prompt)
            finally:
                prompt.destroy()
