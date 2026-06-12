"""
Windows Event Viewer — Desktop GUI
Reads System and Application event logs using pywin32.
Requires: pip install pywin32
"""

import tkinter as tk
from tkinter import ttk, messagebox
import threading
from collections import Counter
import win32evtlog
import win32evtlogutil
import win32con
import pywintypes

EVENT_TYPES = {
    win32con.EVENTLOG_ERROR_TYPE: "Error",
    win32con.EVENTLOG_WARNING_TYPE: "Warning",
    win32con.EVENTLOG_INFORMATION_TYPE: "Information",
    win32con.EVENTLOG_AUDIT_SUCCESS: "Audit Success",
    win32con.EVENTLOG_AUDIT_FAILURE: "Audit Failure",
}

TYPE_COLORS = {
    "Error": "#ffcccc",
    "Warning": "#fff3cc",
    "Information": "#ffffff",
    "Audit Success": "#ccffcc",
    "Audit Failure": "#ffccff",
}

LOG_NAMES = ["System", "Application", "Security"]
MAX_EVENTS = 1000


def read_events(log_name: str, max_count: int) -> list:
    """Read events from a Windows event log."""
    events = []
    try:
        handle = win32evtlog.OpenEventLog(None, log_name)
        flags = win32evtlog.EVENTLOG_BACKWARDS_READ | win32evtlog.EVENTLOG_SEQUENTIAL_READ
        while len(events) < max_count:
            records = win32evtlog.ReadEventLog(handle, flags, 0)
            if not records:
                break
            for ev in records:
                if len(events) >= max_count:
                    break
                try:
                    msg = win32evtlogutil.SafeFormatMessage(ev, log_name)
                except Exception:
                    msg = "(message unavailable)"
                etype = EVENT_TYPES.get(ev.EventType, f"Unknown({ev.EventType})")
                events.append({
                    "time": ev.TimeGenerated.Format() if ev.TimeGenerated else "",
                    "source": ev.SourceName,
                    "event_id": ev.EventID & 0xFFFF,
                    "type": etype,
                    "message": msg.strip().replace("\n", " ").replace("\r", ""),
                    "full_message": msg.strip(),
                    "log": log_name,
                })
        win32evtlog.CloseEventLog(handle)
    except pywintypes.error as e:
        hint = " — run as Administrator to access this log." if e.winerror == 5 else ""
        raise RuntimeError(f"Cannot open '{log_name}' log: {e.strerror}{hint}") from e
    return events


class EventViewerApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Windows Event Viewer")
        self.geometry("1100x700")
        self.minsize(800, 500)
        self._all_events = []
        self._sort_reverse = {}
        self._build_ui()
        self._refresh()

    # ── UI construction ──────────────────────────────────────────────────────

    def _build_ui(self):
        self._build_toolbar()
        self._build_table()
        self._build_recommendations_pane()
        self._build_detail_pane()
        self._build_statusbar()

    def _build_toolbar(self):
        bar = ttk.Frame(self, padding=6)
        bar.pack(fill="x", side="top")

        ttk.Label(bar, text="Log:").pack(side="left")
        self._log_var = tk.StringVar(value="All")
        log_cb = ttk.Combobox(bar, textvariable=self._log_var, width=14,
                              values=["All"] + LOG_NAMES, state="readonly")
        log_cb.pack(side="left", padx=(4, 12))
        log_cb.bind("<<ComboboxSelected>>", lambda _: self._apply_filter())

        ttk.Label(bar, text="Type:").pack(side="left")
        self._type_var = tk.StringVar(value="All")
        type_cb = ttk.Combobox(bar, textvariable=self._type_var, width=14,
                               values=["All", "Error", "Warning", "Information",
                                       "Audit Success", "Audit Failure"],
                               state="readonly")
        type_cb.pack(side="left", padx=(4, 12))
        type_cb.bind("<<ComboboxSelected>>", lambda _: self._apply_filter())

        ttk.Label(bar, text="Search:").pack(side="left")
        self._search_var = tk.StringVar()
        self._search_var.trace_add("write", lambda *_: self._apply_filter())
        ttk.Entry(bar, textvariable=self._search_var, width=24).pack(side="left", padx=(4, 12))

        ttk.Label(bar, text="Max events:").pack(side="left")
        self._max_var = tk.StringVar(value=str(MAX_EVENTS))
        ttk.Entry(bar, textvariable=self._max_var, width=6).pack(side="left", padx=(4, 12))

        self._refresh_btn = ttk.Button(bar, text="Refresh", command=self._refresh)
        self._refresh_btn.pack(side="left")

    def _build_table(self):
        frame = ttk.Frame(self)
        frame.pack(fill="both", expand=True, padx=6, pady=(0, 4))

        cols = ("time", "log", "source", "event_id", "type", "message")
        headings = ("Date / Time", "Log", "Source", "Event ID", "Type", "Message")
        widths = (160, 80, 160, 80, 100, 500)

        self._tree = ttk.Treeview(frame, columns=cols, show="headings", selectmode="browse")
        for col, heading, width in zip(cols, headings, widths):
            self._tree.heading(col, text=heading,
                               command=lambda c=col: self._sort_by(c))
            self._tree.column(col, width=width, stretch=(col == "message"))

        vsb = ttk.Scrollbar(frame, orient="vertical", command=self._tree.yview)
        hsb = ttk.Scrollbar(frame, orient="horizontal", command=self._tree.xview)
        self._tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)

        self._tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)

        for etype, color in TYPE_COLORS.items():
            self._tree.tag_configure(etype, background=color)

        self._tree.bind("<<TreeviewSelect>>", self._on_select)

    def _build_detail_pane(self):
        pane = ttk.LabelFrame(self, text="Event Details", padding=6)
        pane.pack(fill="x", side="bottom", padx=6, pady=(0, 4))

        self._detail_text = tk.Text(pane, height=7, wrap="word",
                                    state="disabled", font=("Consolas", 9))
        sb = ttk.Scrollbar(pane, orient="vertical", command=self._detail_text.yview)
        self._detail_text.configure(yscrollcommand=sb.set)
        self._detail_text.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

    def _build_recommendations_pane(self):
        pane = ttk.LabelFrame(self, text="Summary & Recommendations", padding=6)
        pane.pack(fill="x", side="bottom", padx=6, pady=(0, 4))

        self._rec_text = tk.Text(pane, height=5, wrap="word",
                                 state="disabled", font=("Consolas", 9))
        self._rec_text.tag_configure("summary", foreground="#333333")
        self._rec_text.tag_configure("ok",      foreground="#006600")
        self._rec_text.tag_configure("warn",    foreground="#996600")
        self._rec_text.tag_configure("error",   foreground="#cc0000")

        sb = ttk.Scrollbar(pane, orient="vertical", command=self._rec_text.yview)
        self._rec_text.configure(yscrollcommand=sb.set)
        self._rec_text.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")

    def _update_recommendations(self, events):
        errors   = [ev for ev in events if ev["type"] == "Error"]
        warnings = [ev for ev in events if ev["type"] == "Warning"]
        info     = [ev for ev in events if ev["type"] == "Information"]
        total    = len(events)

        self._rec_text.configure(state="normal")
        self._rec_text.delete("1.0", "end")

        summary = (f"Total: {total}  |  Errors: {len(errors)}"
                   f"  |  Warnings: {len(warnings)}  |  Informational: {len(info)}")
        self._rec_text.insert("end", summary + "\n", "summary")
        self._rec_text.insert("end", "\n")

        recs = self._generate_recommendations(events, errors, warnings)
        if recs:
            for text, tag in recs:
                self._rec_text.insert("end", f"  • {text}\n", tag)
        else:
            self._rec_text.insert("end", "  • No issues detected — system appears healthy.\n", "ok")

        self._rec_text.configure(state="disabled")

    def _generate_recommendations(self, events, errors, warnings):
        recs = []
        if not events:
            return recs

        # High error volume
        if len(errors) > 100:
            recs.append((f"{len(errors)} errors detected — run System Health Report "
                         "(perfmon /report) for a full diagnosis.", "error"))
        elif len(errors) > 20:
            recs.append((f"{len(errors)} errors detected — investigate the top sources below.", "warn"))

        # Top repeat offenders (5+ errors from same source)
        if errors:
            for source, count in Counter(ev["source"] for ev in errors).most_common(3):
                if count >= 5:
                    recs.append((f"'{source}' logged {count} error(s) — investigate this component.", "error"))

        # Disk / storage
        disk_kw = {"disk", "ntfs", "storport", "volmgr", "iastora", "atapi", "cdrom"}
        disk_errors = [ev for ev in errors
                       if any(k in ev["source"].lower() for k in disk_kw)
                       or any(p in ev["message"].lower() for p in ("bad sector", "i/o error", "disk error"))]
        if disk_errors:
            recs.append((f"{len(disk_errors)} disk-related error(s) — run 'chkdsk C: /f /r' "
                         "and check S.M.A.R.T. status.", "error"))

        # Memory
        mem_kw = {"whea-logger", "memorydiagsvc", "paging"}
        mem_errors = [ev for ev in errors
                      if any(k in ev["source"].lower() for k in mem_kw)
                      or "memory" in ev["message"].lower()]
        if mem_errors:
            recs.append((f"{len(mem_errors)} memory-related error(s) — "
                         "run Windows Memory Diagnostic (mdsched.exe).", "error"))

        # Service failures
        svc_errors = [ev for ev in errors if "service control manager" in ev["source"].lower()]
        if svc_errors:
            recs.append((f"{len(svc_errors)} service failure(s) — "
                         "check Services panel (services.msc) for stopped services.", "warn"))

        # Application crashes
        crash_kw = {"application error", "windows error reporting", ".net runtime", "application hang"}
        crashes = [ev for ev in errors if any(k in ev["source"].lower() for k in crash_kw)]
        if crashes:
            recs.append((f"{len(crashes)} application crash(es) — "
                         "update or reinstall the affected application.", "warn"))

        # Driver issues
        driver_errors = [ev for ev in errors
                         if "driver" in ev["source"].lower() or "driver" in ev["message"].lower()]
        if driver_errors:
            recs.append((f"{len(driver_errors)} driver-related error(s) — "
                         "check Device Manager (devmgmt.msc) for problem devices.", "warn"))

        # Network
        net_kw = {"tcpip", "dnsclient", "dhcp", "netlogon", "mrxsmb"}
        net_errors = [ev for ev in errors if any(k in ev["source"].lower() for k in net_kw)]
        if net_errors:
            recs.append((f"{len(net_errors)} network error(s) — "
                         "run 'netsh winsock reset' or check network adapter settings.", "warn"))

        # Only warnings, no errors
        if not errors and len(warnings) > 30:
            recs.append((f"{len(warnings)} warnings present — "
                         "review for potential issues before they escalate.", "warn"))

        return recs

    def _build_statusbar(self):
        self._status_var = tk.StringVar(value="Ready")
        bar = ttk.Label(self, textvariable=self._status_var, anchor="w",
                        relief="sunken", padding=(6, 2))
        bar.pack(fill="x", side="bottom")

    # ── Data loading ─────────────────────────────────────────────────────────

    def _refresh(self):
        try:
            max_events = int(self._max_var.get())
        except ValueError:
            max_events = MAX_EVENTS

        self._refresh_btn.configure(state="disabled")
        self._status_var.set("Loading events...")
        self._tree.delete(*self._tree.get_children())
        self._all_events = []

        def worker():
            results = []
            errors = []
            for log_name in LOG_NAMES:
                try:
                    results.extend(read_events(log_name, max_events))
                except RuntimeError as exc:
                    errors.append(str(exc))
            self.after(0, self._on_loaded, results, errors)

        threading.Thread(target=worker, daemon=True).start()

    def _on_loaded(self, events, errors):
        self._all_events = events
        if errors:
            messagebox.showwarning("Warning", "\n".join(errors))
        self._apply_filter()
        self._refresh_btn.configure(state="normal")

    # ── Filtering & display ───────────────────────────────────────────────────

    def _apply_filter(self):
        log_filter = self._log_var.get()
        type_filter = self._type_var.get()
        search = self._search_var.get().lower()

        filtered = [
            ev for ev in self._all_events
            if (log_filter == "All" or ev["log"] == log_filter)
            and (type_filter == "All" or ev["type"] == type_filter)
            and (not search or search in ev["source"].lower()
                 or search in ev["message"].lower()
                 or search in str(ev["event_id"]))
        ]

        self._tree.delete(*self._tree.get_children())
        for ev in filtered:
            tag = ev["type"] if ev["type"] in TYPE_COLORS else ""
            self._tree.insert("", "end", values=(
                ev["time"], ev["log"], ev["source"],
                ev["event_id"], ev["type"],
                ev["message"][:200],
            ), tags=(tag,))

        total = len(self._all_events)
        shown = len(filtered)
        self._status_var.set(
            f"Showing {shown} of {total} events "
            f"({'all logs' if log_filter == 'All' else log_filter})"
        )
        self._update_recommendations(filtered)

    def _on_select(self, _event):
        sel = self._tree.selection()
        if not sel:
            return
        values = self._tree.item(sel[0], "values")
        time_, log, source, eid, etype, _ = values
        for ev in self._all_events:
            if (ev["time"] == time_ and ev["log"] == log
                    and ev["source"] == source and str(ev["event_id"]) == str(eid)):
                detail = (
                    f"Date/Time : {ev['time']}\n"
                    f"Log       : {ev['log']}\n"
                    f"Source    : {ev['source']}\n"
                    f"Event ID  : {ev['event_id']}\n"
                    f"Type      : {ev['type']}\n"
                    f"\n{ev['full_message']}"
                )
                self._set_detail(detail)
                break

    def _set_detail(self, text: str):
        self._detail_text.configure(state="normal")
        self._detail_text.delete("1.0", "end")
        self._detail_text.insert("end", text)
        self._detail_text.configure(state="disabled")

    # ── Sorting ───────────────────────────────────────────────────────────────

    def _sort_by(self, col: str):
        rev = self._sort_reverse.get(col, False)
        items = [(self._tree.set(k, col), k) for k in self._tree.get_children("")]
        items.sort(key=lambda t: t[0], reverse=rev)
        for idx, (_, k) in enumerate(items):
            self._tree.move(k, "", idx)
        self._sort_reverse[col] = not rev


if __name__ == "__main__":
    app = EventViewerApp()
    app.mainloop()
