import os
import subprocess
import tkinter as tk
import webbrowser
from ctypes import WinDLL, wintypes
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Thread
from time import monotonic
from tkinter import filedialog, messagebox, ttk
from urllib.request import urlopen
from qrcode import QRCode

from .backup import backup_database, backup_directory
from .db import DatabaseSetupError, Profile, database_engine
from .local_runtime import InstanceBusy, RUN_DIR, instance_lock, recent_log, record_event
from .main import WEB_BUILD
from .network import discover_interfaces
from .runtime import RuntimeFailure, Validation, address, check_build, make_server, run_server
from .versions import STAGE, Versions, source_version

TITLE = "EnvMonitor · 运行控制台"
VALIDATION_TITLE = 'EnvMonitor · 隔离验证控制台'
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
VERSION_STATES = {
    'consistent': '当前运行版本一致', 'unknown': '版本来源无法确认',
    'source_update': '本地已有源码更新，须退出控制台再打开', 'rebuild_frontend': '需要重新构建前端',
    'restart_web': '已有新版前端构建，需要重启 Web 服务',
    'migrate_database': '数据库需要迁移', 'database_incompatible': '运行版本与数据库不相容',
    'database_unavailable': '数据库暂不可用',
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
    def __init__(self, root: tk.Tk, profile: Profile, port: int, validation: Validation | None = None):
        self.root = root
        self.profile = profile
        self.port = port
        self.url = address(port)
        self.validation = validation
        self.loaded = source_version()
        self.build = validation.build if validation else WEB_BUILD
        self.versions = Versions(self.loaded, self.build)
        self.events: SimpleQueue = SimpleQueue()
        self.worker = None
        self.server = None
        self.deadline = 0.0
        self.next_probe = 0.0
        self.phase = "stopped"
        self.restart_pending = False
        self.open_on_ready = True
        self.closing = False
        self.log_open = False
        self.operation = None
        self.network_pending = False
        self.interfaces = []
        self.network_status = '正在检查网卡…'
        self.lan = None
        self.restart_lan = None
        self.lan_valid = False
        self.report = None
        self.notice = tk.StringVar()
        self.network = tk.StringVar(value='仅本机访问')
        self.lan_address = tk.StringVar(value='未启用')
        self.network_state = tk.StringVar(value='正在检查网卡…')
        self.version_line = tk.StringVar(value=f'{STAGE} · 等待检查')
        self.backup_line = tk.StringVar(value='本次尚未备份')
        self.build_window()
        self.set_phase("stopped")
        self.check_versions()
        root.after(120, self.poll)
        record_event(f"运行控制台已打开 [{profile}]。")

    def build_window(self):
        root = self.root
        root.title(VALIDATION_TITLE if self.validation else TITLE)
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
        self.database_button = ttk.Button(details, text="检查数据库", command=self.check_versions)
        self.database_button.grid(row=1, column=2, pady=(7, 0), sticky="ew")
        ttk.Label(details, text='访问模式', style='CardMuted.TLabel').grid(row=2, column=0, sticky='w', pady=(9, 0))
        self.mode = ttk.Combobox(details, textvariable=self.network, values=('仅本机访问', '局域网访问'),
                                 width=20, state='readonly')
        self.mode.grid(row=2, column=1, padx=12, pady=(9, 0), sticky='ew')
        self.mode.bind('<<ComboboxSelected>>', lambda _event: self.update_actions())
        self.apply_mode = ttk.Button(details, text='应用模式', command=self.change_mode)
        self.apply_mode.grid(row=2, column=2, pady=(9, 0), sticky='ew')
        self.interface = ttk.Combobox(details, width=25, state='disabled')
        self.interface.grid(row=3, column=1, padx=12, pady=(5, 0), sticky='ew')
        self.interface.bind('<<ComboboxSelected>>', lambda _event: self.update_actions())
        ttk.Label(details, text='网络接口', style='CardMuted.TLabel').grid(row=3, column=0, sticky='w')
        ttk.Label(details, textvariable=self.network_state, style='CardMuted.TLabel', wraplength=430).grid(
            row=4, column=0, columnspan=3, sticky='w', pady=(6, 0))
        ttk.Label(details, text='局域网地址', style='CardMuted.TLabel').grid(row=5, column=0, sticky='w', pady=(5, 0))
        ttk.Label(details, textvariable=self.lan_address, style='Card.TLabel').grid(row=5, column=1, padx=12, sticky='w')
        lan_tools = ttk.Frame(details, style='Card.TFrame')
        lan_tools.grid(row=5, column=2, sticky='e')
        self.lan_copy = ttk.Button(lan_tools, text='复制', command=lambda: self.copy(self.lan_address.get(), '局域网地址已复制。'))
        self.qr_button = ttk.Button(lan_tools, text='扫码', command=self.show_qr)
        self.lan_copy.pack(side='left', padx=(0, 4))
        self.qr_button.pack(side='left')
        ttk.Label(details, text='局域网 HTTP 未加密，仅在受控网络体验虚拟数据。',
                  foreground=AMBER, style='Card.TLabel', wraplength=430).grid(row=6, column=0, columnspan=3, sticky='w', pady=(8, 0))
        ttk.Button(details, text='手机无法连接？', command=self.network_help).grid(row=7, column=2, sticky='e', pady=(5, 0))

        maintenance = ttk.Frame(panel, padding=(16, 12), style='Card.TFrame')
        maintenance.grid(row=3, column=0, sticky='ew', pady=(0, 9))
        ttk.Label(maintenance, text='版本与备份', style='Section.TLabel').pack(anchor='w')
        ttk.Label(maintenance, textvariable=self.version_line, style='Card.TLabel', wraplength=530).pack(anchor='w', pady=4)
        ttk.Label(maintenance, textvariable=self.backup_line, style='CardMuted.TLabel', wraplength=530).pack(anchor='w', pady=(0, 6))
        maintenance_tools = ttk.Frame(maintenance, style='Card.TFrame')
        maintenance_tools.pack(anchor='w')
        self.version_button = ttk.Button(maintenance_tools, text='检查本地更新', command=self.check_versions)
        self.backup_button = ttk.Button(maintenance_tools, text='备份数据库', command=self.backup)
        for button in (self.version_button, ttk.Button(maintenance_tools, text='版本详情', command=self.show_versions),
                       self.backup_button, ttk.Button(maintenance_tools, text='打开备份目录', command=self.open_backups)):
            button.pack(side='left', padx=(0, 5))

        ttk.Label(panel, textvariable=self.notice, foreground=AMBER, wraplength=530).grid(
            row=4, column=0, sticky="w", pady=(0, 7))
        self.log_toggle = ttk.Button(panel, text="查看运行日志", command=self.toggle_log)
        self.log_toggle.grid(row=5, column=0, sticky="w")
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
        self.update_actions()

    def update_actions(self):
        phase = self.phase
        idle = not self.operation and not self.closing and phase in ('stopped', 'running')
        lan_ready = phase == 'running' and self.lan is not None and self.lan_valid
        actual = '当前局域网' if lan_ready else '当前仅本机' if phase == 'running' and not self.lan else 'Web 未启用局域网'
        self.network_state.set(f'{actual} · {self.network_status}')
        self.lan_address.set(address(self.port, self.lan.host) if lan_ready else '未启用' if not self.lan else '当前不可用')
        if self.report and self.report['states'] == ['consistent']:
            commit = self.report['backend']['commit']
            dirty = '（含未提交修改）' if self.report['backend']['dirty'] else ''
            status = '当前运行版本一致' if phase == 'running' else '本地版本匹配，Web 未就绪'
            self.version_line.set(f'{STAGE} {commit[:8]}{dirty} · {status}')
        for widget, enabled in (
            (self.start_button, idle and phase == 'stopped'), (self.stop_button, not self.operation and phase != 'stopped' and not self.closing),
            (self.restart_button, idle and phase == 'running'), (self.browser_button, phase == 'running'),
            (self.database_button, idle), (self.version_button, idle), (self.backup_button, idle),
            (self.apply_mode, idle and (self.network.get() == '仅本机访问' or self.interface.current() >= 0)),
            (self.lan_copy, lan_ready), (self.qr_button, lan_ready),
        ):
            widget.configure(state='normal' if enabled else 'disabled')
        self.mode.configure(state='readonly' if idle else 'disabled')
        self.interface.configure(state='readonly' if idle and self.network.get() == '局域网访问' and self.interfaces else 'disabled')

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
            self.log_panel.grid(row=6, column=0, sticky="nsew", pady=(8, 0))
            self.log_panel.master.rowconfigure(6, weight=1)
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

    def engine(self):
        return self.validation.engine() if self.validation else database_engine(self.profile)

    def maintain(self, kind, action, label):
        if self.operation or self.closing or self.phase not in ('stopped', 'running'):
            return
        self.operation = kind
        self.notice.set(label)
        self.update_actions()

        def run():
            try:
                self.events.put((kind, action(), ''))
            except (DatabaseSetupError, RuntimeError) as exc:
                self.events.put((kind, None, str(exc)))
            except Exception as exc:
                record_event(f'维护操作失败 [{kind}]（{type(exc).__name__}）。')
                self.events.put((kind, None, '操作失败，请检查数据库连接、磁盘空间及运行日志。'))

        Thread(target=run, daemon=True).start()

    def check_versions(self):
        versions = self.versions

        def check():
            engine = None
            try:
                engine = self.engine()
            except DatabaseSetupError:
                pass
            try:
                return versions.report(engine, self.profile)
            finally:
                if engine is not None:
                    engine.dispose()

        self.maintain('version', check, '正在检查本地源码、构建和数据库…')

    def show_versions(self):
        if not self.report:
            self.notice.set('请先完成本地更新检查。')
            return
        report = self.report

        def label(source):
            if not source or not source.get('commit'):
                return '来源未确认'
            suffix = '（含未提交修改）' if source.get('dirty') else ''
            return source['commit'][:12] + suffix

        database = report['database']
        rows = [f'已加载后端  {label(report["backend"])}', f'前端构建  {label(report["frontend"])}',
                f'本地源码  {label(report["workspace"])}', f'当前数据库  {", ".join(database["current"]) or "无法确认"}',
                f'运行后端要求  {", ".join(database["required"])}',
                f'本地源码要求  {", ".join(database["local_required"]) or "无法确认"}']
        rows.extend(VERSION_STATES[state] for state in report['states'])
        rows.extend(('', '已放行的更新：停止服务并备份，退出整个控制台。按 README 迁移及构建，再重新打开控制台，检查版本后启动。'))
        messagebox.showinfo('运行版本与本地更新', '\n'.join(rows), parent=self.root)

    def backup(self):
        def create():
            engine = self.engine()
            try:
                return backup_database(engine, self.profile, backup_directory(self.profile),
                                       test_schema=self.validation.schema if self.validation else None)
            finally:
                engine.dispose()

        self.maintain('backup', create, '正在备份并验证归档，请保持控制台打开…')

    def open_backups(self):
        try:
            directory = backup_directory(self.profile)
            directory.mkdir(parents=True, exist_ok=True)
            os.startfile(directory)
        except (RuntimeError, OSError):
            self.notice.set('无法打开备份目录，请检查本机目录权限。')

    def check_network(self):
        if self.network_pending or self.closing:
            return
        self.network_pending = True
        probe = self.server if self.phase == 'running' else None

        def check():
            if probe:
                try:
                    with urlopen(f'{self.url}/api/v1/health', timeout=0.5) as response:
                        healthy = response.status == 200
                except OSError:
                    healthy = False
                self.events.put(('health', probe, healthy))
            try:
                self.events.put(('network', discover_interfaces(), ''))
            except (OSError, ValueError, subprocess.SubprocessError):
                self.events.put(('network', [], '无法核实网卡连接'))

        Thread(target=check, daemon=True).start()

    def change_mode(self):
        index = self.interface.current()
        selected = self.interfaces[index] if self.network.get() == '局域网访问' and index >= 0 else None
        if selected == self.lan:
            return
        if self.phase == 'running' and not messagebox.askokcancel(
                '切换访问模式', '切换模式会重启当前 Web 服务，浏览器会短暂断开。', parent=self.root):
            return
        if selected and not messagebox.askokcancel('启用局域网 HTTP',
                '普通 HTTP 不加密。请仅在受控网络使用虚拟数据体验，确认使用所选接口？', parent=self.root):
            return
        if self.phase == 'running':
            self.restart(lan=selected)
        else:
            self.lan = selected
            self.lan_valid = selected in self.interfaces
            self.notice.set('访问模式已设置，将在启动 Web 服务时生效。')
            self.update_actions()

    def network_help(self):
        messagebox.showinfo('手机访问',
            '手机需与电脑连接同一个受控网络。请核对局域网地址、所选网卡和专用网络设置。'
            f'\n如果 Windows 防火墙拦截，请由有权限的人员只为 TCP {self.port}、专用网络和本地子网设置 EnvMonitor 入站规则。'
            '\n请保留 Windows 防火墙，PostgreSQL 端口不需要开放。', parent=self.root)

    def show_qr(self):
        if self.phase != 'running' or not self.lan or not self.lan_valid:
            return
        self.invalidate_qr()
        url = self.lan_address.get()
        encoder = QRCode(box_size=6, border=4)
        encoder.add_data(url)
        matrix = encoder.get_matrix()
        window = tk.Toplevel(self.root)
        window.title('手机扫码访问')
        size = len(matrix) * 6
        canvas = tk.Canvas(window, width=size, height=size, background='white', highlightthickness=0)
        canvas.pack(padx=12, pady=12)
        for y, row in enumerate(matrix):
            for x, cell in enumerate(row):
                if cell:
                    canvas.create_rectangle(x * 6, y * 6, (x + 1) * 6, (y + 1) * 6, fill='black', width=0)
        address_box = ttk.Entry(window, width=32)
        address_box.insert(0, url)
        address_box.configure(state='readonly')
        address_box.pack(padx=12, pady=(0, 12))
        self.qr_window = window

    def invalidate_qr(self):
        window = getattr(self, 'qr_window', None)
        if window is not None and window.winfo_exists():
            window.destroy()

    def start(self, *, restarted=False):
        if self.worker is not None or self.closing or self.operation:
            return
        self.notice.set("")
        try:
            check_build(self.validation)
            local = source_version()
            if self.loaded.backend and local.backend and self.loaded.backend != local.backend:
                self.report = None
                self.version_line.set(f'{STAGE} · 本地后端源码已变化，Web 未启动')
                raise RuntimeFailure('后端源码已变化。请退出整个控制台，按已放行的更新流程重新打开。')
            self.server = make_server(self.profile, loaded=self.loaded, lan=self.lan, validation=self.validation)
            self.versions = self.server.config.app.state.versions
        except RuntimeFailure as exc:
            self.notice.set(str(exc))
            self.set_phase("stopped")
            return
        server = self.server
        lan = self.lan

        def run():
            try:
                run_server(server, self.profile, self.port, lan=lan, validation=self.validation)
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

    def restart(self, *, lan=...):
        if self.phase != "running":
            return
        record_event(f"请求重启 Web 服务 [{self.profile}]。")
        self.restart_pending = True
        self.restart_lan = self.lan if lan is ... else lan
        self.invalidate_qr()
        self.set_phase("restarting")
        self.server.should_exit = True

    def stop(self):
        self.restart_pending = False
        self.invalidate_qr()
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
            if kind == 'network':
                self.network_pending = False
                old = self.interface.get()
                self.interfaces = message
                values = [item.label for item in message]
                self.interface.configure(values=values)
                if old in values:
                    self.interface.current(values.index(old))
                elif values:
                    self.interface.current(0)
                else:
                    self.interface.set('')
                self.lan_valid = bool(self.lan and self.lan in message)
                self.network_status = detail or (f'发现 {len(message)} 个可用地址' if message else '未发现可用局域网地址')
                if self.lan and not self.lan_valid and self.phase == 'running':
                    self.notice.set('原局域网地址已失效，正在恢复为仅本机访问。')
                    self.network.set('仅本机访问')
                    self.restart(lan=None)
                self.update_actions()
            elif kind == 'health':
                if message is self.server and self.phase == 'running':
                    self.status.configure(text='●  运行中' if detail else '●  暂无响应', foreground=TEAL if detail else AMBER)
            elif kind in ('version', 'backup'):
                self.operation = None
                if detail:
                    self.notice.set(detail)
                    if kind == 'backup':
                        self.backup_line.set('本次备份失败，既有备份可在备份目录查看。')
                elif kind == 'version':
                    self.report = message
                    database = message['database']
                    db_text = ', '.join(database['current']) or '版本未确认'
                    self.database.configure(text=db_text, foreground=TEAL if database['state'] == 'ok' else AMBER)
                    stage = message['stage']
                    state_text = '；'.join(VERSION_STATES[state] for state in message['states'])
                    if self.phase == 'stopped' and message['states'] == ['consistent']:
                        state_text = '本地版本匹配，Web 未启动'
                    commit = message['backend']['commit']
                    loaded = f' {commit[:8]}' if commit else ''
                    dirty = '（含未提交修改）' if message['backend']['dirty'] else ''
                    self.version_line.set(f'{stage}{loaded}{dirty} · {state_text}')
                    self.notice.set('已检查本地版本。')
                else:
                    self.backup_line.set(f'备份已验证 · {message.created:%Y-%m-%d %H:%M:%S} · {message.size:,} 字节\n{message.path}')
                    self.notice.set('备份成功，SHA-256 已保存在同目录校验文件中。')
                    record_event(f'备份完成 [{self.profile}] {message.size} 字节。')
                self.update_actions()
            else:
                self.notice.set(message)

        if self.worker is not None and not self.worker.is_alive() and (not self.restart_pending or not self.operation):
            self.worker = None
            self.server = None
            changed = True
            if self.restart_pending and not self.closing:
                self.restart_pending = False
                self.lan = self.restart_lan
                self.lan_valid = self.lan in self.interfaces
                self.start(restarted=True)
            else:
                self.set_phase("stopped")
        if self.closing and self.worker is None and self.operation is None:
            record_event(f"运行控制台已关闭 [{self.profile}]。")
            self.root.destroy()
            return

        if self.server is not None and self.phase in ("starting", "restarting") and not self.restart_pending:
            if self.server.started:
                self.set_phase("running")
                self.next_probe = 0
                changed = True
                if self.open_on_ready:
                    self.open_browser()
                self.check_versions()
            elif monotonic() >= self.deadline:
                message = "Web 服务健康检查超时，正在停止。"
                self.notice.set(message)
                record_event(message)
                self.stop()
        if monotonic() >= self.next_probe:
            self.check_network()
            self.next_probe = monotonic() + 8

        if self.log_open and changed:
            self.refresh_log()
        self.root.after(120, self.poll)

def activate_existing(title: str) -> bool:
    user32 = WinDLL("user32")
    find = user32.FindWindowW
    find.argtypes = (wintypes.LPCWSTR, wintypes.LPCWSTR)
    find.restype = wintypes.HWND
    window = find(None, title)
    if not window:
        return False
    show = user32.ShowWindowAsync
    show.argtypes = (wintypes.HWND, wintypes.INT)
    foreground = user32.SetForegroundWindow
    foreground.argtypes = (wintypes.HWND,)
    show(window, 9)  # SW_RESTORE also restores a minimized console.
    return bool(foreground(window))


def launch(profile: Profile, port: int, *, validation: Validation | None = None):
    try:
        with instance_lock('console-validation' if validation else 'console'):
            root = tk.Tk()
            Console(root, profile, port, validation)
            root.mainloop()
    except InstanceBusy:
        record_event("已阻止重复打开运行控制台。")
        if not activate_existing(VALIDATION_TITLE if validation else TITLE):
            prompt = tk.Tk()
            prompt.withdraw()
            try:
                messagebox.showinfo("EnvMonitor", "运行控制台已打开，请从任务栏切回现有窗口。", parent=prompt)
            finally:
                prompt.destroy()
