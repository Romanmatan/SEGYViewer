#!/usr/bin/env python3
# -*- coding: utf-8 -*-
import os
import sys

# Nuitka standalone fix: ensure Tcl/Tk libraries and fontconfig are found
if getattr(sys, 'frozen', False):
    base = os.path.dirname(sys.executable)
    os.environ.setdefault('TCL_LIBRARY', os.path.join(base, 'tcl'))
    os.environ.setdefault('TK_LIBRARY', os.path.join(base, 'tcl'))
    os.environ.setdefault('FONTCONFIG_FILE', os.path.join(base, 'fonts', 'fonts.conf'))

"""
SEGY Slice Viewer with Tkinter GUI (Python 3.7 Compatible)

Changes in this version
-----------------------
NEW  Right-click probe: displays amplitude value and data-space coordinates
     in a white annotation box + white circle marker at the clicked point.
     The same coordinates are shown on both comparison windows simultaneously,
     each displaying the value from its own SEGY file.
NEW  Left-click clears the probe marker and box on both windows.
NEW  Comparison window inherits the origin (Set Start Point) from window A.
FIX  Zoom/pan is now preserved when changing line number (slice change).
     Only a fresh file open or mode switch resets the view.
"""

import json
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import threading
import numpy as np
import segyio
import matplotlib
matplotlib.use('TkAgg')
from matplotlib.figure import Figure
from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg
from matplotlib import colors as clr
from matplotlib import cm


class SlicePanel:
    """
    Self-contained SEGY slice viewer panel.
    Can be embedded in any Tk window (root Tk or Toplevel).
    """

    CMAP_DICT = {
        "Greys":   "Greys",
        "Viridis": "viridis",
        "Jet":     "jet",
        "Seismic": "seismic",
    }

    def __init__(self, root, config_path,
                 show_comparison_btn=False,
                 on_comparison_toggle=None):
        self.root = root
        self.config_path = config_path
        self.show_comparison_btn = show_comparison_btn
        self.on_comparison_toggle = on_comparison_toggle

        # ── Sync state ────────────────────────────────────────────────────────
        self.peer     = None
        self._syncing = False

        # ── SEGY / display state ──────────────────────────────────────────────
        self.resamp_interv = 5
        self.sgy_spacing   = 25
        self.startdepth    = 0

        self.file_path         = ""
        self.current_mode      = "Crossline"
        self.line_number       = 0
        self.current_cmap      = "Greys"
        self.scale_ratio       = 1.0
        self.current_data      = None
        self.data_shape        = (0, 0)
        self.min_line          = 0
        self.max_line          = 0
        self.line_interval     = 1
        self._cbar_initialized = False
        self._is_loading       = False
        self.show_grid         = False
        self._is_panning       = False
        self.cbar              = None
        self.ax                = None

        # ── Pan state (pixel-space anchor — never drifts) ─────────────────────
        self._pan_start_px    = None
        self._pan_xlim        = None
        self._pan_ylim        = None
        self._pan_cid_motion  = None
        self._pan_cid_release = None
        self._pan_moved       = False   # distinguish click from drag

        # ── Probe state ───────────────────────────────────────────────────────
        self._probe_marker     = None   # matplotlib Line2D
        self._probe_annotation = None   # matplotlib Annotation
        self._probe_xdata      = None   # data-space x of active probe
        self._probe_ydata      = None   # data-space y of active probe

        # ── View-preservation state ───────────────────────────────────────────
        # Set to True before update_plot() to restore xlim/ylim after redraw.
        # Consumed (reset to False) inside update_plot().
        self._preserve_view = False

        # ── Origin offsets ────────────────────────────────────────────────────
        self.origin_x = 0.0
        self.origin_y = 0.0
        self.origin_z = 0.0

        # ── Resize debounce ───────────────────────────────────────────────────
        self._last_w = 0
        self._last_h = 0

        self.fig    = Figure(figsize=(8.2, 6.2), dpi=100)
        self.canvas = FigureCanvasTkAgg(self.fig, master=root)

        self.load_config()
        self.setup_ui()

        # Nuitka standalone: ensure a usable ttk theme
        try:
            style = ttk.Style()
            for theme in ('clam', 'alt', 'default'):
                if theme in style.theme_names():
                    style.theme_use(theme)
                    break
        except Exception:
            pass

        self.canvas.get_tk_widget().pack(fill=tk.BOTH, expand=True, padx=4, pady=4)
        self.canvas.draw()

        self.canvas.mpl_connect('scroll_event',       self.on_scroll)
        self.canvas.mpl_connect('button_press_event', self.on_press)

        self.root.bind("<Configure>", self.on_window_resize)

        if self.file_path and os.path.exists(self.file_path):
            self.path_entry_var.set(self.file_path)
            self._bg_load_segy(self.file_path, self.current_mode, self.line_number)

    # ── Config ────────────────────────────────────────────────────────────────

    def load_config(self):
        self.auto_update  = False
        self.last_folder  = ""
        self.cbar_min     = ""
        self.cbar_max     = ""
        self.scale_ratio  = 1.0
        self.origin_x     = 0.0
        self.origin_y     = 0.0
        self.origin_z     = 0.0
        self.show_grid    = False
        self.file_path    = ""
        self.current_mode = "Crossline"
        self.line_number  = 0
        self.current_cmap = "Greys"

        if os.path.exists(self.config_path):
            try:
                with open(self.config_path, 'r') as f:
                    cfg = json.load(f)
                self.auto_update  = bool(cfg.get("auto_update",  False))
                self.last_folder  = cfg.get("last_folder",  "")
                self.file_path    = cfg.get("last_path",     "")
                self.current_mode = cfg.get("mode",          "Crossline")
                self.line_number  = cfg.get("line_number",   0)
                self.current_cmap = cfg.get("cmap",          "Greys")
                self.cbar_min     = cfg.get("cbar_min",      "")
                self.cbar_max     = cfg.get("cbar_max",      "")
                self.scale_ratio  = float(cfg.get("scale_ratio", 1.0))
                self.origin_x     = float(cfg.get("origin_x",    0.0))
                self.origin_y     = float(cfg.get("origin_y",    0.0))
                self.origin_z     = float(cfg.get("origin_z",    0.0))
                self.show_grid    = bool(cfg.get("show_grid",     False))
            except Exception:
                pass

    def save_config(self):
        cfg = {
            "last_path":   self.file_path,
            "mode":        self.current_mode,
            "line_number": self.line_number,
            "cmap":        self.current_cmap,
            "cbar_min":    self.vmin_var.get(),
            "cbar_max":    self.vmax_var.get(),
            "scale_ratio": self.scale_ratio,
            "origin_x":    self.origin_x,
            "origin_y":    self.origin_y,
            "origin_z":    self.origin_z,
            "show_grid":   self.show_grid,
            "last_folder": self.last_folder,
            "auto_update": self.auto_update_var.get(),
        }
        try:
            with open(self.config_path, 'w') as f:
                json.dump(cfg, f)
        except Exception:
            pass

    # ── UI setup ──────────────────────────────────────────────────────────────

    def setup_ui(self):
        # ── Row 1 ─────────────────────────────────────────────────────────────
        ctrl_frame1 = ttk.Frame(self.root)
        ctrl_frame1.pack(fill=tk.X, padx=5, pady=(5, 2))

        self.open_btn = ttk.Button(ctrl_frame1, text="Open SEGY",
                                   command=self.select_file)
        self.open_btn.pack(side=tk.LEFT, padx=2)

        ttk.Button(ctrl_frame1, text="Set Start Point",
                   command=self.set_start_point).pack(side=tk.LEFT, padx=2)

        self.grid_btn = ttk.Button(
            ctrl_frame1,
            text="Hide Grid" if self.show_grid else "Show Grid",
            command=self.toggle_grid)
        self.grid_btn.pack(side=tk.LEFT, padx=2)

        if self.show_comparison_btn and self.on_comparison_toggle:
            self.comparison_btn = ttk.Button(
                ctrl_frame1, text="Comparison",
                command=self.on_comparison_toggle)
            self.comparison_btn.pack(side=tk.LEFT, padx=2)

        self.auto_update_var = tk.BooleanVar(value=self.auto_update)
        self.auto_update_chk = ttk.Checkbutton(
            ctrl_frame1, text="Auto Update",
            variable=self.auto_update_var,
            command=self._on_auto_update_toggled)
        self.auto_update_chk.pack(side=tk.LEFT, padx=6)

        self.save_btn = ttk.Button(ctrl_frame1, text="Save JPEG",
                                   command=self.save_slice, state=tk.DISABLED)
        self.save_btn.pack(side=tk.RIGHT, padx=(15, 2))

        try:
            bg = self.root.cget("background")
        except tk.TclError:
            bg = "SystemButtonFace"

        self.path_entry_var = tk.StringVar(value=self.file_path or "No file selected")
        self.path_label = tk.Entry(
            ctrl_frame1,
            textvariable=self.path_entry_var,
            state="readonly", relief="flat",
            readonlybackground=bg, fg="black")
        self.path_label.pack(side=tk.LEFT, padx=5, fill=tk.X, expand=True)

        # ── Row 2 ─────────────────────────────────────────────────────────────
        ctrl_frame2 = ttk.Frame(self.root)
        ctrl_frame2.pack(fill=tk.X, padx=5, pady=(2, 5))

        ttk.Label(ctrl_frame2, text="Mode:").pack(side=tk.LEFT, padx=(10, 2))
        self.mode_var = tk.StringVar(value=self.current_mode)
        self.mode_combo = ttk.Combobox(
            ctrl_frame2, textvariable=self.mode_var,
            values=["Crossline", "Inline", "Depth Slice"],
            width=10, state="readonly")
        self.mode_combo.pack(side=tk.LEFT, padx=2)
        self.mode_combo.bind("<<ComboboxSelected>>", self.on_mode_change)

        self.line_label = ttk.Label(ctrl_frame2, text="Line #:")
        self.line_label.pack(side=tk.LEFT, padx=(15, 2))
        self.line_var = tk.StringVar(value=str(self.line_number))
        self.line_var.trace_add("write", self._auto_line_update)
        self.line_spin = ttk.Spinbox(ctrl_frame2, textvariable=self.line_var,
                                     from_=0, to=0, increment=1, width=8)
        self.line_spin.pack(side=tk.LEFT, padx=2)
        self.line_spin.bind("<Return>",   self.on_line_change)
        self.line_spin.bind("<FocusOut>", self.on_line_change)

        ttk.Label(ctrl_frame2, text="Colormap:").pack(side=tk.LEFT, padx=(15, 2))
        self.cmap_var = tk.StringVar(value=self.current_cmap)
        self.cmap_combo = ttk.Combobox(
            ctrl_frame2, textvariable=self.cmap_var,
            values=["Greys", "Viridis", "Jet", "Seismic"],
            width=10, state="readonly")
        self.cmap_combo.pack(side=tk.LEFT, padx=2)
        self.cmap_combo.bind("<<ComboboxSelected>>", self.on_cmap_change)

        ttk.Label(ctrl_frame2, text="V/H Ratio:").pack(side=tk.LEFT, padx=(15, 2))
        self.ratio_var = tk.StringVar(value=str(self.scale_ratio))
        self.ratio_var.trace_add("write", self._auto_ratio_update)
        self.ratio_spin = ttk.Spinbox(ctrl_frame2, textvariable=self.ratio_var,
                                      from_=0.1, to=10.0, increment=0.1, width=6)
        self.ratio_spin.pack(side=tk.LEFT, padx=2)
        self.ratio_spin.bind("<Return>",   self.on_ratio_change)
        self.ratio_spin.bind("<FocusOut>", self.on_ratio_change)

        ttk.Label(ctrl_frame2, text="Cbar Min:").pack(side=tk.LEFT, padx=(15, 2))
        self.vmin_var = tk.StringVar(value=str(self.cbar_min))
        self.vmin_var.trace_add("write", self._auto_cbar_update)
        self.vmin_entry = ttk.Entry(ctrl_frame2, textvariable=self.vmin_var, width=8)
        self.vmin_entry.pack(side=tk.LEFT, padx=2)
        self.vmin_entry.bind("<Return>",   self.on_cbar_change)
        self.vmin_entry.bind("<FocusOut>", self.on_cbar_change)

        ttk.Label(ctrl_frame2, text="Max:").pack(side=tk.LEFT, padx=(5, 2))
        self.vmax_var = tk.StringVar(value=str(self.cbar_max))
        self.vmax_var.trace_add("write", self._auto_cbar_update)
        self.vmax_entry = ttk.Entry(ctrl_frame2, textvariable=self.vmax_var, width=8)
        self.vmax_entry.pack(side=tk.LEFT, padx=2)
        self.vmax_entry.bind("<Return>",   self.on_cbar_change)
        self.vmax_entry.bind("<FocusOut>", self.on_cbar_change)

        ttk.Button(ctrl_frame2, text="Reset Cbar",
                   command=self.reset_cbar).pack(side=tk.LEFT, padx=(8, 2))

    # ── Auto-update callbacks ─────────────────────────────────────────────────

    def _on_auto_update_toggled(self):
        self.auto_update = self.auto_update_var.get()
        self.save_config()

    def _auto_line_update(self, *_):
        if self._syncing:
            return
        if not self.auto_update_var.get():
            return
        if not self.file_path or self._is_loading:
            return
        try:
            val = int(self.line_var.get())
        except ValueError:
            return
        if val < self.min_line or val > self.max_line:
            return
        self._is_loading = True
        self.open_btn.config(state=tk.DISABLED)
        threading.Thread(target=self._bg_load_slice,
                         args=(val,), daemon=True).start()

    def _auto_cbar_update(self, *_):
        if self._is_loading:
            return
        if self.auto_update_var.get() and self.file_path:
            self.update_plot()

    def _auto_ratio_update(self, *_):
        if self._syncing:
            return
        if not self.auto_update_var.get():
            return
        try:
            val = float(self.ratio_var.get())
            if val <= 0:
                raise ValueError
            self.scale_ratio = val
            if self.file_path:
                self.update_plot()
        except ValueError:
            return

    # ── UI callbacks ──────────────────────────────────────────────────────────

    def toggle_grid(self):
        self.show_grid = not self.show_grid
        self.grid_btn.config(text="Hide Grid" if self.show_grid else "Show Grid")
        if self.ax:
            self.ax.grid(self.show_grid)
            self.canvas.draw_idle()
        self.save_config()

    def set_start_point(self):
        popup = tk.Toplevel(self.root)
        popup.title("Set Start Point (Origin)")
        popup.geometry("320x220")
        popup.transient(self.root)
        popup.grab_set()
        popup.update_idletasks()
        px = self.root.winfo_x() + (self.root.winfo_width()  - popup.winfo_width())  // 2
        py = self.root.winfo_y() + (self.root.winfo_height() - popup.winfo_height()) // 2
        popup.geometry("+{}+{}".format(px, py))

        ttk.Label(popup, text="X origin (m):").grid(row=0, column=0, padx=15, pady=12, sticky="e")
        x_var = tk.StringVar(value=str(self.origin_x))
        ttk.Entry(popup, textvariable=x_var, width=12).grid(row=0, column=1, padx=5, pady=12)

        ttk.Label(popup, text="Y origin (m):").grid(row=1, column=0, padx=15, pady=12, sticky="e")
        y_var = tk.StringVar(value=str(self.origin_y))
        ttk.Entry(popup, textvariable=y_var, width=12).grid(row=1, column=1, padx=5, pady=12)

        ttk.Label(popup, text="Z origin (m):").grid(row=2, column=0, padx=15, pady=12, sticky="e")
        z_var = tk.StringVar(value=str(self.origin_z))
        ttk.Entry(popup, textvariable=z_var, width=12).grid(row=2, column=1, padx=5, pady=12)

        def on_ok():
            try:
                self.origin_x = float(x_var.get())
                self.origin_y = float(y_var.get())
                self.origin_z = float(z_var.get())
                self.save_config()
                if self.current_data is not None:
                    self.update_plot()
                popup.destroy()
            except ValueError:
                messagebox.showerror("Input Error", "Please enter valid numeric values.")

        ttk.Button(popup, text="Apply & Close",
                   command=on_ok).grid(row=3, column=0, columnspan=2, pady=10)

    def select_file(self):
        if self._is_loading:
            return
        initial = (self.last_folder
                   if self.last_folder and os.path.isdir(self.last_folder)
                   else os.path.expanduser("~"))
        path = filedialog.askopenfilename(
            title="Select SEGY File",
            initialdir=initial,
            filetypes=[("SEGY files", "*.sgy *.segy"), ("All files", "*.*")])
        if not path:
            return
        self.last_folder = os.path.dirname(path)
        if self.peer is not None:
            self.peer.last_folder = self.last_folder
        self.file_path = path
        self.path_entry_var.set("Loading: {}...".format(os.path.basename(path)))
        self.open_btn.config(state=tk.DISABLED)
        self._is_loading = True
        threading.Thread(
            target=self._bg_load_segy,
            args=(path, self.current_mode, self.line_number),
            daemon=True).start()

    # ── Background SEGY loading ───────────────────────────────────────────────

    def _bg_load_segy(self, path, mode, line_num):
        interval = 1
        min_idx  = 0
        max_idx  = 0
        data     = None
        try:
            line_num = int(line_num)
            with segyio.open(path) as sgy:
                if mode == "Depth Slice":
                    n_samples    = len(sgy.samples)
                    min_idx, max_idx = 0, n_samples - 1
                    interval     = 1
                    line_num     = max(min_idx, min(max_idx, line_num))
                    data         = np.transpose(sgy.depth_slice[line_num])
                else:
                    lines        = sgy.xlines if mode == "Crossline" else sgy.ilines
                    sorted_lines = sorted(lines)
                    if not sorted_lines:
                        raise ValueError("No lines found in SEGY file")
                    min_idx, max_idx = sorted_lines[0], sorted_lines[-1]
                    interval = (sorted_lines[1] - sorted_lines[0]
                                if len(sorted_lines) > 1 else 1)
                    if line_num not in set(lines):
                        line_num = min(sorted_lines, key=lambda ln: abs(ln - line_num))
                    if mode == "Crossline":
                        data = np.flipud(np.transpose(sgy.xline[line_num]))
                    else:
                        data = np.flipud(np.transpose(sgy.iline[line_num]))
                shape = data.shape
                dmin, dmax = float(np.min(data)), float(np.max(data))
            self.root.after(0, self._on_segy_loaded,
                            path, data, shape, min_idx, max_idx,
                            interval, line_num, dmin, dmax)
        except Exception as e:
            self.root.after(0, self._handle_load_error,
                            "{}\n(Requested: {})".format(str(e), line_num))

    def _bg_load_slice(self, line_num):
        interval = 1
        min_idx  = 0
        max_idx  = 0
        data     = None
        try:
            line_num = int(line_num)
            with segyio.open(self.file_path) as sgy:
                if self.current_mode == "Depth Slice":
                    n_samples    = len(sgy.samples)
                    min_idx, max_idx = 0, n_samples - 1
                    line_num     = max(min_idx, min(max_idx, line_num))
                    data         = np.transpose(sgy.depth_slice[line_num])
                else:
                    lines        = sgy.xlines if self.current_mode == "Crossline" else sgy.ilines
                    sorted_lines = sorted(lines)
                    min_idx, max_idx = sorted_lines[0], sorted_lines[-1]
                    interval = (sorted_lines[1] - sorted_lines[0]
                                if len(sorted_lines) > 1 else 1)
                    if line_num not in set(lines):
                        line_num = min(sorted_lines, key=lambda ln: abs(ln - line_num))
                    if self.current_mode == "Crossline":
                        data = np.flipud(np.transpose(sgy.xline[line_num]))
                    else:
                        data = np.flipud(np.transpose(sgy.iline[line_num]))
                shape = data.shape
                dmin, dmax = float(np.min(data)), float(np.max(data))
            self.root.after(0, self._on_slice_loaded,
                            data, shape, min_idx, max_idx,
                            interval, line_num, dmin, dmax)
        except Exception as e:
            self.root.after(0, self._handle_load_error, str(e))

    # ── Load callbacks (main thread) ──────────────────────────────────────────

    def _handle_load_error(self, msg):
        self._is_loading = False
        self.open_btn.config(state=tk.NORMAL)
        self.save_btn.config(state=tk.DISABLED)
        messagebox.showerror("SEGY Error", "Failed to load file:\n{}".format(msg))

    def _on_segy_loaded(self, path, data, shape,
                        min_idx, max_idx, interval,
                        line_num, dmin, dmax):
        self.file_path     = path
        self.current_data  = data
        self.data_shape    = shape
        self.min_line      = min_idx
        self.max_line      = max_idx
        self.line_interval = interval
        self.line_number   = line_num

        self.line_spin.config(from_=self.min_line, to=self.max_line,
                              increment=self.line_interval)
        self._syncing = True
        self.line_var.set(str(self.line_number))
        self._syncing = False

        self.path_entry_var.set(path)

        if not self._cbar_initialized:
            if self.vmin_var.get() == "":
                self.vmin_var.set("{:.4g}".format(dmin))
            if self.vmax_var.get() == "":
                self.vmax_var.set("{:.4g}".format(dmax))
            self._cbar_initialized = True

        # Fresh file / mode change — do NOT preserve view
        self._preserve_view = False
        self.update_plot()
        self.save_btn.config(state=tk.NORMAL)
        self.open_btn.config(state=tk.NORMAL)
        self._is_loading = False
        self.save_config()

    def _on_slice_loaded(self, data, shape,
                         min_idx, max_idx, interval,
                         line_num, dmin, dmax):
        self.current_data  = data
        self.data_shape    = shape
        self.min_line      = min_idx
        self.max_line      = max_idx
        self.line_interval = interval
        self.line_number   = line_num
        self._syncing = True
        self.line_var.set(str(self.line_number))
        self._syncing = False

        # Line-number change: PRESERVE the current zoom/pan
        self._preserve_view = True
        self.update_plot()
        self.save_config()

    # ── Control event handlers ────────────────────────────────────────────────

    def on_mode_change(self, event=None):
        if self._is_loading or self._syncing:
            return
        self.current_mode = self.mode_var.get()
        self.line_label.config(
            text="Slice #:" if self.current_mode == "Depth Slice" else "Line #:")

        # Clear probe — coordinates are in a different space after mode change
        self.clear_probe()
        if self.peer is not None:
            self.peer.clear_probe()

        # Sync mode to peer
        if self.peer is not None:
            self.peer._syncing = True
            self.peer.mode_var.set(self.current_mode)
            self.peer.current_mode = self.current_mode
            self.peer.line_label.config(
                text="Slice #:" if self.current_mode == "Depth Slice" else "Line #:")
            if self.peer.file_path and not self.peer._is_loading:
                self.peer._is_loading = True
                self.peer.open_btn.config(state=tk.DISABLED)
                threading.Thread(target=self.peer._bg_load_segy,
                                 args=(self.peer.file_path, self.current_mode,
                                       self.peer.line_number),
                                 daemon=True).start()
            self.peer._syncing = False

        if self.file_path:
            self._is_loading = True
            self.open_btn.config(state=tk.DISABLED)
            threading.Thread(
                target=self._bg_load_segy,
                args=(self.file_path, self.current_mode, self.line_number),
                daemon=True).start()

    def on_line_change(self, event=None):
        if not self.file_path or self._is_loading:
            return
        try:
            val = int(self.line_var.get())
        except ValueError:
            self.line_var.set(str(self.line_number))
            return
        if val < self.min_line or val > self.max_line:
            mode_type = ("slice" if self.current_mode == "Depth Slice"
                         else ("xline" if self.current_mode == "Crossline" else "iline"))
            messagebox.showwarning(
                "Range Warning",
                "Warning: you out of {} range. "
                "The actual range is {} to {}.".format(
                    mode_type, self.min_line, self.max_line))
            self.line_var.set(str(self.line_number))
            return
        self._is_loading = True
        self.open_btn.config(state=tk.DISABLED)
        threading.Thread(target=self._bg_load_slice, args=(val,), daemon=True).start()

    def on_cmap_change(self, event=None):
        self.current_cmap = self.cmap_var.get()
        if self.file_path:
            self.update_plot()
        self.save_config()

    def on_ratio_change(self, event=None):
        if self._syncing:
            return
        try:
            val = float(self.ratio_var.get())
            if val <= 0:
                raise ValueError
            self.scale_ratio = val
            if self.file_path:
                self.update_plot()
            self.save_config()
            if self.peer is not None:
                self.peer._syncing = True
                self.peer.ratio_var.set(self.ratio_var.get())
                self.peer.scale_ratio = self.scale_ratio
                if self.peer.file_path:
                    self.peer.update_plot()
                self.peer._syncing = False
        except ValueError:
            self.ratio_var.set(str(self.scale_ratio))

    def on_cbar_change(self, event=None):
        if self.file_path:
            self.update_plot()

    def reset_cbar(self):
        if self.current_data is not None:
            dmin = float(np.min(self.current_data))
            dmax = float(np.max(self.current_data))
            self.vmin_var.set("{:.4g}".format(dmin))
            self.vmax_var.set("{:.4g}".format(dmax))
            self.update_plot()
            self.save_config()

    def get_cbar_limits(self):
        try:
            vmin = float(self.vmin_var.get()) if self.vmin_var.get() != "" else None
        except ValueError:
            vmin = None
        try:
            vmax = float(self.vmax_var.get()) if self.vmax_var.get() != "" else None
        except ValueError:
            vmax = None
        return vmin, vmax

    # ── Probe helpers ─────────────────────────────────────────────────────────

    def _get_probe_value(self, xdata, ydata):
        """
        Return the amplitude value at data-space coordinates (xdata, ydata).

        Coordinate → array-index mapping
        ---------------------------------
        imshow is called with extent=[x0, x1, y0, y1]  (left,right,bottom,top).
        matplotlib maps row 0  → y1 (top of extent)
                        row N-1 → y0 (bottom of extent)
        So:  row = (y1 - ydata) / (y1 - y0) * nrows
             col = (xdata - x0) / (x1 - x0) * ncols
        This formula is valid for all three modes because:
          - Crossline/Inline use flipud data + invert_yaxis; the row-0=deepest
            convention is preserved by the symmetric formula.
          - Depth Slice uses no flipud and no invert_yaxis; same formula applies.
        """
        if self.current_data is None:
            return None
        data          = self.current_data
        nrows, ncols  = data.shape

        if self.current_mode == "Inline":
            x0 = self.origin_y
            x1 = self.origin_y + self.sgy_spacing * ncols
            y0 = self.origin_z + self.startdepth
            y1 = self.origin_z + self.startdepth + self.resamp_interv * nrows
        elif self.current_mode == "Crossline":
            x0 = self.origin_x
            x1 = self.origin_x + self.sgy_spacing * ncols
            y0 = self.origin_z + self.startdepth
            y1 = self.origin_z + self.startdepth + self.resamp_interv * nrows
        else:  # Depth Slice
            x0 = self.origin_x
            x1 = self.origin_x + self.sgy_spacing * ncols
            y0 = self.origin_y
            y1 = self.origin_y + self.sgy_spacing * nrows

        dx = x1 - x0
        dy = y1 - y0
        if dx == 0 or dy == 0:
            return None

        col = int((xdata - x0) / dx * ncols)
        row = int((y1 - ydata) / dy * nrows)
        col = max(0, min(ncols - 1, col))
        row = max(0, min(nrows - 1, row))
        return float(data[row, col])

    def _draw_probe(self, xdata, ydata):
        """
        Draw a white circle marker and coordinate/value annotation at
        (xdata, ydata) in data-space.  Calculates its own amplitude value
        so that each window shows the value from its own SEGY file.
        """
        # Always remove old artists first (they belong to the previous axes)
        self._remove_probe_artists()

        if self.ax is None or self.current_data is None:
            return

        value = self._get_probe_value(xdata, ydata)
        if value is None:
            return

        # Store so update_plot() can re-draw after a redraw
        self._probe_xdata = xdata
        self._probe_ydata = ydata

        # White circle marker with thin black edge for visibility on any cmap
        self._probe_marker, = self.ax.plot(
            xdata, ydata,
            'o', color='white',
            markersize=8, markeredgecolor='#333333', markeredgewidth=1.5,
            zorder=10)

        # Build label: value + axis-specific coordinate names
        if self.current_mode == "Inline":
            coord_str = "Y: {:.1f} m\nZ: {:.1f} m".format(xdata, ydata)
        elif self.current_mode == "Crossline":
            coord_str = "X: {:.1f} m\nZ: {:.1f} m".format(xdata, ydata)
        else:
            coord_str = "X: {:.1f} m\nY: {:.1f} m".format(xdata, ydata)

        label = "Val: {:.4g}\n{}".format(value, coord_str)

        self._probe_annotation = self.ax.annotate(
            label,
            xy=(xdata, ydata),
            xytext=(12, 12), textcoords='offset points',
            fontsize=9,
            bbox=dict(boxstyle='round,pad=0.35', facecolor='white',
                      alpha=0.92, edgecolor='#888888', linewidth=1),
            zorder=11)

        self.canvas.draw_idle()

    def _remove_probe_artists(self):
        """Remove matplotlib probe artists without clearing the stored coords."""
        if self._probe_marker is not None:
            try:
                self._probe_marker.remove()
            except Exception:
                pass
            self._probe_marker = None
        if self._probe_annotation is not None:
            try:
                self._probe_annotation.remove()
            except Exception:
                pass
            self._probe_annotation = None

    def clear_probe(self):
        """Fully clear probe (artists + stored coordinates) and redraw."""
        self._remove_probe_artists()
        self._probe_xdata = None
        self._probe_ydata = None
        if self.ax is not None:
            self.canvas.draw_idle()

    # ── Plot rendering ────────────────────────────────────────────────────────

    def update_plot(self):
        if self.current_data is None:
            return

        data  = self.current_data
        shape = self.data_shape
        dmin, dmax = float(np.min(data)), float(np.max(data))
        vmin, vmax = self.get_cbar_limits()

        # ── Save current view limits before clearing figure ───────────────────
        saved_xlim = None
        saved_ylim = None
        if self._preserve_view and self.ax is not None:
            saved_xlim = self.ax.get_xlim()
            saved_ylim = self.ax.get_ylim()
        self._preserve_view = False   # consume the flag

        # After clf() all old artists (including probe) are destroyed
        self._probe_marker     = None
        self._probe_annotation = None

        self.fig.clf()
        self.fig.subplots_adjust(left=0.12, right=0.82, top=0.93, bottom=0.11)
        self.ax = self.fig.add_subplot(111)

        cmap_name = self.CMAP_DICT.get(self.current_cmap, "Greys")
        fname     = os.path.basename(self.file_path) if self.file_path else ""

        if self.current_mode == "Inline":
            xlabel, ylabel = "Y, m", "Z, m"
            extent = [
                self.origin_y,
                self.origin_y + self.sgy_spacing * shape[1],
                self.origin_z + self.startdepth,
                self.origin_z + self.startdepth + self.resamp_interv * shape[0],
            ]
            title = "Inline {}  |  {}".format(self.line_number, fname)

        elif self.current_mode == "Crossline":
            xlabel, ylabel = "X, m", "Z, m"
            extent = [
                self.origin_x,
                self.origin_x + self.sgy_spacing * shape[1],
                self.origin_z + self.startdepth,
                self.origin_z + self.startdepth + self.resamp_interv * shape[0],
            ]
            title = "Crossline {}  |  {}".format(self.line_number, fname)

        else:  # Depth Slice
            xlabel, ylabel = "X, m", "Y, m"
            extent = [
                self.origin_x,
                self.origin_x + self.sgy_spacing * shape[1],
                self.origin_y,
                self.origin_y + self.sgy_spacing * shape[0],
            ]
            z_val = self.origin_z + self.startdepth + self.line_number * self.resamp_interv
            title = "Depth Slice {} (Z={:.1f} m)  |  {}".format(
                self.line_number, z_val, fname)

        self.ax.imshow(data, cmap=cmap_name, extent=extent, vmin=vmin, vmax=vmax)
        self.ax.set_aspect(1.0 / self.scale_ratio, adjustable='box', anchor='C')

        if self.current_mode != "Depth Slice":
            self.ax.invert_yaxis()

        self.ax.grid(self.show_grid)
        self.ax.set_xlabel(xlabel, fontsize=12)
        self.ax.set_ylabel(ylabel, fontsize=12)
        self.ax.set_title(title, fontsize=10, pad=8.5)
        self.ax.tick_params(axis='both', labelsize=10)

        norm     = clr.Normalize(vmin=vmin if vmin is not None else dmin,
                                  vmax=vmax if vmax is not None else dmax)
        mappable = cm.ScalarMappable(norm=norm, cmap=cmap_name)
        self.cbar = self.fig.colorbar(mappable, ax=self.ax, fraction=0.04, pad=0.03)
        self.cbar.ax.tick_params(labelsize=10)

        # ── Restore saved view if this was a slice-number change ──────────────
        if saved_xlim is not None:
            self.ax.set_xlim(saved_xlim)
            self.ax.set_ylim(saved_ylim)

        # ── Re-draw probe if one was active ───────────────────────────────────
        if self._probe_xdata is not None:
            self._draw_probe(self._probe_xdata, self._probe_ydata)
            # _draw_probe calls draw_idle; return early to avoid duplicate call
            self._is_loading = False
            self.open_btn.config(state=tk.NORMAL)
            return

        self._is_loading = False
        self.open_btn.config(state=tk.NORMAL)
        self.canvas.draw_idle()

    # ── Sync helpers ──────────────────────────────────────────────────────────

    def apply_view(self, xlim, ylim):
        if self._syncing or self.ax is None:
            return
        self._syncing = True
        self.ax.set_xlim(xlim)
        self.ax.set_ylim(ylim)
        self.canvas.draw_idle()
        self._syncing = False

    def _push_limits(self):
        if self.peer is not None and not self._syncing and self.ax is not None:
            self.peer.apply_view(self.ax.get_xlim(), self.ax.get_ylim())

    # ── Mouse interaction ─────────────────────────────────────────────────────

    def on_scroll(self, event):
        if self.ax is None or event.inaxes != self.ax:
            return
        factor = 1.1 if event.button == 'down' else 0.9
        xdata  = event.xdata
        ydata  = event.ydata
        xlim   = self.ax.get_xlim()
        ylim   = self.ax.get_ylim()
        self.ax.set_xlim([xdata - (xdata - xlim[0]) * factor,
                          xdata + (xlim[1] - xdata) * factor])
        self.ax.set_ylim([ydata - (ydata - ylim[0]) * factor,
                          ydata + (ylim[1] - ydata) * factor])
        self.canvas.draw_idle()
        self._push_limits()

    def on_press(self, event):
        if self.ax is None or event.inaxes != self.ax:
            return

        if event.button == 3:
            # ── Right-click: show probe ───────────────────────────────────────
            if event.xdata is None or event.ydata is None:
                return
            xdata, ydata = event.xdata, event.ydata
            self._draw_probe(xdata, ydata)
            # Peer shows same coordinates but its own amplitude value
            if self.peer is not None:
                self.peer._draw_probe(xdata, ydata)

        elif event.button == 1:
            # ── Left-click: start pan (clear probe on release if no drag) ─────
            self._is_panning   = True
            self._pan_moved    = False
            self._pan_start_px = (event.x, event.y)
            self._pan_xlim     = self.ax.get_xlim()
            self._pan_ylim     = self.ax.get_ylim()
            self._pan_cid_motion  = self.canvas.mpl_connect(
                'motion_notify_event',  self.on_motion)
            self._pan_cid_release = self.canvas.mpl_connect(
                'button_release_event', self.on_release)

    def on_motion(self, event):
        if self._pan_start_px is None or self.ax is None or event.inaxes != self.ax:
            return
        dx_px = event.x - self._pan_start_px[0]
        dy_px = event.y - self._pan_start_px[1]

        if abs(dx_px) < 1 and abs(dy_px) < 1:
            return

        self._pan_moved = True   # it's a drag, not a click

        bbox    = self.ax.get_window_extent()
        ax_w_px = max(bbox.width,  1)
        ax_h_px = max(bbox.height, 1)

        x0, x1 = self._pan_xlim
        y0, y1 = self._pan_ylim

        dx_data = -dx_px / ax_w_px * (x1 - x0)
        dy_data = -dy_px / ax_h_px * (y1 - y0)

        self.ax.set_xlim(x0 + dx_data, x1 + dx_data)
        self.ax.set_ylim(y0 + dy_data, y1 + dy_data)
        self.canvas.draw()
        self._push_limits()

    def on_release(self, event):
        if not self._pan_moved:
            # Pure click (no drag) — clear probe on both windows
            self.clear_probe()
            if self.peer is not None:
                self.peer.clear_probe()

        self._pan_start_px = None
        self._is_panning   = False
        self._pan_moved    = False
        try:
            self.canvas.mpl_disconnect(self._pan_cid_motion)
            self.canvas.mpl_disconnect(self._pan_cid_release)
        except Exception:
            pass
        if self.ax is not None:
            self.canvas.draw_idle()

    # ── Window resize ─────────────────────────────────────────────────────────

    def on_window_resize(self, event):
        if event.widget != self.root or self._is_panning:
            return
        w_px = self.canvas.get_tk_widget().winfo_width()
        h_px = self.canvas.get_tk_widget().winfo_height()
        if w_px > 50 and h_px > 50:
            if self._last_w == w_px and self._last_h == h_px:
                return
            self._last_w, self._last_h = w_px, h_px
            self.fig.set_size_inches(w_px / self.fig.dpi, h_px / self.fig.dpi)
            scale = max(0.6, min(1.5, w_px / 800.0))
            if self.ax:
                self.ax.set_xlabel(self.ax.get_xlabel(), fontsize=int(12 * scale))
                self.ax.set_ylabel(self.ax.get_ylabel(), fontsize=int(12 * scale))
                self.ax.set_title(self.ax.get_title(),   fontsize=int(10 * scale), pad=8.5)
                self.ax.tick_params(axis='both', labelsize=int(10 * scale))
                if self.cbar:
                    self.cbar.ax.tick_params(labelsize=int(10 * scale))
            self.canvas.draw_idle()

    # ── Save ──────────────────────────────────────────────────────────────────

    def save_slice(self):
        if self.current_data is None or not self.file_path:
            return
        base_name = os.path.splitext(os.path.basename(self.file_path))[0]
        suffix    = ("crossline" if self.current_mode == "Crossline"
                     else ("inline" if self.current_mode == "Inline" else "depthslice"))
        out_name  = "{}_{}_{}.jpeg".format(base_name, self.line_number, suffix)
        out_path  = os.path.join(os.path.dirname(self.file_path), out_name)
        try:
            self.fig.savefig(out_path, dpi=100, bbox_inches='tight', format='jpeg')
            messagebox.showinfo("Success", "Window view saved to:\n{}".format(out_path))
        except Exception as e:
            messagebox.showerror("Save Error", str(e))


# ── Application shell ─────────────────────────────────────────────────────────

class SEGYViewerApp:

    def __init__(self, root):
        self.root = root
        self.root.title("SEGY Slice Viewer — A")
        self.root.geometry("1100x910")
        self.root.minsize(1100, 910)

        self._comparison_win = None
        self._panel_b        = None

        config_a = os.path.expanduser("~/.segy_viewer_config.json")
        self.panel_a = SlicePanel(
            root=root,
            config_path=config_a,
            show_comparison_btn=True,
            on_comparison_toggle=self.toggle_comparison,
        )

        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

    # ── Comparison window management ──────────────────────────────────────────

    def toggle_comparison(self):
        if self._comparison_win is None:
            self._open_comparison()
        else:
            self._close_comparison()

    def _open_comparison(self):
        win = tk.Toplevel(self.root)
        win.title("SEGY Slice Viewer — B  (Comparison)")
        win.geometry("1100x910")
        win.minsize(1100, 910)

        config_b = os.path.expanduser("~/.segy_viewer_b_config.json")
        panel_b  = SlicePanel(root=win, config_path=config_b)

        # Inherit all shared state from panel A before cross-linking.
        # _syncing=True suppresses all trace callbacks during setup.
        panel_b._syncing = True
        panel_b.last_folder  = self.panel_a.last_folder

        # Inherit coordinate origin so right-click probes show identical
        # coordinates on both windows until the user changes them separately.
        panel_b.origin_x = self.panel_a.origin_x
        panel_b.origin_y = self.panel_a.origin_y
        panel_b.origin_z = self.panel_a.origin_z

        panel_b.mode_var.set(self.panel_a.current_mode)
        panel_b.current_mode = self.panel_a.current_mode
        panel_b.ratio_var.set(str(self.panel_a.scale_ratio))
        panel_b.scale_ratio  = self.panel_a.scale_ratio
        panel_b.line_label.config(
            text="Slice #:" if self.panel_a.current_mode == "Depth Slice" else "Line #:")
        if panel_b.current_data is not None:
            panel_b.line_var.set(str(self.panel_a.line_number))
            panel_b.update_plot()
        panel_b._syncing = False

        self.panel_a.peer = panel_b
        panel_b.peer      = self.panel_a

        self._comparison_win = win
        self._panel_b        = panel_b

        self.panel_a.comparison_btn.config(text="Close Comparison")
        win.protocol("WM_DELETE_WINDOW", self._close_comparison)

    def _close_comparison(self):
        if self._comparison_win is None:
            return
        self.panel_a.peer = None
        if self._panel_b is not None:
            self._panel_b.peer = None
            self._panel_b.save_config()

        self._comparison_win.destroy()
        self._comparison_win = None
        self._panel_b        = None

        self.panel_a.comparison_btn.config(text="Comparison")

    # ── App close ─────────────────────────────────────────────────────────────

    def on_close(self):
        self._close_comparison()
        self.panel_a.save_config()
        self.root.destroy()


# ── Entry point ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    root = tk.Tk()
    app  = SEGYViewerApp(root)
    root.mainloop()