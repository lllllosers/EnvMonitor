import tkinter as tk
import webbrowser
from queue import Empty, SimpleQueue
from threading import Thread
from time import monotonic
from tkinter import ttk
from urllib.error import URLError
from urllib.request import urlopen

from .db import DatabaseSetupError, Profile, check_database, database_engine
from .runtime import address, check_build, listen_socket, make_server


class Console:
    def __init__(self, root: tk.Tk, profile: Profile, port: int):
        self.root = root
        self.profile = profile
        self.port = port
        self.url = address(port)
        self.events: SimpleQueue[tuple[str, str]] = SimpleQueue()
        self.worker = None
        self.server = None
        self.deadline = 0.0
        self.running = False
        self.stopping = False
        self.closing = False
        self.status = tk.StringVar(value="已停止")
        self.database = tk.StringVar(value="待检查")
        self.notice = tk.StringVar()

        root.title("EnvMonitor · 运行控制台")
        root.configure(background="#f5f7fa")
        root.resizable(False, False)
        root.protocol("WM_DELETE_WINDOW", self.close)
        panel = ttk.Frame(root, padding=24)
        panel.grid()
        ttk.Label(panel, text="EnvMonitor", foreground="#0f766e", font=("Segoe UI", 20, "bold")).grid(sticky="w")
        ttk.Label(panel, text="环境监测实验管理系统", font=("Microsoft YaHei UI", 10)).grid(sticky="w", pady=(0, 12))
        for row, (label, value) in enumerate((
            ("本机地址", self.url), ("Web 服务", self.status), ("数据库", self.database)
        ), start=2):
            ttk.Label(panel, text=label, foreground="#475569").grid(row=row, column=0, sticky="w", pady=4)
            ttk.Label(panel, textvariable=value if isinstance(value, tk.StringVar) else None,
                      text=value if isinstance(value, str) else "", width=44).grid(
                          row=row, column=1, sticky="w", padx=(12, 0), pady=4)
        actions = ttk.Frame(panel)
        actions.grid(row=5, columnspan=2, sticky="ew", pady=(15, 4))
        self.start_button = ttk.Button(actions, text="启动服务", command=self.start)
        self.start_button.pack(side="left")
        self.stop_button = ttk.Button(actions, text="停止服务", command=self.stop, state="disabled")
        self.stop_button.pack(side="left", padx=5)
        self.browser_button = ttk.Button(actions, text="打开网页", command=self.open_browser, state="disabled")
        self.browser_button.pack(side="left")
        self.database_button = ttk.Button(actions, text="检查数据库", command=self.check_db)
        self.database_button.pack(side="left", padx=(5, 0))
        ttk.Label(panel, textvariable=self.notice, wraplength=360, foreground="#8a471f").grid(
            row=6, columnspan=2, sticky="w", pady=(8, 0))
        self.check_db()
        root.after(150, self.poll)

    def check_db(self):
        self.database_button.configure(state="disabled")
        self.database.set("检查中…")

        def check():
            try:
                engine = database_engine(self.profile)
                try:
                    check_database(engine, self.profile, require_migration=True)
                finally:
                    engine.dispose()
            except DatabaseSetupError as exc:
                self.events.put(("database", str(exc)))
            else:
                self.events.put(("database", "连接正常"))

        Thread(target=check, daemon=True).start()

    def start(self):
        if self.worker is not None:
            return
        try:
            check_build()
            self.server = make_server(self.profile)
        except RuntimeError as exc:
            self.notice.set(str(exc))
            return
        server = self.server

        def run():
            try:
                with listen_socket(self.port) as listener:
                    server.run(sockets=[listener])
            except RuntimeError as exc:
                self.events.put(("error", str(exc)))
            except (SystemExit, OSError):
                self.events.put(("error", "Web 服务启动失败，请检查端口和前端构建。"))

        self.notice.set("")
        self.status.set("启动中…")
        self.start_button.configure(state="disabled")
        self.stop_button.configure(state="normal")
        self.deadline = monotonic() + 12
        self.worker = Thread(target=run, daemon=True)
        self.worker.start()

    def stop(self):
        if self.server is not None:
            self.stopping = True
            self.status.set("停止中…")
            self.stop_button.configure(state="disabled")
            self.browser_button.configure(state="disabled")
            self.server.should_exit = True

    def open_browser(self):
        if not webbrowser.open(self.url):
            self.notice.set("浏览器未能自动打开，请复制本机地址访问。")

    def close(self):
        self.closing = True
        self.start_button.configure(state="disabled")
        self.stop()

    def poll(self):
        while True:
            try:
                kind, message = self.events.get_nowait()
            except Empty:
                break
            if kind == "database":
                self.database.set(message)
                self.database_button.configure(state="normal")
            else:
                self.notice.set(message)
        if self.worker is not None and not self.worker.is_alive():
            if not self.running and not self.stopping and not self.notice.get():
                self.notice.set("Web 服务未能启动。")
            self.worker = None
            self.server = None
            self.running = False
            self.stopping = False
            self.status.set("已停止")
            self.start_button.configure(state="normal")
            self.stop_button.configure(state="disabled")
            self.browser_button.configure(state="disabled")
        if self.closing and self.worker is None:
            self.root.destroy()
            return
        if self.server is not None and not self.running and not self.stopping:
            if self.server.started and self.healthy():
                self.running = True
                self.status.set("运行中")
                self.browser_button.configure(state="normal")
                self.open_browser()
            elif monotonic() >= self.deadline:
                self.notice.set("未在规定时间内取得健康检查响应。")
                self.stop()
        self.root.after(150, self.poll)

    def healthy(self) -> bool:
        try:
            with urlopen(f"{self.url}/api/v1/health", timeout=0.35) as response:
                return response.status == 200
        except (OSError, URLError):
            return False


def launch(profile: Profile, port: int):
    root = tk.Tk()
    Console(root, profile, port)
    root.mainloop()
