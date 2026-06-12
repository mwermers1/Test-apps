#!/usr/bin/env python3
"""IT Asset Lifecycle Tracker — desktop app for managing hardware, software, and peripheral assets."""

import tkinter as tk
from tkinter import ttk, messagebox, filedialog
import sqlite3
import csv
import json
import threading
import base64
import urllib.request
import urllib.parse
import urllib.error
from datetime import datetime, date, timedelta
from pathlib import Path

# ─── Config ───────────────────────────────────────────────────────────────────

DB_PATH = Path(__file__).parent / "it_assets.db"

ASSET_TYPES = ["Hardware", "Software", "Peripheral"]
CATEGORIES = {
    "Hardware":   ["Laptop", "Desktop", "Server", "Workstation", "Tablet"],
    "Software":   ["OS License", "Productivity Suite", "Security Software",
                   "Dev Tool", "Subscription", "Other"],
    "Peripheral": ["Monitor", "Printer", "IP Phone", "Keyboard/Mouse",
                   "Webcam", "Docking Station", "UPS", "Scanner", "Other"],
}
STATUSES         = ["Active", "In Storage", "In Repair", "Retired"]
DISPOSAL_METHODS = ["Donated", "Recycled", "Sold", "Destroyed",
                    "Returned to Vendor", "Other"]

COLS = [
    ("asset_tag",       "Tag",              85),
    ("type",            "Type",             80),
    ("category",        "Category",        110),
    ("name",            "Name",            200),
    ("hostname",        "Hostname",        150),
    ("operating_system","OS",              180),
    ("ip_address",      "Internal IP",     120),
    ("status",          "Status",           90),
    ("assigned_to",     "Assigned To",     140),
    ("department",      "Dept",            100),
    ("location",        "Location",        110),
    ("purchase_date",   "Purchased",        95),
    ("warranty_expiry", "Warranty/Expiry",  95),
    ("purchase_cost",   "Cost",             70),
    ("manufacturer",    "Manufacturer",    130),
    ("model",           "Model",           130),
    ("serial_number",   "Serial #",        120),
    ("vendor",          "Vendor",          110),
]

# Columns shown by default (others are available via Columns… button)
DEFAULT_VISIBLE_COLS = {
    "asset_tag", "type", "category", "name", "hostname",
    "operating_system", "ip_address", "status", "assigned_to",
    "department", "purchase_date", "warranty_expiry", "purchase_cost",
}

# Frozen snapshot of built-in column keys before custom ones are appended
BUILTIN_COL_KEYS = frozenset(c[0] for c in COLS)

TAG_PREFIXES = {"Hardware": "HW", "Software": "SW", "Peripheral": "PR"}

DATTO_CONFIG_PATH      = Path(__file__).parent / "datto_config.json"
CATEGORIES_CONFIG_PATH = Path(__file__).parent / "categories.json"
COLUMNS_CONFIG_PATH    = Path(__file__).parent / "columns.json"
CUSTOM_COLS_PATH       = Path(__file__).parent / "custom_columns.json"


def _load_categories():
    if not CATEGORIES_CONFIG_PATH.exists():
        return
    try:
        data = json.loads(CATEGORIES_CONFIG_PATH.read_text(encoding="utf-8"))
        for key in CATEGORIES:
            if key in data and isinstance(data[key], list):
                CATEGORIES[key] = data[key]
    except Exception:
        pass


def _save_categories():
    CATEGORIES_CONFIG_PATH.write_text(
        json.dumps(CATEGORIES, indent=2), encoding="utf-8"
    )


_load_categories()


def _load_visible_cols():
    if COLUMNS_CONFIG_PATH.exists():
        try:
            data = json.loads(COLUMNS_CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return set(data)
        except Exception:
            pass
    return set(DEFAULT_VISIBLE_COLS)


def _save_visible_cols(visible):
    COLUMNS_CONFIG_PATH.write_text(
        json.dumps(sorted(visible), indent=2), encoding="utf-8"
    )


_CUSTOM_COLS: list = []   # list of (key, label, width)


def _init_custom_cols():
    global _CUSTOM_COLS
    if not CUSTOM_COLS_PATH.exists():
        return
    try:
        data = json.loads(CUSTOM_COLS_PATH.read_text(encoding="utf-8"))
        _CUSTOM_COLS = [(c["key"], c["label"], c.get("width", 120)) for c in data]
        existing = {c[0] for c in COLS}
        for col in _CUSTOM_COLS:
            if col[0] not in existing:
                COLS.append(col)
    except Exception:
        pass


def _save_custom_cols():
    data = [{"key": k, "label": l, "width": w} for k, l, w in _CUSTOM_COLS]
    CUSTOM_COLS_PATH.write_text(json.dumps(data, indent=2), encoding="utf-8")


_init_custom_cols()


# ─── Database ─────────────────────────────────────────────────────────────────

class AssetDB:
    def __init__(self, path):
        self.conn = sqlite3.connect(str(path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self._init()

    def _init(self):
        self.conn.executescript("""
            CREATE TABLE IF NOT EXISTS assets (
                id              INTEGER PRIMARY KEY AUTOINCREMENT,
                asset_tag       TEXT UNIQUE,
                type            TEXT NOT NULL,
                category        TEXT,
                name            TEXT NOT NULL,
                manufacturer    TEXT,
                model           TEXT,
                serial_number   TEXT,
                purchase_date   TEXT,
                purchase_cost   REAL,
                vendor          TEXT,
                po_number       TEXT,
                warranty_expiry TEXT,
                status          TEXT DEFAULT 'Active',
                assigned_to     TEXT,
                department      TEXT,
                location        TEXT,
                assignment_date TEXT,
                retirement_date TEXT,
                disposal_method TEXT,
                notes           TEXT,
                hostname        TEXT,
                created_at      TEXT,
                updated_at      TEXT
            );
        """)
        # Migrations for columns added after initial release
        for _col in ("hostname", "operating_system", "ip_address") + tuple(c[0] for c in _CUSTOM_COLS):
            try:
                self.conn.execute(f"ALTER TABLE assets ADD COLUMN {_col} TEXT")
            except Exception:
                pass
        self.conn.commit()

    def add_column(self, key):
        """Add a new custom column to the live database."""
        try:
            self.conn.execute(f"ALTER TABLE assets ADD COLUMN {key} TEXT")
            self.conn.commit()
        except Exception:
            pass

    def _next_tag(self, asset_type):
        prefix = TAG_PREFIXES.get(asset_type, "AS")
        count  = self.conn.execute(
            "SELECT COUNT(*) FROM assets WHERE type=?", (asset_type,)
        ).fetchone()[0]
        return f"{prefix}-{count + 1:04d}"

    def add(self, data):
        now  = datetime.now().isoformat(timespec="seconds")
        data = dict(data)
        data["asset_tag"]  = self._next_tag(data["type"])
        data["created_at"] = now
        data["updated_at"] = now
        cols = ", ".join(data)
        ph   = ", ".join("?" * len(data))
        self.conn.execute(f"INSERT INTO assets ({cols}) VALUES ({ph})",
                          list(data.values()))
        self.conn.commit()

    def update(self, asset_id, data):
        data = dict(data)
        data["updated_at"] = datetime.now().isoformat(timespec="seconds")
        sets = ", ".join(f"{k}=?" for k in data)
        self.conn.execute(f"UPDATE assets SET {sets} WHERE id=?",
                          list(data.values()) + [asset_id])
        self.conn.commit()

    def delete(self, asset_id):
        self.conn.execute("DELETE FROM assets WHERE id=?", (asset_id,))
        self.conn.commit()

    def query(self, asset_type=None, status=None, search=None):
        sql    = "SELECT * FROM assets WHERE 1=1"
        params = []
        if asset_type:
            sql += " AND type=?";   params.append(asset_type)
        if status:
            sql += " AND status=?"; params.append(status)
        if search:
            t    = f"%{search}%"
            sql += (" AND (name LIKE ? OR asset_tag LIKE ? OR serial_number LIKE ?"
                    " OR assigned_to LIKE ? OR manufacturer LIKE ? OR model LIKE ?"
                    " OR vendor LIKE ? OR department LIKE ?)")
            params.extend([t] * 8)
        sql += " ORDER BY asset_tag"
        return self.conn.execute(sql, params).fetchall()

    def get(self, asset_id):
        return self.conn.execute(
            "SELECT * FROM assets WHERE id=?", (asset_id,)
        ).fetchone()

    def summary(self):
        c     = self.conn.execute
        today = date.today().isoformat()
        soon  = (date.today() + timedelta(days=30)).isoformat()
        def cnt(where=""):
            return c(f"SELECT COUNT(*) FROM assets {where}").fetchone()[0]
        return {
            "total":      cnt(),
            "active":     cnt("WHERE status='Active'"),
            "retired":    cnt("WHERE status='Retired'"),
            "hardware":   cnt("WHERE type='Hardware'"),
            "software":   cnt("WHERE type='Software'"),
            "peripheral": cnt("WHERE type='Peripheral'"),
            "expiring":   cnt(f"WHERE warranty_expiry BETWEEN '{today}' AND '{soon}'"),
        }


# ─── Datto RMM Integration ────────────────────────────────────────────────────

def _datto_load_config():
    if not DATTO_CONFIG_PATH.exists():
        return None
    try:
        return json.loads(DATTO_CONFIG_PATH.read_text(encoding="utf-8"))
    except Exception:
        return None


def _datto_save_config(cfg):
    DATTO_CONFIG_PATH.write_text(json.dumps(cfg, indent=2), encoding="utf-8")


def _datto_infer_category(device):
    dt       = device.get("deviceType") or {}
    combined = " ".join([
        dt.get("category") or "",
        dt.get("type")     or "",
        device.get("operatingSystem") or "",
    ]).lower()
    if "server" in combined:
        return "Server"
    if "laptop" in combined or "notebook" in combined or "portable" in combined:
        return "Laptop"
    if "workstation" in combined:
        return "Workstation"
    return "Desktop"


def _datto_parse_date(val):
    """Convert a Datto timestamp (ms or s) or date string to YYYY-MM-DD."""
    if not val:
        return None
    if isinstance(val, (int, float)) and val > 0:
        try:
            ts = val / 1000 if val > 1e10 else val   # Datto uses milliseconds
            return datetime.fromtimestamp(ts).strftime("%Y-%m-%d")
        except (OSError, ValueError):
            return None
    if isinstance(val, str):
        for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%d/%m/%Y"):
            try:
                return datetime.strptime(val, fmt).strftime("%Y-%m-%d")
            except ValueError:
                pass
    return None


def _datto_strip_domain(user):
    """Strip a domain prefix like 'CHR\\\\username' → 'username'."""
    if user and "\\" in user:
        return user.split("\\", 1)[1]
    return user or ""


class DattoRMM:
    """Thin wrapper around the Datto RMM API v2 using only stdlib."""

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

    def _get_json(self, url):
        req = urllib.request.Request(
            url,
            headers={"Authorization": f"Bearer {self._token}"},
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read())

    def get_sites(self):
        """Return list of all sites in the account."""
        if not self._token:
            self.authenticate()
        data = self._get_json(f"{self.base_url}/api/v2/account/sites")
        return data.get("sites", [])

    def get_all_devices(self, site_uid=None):
        """Yield every basic device record, optionally scoped to one site."""
        if not self._token:
            self.authenticate()
        if site_uid:
            url = f"{self.base_url}/api/v2/site/{site_uid}/devices"
        else:
            url = f"{self.base_url}/api/v2/account/devices"
        while url:
            data = self._get_json(url)
            yield from data.get("devices", [])
            url = data.get("pageDetails", {}).get("nextPageUrl")

    def get_device(self, uid):
        """Fetch full device detail (includes serialNumber, manufacturer, model, warrantyDate)."""
        if not self._token:
            self.authenticate()
        return self._get_json(f"{self.base_url}/api/v2/device/{uid}")

    def get_device_audit(self, uid):
        """Fetch hardware audit data — fallback source for serial/manufacturer/model."""
        if not self._token:
            self.authenticate()
        for endpoint in ("desktop", "server"):
            try:
                return self._get_json(
                    f"{self.base_url}/api/v2/device/{uid}/audit/{endpoint}"
                )
            except urllib.error.HTTPError:
                pass
        return {}


# ─── Asset Dialog ─────────────────────────────────────────────────────────────

class AssetDialog(tk.Toplevel):
    """Modal add/edit dialog for a single asset."""

    def __init__(self, parent, db, asset_id=None):
        super().__init__(parent)
        self.db       = db
        self.asset_id = asset_id
        self.result   = False
        self._vars    = {}

        title = f"Edit Asset" if asset_id else "Add Asset"
        self.title(title)
        self.geometry("530x470")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()

        self._build_ui()
        if asset_id:
            self._load(db.get(asset_id))

        self.wait_window()

    # ── UI ────────────────────────────────────────────────────────────────────

    def _build_ui(self):
        outer = ttk.Frame(self, padding=10)
        outer.pack(fill=tk.BOTH, expand=True)

        nb = ttk.Notebook(outer)
        nb.pack(fill=tk.BOTH, expand=True)

        self._build_basic(nb)
        self._build_procurement(nb)
        self._build_assignment(nb)
        self._build_retirement(nb)
        self._build_notes(nb)
        if _CUSTOM_COLS:
            self._build_custom(nb)

        btns = ttk.Frame(outer)
        btns.pack(fill=tk.X, pady=(8, 0))
        ttk.Button(btns, text="Save",   command=self._save).pack(side=tk.RIGHT, padx=(4, 0))
        ttk.Button(btns, text="Cancel", command=self.destroy).pack(side=tk.RIGHT)

        self.bind("<Escape>", lambda _: self.destroy())

    def _frame(self, nb):
        f = ttk.Frame(nb, padding=12)
        f.columnconfigure(1, weight=1)
        return f

    def _row(self, f, row, label, key):
        ttk.Label(f, text=label, width=20, anchor=tk.W).grid(
            row=row, column=0, sticky=tk.W, pady=3)
        var = tk.StringVar()
        ttk.Entry(f, textvariable=var, width=34).grid(
            row=row, column=1, sticky=tk.EW, pady=3, columnspan=2)
        self._vars[key] = var
        return var

    def _combo_row(self, f, row, label, key, values, default=""):
        ttk.Label(f, text=label, width=20, anchor=tk.W).grid(
            row=row, column=0, sticky=tk.W, pady=3)
        var = tk.StringVar(value=default)
        ttk.Combobox(f, textvariable=var, values=values,
                     state="readonly", width=33).grid(
            row=row, column=1, sticky=tk.EW, pady=3, columnspan=2)
        self._vars[key] = var
        return var

    def _hint(self, f, row, text):
        ttk.Label(f, text=text, foreground="#888888", font=("Segoe UI", 8)).grid(
            row=row, column=1, sticky=tk.W, padx=(2, 0))

    def _build_basic(self, nb):
        f = self._frame(nb)
        nb.add(f, text="Basic Info")

        type_var = tk.StringVar(value="Hardware")
        self._vars["type"] = type_var
        ttk.Label(f, text="Type *", width=20, anchor=tk.W).grid(
            row=0, column=0, sticky=tk.W, pady=3)
        rf = ttk.Frame(f)
        rf.grid(row=0, column=1, sticky=tk.W, columnspan=2)
        for t in ASSET_TYPES:
            ttk.Radiobutton(rf, text=t, variable=type_var, value=t,
                            command=self._on_type_change).pack(side=tk.LEFT, padx=(0, 14))

        cat_var = tk.StringVar()
        self._vars["category"] = cat_var
        ttk.Label(f, text="Category", width=20, anchor=tk.W).grid(
            row=1, column=0, sticky=tk.W, pady=3)
        self._cat_cb = ttk.Combobox(f, textvariable=cat_var,
                                    values=CATEGORIES["Hardware"],
                                    state="readonly", width=33)
        self._cat_cb.grid(row=1, column=1, sticky=tk.EW, pady=3, columnspan=2)

        self._row(f, 2, "Name *",       "name")
        self._row(f, 3, "Manufacturer", "manufacturer")
        self._row(f, 4, "Model",        "model")

        self._serial_lbl = ttk.Label(f, text="Serial Number", width=20, anchor=tk.W)
        self._serial_lbl.grid(row=5, column=0, sticky=tk.W, pady=3)
        serial_var = tk.StringVar()
        self._vars["serial_number"] = serial_var
        ttk.Entry(f, textvariable=serial_var, width=34).grid(
            row=5, column=1, sticky=tk.EW, pady=3, columnspan=2)

        self._row(f, 6, "Hostname",   "hostname")
        self._row(f, 7, "OS",         "operating_system")
        self._row(f, 8, "Internal IP","ip_address")

    def _build_procurement(self, nb):
        f = self._frame(nb)
        nb.add(f, text="Procurement")

        self._row(f, 0, "Purchase Date", "purchase_date")
        self._hint(f, 0, "YYYY-MM-DD")
        self._row(f, 1, "Purchase Cost ($)", "purchase_cost")
        self._row(f, 2, "Vendor",            "vendor")
        self._row(f, 3, "PO Number",         "po_number")
        self._row(f, 4, "Warranty/Exp Date", "warranty_expiry")
        self._hint(f, 4, "YYYY-MM-DD")

    def _build_assignment(self, nb):
        f = self._frame(nb)
        nb.add(f, text="Assignment")

        self._combo_row(f, 0, "Status *", "status", STATUSES, default="Active")
        self._row(f, 1, "Assigned To",     "assigned_to")
        self._row(f, 2, "Department",      "department")
        self._row(f, 3, "Location",        "location")
        self._row(f, 4, "Assignment Date", "assignment_date")
        self._hint(f, 4, "YYYY-MM-DD")

    def _build_retirement(self, nb):
        f = self._frame(nb)
        nb.add(f, text="Retirement")

        ttk.Label(f, text="Fill in when retiring an asset.",
                  foreground="#888888").grid(row=0, column=0, columnspan=3,
                                            sticky=tk.W, pady=(0, 8))
        self._row(f, 1, "Retirement Date",  "retirement_date")
        self._hint(f, 1, "YYYY-MM-DD")
        self._combo_row(f, 2, "Disposal Method", "disposal_method",
                        [""] + DISPOSAL_METHODS)

    def _build_notes(self, nb):
        f = ttk.Frame(nb, padding=12)
        nb.add(f, text="Notes")
        self._notes = tk.Text(f, wrap=tk.WORD, font=("Segoe UI", 9))
        self._notes.pack(fill=tk.BOTH, expand=True)

    def _build_custom(self, nb):
        f = self._frame(nb)
        nb.add(f, text="Custom Fields")
        for i, (key, label, _) in enumerate(_CUSTOM_COLS):
            self._row(f, i, label, key)

    # ── Logic ─────────────────────────────────────────────────────────────────

    def _on_type_change(self):
        t    = self._vars["type"].get()
        cats = CATEGORIES.get(t, [])
        self._cat_cb["values"] = cats
        if self._vars["category"].get() not in cats:
            self._vars["category"].set(cats[0] if cats else "")
        self._serial_lbl.config(
            text="License Key" if t == "Software" else "Serial Number"
        )

    def _load(self, row):
        row_keys = row.keys()
        for key, var in self._vars.items():
            v = row[key] if key in row_keys else None
            var.set(v if v is not None else "")
        self._notes.delete("1.0", tk.END)
        if row["notes"]:
            self._notes.insert("1.0", row["notes"])
        self._on_type_change()
        if row["category"]:
            self._vars["category"].set(row["category"])

    def _collect(self):
        data = {}
        for key, var in self._vars.items():
            v = var.get().strip()
            data[key] = v if v else None
        notes = self._notes.get("1.0", tk.END).strip()
        data["notes"] = notes if notes else None
        if data.get("purchase_cost"):
            try:
                data["purchase_cost"] = float(
                    str(data["purchase_cost"]).replace("$", "").replace(",", "")
                )
            except ValueError:
                data["purchase_cost"] = None
        return data

    def _validate(self, data):
        if not data.get("name"):
            return "Name is required."
        if not data.get("type"):
            return "Type is required."
        for field in ("purchase_date", "warranty_expiry",
                      "assignment_date", "retirement_date"):
            v = data.get(field)
            if v:
                try:
                    datetime.strptime(v, "%Y-%m-%d")
                except ValueError:
                    label = field.replace("_", " ").title()
                    return f"'{label}' must be in YYYY-MM-DD format."
        return None

    def _save(self):
        data = self._collect()
        err  = self._validate(data)
        if err:
            messagebox.showerror("Validation Error", err, parent=self)
            return
        if self.asset_id:
            self.db.update(self.asset_id, data)
        else:
            self.db.add(data)
        self.result = True
        self.destroy()


# ─── Manage Columns Dialog ───────────────────────────────────────────────────

class ManageColumnsDialog(tk.Toplevel):
    """Show/hide built-in columns; add and delete custom columns."""

    def __init__(self, parent, visible_cols, on_apply):
        super().__init__(parent)
        self.title("Manage Columns")
        self.geometry("310x520")
        self.minsize(280, 360)
        self.resizable(True, True)
        self.transient(parent)
        self.grab_set()

        self._on_apply   = on_apply
        self._vis_vars   = {}   # col_key → BooleanVar
        self._col_rows   = {}   # col_key → Frame (for runtime removal)

        outer = ttk.Frame(self, padding=10)
        outer.pack(fill=tk.BOTH, expand=True)
        outer.columnconfigure(0, weight=1)
        outer.rowconfigure(1, weight=1)

        # ── Scrollable column list ────────────────────────────────────────
        ttk.Label(outer, text="Built-in columns",
                  font=("Segoe UI", 9, "bold")).grid(row=0, column=0, sticky=tk.W)

        list_frame = ttk.Frame(outer, relief="sunken", borderwidth=1)
        list_frame.grid(row=1, column=0, sticky="nsew", pady=(4, 0))
        list_frame.columnconfigure(0, weight=1)
        list_frame.rowconfigure(0, weight=1)

        canvas = tk.Canvas(list_frame, borderwidth=0, highlightthickness=0)
        vsb    = ttk.Scrollbar(list_frame, orient=tk.VERTICAL, command=canvas.yview)
        canvas.configure(yscrollcommand=vsb.set)
        canvas.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")

        self._inner = ttk.Frame(canvas)
        self._win   = canvas.create_window((0, 0), window=self._inner, anchor="nw")

        self._inner.bind("<Configure>",
                         lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>",
                    lambda e: canvas.itemconfig(self._win, width=e.width))
        canvas.bind_all("<MouseWheel>",
                        lambda e: canvas.yview_scroll(-1 if e.delta > 0 else 1, "units"))

        # Populate rows
        self._custom_header = None
        for col_key, col_label, _ in COLS:
            self._add_row(col_key, col_label, col_key in visible_cols)

        # ── Add custom column ─────────────────────────────────────────────
        ttk.Separator(outer, orient=tk.HORIZONTAL).grid(
            row=2, column=0, sticky=tk.EW, pady=8)

        ttk.Label(outer, text="Add custom column",
                  font=("Segoe UI", 9, "bold")).grid(row=3, column=0, sticky=tk.W)

        add_row = ttk.Frame(outer)
        add_row.grid(row=4, column=0, sticky=tk.EW, pady=(4, 0))
        add_row.columnconfigure(0, weight=1)

        self._new_var = tk.StringVar()
        entry = ttk.Entry(add_row, textvariable=self._new_var)
        entry.grid(row=0, column=0, sticky=tk.EW, padx=(0, 4))
        ttk.Button(add_row, text="Add", command=self._add_col).grid(row=0, column=1)
        entry.bind("<Return>", lambda _: self._add_col())

        # ── Buttons ───────────────────────────────────────────────────────
        btns = ttk.Frame(outer)
        btns.grid(row=5, column=0, sticky=tk.EW, pady=(10, 0))
        ttk.Button(btns, text="Apply",  command=self._apply).pack(side=tk.RIGHT, padx=(4, 0))
        ttk.Button(btns, text="Cancel", command=self.destroy).pack(side=tk.RIGHT)

        self.bind("<Escape>", lambda _: self.destroy())
        self.wait_window()

    # ── helpers ───────────────────────────────────────────────────────────

    def _add_row(self, col_key, col_label, is_visible):
        is_custom = col_key not in BUILTIN_COL_KEYS
        is_tag    = col_key == "asset_tag"

        # Insert a "Custom columns" header label the first time
        if is_custom and self._custom_header is None:
            self._custom_header = ttk.Label(
                self._inner, text="Custom columns",
                font=("Segoe UI", 8, "bold"), foreground="#555555")
            self._custom_header.pack(anchor=tk.W, padx=6, pady=(6, 0))

        row = ttk.Frame(self._inner)
        row.pack(fill=tk.X, padx=4, pady=1)

        var = tk.BooleanVar(value=is_visible)
        ttk.Checkbutton(row, text=col_label, variable=var,
                        state="disabled" if is_tag else "normal"
                        ).pack(side=tk.LEFT)

        if is_custom:
            ttk.Button(row, text="×", width=2,
                       command=lambda k=col_key, r=row: self._delete_col(k, r)
                       ).pack(side=tk.RIGHT, padx=(0, 2))

        self._vis_vars[col_key] = var
        self._col_rows[col_key] = row

    def _add_col(self):
        label = self._new_var.get().strip()
        if not label:
            return
        key = "c_" + "".join(c if c.isalnum() else "_" for c in label.lower()).strip("_")
        if not key or key == "c_":
            messagebox.showwarning("Invalid Name", "Enter a valid column name.", parent=self)
            return
        if key in {c[0] for c in COLS}:
            messagebox.showwarning("Duplicate",
                                   "A column with that name already exists.", parent=self)
            return
        _CUSTOM_COLS.append((key, label, 120))
        COLS.append((key, label, 120))
        _save_custom_cols()
        self._add_row(key, label, True)
        self._new_var.set("")

    def _delete_col(self, col_key, row_frame):
        if not messagebox.askyesno(
            "Remove Custom Column",
            "Remove this column from the app?\n\nExisting data is kept in the database.",
            parent=self,
        ):
            return
        global _CUSTOM_COLS
        _CUSTOM_COLS = [(k, l, w) for k, l, w in _CUSTOM_COLS if k != col_key]
        for i, (k, _, __) in enumerate(COLS):
            if k == col_key:
                COLS.pop(i)
                break
        _save_custom_cols()
        self._vis_vars.pop(col_key, None)
        row_frame.destroy()

    def _apply(self):
        visible = {k for k, v in self._vis_vars.items() if v.get()}
        visible.add("asset_tag")
        _save_visible_cols(visible)
        self._on_apply(visible)
        self.destroy()


# ─── Manage Categories Dialog ────────────────────────────────────────────────

class ManageCategoriesDialog(tk.Toplevel):
    """Dialog for adding and removing categories per asset type."""

    def __init__(self, parent):
        super().__init__(parent)
        self.title("Manage Categories")
        self.geometry("380x320")
        self.minsize(300, 240)
        self.transient(parent)
        self.grab_set()

        self._listboxes = {}
        self._build_ui()
        self.bind("<Escape>", lambda _: self.destroy())
        self.wait_window()

    def _build_ui(self):
        nb = ttk.Notebook(self)
        nb.pack(fill=tk.BOTH, expand=True, padx=10, pady=(10, 4))

        for asset_type in ASSET_TYPES:
            f = ttk.Frame(nb, padding=(6, 6))
            nb.add(f, text=asset_type)
            f.rowconfigure(0, weight=1)
            f.columnconfigure(0, weight=1)

            lb = tk.Listbox(f, selectmode=tk.SINGLE,
                            font=("Segoe UI", 9), activestyle="dotbox")
            sb = ttk.Scrollbar(f, orient=tk.VERTICAL, command=lb.yview)
            lb.configure(yscrollcommand=sb.set)
            lb.grid(row=0, column=0, sticky="nsew")
            sb.grid(row=0, column=1, sticky="ns")

            for cat in CATEGORIES[asset_type]:
                lb.insert(tk.END, cat)
            self._listboxes[asset_type] = lb

            add_row = ttk.Frame(f)
            add_row.grid(row=1, column=0, columnspan=2, sticky=tk.EW, pady=(6, 0))
            add_row.columnconfigure(0, weight=1)

            entry_var = tk.StringVar()
            entry = ttk.Entry(add_row, textvariable=entry_var)
            entry.grid(row=0, column=0, sticky=tk.EW, padx=(0, 4))
            ttk.Button(add_row, text="Add",
                       command=lambda t=asset_type, v=entry_var: self._add(t, v)
                       ).grid(row=0, column=1)
            ttk.Button(add_row, text="Remove",
                       command=lambda t=asset_type: self._remove(t)
                       ).grid(row=0, column=2, padx=(4, 0))

            entry.bind("<Return>",
                       lambda _, t=asset_type, v=entry_var: self._add(t, v))

        btns = ttk.Frame(self)
        btns.pack(fill=tk.X, padx=10, pady=(0, 10))
        ttk.Button(btns, text="Save",   command=self._save).pack(side=tk.RIGHT, padx=(4, 0))
        ttk.Button(btns, text="Cancel", command=self.destroy).pack(side=tk.RIGHT)

    def _add(self, asset_type, entry_var):
        name = entry_var.get().strip()
        if not name:
            return
        lb = self._listboxes[asset_type]
        if name in lb.get(0, tk.END):
            messagebox.showwarning("Duplicate",
                                   f"'{name}' already exists in {asset_type}.",
                                   parent=self)
            return
        lb.insert(tk.END, name)
        lb.see(tk.END)
        entry_var.set("")

    def _remove(self, asset_type):
        lb  = self._listboxes[asset_type]
        sel = lb.curselection()
        if sel:
            lb.delete(sel[0])

    def _save(self):
        for asset_type, lb in self._listboxes.items():
            CATEGORIES[asset_type] = list(lb.get(0, tk.END))
        _save_categories()
        self.destroy()


# ─── Datto Config Dialog ──────────────────────────────────────────────────────

class DattoConfigDialog(tk.Toplevel):
    """Modal dialog for entering/editing Datto RMM credentials."""

    def __init__(self, parent):
        super().__init__(parent)
        self.title("Datto RMM Configuration")
        self.geometry("460x255")
        self.resizable(False, False)
        self.transient(parent)
        self.grab_set()

        self._vars     = {}
        self._site_map = {}   # display name → uid
        f = ttk.Frame(self, padding=16)
        f.pack(fill=tk.BOTH, expand=True)
        f.columnconfigure(1, weight=1)

        fields = [
            ("base_url",   "Base URL",   "https://zinfandel-api.centrastage.net"),
            ("api_key",    "API Key",    ""),
            ("secret_key", "Secret Key", ""),
        ]
        for row, (key, label, _) in enumerate(fields):
            ttk.Label(f, text=label, width=12, anchor=tk.W).grid(
                row=row, column=0, sticky=tk.W, pady=4)
            var = tk.StringVar()
            show = "*" if key == "secret_key" else ""
            ttk.Entry(f, textvariable=var, show=show, width=36).grid(
                row=row, column=1, sticky=tk.EW, pady=4, columnspan=2)
            self._vars[key] = var

        # Site filter row
        SITE_ROW = len(fields)
        ttk.Label(f, text="Site filter", width=12, anchor=tk.W).grid(
            row=SITE_ROW, column=0, sticky=tk.W, pady=4)
        self._site_var = tk.StringVar(value="(all sites)")
        self._site_cb  = ttk.Combobox(f, textvariable=self._site_var,
                                      values=["(all sites)"],
                                      state="readonly", width=27)
        self._site_cb.grid(row=SITE_ROW, column=1, sticky=tk.EW, pady=4)
        ttk.Button(f, text="Load Sites",
                   command=self._load_sites).grid(row=SITE_ROW, column=2, padx=(6, 0))

        cfg = _datto_load_config()
        if cfg:
            for key, var in self._vars.items():
                var.set(cfg.get(key, ""))
            saved_name = cfg.get("site_name", "")
            saved_uid  = cfg.get("site_uid",  "")
            if saved_name and saved_uid:
                self._site_map[saved_name] = saved_uid
                self._site_cb["values"] = ["(all sites)", saved_name]
                self._site_var.set(saved_name)
        else:
            self._vars["base_url"].set(fields[0][2])

        btns = ttk.Frame(f)
        btns.grid(row=SITE_ROW + 1, column=0, columnspan=3, sticky=tk.EW, pady=(12, 0))
        ttk.Button(btns, text="Save",   command=self._save).pack(side=tk.RIGHT, padx=(4, 0))
        ttk.Button(btns, text="Cancel", command=self.destroy).pack(side=tk.RIGHT)
        ttk.Button(btns, text="Test Connection",
                   command=self._test).pack(side=tk.LEFT)

        self.bind("<Escape>", lambda _: self.destroy())
        self.wait_window()

    def _load_sites(self):
        cfg = {k: v.get().strip() for k, v in self._vars.items()}
        if not all(cfg.values()):
            messagebox.showerror("Missing Fields",
                                 "Fill in Base URL, API Key, and Secret Key first.",
                                 parent=self)
            return
        try:
            rmm = DattoRMM(cfg["base_url"], cfg["api_key"], cfg["secret_key"])
            sites = rmm.get_sites()
        except Exception as exc:
            messagebox.showerror("Load Sites Failed", str(exc), parent=self)
            return
        if not sites:
            messagebox.showinfo("No Sites", "No sites found in this account.", parent=self)
            return
        self._site_map = {s.get("name", s.get("uid", "?")): s.get("uid", "") for s in sites}
        names = sorted(self._site_map)
        self._site_cb["values"] = ["(all sites)"] + names
        # Auto-select if only one, or keep current selection if it's still valid
        current = self._site_var.get()
        if current not in names:
            self._site_var.set(names[0] if len(names) == 1 else "(all sites)")

    def _test(self):
        cfg = {k: v.get().strip() for k, v in self._vars.items()}
        if not all(cfg.values()):
            messagebox.showerror("Missing Fields",
                                 "Fill in all fields before testing.", parent=self)
            return
        try:
            rmm = DattoRMM(cfg["base_url"], cfg["api_key"], cfg["secret_key"])
            rmm.authenticate()
            first = next(iter(rmm.get_all_devices()), None)
            if first is None:
                messagebox.showinfo("Test Connection",
                                    "Auth succeeded — no devices found.", parent=self)
                return
            uid    = first.get("uid", "")
            detail = rmm.get_device(uid) if uid else first
            raw    = json.dumps(detail, indent=2)
        except Exception as exc:
            messagebox.showerror("Test Failed", str(exc), parent=self)
            return

        win = tk.Toplevel(self)
        win.title("First Device — Raw API Response")
        win.geometry("560x500")
        txt = tk.Text(win, wrap=tk.NONE, font=("Consolas", 9))
        vsb = ttk.Scrollbar(win, orient=tk.VERTICAL,   command=txt.yview)
        hsb = ttk.Scrollbar(win, orient=tk.HORIZONTAL, command=txt.xview)
        txt.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        txt.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")
        win.rowconfigure(0, weight=1)
        win.columnconfigure(0, weight=1)
        txt.insert("1.0", raw)
        txt.config(state=tk.DISABLED)

    def _save(self):
        cfg = {k: v.get().strip() for k, v in self._vars.items()}
        if not all(cfg.values()):
            messagebox.showerror("Missing Fields",
                                 "Base URL, API Key, and Secret Key are required.",
                                 parent=self)
            return
        site_name = self._site_var.get()
        if site_name and site_name != "(all sites)":
            cfg["site_name"] = site_name
            cfg["site_uid"]  = self._site_map.get(site_name, "")
        else:
            cfg["site_name"] = ""
            cfg["site_uid"]  = ""
        _datto_save_config(cfg)
        messagebox.showinfo("Saved",
                            f"Datto config saved to:\n{DATTO_CONFIG_PATH}",
                            parent=self)
        self.destroy()


# ─── Main Window ──────────────────────────────────────────────────────────────

class App(tk.Tk):

    def __init__(self):
        super().__init__()
        self.title("IT Asset Lifecycle Tracker")
        self.geometry("1180x730")
        self.minsize(920, 580)

        self.db           = AssetDB(DB_PATH)
        self._sort_col    = "asset_tag"
        self._sort_asc    = True
        self._sel_id      = None
        self._visible_cols = _load_visible_cols()

        self._apply_style()
        self._build_ui()

        self.bind("<F5>",        lambda _: self.refresh())
        self.bind("<Control-n>", lambda _: self._add())
        self.bind("<Delete>",    lambda _: self._delete())

        self.refresh()

    # ── Style ─────────────────────────────────────────────────────────────────

    def _apply_style(self):
        s = ttk.Style(self)
        s.theme_use("clam")

        bg = "#f2f4f7"
        s.configure("TFrame",        background=bg)
        s.configure("TLabel",        background=bg,  font=("Segoe UI", 9))
        s.configure("TButton",       font=("Segoe UI", 9), padding=(8, 4))
        s.configure("TEntry",        font=("Segoe UI", 9))
        s.configure("TCombobox",     font=("Segoe UI", 9))
        s.configure("TNotebook",     background=bg)
        s.configure("TNotebook.Tab", font=("Segoe UI", 9), padding=(10, 4))
        s.configure("TLabelframe",         background=bg)
        s.configure("TLabelframe.Label",   background=bg, font=("Segoe UI", 9, "bold"))
        s.configure("TSeparator",          background="#cccccc")

        s.configure("Treeview",
                    rowheight=24, font=("Segoe UI", 9),
                    background="#ffffff", fieldbackground="#ffffff")
        s.configure("Treeview.Heading",
                    font=("Segoe UI", 9, "bold"),
                    background="#e4e8ed", foreground="#1a2030")
        s.map("Treeview",
              background=[("selected", "#2a72c8")],
              foreground=[("selected", "#ffffff")])

        # Header bar
        s.configure("Header.TFrame",   background="#1c3a5e")
        s.configure("Header.TLabel",   background="#1c3a5e", foreground="#ffffff",
                    font=("Segoe UI", 14, "bold"))
        s.configure("Stat.TLabel",     background="#122a47", foreground="#a0c8ff",
                    font=("Segoe UI", 8))
        s.configure("StatVal.TLabel",  background="#122a47", foreground="#ffffff",
                    font=("Segoe UI", 13, "bold"))
        s.configure("StatBox.TFrame",  background="#122a47")

        self.configure(background=bg)

    # ── UI ─────────────────────────────────────────────────────────────────────

    def _build_ui(self):
        self._build_header()
        self._build_toolbar()
        self._build_filter_row()
        self._build_pane()

    def _build_header(self):
        hdr = ttk.Frame(self, style="Header.TFrame", padding=(14, 10))
        hdr.pack(fill=tk.X)
        ttk.Label(hdr, text="IT Asset Lifecycle Tracker",
                  style="Header.TLabel").pack(side=tk.LEFT)
        self._stat_frame = ttk.Frame(hdr, style="Header.TFrame")
        self._stat_frame.pack(side=tk.RIGHT)

    def _build_toolbar(self):
        tb = ttk.Frame(self, padding=(8, 6, 8, 2))
        tb.pack(fill=tk.X)

        ttk.Button(tb, text="+ Add Asset", command=self._add).pack(side=tk.LEFT, padx=(0, 3))
        ttk.Button(tb, text="Edit",        command=self._edit).pack(side=tk.LEFT, padx=3)
        ttk.Button(tb, text="Delete",      command=self._delete).pack(side=tk.LEFT, padx=3)
        ttk.Separator(tb, orient=tk.VERTICAL).pack(side=tk.LEFT, fill=tk.Y, padx=8, pady=2)
        ttk.Button(tb, text="Export CSV",   command=self._export).pack(side=tk.LEFT, padx=3)
        ttk.Button(tb, text="Refresh",      command=self.refresh).pack(side=tk.LEFT, padx=3)
        ttk.Button(tb, text="Categories…",  command=self._manage_categories).pack(side=tk.LEFT, padx=3)
        ttk.Button(tb, text="Columns…",     command=self._manage_columns).pack(side=tk.LEFT, padx=3)
        ttk.Separator(tb, orient=tk.VERTICAL).pack(side=tk.LEFT, fill=tk.Y, padx=8, pady=2)
        self._datto_btn = ttk.Button(tb, text="Sync Datto",
                                     command=self._sync_datto)
        self._datto_btn.pack(side=tk.LEFT, padx=3)
        ttk.Button(tb, text="Datto Config",
                   command=self._configure_datto).pack(side=tk.LEFT, padx=3)

        ttk.Label(tb, text="Search:").pack(side=tk.RIGHT, padx=(4, 0))
        self._search_var = tk.StringVar()
        self._search_var.trace_add("write", lambda *_: self.after(200, self.refresh))
        ttk.Entry(tb, textvariable=self._search_var, width=22).pack(side=tk.RIGHT, padx=4)

        ttk.Label(tb, text="Status:").pack(side=tk.RIGHT, padx=(8, 0))
        self._status_var = tk.StringVar(value="All")
        cb = ttk.Combobox(tb, textvariable=self._status_var,
                          values=["All"] + STATUSES, width=12, state="readonly")
        cb.pack(side=tk.RIGHT, padx=3)
        cb.bind("<<ComboboxSelected>>", lambda _: self.refresh())

    def _build_filter_row(self):
        fr = ttk.Frame(self, padding=(8, 4, 8, 0))
        fr.pack(fill=tk.X)

        self._type_var = tk.StringVar(value="")
        tabs = [("All Assets", "")] + [(t, t) for t in ASSET_TYPES]
        for label, val in tabs:
            rb = tk.Radiobutton(
                fr, text=label,
                variable=self._type_var, value=val,
                command=self.refresh,
                indicatoron=False,
                relief=tk.GROOVE, borderwidth=1,
                padx=12, pady=4,
                font=("Segoe UI", 9),
                background="#dce3ec",
                selectcolor="#2a72c8",
                activebackground="#2a72c8",
                foreground="#1a2030",
                activeforeground="#ffffff",
            )
            rb.pack(side=tk.LEFT, padx=(0, 3))

        # Legend
        legend = ttk.Frame(fr)
        legend.pack(side=tk.RIGHT)
        for color, label in [
            ("#fdecea", "Retired/Expired"),
            ("#fff8e1", "Expiring soon"),
            ("#fef9c3", "In Repair"),
            ("#f3f4f6", "In Storage"),
        ]:
            box = tk.Label(legend, background=color, width=2, relief="solid",
                           borderwidth=1)
            box.pack(side=tk.LEFT, padx=(4, 1), pady=2)
            ttk.Label(legend, text=label, font=("Segoe UI", 8)).pack(
                side=tk.LEFT, padx=(0, 6))

    def _build_pane(self):
        pane = ttk.PanedWindow(self, orient=tk.VERTICAL)
        pane.pack(fill=tk.BOTH, expand=True, padx=8, pady=(4, 8))
        self._pane = pane

        # Tree frame
        tree_outer = ttk.Frame(pane)
        pane.add(tree_outer, weight=4)

        cols = [c[0] for c in COLS]
        self._tree = ttk.Treeview(tree_outer, columns=cols, show="headings",
                                  selectmode="browse")
        for col, hdr, width in COLS:
            self._tree.heading(col, text=hdr,
                               command=lambda c=col: self._sort(c))
            self._tree.column(col, width=width, minwidth=50)
        self._apply_column_visibility()

        vsb = ttk.Scrollbar(tree_outer, orient=tk.VERTICAL,   command=self._tree.yview)
        hsb = ttk.Scrollbar(tree_outer, orient=tk.HORIZONTAL, command=self._tree.xview)
        self._tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        self._tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")
        tree_outer.rowconfigure(0, weight=1)
        tree_outer.columnconfigure(0, weight=1)

        self._tree.tag_configure("retired",  background="#fdecea")
        self._tree.tag_configure("expired",  background="#fdecea")
        self._tree.tag_configure("expiring", background="#fff8e1")
        self._tree.tag_configure("repair",   background="#fef9c3")
        self._tree.tag_configure("storage",  background="#f3f4f6")
        self._tree.tag_configure("active",   background="#ffffff")

        self._tree.bind("<<TreeviewSelect>>", self._on_select)
        self._tree.bind("<Double-1>",         lambda _: self._edit())
        self._tree.bind("<Return>",           lambda _: self._edit())

        # Detail panel
        detail_outer = ttk.LabelFrame(pane, text="Asset Detail", padding=8)
        pane.add(detail_outer, weight=1)

        self._detail = tk.Text(
            detail_outer, height=7, wrap=tk.WORD,
            font=("Consolas", 9), state=tk.DISABLED,
            relief=tk.FLAT, background="#fafbfc",
        )
        self._detail.pack(fill=tk.BOTH, expand=True)

    # ── Refresh ───────────────────────────────────────────────────────────────

    def refresh(self):
        atype  = self._type_var.get() or None
        status = self._status_var.get()
        status = None if status in ("", "All") else status
        search = self._search_var.get().strip() or None

        rows = self.db.query(atype, status, search)
        rows = sorted(rows,
                      key=lambda r: (r[self._sort_col] or ""),
                      reverse=not self._sort_asc)

        self._tree.delete(*self._tree.get_children())

        today = date.today().isoformat()
        soon  = (date.today() + timedelta(days=30)).isoformat()

        for row in rows:
            vals = []
            row_keys = row.keys()
            for col, _, _ in COLS:
                v = row[col] if col in row_keys else None
                if col == "purchase_cost" and v is not None:
                    v = f"${v:,.0f}"
                vals.append(v if v is not None else "")

            s   = (row["status"] or "").lower()
            exp = row["warranty_expiry"] or ""

            if s == "retired":
                tag = "retired"
            elif exp and exp < today:
                tag = "expired"
            elif exp and exp <= soon:
                tag = "expiring"
            elif s == "in repair":
                tag = "repair"
            elif s == "in storage":
                tag = "storage"
            else:
                tag = "active"

            self._tree.insert("", tk.END, iid=str(row["id"]),
                              values=vals, tags=(tag,))

        self._refresh_stats()
        self._show_detail(None)

    def _refresh_stats(self):
        for w in self._stat_frame.winfo_children():
            w.destroy()
        s = self.db.summary()
        items = [
            ("Total",          s["total"]),
            ("Active",         s["active"]),
            ("Retired",        s["retired"]),
            ("Hardware",       s["hardware"]),
            ("Software",       s["software"]),
            ("Peripherals",    s["peripheral"]),
            ("Expiring <=30d", s["expiring"]),
        ]
        for label, val in items:
            box = ttk.Frame(self._stat_frame, style="StatBox.TFrame", padding=(10, 4))
            box.pack(side=tk.LEFT, padx=3)
            ttk.Label(box, text=str(val), style="StatVal.TLabel").pack()
            ttk.Label(box, text=label,   style="Stat.TLabel").pack()

    def _show_detail(self, asset_id):
        self._detail.config(state=tk.NORMAL)
        self._detail.delete("1.0", tk.END)
        if asset_id:
            r = self.db.get(asset_id)
            if r:
                cost = f"${r['purchase_cost']:,.2f}" if r["purchase_cost"] else ""
                lines = [
                    f"{'Tag:':<22}{r['asset_tag'] or '':<22}{'Status:':<14}{r['status'] or ''}",
                    f"{'Name:':<22}{r['name'] or ''}",
                    f"{'Manufacturer/Model:':<22}{(r['manufacturer'] or '')} {(r['model'] or '')}".rstrip(),
                    f"{'Serial / License Key:':<22}{r['serial_number'] or '':<22}{'Hostname:':<14}{r['hostname'] or ''}",
                    f"{'Vendor:':<22}{r['vendor'] or '':<22}{'PO:':<14}{r['po_number'] or ''}",
                    f"{'Purchase Date:':<22}{r['purchase_date'] or '':<22}{'Cost:':<14}{cost}",
                    f"{'Warranty / Expiry:':<22}{r['warranty_expiry'] or ''}",
                    f"{'Assigned To:':<22}{r['assigned_to'] or '':<22}{'Dept:':<14}{r['department'] or ''}",
                    f"{'Location:':<22}{r['location'] or ''}",
                ]
                if r["retirement_date"]:
                    lines.append(
                        f"{'Retired:':<22}{r['retirement_date']:<22}"
                        f"{'Disposal:':<14}{r['disposal_method'] or ''}"
                    )
                if r["notes"]:
                    lines.append(f"\n{'Notes:':<22}{r['notes']}")
                self._detail.insert("1.0", "\n".join(lines))
        self._detail.config(state=tk.DISABLED)

    # ── Events ────────────────────────────────────────────────────────────────

    def _on_select(self, _=None):
        sel = self._tree.selection()
        if sel:
            self._sel_id = int(sel[0])
            self._show_detail(self._sel_id)
        else:
            self._sel_id = None
            self._show_detail(None)

    def _sort(self, col):
        if self._sort_col == col:
            self._sort_asc = not self._sort_asc
        else:
            self._sort_col = col
            self._sort_asc = True
        self.refresh()

    def _add(self):
        dlg = AssetDialog(self, self.db)
        if dlg.result:
            self.refresh()

    def _edit(self):
        if not self._sel_id:
            messagebox.showinfo("No Selection", "Select an asset to edit.", parent=self)
            return
        dlg = AssetDialog(self, self.db, self._sel_id)
        if dlg.result:
            self.refresh()

    def _delete(self):
        if not self._sel_id:
            return
        r = self.db.get(self._sel_id)
        if not r:
            return
        if messagebox.askyesno(
            "Confirm Delete",
            f"Permanently delete {r['asset_tag']} — {r['name']}?\n\nThis cannot be undone.",
            parent=self,
        ):
            self.db.delete(self._sel_id)
            self._sel_id = None
            self.refresh()

    def _export(self):
        path = filedialog.asksaveasfilename(
            defaultextension=".csv",
            filetypes=[("CSV files", "*.csv")],
            initialfile="it_assets_export.csv",
            title="Export Assets to CSV",
            parent=self,
        )
        if not path:
            return
        atype  = self._type_var.get() or None
        status = self._status_var.get()
        status = None if status in ("", "All") else status
        search = self._search_var.get().strip() or None
        rows   = self.db.query(atype, status, search)
        if not rows:
            messagebox.showinfo("Export", "No assets match the current filters.", parent=self)
            return
        with open(path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=rows[0].keys())
            writer.writeheader()
            for r in rows:
                writer.writerow({k: r[k] for k in r.keys()})
        messagebox.showinfo("Export Complete",
                            f"Exported {len(rows)} asset(s) to:\n{path}",
                            parent=self)

    def _apply_column_visibility(self):
        visible = [c[0] for c in COLS if c[0] in self._visible_cols]
        self._tree["displaycolumns"] = visible if visible else [COLS[0][0]]

    def _rebuild_tree(self):
        self._pane.destroy()
        self._build_pane()
        self._apply_column_visibility()
        self.refresh()

    def _manage_columns(self):
        def on_apply(new_visible):
            self._visible_cols = new_visible
            for key, _, _ in _CUSTOM_COLS:
                self._visible_cols.add(key)
                self.db.add_column(key)   # no-op if already exists
            self._rebuild_tree()
        ManageColumnsDialog(self, self._visible_cols, on_apply)

    def _manage_categories(self):
        ManageCategoriesDialog(self)

    def _configure_datto(self):
        DattoConfigDialog(self)

    def _sync_datto(self):
        cfg = _datto_load_config()
        if not cfg:
            if messagebox.askyesno(
                "Datto Not Configured",
                "No Datto config found. Open the configuration dialog?",
                parent=self,
            ):
                self._configure_datto()
            return

        self._datto_btn.config(state=tk.DISABLED, text="Syncing…")
        self.update_idletasks()

        def run():
            try:
                rmm = DattoRMM(cfg["base_url"], cfg["api_key"], cfg["secret_key"])
                rmm.authenticate()

                site_uid   = cfg.get("site_uid") or None
                basic_list = list(rmm.get_all_devices(site_uid=site_uid))
                total    = len(basic_list)
                updated  = 0
                created  = 0
                # Remove duplicate assets (same hostname, kept lowest id)
                cur = self.db.conn.execute("""
                    DELETE FROM assets
                    WHERE id NOT IN (
                        SELECT MIN(id) FROM assets
                        WHERE hostname IS NOT NULL AND hostname != ''
                        GROUP BY hostname
                    )
                    AND hostname IS NOT NULL AND hostname != ''
                """)
                deduped = cur.rowcount
                self.db.conn.commit()
                skipped = 0

                for i, basic in enumerate(basic_list, 1):
                    self.after(0, lambda i=i: self._datto_btn.config(
                        text=f"Syncing… ({i}/{total})"))

                    uid = basic.get("uid") or basic.get("id", "")
                    if not uid:
                        skipped += 1
                        continue

                    try:
                        device = rmm.get_device(uid)
                    except Exception:
                        skipped += 1
                        continue

                    serial   = (device.get("serialNumber") or "").strip()
                    hostname = (device.get("hostname") or "").strip()

                    # Match by serial first, fall back to hostname
                    existing = None
                    if serial:
                        existing = self.db.conn.execute(
                            "SELECT id FROM assets WHERE serial_number=?", (serial,)
                        ).fetchone()
                    if not existing and hostname:
                        existing = self.db.conn.execute(
                            "SELECT id FROM assets WHERE hostname=?", (hostname,)
                        ).fetchone()
                    wd        = _datto_parse_date(device.get("warrantyDate"))
                    last_user = _datto_strip_domain(device.get("lastLoggedInUser"))
                    os_str    = (device.get("operatingSystem") or "").strip()
                    ip_addr   = (device.get("intIpAddress") or "").strip()

                    # If hardware fields are missing from device detail, try audit
                    manuf = (device.get("manufacturer") or "").strip()
                    model = (device.get("model") or "").strip()
                    if not serial or not manuf or not model:
                        try:
                            audit = rmm.get_device_audit(uid)
                            bios  = audit.get("bios") or {}
                            if not serial:
                                serial = (
                                    audit.get("serialNumber") or
                                    bios.get("serialNumber") or ""
                                ).strip()
                            if not manuf:
                                manuf = (
                                    audit.get("manufacturer") or
                                    bios.get("manufacturer") or ""
                                ).strip()
                            if not model:
                                model = (audit.get("model") or "").strip()
                            if not wd:
                                wd = _datto_parse_date(
                                    audit.get("warrantyDate") or
                                    bios.get("warrantyDate")
                                )
                        except Exception:
                            pass

                    if existing:
                        patch = {}
                        if manuf:      patch["manufacturer"]    = manuf
                        if model:      patch["model"]           = model
                        if wd:         patch["warranty_expiry"] = wd
                        if hostname:   patch["hostname"]        = hostname
                        if last_user:  patch["assigned_to"]     = last_user
                        if os_str:     patch["operating_system"]= os_str
                        if ip_addr:    patch["ip_address"]      = ip_addr
                        if patch:
                            self.db.update(existing["id"], patch)
                            updated += 1
                        else:
                            skipped += 1
                    else:
                        new_data = {
                            "type":     "Hardware",
                            "category": _datto_infer_category(device),
                            "name":     hostname or uid,
                            "status":   "Active",
                        }
                        if manuf:      new_data["manufacturer"]     = manuf
                        if model:      new_data["model"]            = model
                        if serial:     new_data["serial_number"]    = serial
                        if wd:         new_data["warranty_expiry"]  = wd
                        if hostname:   new_data["hostname"]         = hostname
                        if last_user:  new_data["assigned_to"]      = last_user
                        if os_str:     new_data["operating_system"] = os_str
                        if ip_addr:    new_data["ip_address"]       = ip_addr
                        self.db.add(new_data)
                        created += 1

                self.after(0, lambda: self._datto_sync_done(total, created, updated, skipped, deduped, None))
            except urllib.error.HTTPError as exc:
                self.after(0, lambda: self._datto_sync_done(0, 0, 0, 0, 0, f"HTTP {exc.code}: {exc.reason}"))
            except Exception as exc:
                self.after(0, lambda: self._datto_sync_done(0, 0, 0, 0, 0, str(exc)))

        threading.Thread(target=run, daemon=True).start()

    def _datto_sync_done(self, total, created, updated, skipped, deduped, error):
        self._datto_btn.config(state=tk.NORMAL, text="Sync Datto")
        if error:
            messagebox.showerror("Datto Sync Failed", error, parent=self)
        else:
            self.refresh()
            lines = [
                f"Devices found in Datto:  {total}",
                f"New assets created:      {created}",
                f"Existing assets updated: {updated}",
                f"Skipped (no uid/error):  {skipped}",
            ]
            if deduped:
                lines.append(f"Duplicates removed:      {deduped}")
            messagebox.showinfo("Datto Sync Complete", "\n".join(lines), parent=self)


# ─── Entry Point ──────────────────────────────────────────────────────────────

if __name__ == "__main__":
    app = App()
    app.mainloop()
