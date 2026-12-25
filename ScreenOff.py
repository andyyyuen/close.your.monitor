"""螢幕休眠器 (Python 版) — Screen Sleeper (Python edition)

直接關閉顯示器、延遲倒數、OLED 黑幕模式，鍵鼠一動即恢復。
單檔、免安裝、免管理員（只有「檢查阻擋者」會提權）。

以 ctypes 直接呼叫 Win32 API，GUI 用 tkinter，系統匣用 pystray。
"""

import ctypes
import ctypes.wintypes as wt
import datetime
import os
import subprocess
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont

APP_DIR = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "ScreenOffTool")
SETTING_FILE = os.path.join(APP_DIR, "settings_py.ini")

# ---------------------------------------------------------------- Win32 介面

user32 = ctypes.WinDLL("user32", use_last_error=True)

HWND_BROADCAST = 0xFFFF
WM_SYSCOMMAND = 0x0112
SC_MONITORPOWER = 0xF170
SMTO_ABORTIFHUNG = 0x0002

# SendMessageTimeoutW 的第 1 個參數是 HWND（64 位元），必須宣告型別，否則 ctypes 會當成 32 位元整數
user32.SendMessageTimeoutW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM,
                                       wt.UINT, wt.UINT, ctypes.POINTER(wt.DWORD)]
user32.SendMessageTimeoutW.restype = wt.LPARAM

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.UINT), ("dwTime", wt.DWORD)]


def last_input_tick():
    info = LASTINPUTINFO()
    info.cbSize = ctypes.sizeof(LASTINPUTINFO)
    if not user32.GetLastInputInfo(ctypes.byref(info)):
        return 0
    return info.dwTime


def idle_seconds():
    return _idle()


def _idle():
    info = LASTINPUTINFO()
    info.cbSize = ctypes.sizeof(LASTINPUTINFO)
    if not user32.GetLastInputInfo(ctypes.byref(info)):
        return 0
    tick = ctypes.windll.kernel32.GetTickCount()
    return int(((tick - info.dwTime) & 0xFFFFFFFF) / 1000)


def monitor_off():
    res = wt.DWORD(0)
    user32.SendMessageTimeoutW(HWND_BROADCAST, WM_SYSCOMMAND, SC_MONITORPOWER, 2,
                               SMTO_ABORTIFHUNG, 2000, ctypes.byref(res))


def monitor_on():
    res = wt.DWORD(0)
    user32.SendMessageTimeoutW(HWND_BROADCAST, WM_SYSCOMMAND, SC_MONITORPOWER, -1,
                               SMTO_ABORTIFHUNG, 2000, ctypes.byref(res))


def lock_workstation():
    user32.LockWorkStation()


def virtual_screen():
    return (user32.GetSystemMetrics(SM_XVIRTUALSCREEN),
            user32.GetSystemMetrics(SM_YVIRTUALSCREEN),
            user32.GetSystemMetrics(SM_CXVIRTUALSCREEN),
            user32.GetSystemMetrics(SM_CYVIRTUALSCREEN))


def show_cursor(flag):
    user32.ShowCursor(1 if flag else 0)


def set_dpi_aware():
    """讓座標就是實體像素，黑幕才不會蓋不滿（150% / 120% 縮放都準確）。"""
    try:
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        return user32.GetDpiForSystem()
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        return user32.GetDpiForSystem()
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass
        return 96


# ---- DDC/CI（強制模式）----------------------------------------------------

class PHYSICAL_MONITOR(ctypes.Structure):
    _fields_ = [("hPhysicalMonitor", wt.HANDLE),
                ("szPhysicalMonitorDescription", wt.WCHAR * 128)]


MONITORENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HMONITOR, wt.HDC, ctypes.POINTER(wt.RECT), wt.LPARAM)


def _each_physical_monitor(action):
    try:
        dxva2 = ctypes.WinDLL("dxva2")
    except OSError:
        return 0
    done = [0]

    def cb(hmon, hdc, rect, data):
        count = wt.DWORD(0)
        if dxva2.GetNumberOfPhysicalMonitorsFromHMONITOR(hmon, ctypes.byref(count)) and count.value:
            arr = (PHYSICAL_MONITOR * count.value)()
            if dxva2.GetPhysicalMonitorsFromHMONITOR(hmon, count.value, arr):
                for i in range(count.value):
                    if action(dxva2, arr[i].hPhysicalMonitor):
                        done[0] += 1
                dxva2.DestroyPhysicalMonitors(count.value, arr)
        return True

    user32.EnumDisplayMonitors(None, None, MONITORENUMPROC(cb), 0)
    return done[0]


def ddc_power(value):
    return _each_physical_monitor(lambda d, h: bool(d.SetVCPFeature(wt.HANDLE(h), ctypes.c_ubyte(0xD6), wt.DWORD(value))))


def ddc_read_power():
    out = []

    def act(dxva2, h):
        typ, cur, mx = wt.DWORD(0), wt.DWORD(0), wt.DWORD(0)
        ok = dxva2.GetVCPFeatureAndVCPFeatureReply(wt.HANDLE(h), ctypes.c_ubyte(0xD6),
                                                  ctypes.byref(typ), ctypes.byref(cur), ctypes.byref(mx))
        if ok:
            out.append(cur.value)
            return True
        return False

    _each_physical_monitor(act)
    return out[0] if out else None


# ---------------------------------------------------------------- 設定與字串

STRINGS = {
    "title": ("螢幕休眠器", "Screen Sleeper"),
    "sub": ("直接關閉顯示器\n不受 Discord / AnyDesk 等背景程式的電源請求阻擋",
            "Turns the display off directly\nNot blocked by Discord / AnyDesk power requests"),
    "btn.off": ("關閉螢幕", "Turn Screen Off"),
    "grp.delay": ("延遲關閉", "Delayed turn-off"),
    "btn.start": ("開始倒數", "Start"),
    "btn.cancel": ("取消", "Cancel"),
    "chk.lock": ("同時鎖定電腦（Win + L）", "Also lock the PC (Win + L)"),
    "chk.force": ("強制模式（DDC/CI）：繞過電源管理，鍵鼠一動自動叫回",
                  "Force mode (DDC/CI): bypasses power management"),
    "chk.black": ("黑幕模式（OLED 純黑不發光）：USB 埠不斷電，任何輸入即恢復",
                  "Blackout (OLED true black): USB ports stay powered"),
    "grp.plan": ("系統關屏逾時（電源計劃）", "System display timeout (power plan)"),
    "plan.now": ("目前：交流電 {0}　／　電池 {1}", "Now: AC {0}   /   Battery {1}"),
    "plan.failed": ("目前：讀取失敗", "Now: unavailable"),
    "time.never": ("永不", "never"),
    "unit.hour": ("小時", "h"),
    "unit.min": ("分鐘", "min"),
    "unit.sec": ("秒", "s"),
    "set.1": ("設為 1 分鐘", "Set 1 min"),
    "set.3": ("設為 3 分鐘", "Set 3 min"),
    "set.10": ("設為 10 分鐘", "Set 10 min"),
    "grp.state": ("即時狀態", "Live status"),
    "state.idle": ("最後一次鍵鼠輸入：{0} 秒前", "Last input: {0}s ago"),
    "state.black": ("黑幕中 － 按任意鍵或移動滑鼠即恢復", "Blackout – press any key or move the mouse"),
    "btn.diag": ("檢查阻擋者（管理員）", "Check blockers (admin)"),
    "btn.hide": ("隱藏到系統匣", "Hide to tray"),
    "btn.lang": ("English", "中文"),
    "btn.dark": ("深色", "Dark"),
    "btn.light": ("淺色", "Light"),
    "tray.off": ("關閉螢幕", "Turn screen off"),
    "tray.delay1": ("延遲 1 分鐘", "Delay 1 min"),
    "tray.wake": ("開回螢幕", "Wake screen"),
    "tray.show": ("顯示視窗", "Show window"),
    "tray.exit": ("結束", "Exit"),
    "count.idle": ("立即關閉", "Immediately"),
    "count.title": ("螢幕休眠器 － {0} 後關屏", "Screen Sleeper – off in {0}"),
}

DELAY_NAMES = [
    ("立即", "Immediately"), ("10 秒", "10 s"), ("30 秒", "30 s"), ("1 分鐘", "1 min"),
    ("5 分鐘", "5 min"), ("15 分鐘", "15 min"), ("1 小時", "1 hour"), ("2 小時", "2 hours"),
    ("3 小時", "3 hours"), ("4 小時", "4 hours"), ("5 小時", "5 hours"), ("6 小時", "6 hours"),
    ("7 小時", "7 hours"), ("8 小時", "8 hours"),
]
DELAY_SECONDS = [0, 10, 30, 60, 300, 900, 3600, 7200, 10800, 14400, 18000, 21600, 25200, 28800]

LIGHT = dict(canvas="#f6f7fa", panel="#ffffff", soft="#eef1f7", ink="#20242c",
             muted="#7a8291", line="#dadee6", edge="#c6ccd8", track="#e4e8f0", accent="#2f6fed")
DARK = dict(canvas="#1b1e23", panel="#262a31", soft="#333942", ink="#eef1f6",
            muted="#98a1af", line="#383e48", edge="#4a515d", track="#3a404a", accent="#4e8dff")


class Settings:
    def __init__(self):
        self.lang = "zh"
        self.theme = "light"
        self.blackout = False
        self.load()

    def load(self):
        try:
            with open(SETTING_FILE, "r", encoding="utf-8") as fh:
                for raw in fh:
                    line = raw.strip()
                    if "=" not in line:
                        continue
                    key, value = [p.strip().lower() for p in line.split("=", 1)]
                    if key == "lang":
                        self.lang = "en" if value == "en" else "zh"
                    elif key == "theme":
                        self.theme = "dark" if value == "dark" else "light"
                    elif key == "blackout":
                        self.blackout = value != "0"
        except OSError:
            pass

    def save(self):
        try:
            os.makedirs(APP_DIR, exist_ok=True)
            with open(SETTING_FILE, "w", encoding="utf-8") as fh:
                fh.write("lang=%s\ntheme=%s\nblackout=%d\n"
                         % (self.lang, self.theme, 1 if self.blackout else 0))
        except OSError:
            pass


CFG = Settings()


def T(key):
    zh, en = STRINGS[key]
    return en if CFG.lang == "en" else zh


def delay_name(index):
    zh, en = DELAY_NAMES[index]
    return en if CFG.lang == "en" else zh


def colors():
    return DARK if CFG.theme == "dark" else LIGHT


def fmt_sec(sec):
    if sec >= 3600:
        return "%d:%02d:%02d" % (sec // 3600, (sec % 3600) // 60, sec % 60)
    if sec >= 60:
        return "%d:%02d" % (sec // 60, sec % 60)
    return "%ds" % sec


def describe(sec):
    if sec < 0:
        return T("plan.failed")
    if sec == 0:
        return T("time.never")
    if sec % 3600 == 0:
        return "%d %s" % (sec // 3600, T("unit.hour"))
    if sec % 60 == 0:
        return "%d %s" % (sec // 60, T("unit.min"))
    return "%d %s" % (sec, T("unit.sec"))


def read_plan_timeout():
    """從登錄檔讀電源計劃的關屏逾時，成功回傳 (ac, dc)，失敗回傳 None。"""
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"SYSTEM\CurrentControlSet\Control\Power\User\PowerSchemes") as root:
            active, _ = winreg.QueryValueEx(root, "ActivePowerScheme")
        path = (active + r"\7516b95f-f776-4464-8c53-06167f40cc99"
                         r"\3c0bc021-c8a8-4e07-a973-6b14cbcb2b7e")
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"SYSTEM\CurrentControlSet\Control\Power\User\PowerSchemes\\" + path) as sub:
            ac, _ = winreg.QueryValueEx(sub, "ACSettingIndex")
            dc, _ = winreg.QueryValueEx(sub, "DCSettingIndex")
        return int(ac), int(dc)
    except OSError:
        return None


# ---------------------------------------------------------------- 黑幕視窗

class Blackout:
    def __init__(self, app):
        self.app = app
        self.windows = []
        self.active = False
        self.start_tick = 0

    def start(self):
        if self.active:
            return
        self.active = True
        self.start_tick = time.time()
        x, y, w, h = virtual_screen()
        win = tk.Toplevel(self.app.root)
        win.overrideredirect(True)
        win.geometry("%dx%d+%d+%d" % (w + 2, h + 2, x, y))
        win.configure(bg="black")
        win.attributes("-topmost", True)
        try:
            win.attributes("-toolwindow", True)
        except tk.TclError:
            pass
        win.bind("<Any-KeyPress>", self._on_key)
        win.bind("<Motion>", self._on_motion)
        win.bind("<Button>", self._on_click)
        win.focus_force()
        win.lift()
        show_cursor(False)
        self.windows.append(win)
        self._log(win)
        self.app.watch_start()

    def _log(self, win):
        try:
            os.makedirs(APP_DIR, exist_ok=True)
            with open(os.path.join(APP_DIR, "blackout_py.log"), "a", encoding="utf-8") as fh:
                fh.write("=== %s 黑幕 ===\n" % datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
                fh.write("虛擬螢幕: %r\n視窗 geometry: %s\n" % (virtual_screen(), win.geometry()))
        except OSError:
            pass

    def _guarded(self):
        return (time.time() - self.start_tick) < 0.7

    def _on_key(self, event):
        if event.keysym == "Escape" or not self._guarded():
            self.stop()

    def _on_motion(self, event):
        if not self._guarded():
            self.stop()

    def _on_click(self, event):
        if not self._guarded():
            self.stop()

    def stop(self):
        if not self.active:
            return
        self.active = False
        show_cursor(True)
        for win in self.windows:
            try:
                win.destroy()
            except tk.TclError:
                pass
        self.windows = []
        self.app.watch_stop()
        self.app.refresh_status()


# ---------------------------------------------------------------- 主視窗

class App:
    def __init__(self):
        dpi = set_dpi_aware() or 96
        self.scale = dpi / 96.0

        self.root = tk.Tk()
        self.root.title(T("title"))
        self.root.resizable(False, False)
        self.root.configure(bg=colors()["canvas"])
        self.root.protocol("WM_DELETE_WINDOW", self.hide_to_tray)

        try:
            self.root.tk.call("tk", "scaling", dpi / 72.0)
        except tk.TclError:
            pass

        self.f_ui = ("Microsoft JhengHei UI", 9)
        self.f_title = ("Microsoft JhengHei UI", 17, "bold")
        self.f_big = ("Microsoft JhengHei UI", 21, "bold")

        self.delay_index = 2
        self.remain = -1
        self.total = 0
        self.deadline = None
        self.watching = False
        self.last_tick = 0
        self.tray = None
        self._countdown_job = None
        self._tick_job = None

        self.blackout = Blackout(self)

        w = int(470 * self.scale)
        h = int(682 * self.scale)
        x = (self.root.winfo_screenwidth() - w) // 2
        y = max(20, (self.root.winfo_screenheight() - h) // 3)
        self.root.geometry("%dx%d+%d+%d" % (w, h, x, y))

        self.build()
        self.apply_theme()
        self.apply_language()
        self.refresh_plan()
        self.refresh_status()
        self.start_tick_loop()
        self.root.update_idletasks()
        self.root.after(60, self.apply_titlebar)

    # -- 佈局小工具 ------------------------------------------------------
    def px(self, value):
        return int(round(value * self.scale))

    def place(self, widget, x, y, w, h):
        widget.place(x=self.px(x), y=self.px(y), width=self.px(w), height=self.px(h))

    def make_button(self, parent, text, x, y, w, h, outlined, command=None, font=None, anchor="center"):
        """outlined=True 時用一個 1px 邊框容器包住按鈕（Tk 9 的 Button 不畫 highlight 邊框）。"""
        holder = None
        if outlined:
            holder = tk.Frame(parent, bd=0, highlightthickness=0, bg=colors()["edge"])
            if parent is self.root:
                self.place(holder, x, y, w, h)
            else:
                holder.place(x=self.px(x), y=self.px(y), width=self.px(w), height=self.px(h))
        btn = tk.Button(parent if holder is None else holder, text=text, command=command,
                        bd=0, relief="flat", highlightthickness=0, anchor=anchor,
                        padx=self.px(8) if anchor == "w" else self.px(2),
                        font=font or self.f_ui, cursor="hand2")
        if holder is None:
            if parent is self.root:
                self.place(btn, x, y, w, h)
            else:
                btn.place(x=self.px(x), y=self.px(y), width=self.px(w), height=self.px(h))
        else:
            btn.pack(fill="both", expand=True, padx=1, pady=1)
            btn._holder = holder
        return btn

    def make_group(self, text, y, h):
        group = tk.LabelFrame(self.root, text=text, bd=0, relief="flat",
                              highlightthickness=1, highlightbackground=colors()["edge"],
                              font=self.f_ui)
        self.place(group, 16, y, 438, h)
        return group

    # -- 建立介面 --------------------------------------------------------
    def build(self):
        self.lbl_title = tk.Label(self.root, text="", font=self.f_title, anchor="w", bd=0)
        self.place(self.lbl_title, 16, 10, 262, 32)
        self.lbl_sub = tk.Label(self.root, text="", font=("Microsoft JhengHei UI", 8),
                                anchor="nw", justify="left", bd=0)
        self.place(self.lbl_sub, 17, 46, 436, 40)

        self.btn_theme = self.make_button(self.root, "", 292, 12, 72, 28, True, self.toggle_theme)
        self.btn_lang = self.make_button(self.root, "", 372, 12, 82, 28, True, self.toggle_lang)

        self.btn_off = self.make_button(self.root, "", 16, 90, 438, 68, False, self.do_off,
                                        font=("Microsoft JhengHei UI", 14, "bold"))

        self.g_delay = self.make_group("", 172, 132)
        self.btn_delay = self.make_button(self.g_delay, "", 14, 30, 132, 30, True,
                                          self.show_delay_menu, anchor="w")
        self.menu = tk.Menu(self.root, tearoff=0, font=self.f_ui)
        for i in range(len(DELAY_SECONDS)):
            self.menu.add_command(label=delay_name(i), command=lambda idx=i: self.pick_delay(idx))
        self.btn_start = self.make_button(self.g_delay, "", 150, 29, 96, 28, False, self.start_countdown)
        self.btn_cancel = self.make_button(self.g_delay, "", 254, 29, 58, 28, False, self.stop_countdown)

        self.lbl_count = tk.Label(self.g_delay, text="", font=self.f_big, anchor="w", bd=0)
        self.lbl_count.place(x=self.px(14), y=self.px(58), width=self.px(410), height=self.px(42))

        self.bar = tk.Canvas(self.g_delay, bd=0, highlightthickness=0, height=self.px(10))
        self.bar.place(x=self.px(14), y=self.px(106), width=self.px(410), height=self.px(12))
        self.bar.bind("<Configure>", lambda e: self.draw_bar())

        self.var_lock = tk.BooleanVar(value=False)
        self.var_force = tk.BooleanVar(value=False)
        self.var_black = tk.BooleanVar(value=CFG.blackout)

        self.chk_lock = tk.Checkbutton(self.root, text="", variable=self.var_lock, bd=0,
                                       anchor="w", font=self.f_ui, highlightthickness=0)
        self.place(self.chk_lock, 18, 310, 438, 26)
        self.chk_force = tk.Checkbutton(self.root, text="", variable=self.var_force, bd=0,
                                        anchor="w", font=self.f_ui, highlightthickness=0)
        self.place(self.chk_force, 18, 346, 438, 26)
        self.chk_black = tk.Checkbutton(self.root, text="", variable=self.var_black, bd=0,
                                        anchor="w", font=self.f_ui, highlightthickness=0,
                                        command=self.on_black_toggle)
        self.place(self.chk_black, 18, 382, 438, 30)

        self.g_plan = self.make_group("", 432, 110)
        self.lbl_plan = tk.Label(self.g_plan, text="", font=self.f_ui, anchor="w", bd=0)
        self.lbl_plan.place(x=self.px(14), y=self.px(20), width=self.px(410), height=self.px(30))
        self.btn_set1 = self.make_button(self.g_plan, "", 14, 60, 118, 32, False, lambda: self.set_plan(60))
        self.btn_set3 = self.make_button(self.g_plan, "", 142, 60, 118, 32, False, lambda: self.set_plan(180))
        self.btn_set10 = self.make_button(self.g_plan, "", 270, 60, 128, 32, False, lambda: self.set_plan(600))

        self.g_state = self.make_group("", 550, 70)
        self.lbl_status = tk.Label(self.g_state, text="", font=self.f_ui, anchor="w",
                                   justify="left", bd=0)
        self.lbl_status.place(x=self.px(14), y=self.px(20), width=self.px(410), height=self.px(42))

        self.btn_diag = self.make_button(self.root, "", 16, 632, 220, 32, True, self.diagnose)
        self.btn_hide = self.make_button(self.root, "", 250, 632, 204, 32, True, self.hide_to_tray)

    # -- 主題與語言 ------------------------------------------------------
    def apply_theme(self):
        c = colors()
        self.root.configure(bg=c["canvas"])
        for widget in (self.lbl_title, self.lbl_sub, self.chk_lock, self.chk_force, self.chk_black):
            widget.configure(bg=c["canvas"], fg=c["ink"] if widget is not self.lbl_sub else c["muted"])
        for group in (self.g_delay, self.g_plan, self.g_state):
            group.configure(bg=c["panel"], fg=c["muted"], highlightbackground=c["edge"],
                            highlightcolor=c["edge"], bd=0, highlightthickness=1)
            for child in group.winfo_children():
                if isinstance(child, tk.Label):
                    child.configure(bg=c["panel"], fg=c["ink"])
                elif isinstance(child, tk.Canvas):
                    child.configure(bg=c["panel"])
        for chk in (self.chk_lock, self.chk_force, self.chk_black):
            chk.configure(bg=c["canvas"], fg=c["ink"], activebackground=c["canvas"],
                          activeforeground=c["ink"], selectcolor=c["panel"])
        self.lbl_count.configure(bg=c["panel"])
        self.bar.configure(bg=c["panel"])
        for btn in (self.btn_start, self.btn_cancel, self.btn_set1, self.btn_set3, self.btn_set10):
            btn.configure(bg=c["soft"], fg=c["ink"], activebackground=c["line"], activeforeground=c["ink"])
        for btn in (self.btn_theme, self.btn_lang, self.btn_delay, self.btn_diag, self.btn_hide):
            btn.configure(bg=c["panel"], fg=c["ink"], activebackground=c["soft"],
                          activeforeground=c["ink"])
            holder = getattr(btn, "_holder", None)
            if holder is not None:
                holder.configure(bg=c["edge"])
        self.btn_off.configure(bg=c["accent"], fg="#ffffff", activebackground=c["accent"],
                               activeforeground="#ffffff")
        self.menu.configure(bg=c["panel"], fg=c["ink"], activebackground=c["accent"],
                            activeforeground="#ffffff", bd=0)
        self.draw_bar()
        self.root.after(80, self.draw_bar)
        self.refresh_status()

    def apply_language(self):
        self.root.title(T("title"))
        self.lbl_title.configure(text=T("title"))
        self.lbl_sub.configure(text=T("sub"))
        self.btn_off.configure(text=T("btn.off"))
        self.btn_lang.configure(text=T("btn.lang"))
        self.btn_theme.configure(text=T("btn.light") if CFG.theme == "dark" else T("btn.dark"))
        self.g_delay.configure(text=T("grp.delay"))
        self.btn_start.configure(text=T("btn.start"))
        self.btn_cancel.configure(text=T("btn.cancel"))
        self.chk_lock.configure(text=T("chk.lock"))
        self.chk_force.configure(text=T("chk.force"))
        self.chk_black.configure(text=T("chk.black"))
        self.g_plan.configure(text=T("grp.plan"))
        self.btn_set1.configure(text=T("set.1"))
        self.btn_set3.configure(text=T("set.3"))
        self.btn_set10.configure(text=T("set.10"))
        self.g_state.configure(text=T("grp.state"))
        self.btn_diag.configure(text=T("btn.diag"))
        self.btn_hide.configure(text=T("btn.hide"))
        for i in range(len(DELAY_SECONDS)):
            self.menu.entryconfigure(i, label=delay_name(i))
        self.refresh_plan()
        self.refresh_status()
        self.update_countdown_ui()

    def toggle_theme(self):
        CFG.theme = "dark" if CFG.theme == "light" else "light"
        CFG.save()
        self.apply_theme()
        self.apply_language()
        self.apply_titlebar()

    def apply_titlebar(self):
        """讓 Windows 標題列跟著深色/淺色（DwmSetWindowAttribute 20 = immersive dark mode）。"""
        try:
            hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id())
            if not hwnd:
                hwnd = self.root.winfo_id()
            value = ctypes.c_int(1 if CFG.theme == "dark" else 0)
            dwm = ctypes.windll.dwmapi
            dwm.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(value), ctypes.sizeof(value))
            dwm.DwmSetWindowAttribute(hwnd, 19, ctypes.byref(value), ctypes.sizeof(value))
            if CFG.theme == "dark":
                # 強制重繪標題列
                self.root.withdraw()
                self.root.deiconify()
        except Exception:
            pass

    def toggle_lang(self):
        CFG.lang = "en" if CFG.lang == "zh" else "zh"
        CFG.save()
        self.apply_language()

    def on_black_toggle(self):
        CFG.blackout = bool(self.var_black.get())
        CFG.save()

    # -- 延遲與倒數 ------------------------------------------------------
    def show_delay_menu(self):
        self.btn_delay.configure(relief="flat")
        try:
            self.menu.tk_popup(self.btn_delay.winfo_rootx(),
                               self.btn_delay.winfo_rooty() + self.btn_delay.winfo_height())
        finally:
            self.menu.grab_release()

    def pick_delay(self, index):
        self.delay_index = index
        self.update_countdown_ui()

    def selected_seconds(self):
        return DELAY_SECONDS[self.delay_index]

    def start_countdown(self):
        self.remain = self.selected_seconds()
        if self.remain <= 0:
            self.do_off()
            return
        self.total = self.remain
        self.deadline = time.time() + self.remain
        self.btn_cancel.configure(state="normal")
        self.btn_start.configure(state="disabled")
        self.update_countdown_ui()
        self.schedule_countdown()
        if self.root.state() == "normal" and not self.root.winfo_viewable():
            self.hide_to_tray()

    def schedule_countdown(self):
        if self._countdown_job:
            self.root.after_cancel(self._countdown_job)
        self._countdown_job = self.root.after(250, self.on_countdown)

    def on_countdown(self):
        if self.deadline is None:
            return
        left = int(round(self.deadline - time.time() + 0.49))
        if left <= 0:
            self.do_off()
            return
        if left != self.remain:
            self.remain = left
            self.update_countdown_ui()
        self.schedule_countdown()

    def stop_countdown(self):
        if self._countdown_job:
            self.root.after_cancel(self._countdown_job)
            self._countdown_job = None
        self.deadline = None
        self.remain = -1
        self.total = 0
        self.btn_cancel.configure(state="disabled")
        self.btn_start.configure(state="normal")
        self.update_countdown_ui()

    def update_countdown_ui(self):
        c = colors()
        self.btn_delay.configure(text=delay_name(self.delay_index) + "    ▾")
        if self.remain > 0:
            text = fmt_sec(self.remain)
            self.lbl_count.configure(text=text, fg=c["accent"])
            self.root.title(T("count.title").format(text))
            if self.tray:
                self.tray.title = T("title") + " " + text
        else:
            sec = self.selected_seconds()
            self.lbl_count.configure(text=T("count.idle") if sec <= 0 else fmt_sec(sec), fg=c["muted"])
            self.root.title(T("title"))
            if self.tray:
                self.tray.title = T("title")
        self.draw_bar()

    def draw_bar(self):
        c = colors()
        self.bar.delete("all")
        w = self.bar.winfo_width() or self.px(410)
        h = self.px(8)
        self.bar.create_rectangle(0, 0, w, h, fill=c["track"], outline="")
        if self.remain > 0 and self.total > 0:
            filled = max(int(w * self.remain / self.total), self.px(6))
            self.bar.create_rectangle(0, 0, min(filled, w), h, fill=c["accent"], outline="")

    # -- 關屏 / 喚醒 -----------------------------------------------------
    def do_off(self):
        self.stop_countdown()
        if self.var_lock.get():
            try:
                lock_workstation()
            except Exception:
                pass
        if CFG.blackout:
            self.blackout.start()
            return
        monitor_off()
        if self.var_force.get():
            ddc_power(4)
        self.watch_start()

    def watch_start(self):
        if self.watching:
            return
        self.watching = True
        self.last_tick = last_input_tick()
        threading.Thread(target=self._watch_loop, daemon=True).start()

    def watch_stop(self):
        self.watching = False

    def _watch_loop(self):
        while self.watching:
            time.sleep(0.2)
            tick = last_input_tick()
            if tick != self.last_tick:
                self.last_tick = tick
                if (time.time() - self.blackout.start_tick) < 0.7 and self.blackout.active:
                    continue
                self.root.after(0, self.on_input_seen)
                return

    def on_input_seen(self):
        if self.blackout.active:
            self.blackout.stop()
            return
        self.send_wake_burst()

    def send_wake_burst(self):
        monitor_on()
        if self.var_force.get():
            ddc_power(1)
        for delay in (600, 1200):
            self.root.after(delay, self._wake_again)

    def _wake_again(self):
        monitor_on()
        if self.var_force.get():
            ddc_power(1)

    def do_wake(self):
        self.watch_stop()
        self.blackout.stop()
        try:
            ddc_power(1)
        except Exception:
            pass
        self.send_wake_burst()

    # -- 電源計劃 --------------------------------------------------------
    def refresh_plan(self):
        data = read_plan_timeout()
        if data:
            self.lbl_plan.configure(text=T("plan.now").format(describe(data[0]), describe(data[1])))
        else:
            self.lbl_plan.configure(text=T("plan.failed"))

    def set_plan(self, seconds):
        for args in (("/setacvalueindex SCHEME_CURRENT SUB_VIDEO VIDEOIDLE %d" % seconds),
                     ("/setdcvalueindex SCHEME_CURRENT SUB_VIDEO VIDEOIDLE %d" % seconds),
                     "/setactive SCHEME_CURRENT"):
            try:
                subprocess.run(["powercfg"] + args.split(), capture_output=True, timeout=8)
            except Exception:
                pass
        self.refresh_plan()

    # -- 狀態 ------------------------------------------------------------
    def start_tick_loop(self):
        self.refresh_status()
        self._tick_job = self.root.after(1000, self.start_tick_loop)

    def refresh_status(self):
        if self.blackout.active:
            self.lbl_status.configure(text=T("state.black"))
            return
        self.lbl_status.configure(text=T("state.idle").format(_idle()))

    def diagnose(self):
        hint = "Any [PROCESS] entry under DISPLAY above is the blocker"
        if CFG.lang == "zh":
            hint = "=== 以上 DISPLAY 段落若有 [PROCESS] 就是它在阻擋 ==="
        try:
            ctypes.windll.shell32.ShellExecuteW(
                None, "runas", "cmd.exe", '/k powercfg /requests & echo. & echo %s' % hint, None, 1)
        except Exception:
            pass

    # -- 系統匣 ----------------------------------------------------------
    def hide_to_tray(self):
        if self.tray is None:
            self.build_tray()
        self.root.withdraw()

    def build_tray(self):
        import pystray
        from PIL import Image, ImageDraw

        size = 64
        img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.ellipse((0, 0, size - 1, size - 1), fill=colors()["accent"])
        d.rectangle((16, 18, 48, 40), outline="white", width=5)
        d.line((32, 40, 32, 48), fill="white", width=5)
        d.line((22, 48, 42, 48), fill="white", width=5)

        menu = pystray.Menu(
            pystray.MenuItem(T("tray.off"), lambda *_: self.root.after(0, self.do_off), default=True),
            pystray.MenuItem(T("tray.delay1"), lambda *_: self.root.after(0, self._tray_delay)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(T("tray.wake"), lambda *_: self.root.after(0, self.do_wake)),
            pystray.MenuItem(T("tray.show"), lambda *_: self.root.after(0, self.show_window)),
            pystray.MenuItem(T("tray.exit"), lambda *_: self.root.after(0, self.quit)),
        )
        self.tray = pystray.Icon("ScreenSleeperPy", img, T("title"), menu)
        threading.Thread(target=self.tray.run, daemon=True).start()

    def _tray_delay(self):
        self.delay_index = 3
        self.start_countdown()

    def show_window(self):
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def quit(self):
        self.watching = False
        if self.tray:
            try:
                self.tray.stop()
            except Exception:
                pass
        self.root.destroy()

    def run(self):
        self.root.mainloop()


def main():
    app = App()

    args = sys.argv[1:]
    if "--off-now" in args:
        app.root.after(800, app.do_off)
    if "--blackout-now" in args:
        CFG.blackout = True
        app.var_black.set(True)
        app.root.after(800, app.do_off)

    app.run()


if __name__ == "__main__":
    main()
