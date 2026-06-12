#!/usr/bin/env python3
"""Datto RMM OS Dashboard — live device OS status viewer."""

import tkinter as tk
from tkinter import ttk, messagebox
import json
import threading
import base64
import urllib.request
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

CONFIG_PATH = Path(__file__).parent / "datto_config.json"

# ─── Helpers ──────────────────────────────────────────────────────────────────

def _load_config():
    if not CONFIG_PATH.exists():
        return None
    try:
        return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except Exception:
        return None


def _strip_domain(user):
    if user and "\\" in user:
        return user.split("\\", 1)[1]
    return user or ""


def _parse_last_seen(val):
    if not val:
        return ""
    try:
        ts = val / 1000 if val > 1e10 else val
        dt = datetime.fromtimestamp(ts)
        secs = int((datetime.now() - dt).total_seconds())
        if secs < 60:
            return f"{secs}s ago"
        if secs < 3600:
            return f"{secs // 60}m ago"
        if secs < 86400:
            return f"{secs // 3600}h ago"
        return f"{secs // 86400}d ago"
    except Exception:
        return ""


def _categorize_os(os_str):
    s = (os_str or "").lower()
    if "windows 11" in s:
        return "Windows 11"
    if "windows 10" in s:
        return "Windows 10"
    if "windows server" in s or "server 20" in s:
        return "Server"
    if "windows 7" in s or "windows 8" in s:
        return "Legacy Windows"
    if "mac" in s or "os x" in s or "macos" in s:
        return "macOS"
    if any(x in s for x in ("linux", "ubuntu", "centos", "debian", "rhel", "fedora")):
        return "Linux"
    return "Other" if s else "Unknown"


def _normalize(device):
    os_str = (device.get("operatingSystem") or "").strip()
    return {
        "_uid":         device.get("uid") or device.get("id") or "",
        "hostname":     (device.get("hostname") or device.get("displayName") or "").strip(),
        "manufacturer": "",
        "model":        "",
        "os":           os_str,
        "os_family":    _categorize_os(os_str),
        "status":       "Online" if device.get("online") else "Offline",
        "last_seen":    _parse_last_seen(device.get("lastSeen") or device.get("lastContact")),
        "last_user":    _strip_domain(device.get("lastLoggedInUser")),
        "ip":           (device.get("intIpAddress") or "").strip(),
        "site":         (device.get("siteName") or "").strip(),
    }


# ─── Datto API ────────────────────────────────────────────────────────────────

class DattoRMM:
    _AUTH_CREDS = base64.b64encode(b"public-client:public").decode()

    def __init__(self, base_url, api_key, secret_key):
        self.base_url   = base_url.rstrip("/")
        self.api_key    = api_key
        self.secret_key = secret_key
        self._token     = None

    def authenticate(self):
        payload = urllib.parse.urlencode({
            "grant_type": "password",
            "username":   self.api_key,
            "password":   self.secret_key,
        }).encode()
        req = urllib.request.Request(
            f"{self.base_url}/auth/oauth/token",
            data    = payload,
            headers = {
                "Authorization": f"Basic {self._AUTH_CREDS}",
                "Content-Type":  "application/x-www-form-urlencoded",
            },
            method  = "POST",
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read())
        self._token = data["access_token"]

    def _get(self, url):
        req = urllib.request.Request(
            url, headers={"Authorization": f"Bearer {self._token}"},
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read())

    def get_device(self, uid):
        return self._get(f"{self.base_url}/api/v2/device/{uid}")

    def get_devices(self, site_uid=None):
        if not self._token:
            self.authenticate()
        url = (f"{self.base_url}/api/v2/site/{site_uid}/devices"
               if site_uid else f"{self.base_url}/api/v2/account/devices")
        devices = []
        while url:
            data = self._get(url)
            devices.extend(data.get("devices", []))
            url = data.get("pageDetails", {}).get("nextPageUrl")
        return devices


# ─── Dashboard ────────────────────────────────────────────────────────────────

COLS = [
    ("hostname",     "Hostname",          180),
    ("manufacturer", "Manufacturer",      130),
    ("model",        "Model",             150),
    ("os",           "Operating System",  240),
    ("os_family",    "OS Family",         110),
    ("status",       "Status",             72),
    ("last_seen",    "Last Seen",         100),
    ("last_user",    "Last User",         140),
    ("ip",           "IP Address",        120),
    ("site",         "Site",              140),
]

# (key, label, color, filter_type, filter_value)
# filter_type: "status" | "os_family" | None (show all)
# filter_value: "_other_" = everything not in _MAIN_OS_FAMILIES
CARDS = [
    ("total",   "Total",      "#333333", None,        None),
    ("online",  "Online",     "#2E7D32", "status",    "Online"),
    ("offline", "Offline",    "#C62828", "status",    "Offline"),
    ("win11",   "Windows 11", "#1565C0", "os_family", "Windows 11"),
    ("win10",   "Windows 10", "#0277BD", "os_family", "Windows 10"),
    ("server",  "Server",     "#6A1B9A", "os_family", "Server"),
    ("other",   "Other OS",   "#555555", "os_family", "_other_"),
]

_MAIN_OS_FAMILIES  = frozenset({"Windows 11", "Windows 10", "Server"})
_CARD_BG_NORMAL    = "#FFFFFF"
_CARD_BG_SELECTED  = "#F0F0FF"
_CARD_BORDER_NORM  = "#CCCCCC"


class DattoOSDashboard(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Datto OS Dashboard")
        self.geometry("1280x720")
        self.minsize(900, 500)

        self._all_devices     = []
        self._sort_col        = "hostname"
        self._sort_rev        = False
        self._other_os_active = False   # True when "Other OS" card is active
        self._hn_hide_mode    = False   # True = hide matching, False = show only

        self._build_ui()
        self.after(150, self._refresh)

    # ── Build UI ──────────────────────────────────────────────────────────────

    def _build_ui(self):
        self.columnconfigure(0, weight=1)
        self.rowconfigure(3, weight=1)

        # Header
        hdr = ttk.Frame(self, padding=(12, 8, 12, 4))
        hdr.grid(row=0, column=0, sticky="ew")
        ttk.Label(hdr, text="Datto OS Dashboard",
                  font=("Segoe UI", 14, "bold")).pack(side=tk.LEFT)
        self._status_lbl = ttk.Label(hdr, text="", foreground="#777777")
        self._status_lbl.pack(side=tk.LEFT, padx=14)
        self._refresh_btn = ttk.Button(hdr, text="Refresh", command=self._refresh)
        self._refresh_btn.pack(side=tk.RIGHT)

        # Summary cards — clickable
        cards_frame = ttk.Frame(self, padding=(12, 0, 12, 8))
        cards_frame.grid(row=1, column=0, sticky="ew")
        self._card_frames   = {}
        self._card_vars     = {}
        self._card_children = {}   # key → list of child widgets for bg sync

        for key, label, color, ftype, fval in CARDS:
            outer = tk.Frame(cards_frame, bg=_CARD_BG_NORMAL,
                             highlightthickness=1,
                             highlightbackground=_CARD_BORDER_NORM,
                             cursor="hand2")
            outer.pack(side=tk.LEFT, padx=3, fill=tk.Y, ipadx=8, ipady=4)

            title_lbl = tk.Label(outer, text=label, font=("Segoe UI", 8),
                                 fg="#666666", bg=_CARD_BG_NORMAL)
            title_lbl.pack(pady=(6, 0))

            var = tk.StringVar(value="—")
            num_lbl = tk.Label(outer, textvariable=var,
                               font=("Segoe UI", 20, "bold"),
                               fg=color, width=5, anchor="center",
                               bg=_CARD_BG_NORMAL)
            num_lbl.pack(pady=(0, 6))

            for w in (outer, title_lbl, num_lbl):
                w.bind("<Button-1>",
                       lambda _, k=key, ft=ftype, fv=fval: self._card_click(k, ft, fv))

            self._card_frames[key]   = outer
            self._card_vars[key]     = var
            self._card_children[key] = [title_lbl, num_lbl]

        # Filter bar
        fbar = ttk.Frame(self, padding=(12, 0, 12, 6))
        fbar.grid(row=2, column=0, sticky="ew")

        ttk.Label(fbar, text="OS Family:").pack(side=tk.LEFT)
        self._os_filter = tk.StringVar(value="All")
        self._os_cb = ttk.Combobox(fbar, textvariable=self._os_filter,
                                   values=["All"], state="readonly", width=15)
        self._os_cb.pack(side=tk.LEFT, padx=(4, 14))
        self._os_cb.bind("<<ComboboxSelected>>",
                         lambda _: self._on_os_combobox_changed())

        ttk.Label(fbar, text="Status:").pack(side=tk.LEFT)
        self._status_filter = tk.StringVar(value="All")
        status_cb = ttk.Combobox(fbar, textvariable=self._status_filter,
                                 values=["All", "Online", "Offline"],
                                 state="readonly", width=9)
        status_cb.pack(side=tk.LEFT, padx=(4, 14))
        status_cb.bind("<<ComboboxSelected>>", lambda _: self._apply_filters())

        ttk.Label(fbar, text="Search:").pack(side=tk.LEFT)
        self._search_var = tk.StringVar()
        ttk.Entry(fbar, textvariable=self._search_var, width=20).pack(
            side=tk.LEFT, padx=(4, 14))
        self._search_var.trace_add("write", lambda *_: self._apply_filters())

        ttk.Label(fbar, text="Hostname starts with:").pack(side=tk.LEFT)
        self._hn_filter_var = tk.StringVar()
        ttk.Entry(fbar, textvariable=self._hn_filter_var, width=12).pack(
            side=tk.LEFT, padx=(4, 4))
        self._hn_filter_var.trace_add("write", lambda *_: self._apply_filters())
        self._hn_toggle_btn = ttk.Button(
            fbar, text="Show only", width=10, command=self._toggle_hn_mode)
        self._hn_toggle_btn.pack(side=tk.LEFT)

        # Table
        tbl = ttk.Frame(self)
        tbl.grid(row=3, column=0, sticky="nsew", padx=12)
        tbl.columnconfigure(0, weight=1)
        tbl.rowconfigure(0, weight=1)

        self._tree = ttk.Treeview(tbl, columns=[c[0] for c in COLS],
                                  show="headings", selectmode="browse")
        for key, label, width in COLS:
            self._tree.heading(key, text=label,
                               command=lambda k=key: self._sort_by(k))
            self._tree.column(key, width=width, minwidth=50)

        vsb = ttk.Scrollbar(tbl, orient="vertical",   command=self._tree.yview)
        hsb = ttk.Scrollbar(tbl, orient="horizontal", command=self._tree.xview)
        self._tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        self._tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")

        self._tree.tag_configure("online",  background="#E8F5E9")
        self._tree.tag_configure("offline", background="#FFEBEE")

        # Footer count
        self._count_lbl = ttk.Label(self, text="", foreground="#888888",
                                    padding=(12, 3, 0, 6))
        self._count_lbl.grid(row=4, column=0, sticky="w")

    # ── Card interaction ──────────────────────────────────────────────────────

    def _card_click(self, key, filter_type, filter_value):
        if self._is_card_selected(key):
            # clicking the active card resets to show-all
            self._os_filter.set("All")
            self._status_filter.set("All")
            self._other_os_active = False
        elif filter_type is None:
            self._os_filter.set("All")
            self._status_filter.set("All")
            self._other_os_active = False
        elif filter_type == "status":
            self._status_filter.set(filter_value)
            self._os_filter.set("All")
            self._other_os_active = False
        elif filter_type == "os_family":
            self._status_filter.set("All")
            if filter_value == "_other_":
                self._os_filter.set("All")
                self._other_os_active = True
            else:
                self._os_filter.set(filter_value)
                self._other_os_active = False

        self._apply_filters()

    def _toggle_hn_mode(self):
        self._hn_hide_mode = not self._hn_hide_mode
        self._hn_toggle_btn.config(
            text="Hide matching" if self._hn_hide_mode else "Show only"
        )
        self._apply_filters()

    def _on_os_combobox_changed(self):
        self._other_os_active = False
        self._apply_filters()

    def _is_card_selected(self, key):
        os_fam = self._os_filter.get()
        status = self._status_filter.get()
        if key == "total":
            return os_fam == "All" and status == "All" and not self._other_os_active
        if key == "online":
            return status == "Online"
        if key == "offline":
            return status == "Offline"
        if key == "win11":
            return os_fam == "Windows 11" and not self._other_os_active
        if key == "win10":
            return os_fam == "Windows 10" and not self._other_os_active
        if key == "server":
            return os_fam == "Server" and not self._other_os_active
        if key == "other":
            return self._other_os_active
        return False

    def _update_card_styles(self):
        for key, color in ((c[0], c[2]) for c in CARDS):
            frame    = self._card_frames[key]
            selected = self._is_card_selected(key)
            bg        = _CARD_BG_SELECTED if selected else _CARD_BG_NORMAL
            border    = color             if selected else _CARD_BORDER_NORM
            thickness = 2                 if selected else 1
            frame.config(bg=bg, highlightbackground=border,
                         highlightthickness=thickness)
            for child in self._card_children[key]:
                child.config(bg=bg)

    # ── Data ──────────────────────────────────────────────────────────────────

    def _refresh(self):
        cfg = _load_config()
        if not cfg:
            messagebox.showerror(
                "Config Missing",
                f"Could not read:\n{CONFIG_PATH}\n\n"
                "Ensure datto_config.json contains valid credentials.",
                parent=self,
            )
            return

        self._refresh_btn.config(state=tk.DISABLED, text="Loading…")
        self._status_lbl.config(text="Fetching devices…", foreground="#555555")
        self.update_idletasks()

        def run():
            try:
                rmm  = DattoRMM(cfg["base_url"], cfg["api_key"], cfg["secret_key"])
                raw  = rmm.get_devices(site_uid=cfg.get("site_uid") or None)
                devs = [_normalize(d) for d in raw]
                self._rmm = rmm
                self.after(0, lambda: self._on_loaded(devs, None))
            except Exception as exc:
                err = str(exc)
                self.after(0, lambda: self._on_loaded([], err))

        threading.Thread(target=run, daemon=True).start()

    def _on_loaded(self, devices, error):
        self._refresh_btn.config(state=tk.NORMAL, text="Refresh")
        if error:
            self._status_lbl.config(text=f"Error: {error}", foreground="#CC0000")
            messagebox.showerror("Load Failed", error, parent=self)
            return

        self._all_devices = devices
        self._status_lbl.config(
            text=f"Updated {datetime.now().strftime('%H:%M:%S')}",
            foreground="#555555",
        )
        self._update_cards()
        self._update_os_filter()
        self._apply_filters()
        self.after(100, self._load_device_details)

    # ── Detail loading ────────────────────────────────────────────────────────

    def _load_device_details(self):
        rmm     = getattr(self, "_rmm", None)
        devices = self._all_devices
        if not rmm or not devices:
            return

        uid_map = {d["_uid"]: d for d in devices if d["_uid"]}
        if not uid_map:
            return

        total = len(uid_map)
        self._status_lbl.config(text=f"Loading details… 0/{total}", foreground="#555555")

        def fetch_one(uid):
            try:
                detail = rmm.get_device(uid)
                return uid, detail
            except Exception:
                return uid, {}

        def run():
            done = 0
            milestones = {total // 4, total // 2, (3 * total) // 4, total}
            with ThreadPoolExecutor(max_workers=10) as pool:
                futures = {pool.submit(fetch_one, uid): uid for uid in uid_map}
                for future in as_completed(futures):
                    uid, detail = future.result()
                    dev = uid_map.get(uid)
                    if dev:
                        dev["manufacturer"] = (detail.get("manufacturer") or "").strip()
                        dev["model"]        = (detail.get("model") or "").strip()
                    done += 1
                    if done in milestones:
                        self.after(0, lambda d=done, t=total: self._on_details_progress(d, t))
            self.after(0, self._on_details_done)

        threading.Thread(target=run, daemon=True).start()

    def _on_details_progress(self, done, total):
        self._status_lbl.config(text=f"Loading details… {done}/{total}", foreground="#555555")
        self._apply_filters()

    def _on_details_done(self):
        self._status_lbl.config(
            text=f"Updated {datetime.now().strftime('%H:%M:%S')}",
            foreground="#555555",
        )
        self._apply_filters()

    # ── Cards / Filters / Table ───────────────────────────────────────────────

    def _update_cards(self):
        devs   = self._all_devices
        total  = len(devs)
        online = sum(1 for d in devs if d["status"] == "Online")
        fam    = {}
        for d in devs:
            fam[d["os_family"]] = fam.get(d["os_family"], 0) + 1

        self._card_vars["total"].set(str(total))
        self._card_vars["online"].set(str(online))
        self._card_vars["offline"].set(str(total - online))
        self._card_vars["win11"].set(str(fam.get("Windows 11", 0)))
        self._card_vars["win10"].set(str(fam.get("Windows 10", 0)))
        self._card_vars["server"].set(str(fam.get("Server", 0)))
        other = sum(v for k, v in fam.items() if k not in _MAIN_OS_FAMILIES)
        self._card_vars["other"].set(str(other))

    def _update_os_filter(self):
        families = sorted({d["os_family"] for d in self._all_devices})
        self._os_cb["values"] = ["All"] + families

    def _apply_filters(self):
        os_fam = self._os_filter.get()
        status = self._status_filter.get()
        search = self._search_var.get().lower().strip()

        rows = self._all_devices

        if self._other_os_active:
            rows = [d for d in rows if d["os_family"] not in _MAIN_OS_FAMILIES]
        elif os_fam != "All":
            rows = [d for d in rows if d["os_family"] == os_fam]

        if status == "Online":
            rows = [d for d in rows if d["status"] == "Online"]
        elif status == "Offline":
            rows = [d for d in rows if d["status"] == "Offline"]

        if search:
            rows = [d for d in rows if any(
                search in (d.get(f) or "").lower()
                for f in ("hostname", "os", "last_user", "ip", "site")
            )]

        hn_prefix = self._hn_filter_var.get().lower().strip()
        if hn_prefix:
            matches = lambda d: (d["hostname"] or "").lower().startswith(hn_prefix)
            if self._hn_hide_mode:
                rows = [d for d in rows if not matches(d)]
            else:
                rows = [d for d in rows if matches(d)]

        rows = sorted(rows,
                      key=lambda d: (d.get(self._sort_col) or "").lower(),
                      reverse=self._sort_rev)

        self._tree.delete(*self._tree.get_children())
        for d in rows:
            tag = "online" if d["status"] == "Online" else "offline"
            self._tree.insert("", "end", values=[d[c[0]] for c in COLS], tags=(tag,))

        self._count_lbl.config(
            text=f"{len(rows)} of {len(self._all_devices)} device(s)"
        )
        self._update_card_styles()

    # ── Sort ──────────────────────────────────────────────────────────────────

    def _sort_by(self, col):
        if self._sort_col == col:
            self._sort_rev = not self._sort_rev
        else:
            self._sort_col = col
            self._sort_rev = False
        self._apply_filters()


# ─── Entry point ──────────────────────────────────────────────────────────────

if __name__ == "__main__":
    app = DattoOSDashboard()
    app.mainloop()
