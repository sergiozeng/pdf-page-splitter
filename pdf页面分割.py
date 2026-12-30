import os
import tkinter as tk
from tkinter import filedialog, messagebox
import fitz  # PyMuPDF
from PIL import Image, ImageTk

# 尝试导入拖放支持库
try:
    from tkinterdnd2 import DND_FILES, TkinterDnD
    DND_SUPPORTED = True
except ImportError:
    DND_SUPPORTED = False
    print("未安装 tkinterdnd2，不支持文件拖入。请运行: pip install tkinterdnd2")

# 如果支持拖拽，使用 TkinterDnD.Tk()，否则降级使用普通 tk.Tk()
BaseTk = TkinterDnD.Tk if DND_SUPPORTED else tk.Tk

# 页面四周最小留白（画布像素）
MARGIN = 20
# 缩放范围与每档滚轮的缩放倍率
MIN_ZOOM = 0.15
MAX_ZOOM = 8.0
ZOOM_STEP = 1.12

# 坐标体系说明
# ------------------------------------------------------------------
# 框选坐标一律以「归一化页面坐标 0~1」存储，与像素 / 缩放 / 窗口尺寸解耦。
# 视图平移由 self.pan_x / self.pan_y 自己维护（页面左上角在画布中的位置），
# 不使用 Canvas 的 scrollregion 滚动机制 —— 因为 Tk 在内容小于视口时会把
# 滚动量强制归零，导致「页面从比窗口小变成比窗口大」的瞬间产生跳变，
# 缩放锚点就会漂移。自己维护 pan 后，坐标换算是纯线性运算，无跳变。
# ------------------------------------------------------------------


class PDFCropperApp:
    def __init__(self, root):
        self.root = root
        self.root.title("PDF 试卷可视化裁剪大师 V2.1")
        self.root.geometry("1100x800")

        # 核心变量
        self.pdf_path = None
        self.doc = None
        self.current_page = 0
        self.tk_img = None
        self.img_id = None
        self.scale = 1.0          # 画布像素 / PDF 点
        self.img_w = 0
        self.img_h = 0
        self.base_w = 0           # zoom=100%（适应窗口）时的尺寸
        self.base_h = 0
        self.zoom = 1.0           # 当前缩放倍率

        # 视图平移量：页面左上角在画布坐标系中的位置
        self.pan_x = 0.0
        self.pan_y = 0.0
        self._last_canvas_size = (0, 0)

        self._render_job = None   # 滚轮连续触发时的渲染节流句柄

        # 框选交互变量：每个框为 [nx0, ny0, nx1, ny1]，归一化页面坐标
        self.boxes = []
        self.default_w = None
        self.default_h = None

        self.active_box = None          # 正在被拖拽的框
        self.active_handle = None       # 正在被拖拽的部位(边角)
        self.selected_box_index = None  # 当前被选中高亮的框

        self.start_x = 0
        self.start_y = 0

        # 中键平移状态
        self._pan_anchor = None

        self.setup_ui()
        self.bind_events()

        # 注册拖放功能
        if DND_SUPPORTED:
            self.root.drop_target_register(DND_FILES)
            self.root.dnd_bind('<<Drop>>', self.on_drop)

    def setup_ui(self):
        # 顶部工具栏 1 (文件与导航)
        toolbar1 = tk.Frame(self.root, bg="#f0f0f0", bd=1, relief="raised")
        toolbar1.pack(side="top", fill="x", pady=2)

        tk.Button(toolbar1, text="📂 打开PDF", command=self.load_pdf,
                  font=("微软雅黑", 10, "bold")).pack(side="left", padx=5)

        # 翻页控制区
        nav_frame = tk.Frame(toolbar1, bg="#f0f0f0")
        nav_frame.pack(side="left", padx=20)
        tk.Button(nav_frame, text="◀ 上一页", command=self.prev_page).pack(side="left")
        self.page_var = tk.StringVar(value="第 0 / 0 页")
        tk.Label(nav_frame, textvariable=self.page_var, bg="#f0f0f0", width=12).pack(side="left", padx=5)
        tk.Button(nav_frame, text="下一页 ▶", command=self.next_page).pack(side="left")

        # 缩放控制区（放第一排右侧，空间更充裕）
        zoom_frame = tk.Frame(toolbar1, bg="#f0f0f0")
        zoom_frame.pack(side="right", padx=10)

        tk.Button(zoom_frame, text="−", width=3, font=("微软雅黑", 11, "bold"),
                  command=lambda: self.zoom_step(1 / ZOOM_STEP)).pack(side="left")
        self.zoom_var = tk.StringVar(value="缩放 100%")
        tk.Label(zoom_frame, textvariable=self.zoom_var, bg="#f0f0f0", width=9,
                 font=("微软雅黑", 9)).pack(side="left", padx=3)
        tk.Button(zoom_frame, text="＋", width=3, font=("微软雅黑", 11, "bold"),
                  command=lambda: self.zoom_step(ZOOM_STEP)).pack(side="left")
        tk.Button(zoom_frame, text="🔄 默认视图", command=self.reset_view,
                  font=("微软雅黑", 9, "bold"), bg="#2196F3", fg="white",
                  activebackground="#1976D2", activeforeground="white").pack(side="left", padx=(10, 0))

        tk.Button(toolbar1, text="💾 导出多页PDF", command=self.export_pdf, bg="#4CAF50", fg="white",
                  font=("微软雅黑", 10, "bold")).pack(side="right", padx=10)

        # 顶部工具栏 2 (快捷操作)
        toolbar2 = tk.Frame(self.root, bg="#e0e0e0", bd=1, relief="raised")
        toolbar2.pack(side="top", fill="x")

        tk.Label(toolbar2, text="自动排版:", bg="#e0e0e0").pack(side="left", padx=5)
        tk.Button(toolbar2, text="1 × 2", command=lambda: self.auto_split(2)).pack(side="left", padx=2)
        tk.Button(toolbar2, text="1 × 3", command=lambda: self.auto_split(3)).pack(side="left", padx=2)
        tk.Button(toolbar2, text="1 × 4", command=lambda: self.auto_split(4)).pack(side="left", padx=2)
        tk.Button(toolbar2, text="🎯 仅裁切边框", command=self.crop_margins).pack(side="left", padx=15)

        tk.Button(toolbar2, text="🗑️ 删除选中框 (Del)", command=self.delete_selected_box).pack(side="left", padx=5)
        tk.Button(toolbar2, text="🧹 清空全部", command=self.clear_boxes, fg="red").pack(side="right", padx=5)

        # 提示信息
        tips = ("提示：滚轮缩放 · 按住鼠标中键拖动平移 · Shift+滚轮上下滚动 · "
                "点击画框，选中后呈蓝色高亮，按 Delete 键可删除单个框体。")
        self.info_var = tk.StringVar(value=tips)
        tk.Label(self.root, textvariable=self.info_var, fg="#666666", anchor="w").pack(
            side="bottom", fill="x", padx=10, pady=2)

        # 画布区域（带双向滚动条）
        canvas_frame = tk.Frame(self.root, bg="#d3d3d3")
        canvas_frame.pack(side="left", fill="both", expand=True)

        self.canvas = tk.Canvas(canvas_frame, bg="#d3d3d3", cursor="crosshair",
                                highlightthickness=0, bd=0)
        self.vbar = tk.Scrollbar(canvas_frame, orient="vertical",
                                 command=lambda *a: self._on_scrollbar('y', *a))
        self.hbar = tk.Scrollbar(canvas_frame, orient="horizontal",
                                 command=lambda *a: self._on_scrollbar('x', *a))

        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.vbar.grid(row=0, column=1, sticky="ns")
        self.hbar.grid(row=1, column=0, sticky="ew")
        canvas_frame.rowconfigure(0, weight=1)
        canvas_frame.columnconfigure(0, weight=1)

    # ================= 坐标换算 =================
    def box_to_canvas(self, box):
        """归一化页面坐标 -> 画布坐标"""
        return (self.pan_x + box[0] * self.img_w, self.pan_y + box[1] * self.img_h,
                self.pan_x + box[2] * self.img_w, self.pan_y + box[3] * self.img_h)

    def canvas_to_norm(self, cx, cy):
        """画布坐标 -> 归一化页面坐标"""
        nx = (cx - self.pan_x) / max(1, self.img_w)
        ny = (cy - self.pan_y) / max(1, self.img_h)
        return nx, ny

    # ================= 平移与滚动条 =================
    def _pan_limits(self):
        """返回 (x_min, x_max, y_min, y_max)，即 pan 的合法范围。
        pan 表示页面左上角在画布中的位置。范围只要求页面至少露出 KEEP 像素，
        不做「贴边 / 居中」的硬约束 —— 因为放大时若要把光标下的内容锁在原地，
        页面有时必须向左上偏移并留出空白（Chrome 等阅读器同样如此）。
        若强行限制在视口内，锚点就会在边缘处被拽走，产生漂移。"""
        vw = self.canvas.winfo_width() or 1
        vh = self.canvas.winfo_height() or 1
        keep = 40.0     # 页面至少露出的像素，避免被拖到完全看不见

        return (keep - self.img_w, vw - keep,
                keep - self.img_h, vh - keep)

    def _clamp_pan(self, x, y):
        x_lo, x_hi, y_lo, y_hi = self._pan_limits()
        return max(x_lo, min(x, x_hi)), max(y_lo, min(y, y_hi))

    def _apply_pan(self, x, y, redraw=True):
        """设置平移量并只移动已有图元（不重新栅格化，保证拖动流畅）。"""
        self.pan_x, self.pan_y = self._clamp_pan(x, y)

        if self.img_id is not None:
            try:
                self.canvas.coords(self.img_id, self.pan_x, self.pan_y)
            except tk.TclError:
                self.img_id = None

        if redraw:
            self.redraw_boxes()
        self._sync_scrollbars()

    def _scroll_range(self):
        """滚动条实际使用的范围：页面比视口大时可滚，否则固定（滑块满格）。"""
        vw = self.canvas.winfo_width() or 1
        vh = self.canvas.winfo_height() or 1

        if self.img_w + MARGIN * 2 > vw:
            x_lo, x_hi = vw - self.img_w - MARGIN, float(MARGIN)
        else:
            c = (vw - self.img_w) / 2.0
            x_lo = x_hi = c

        if self.img_h + MARGIN * 2 > vh:
            y_lo, y_hi = vh - self.img_h - MARGIN, float(MARGIN)
        else:
            c = (vh - self.img_h) / 2.0
            y_lo = y_hi = c

        return x_lo, x_hi, y_lo, y_hi

    def _sync_scrollbars(self):
        """滚动条滑块位置 = 当前视口在「可滚动区间」中的相对位置。"""
        vw = self.canvas.winfo_width() or 1
        vh = self.canvas.winfo_height() or 1
        x_lo, x_hi, y_lo, y_hi = self._scroll_range()

        span_x = x_hi - x_lo
        if span_x <= 0.5:
            self.hbar.set(0, 1)      # 无需滚动
        else:
            content_w = self.img_w + span_x
            first = (x_hi - self.pan_x) / content_w
            self.hbar.set(first, first + vw / content_w)

        span_y = y_hi - y_lo
        if span_y <= 0.5:
            self.vbar.set(0, 1)
        else:
            content_h = self.img_h + span_y
            first = (y_hi - self.pan_y) / content_h
            self.vbar.set(first, first + vh / content_h)

    def _on_scrollbar(self, axis, *args):
        if not args:
            return
        x_lo, x_hi, y_lo, y_hi = self._scroll_range()
        lo, hi = (x_lo, x_hi) if axis == 'x' else (y_lo, y_hi)
        cur = self.pan_x if axis == 'x' else self.pan_y

        span = hi - lo
        if span <= 0.5:
            return          # 没有可滚动空间

        op = args[0]
        if op == "moveto":
            frac = max(0.0, min(1.0, float(args[1])))
            new = hi - frac * span
        elif op == "scroll":
            amount = float(args[1])
            unit = args[2] if len(args) > 2 else "units"
            step = 40.0 if unit == "units" else span * 0.9
            # Tk 约定：正数 = 向右/向下滚动，即页面往左/上走，pan 减小
            new = cur - amount * step
        else:
            return

        new = max(lo, min(new, hi))
        if abs(new - cur) < 0.01:
            return
        if axis == 'x':
            self._apply_pan(new, self.pan_y)
        else:
            self._apply_pan(self.pan_x, new)

    # ================= 文件处理与渲染 =================
    def on_drop(self, event):
        filepath = event.data
        # 处理 Windows 拖拽路径带大括号的问题
        if filepath.startswith('{') and filepath.endswith('}'):
            filepath = filepath[1:-1]
        if filepath.lower().endswith(".pdf"):
            self.load_pdf(filepath)

    def load_pdf(self, path=None):
        if not path:
            path = filedialog.askopenfilename(filetypes=[("PDF Files", "*.pdf")])
        if not path: return

        self.pdf_path = path
        self.doc = fitz.open(self.pdf_path)
        self.current_page = 0
        self.boxes.clear()
        self.selected_box_index = None
        self.default_w = None
        self.default_h = None

        # 换文件后重新按当前窗口大小计算基准尺寸，回到 100% 并居中
        self.zoom = 1.0
        self.img_w = 0
        self.base_w = 0
        self.base_h = 0
        self.render_page(recenter=True)

    def prev_page(self):
        if self.doc and self.current_page > 0:
            self.current_page -= 1
            self.render_page()

    def next_page(self):
        if self.doc and self.current_page < len(self.doc) - 1:
            self.current_page += 1
            self.render_page()

    def _compute_base_size(self, page):
        """按当前画布大小算出 zoom=100%（整页适应窗口）的显示尺寸。"""
        cw = self.canvas.winfo_width()
        ch = self.canvas.winfo_height()
        if cw < 50 or ch < 50:      # 界面还没布局完，给个兜底值
            cw, ch = 800, 700

        ref_w = page.rect.width * 2.0
        ref_h = page.rect.height * 2.0
        scale_w = cw / ref_w if ref_w > cw else 1.0
        scale_h = ch / ref_h if ref_h > ch else 1.0
        display_scale = min(scale_w, scale_h) * 0.95

        self.base_w = max(1, int(ref_w * display_scale))
        self.base_h = max(1, int(ref_h * display_scale))

    def _apply_size(self, page):
        self.img_w = max(1, int(round(self.base_w * self.zoom)))
        self.img_h = max(1, int(round(self.base_h * self.zoom)))
        self.scale = self.img_w / page.rect.width   # 画布像素 / PDF 点

    def _update_zoom_label(self):
        self.zoom_var.set(f"缩放 {int(round(self.zoom * 100))}%")

    def render_page(self, recenter=False):
        if not self.doc: return
        page = self.doc[self.current_page]
        self.page_var.set(f"第 {self.current_page + 1} / {len(self.doc)} 页")

        if self.base_w == 0:
            self._compute_base_size(page)
        self._apply_size(page)

        if recenter:
            vw = self.canvas.winfo_width() or 1
            vh = self.canvas.winfo_height() or 1
            self.pan_x = (vw - self.img_w) / 2.0
            self.pan_y = (vh - self.img_h) / 2.0
        self.pan_x, self.pan_y = self._clamp_pan(self.pan_x, self.pan_y)

        # 渲染倍率跟随实际显示像素，放大后依然清晰；同时给内存留上限
        render_zoom = min(max(2.0, self.scale), 6.0)
        if page.rect.width * render_zoom > 5000:
            render_zoom = 5000 / page.rect.width

        mat = fitz.Matrix(render_zoom, render_zoom)
        pix = page.get_pixmap(matrix=mat)
        img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
        img = img.resize((self.img_w, self.img_h), Image.Resampling.LANCZOS)
        self.tk_img = ImageTk.PhotoImage(img)

        # 每次替换背景图，位置跟随 pan
        self.canvas.delete("bg_image")
        self.img_id = self.canvas.create_image(self.pan_x, self.pan_y, anchor="nw",
                                               image=self.tk_img, tags="bg_image")
        self.canvas.tag_lower("bg_image")  # 确保图片在最底层

        self.redraw_boxes()
        self._update_zoom_label()
        self._sync_scrollbars()

    # ================= 缩放与视图 =================
    def zoom_step(self, factor, anchor=None):
        """按倍率缩放。anchor 为鼠标位置(控件坐标)，用于以鼠标为中心缩放。"""
        if not self.doc or self.base_w == 0:
            return
        self.set_zoom(self.zoom * factor, anchor)

    def set_zoom(self, new_zoom, anchor=None):
        if not self.doc or self.base_w == 0:
            return

        new_zoom = max(MIN_ZOOM, min(MAX_ZOOM, new_zoom))
        if abs(new_zoom - self.zoom) < 1e-9:
            return

        # 记录鼠标下那一点对应的归一化页面坐标
        norm_at_cursor = None
        if anchor is not None:
            cx = self.canvas.canvasx(anchor[0])
            cy = self.canvas.canvasy(anchor[1])
            norm_at_cursor = self.canvas_to_norm(cx, cy)

        self.zoom = new_zoom
        page = self.doc[self.current_page]
        self._apply_size(page)

        # 反解出新的平移量，使鼠标下的页面位置保持不动
        if norm_at_cursor is not None:
            nx, ny = norm_at_cursor
            target_x = self.canvas.canvasx(anchor[0]) - nx * self.img_w
            target_y = self.canvas.canvasy(anchor[1]) - ny * self.img_h
            self.pan_x, self.pan_y = target_x, target_y
            self.pan_x, self.pan_y = self._clamp_pan(self.pan_x, self.pan_y)

        # 先按新尺寸移动/缩放已有图元，再异步重新栅格化，保证手感流畅
        self._update_zoom_label()
        self._apply_pan(self.pan_x, self.pan_y, redraw=True)
        self._schedule_render()

    def _schedule_render(self, delay=70):
        """滚轮会连续触发，做个节流避免卡顿。"""
        if self._render_job is not None:
            try:
                self.root.after_cancel(self._render_job)
            except Exception:
                pass
        self._render_job = self.root.after(delay, self._do_scheduled_render)

    def _do_scheduled_render(self):
        self._render_job = None
        self.render_page()

    def reset_view(self):
        """默认视图：回到 100%（整页适应窗口），框选内容保持原位置。"""
        if not self.doc:
            return
        self.zoom = 1.0
        self.base_w = 0
        self.base_h = 0
        self.render_page(recenter=True)   # 按当前窗口重算基准尺寸并居中

    def on_mousewheel(self, event):
        if not self.doc:
            return "break"

        # Windows/macOS 用 event.delta；Linux 用 event.num（4=上滚 5=下滚）
        delta = getattr(event, "delta", 0) or 0
        num = getattr(event, "num", 0) or 0

        if delta:
            steps = delta / 120.0
        elif num in (4, 5):
            steps = 1.0 if num == 4 else -1.0
        else:
            return "break"     # 没有有效滚动信息，直接忽略

        if abs(steps) < 1e-9:
            return "break"

        # Shift + 滚轮 = 上下平移，方便放大后浏览
        if event.state & 0x0001:
            self._apply_pan(self.pan_x, self.pan_y - steps * 60)
            return "break"

        factor = ZOOM_STEP ** steps
        self.set_zoom(self.zoom * factor, anchor=(event.x, event.y))
        return "break"

    # ================= 鼠标交互与画框 =================
    def bind_events(self):
        self.canvas.bind("<ButtonPress-1>", self.on_press)
        self.canvas.bind("<B1-Motion>", self.on_drag)
        self.canvas.bind("<ButtonRelease-1>", self.on_release)
        self.canvas.bind("<Motion>", self.on_hover)

        # 滚轮缩放
        self.canvas.bind("<MouseWheel>", self.on_mousewheel)          # Windows / macOS
        self.canvas.bind("<Button-4>", self.on_mousewheel)            # Linux 上滚
        self.canvas.bind("<Button-5>", self.on_mousewheel)            # Linux 下滚

        # 中键拖动平移
        self.canvas.bind("<ButtonPress-2>", self._pan_start)
        self.canvas.bind("<B2-Motion>", self._pan_move)
        self.canvas.bind("<ButtonRelease-2>", lambda e: setattr(self, "_pan_anchor", None))

        # 键盘删除键
        self.root.bind("<Delete>", self.delete_selected_box)
        self.root.bind("<BackSpace>", self.delete_selected_box)

        # 快捷键：Ctrl +/- 缩放，Ctrl+0 回到默认视图
        self.root.bind("<Control-equal>", lambda e: self.zoom_step(ZOOM_STEP))
        self.root.bind("<Control-plus>", lambda e: self.zoom_step(ZOOM_STEP))
        self.root.bind("<Control-KP_Add>", lambda e: self.zoom_step(ZOOM_STEP))
        self.root.bind("<Control-minus>", lambda e: self.zoom_step(1 / ZOOM_STEP))
        self.root.bind("<Control-KP_Subtract>", lambda e: self.zoom_step(1 / ZOOM_STEP))
        self.root.bind("<Control-Key-0>", lambda e: self.reset_view())

        # 窗口尺寸变化时重新居中 / 修正滚动条
        self.canvas.bind("<Configure>", self._on_canvas_resize)

    def _on_canvas_resize(self, event):
        size = (event.width, event.height)
        if size == self._last_canvas_size:
            return
        self._last_canvas_size = size
        if not self.doc:
            return
        # 已经加载过文档：保持当前缩放，按新尺寸重新居中基准并修正 pan
        self.base_w = 0
        self.base_h = 0
        self.render_page(recenter=(self._render_job is None))

    def _pan_start(self, event):
        self._pan_anchor = (event.x, event.y)

    def _pan_move(self, event):
        if self._pan_anchor is None:
            return
        dx = event.x - self._pan_anchor[0]
        dy = event.y - self._pan_anchor[1]
        self._pan_anchor = (event.x, event.y)
        self._apply_pan(self.pan_x + dx, self.pan_y + dy)

    def get_handle(self, cx, cy):
        """命中检测。cx/cy 为画布坐标。"""
        t = 8  # 边缘检测容差（画布像素）
        for i in range(len(self.boxes) - 1, -1, -1):
            x1, y1, x2, y2 = self.box_to_canvas(self.boxes[i])
            if abs(cx-x1) < t and abs(cy-y1) < t: return i, 'nw'
            if abs(cx-x2) < t and abs(cy-y2) < t: return i, 'se'
            if abs(cx-x1) < t and abs(cy-y2) < t: return i, 'sw'
            if abs(cx-x2) < t and abs(cy-y1) < t: return i, 'ne'
            if abs(cx-x1) < t and y1 < cy < y2: return i, 'w'
            if abs(cx-x2) < t and y1 < cy < y2: return i, 'e'
            if abs(cy-y1) < t and x1 < cx < x2: return i, 'n'
            if abs(cy-y2) < t and x1 < cx < x2: return i, 's'
            if x1 < cx < x2 and y1 < cy < y2: return i, 'move'
        return None, None

    def on_hover(self, event):
        if not self.tk_img: return
        cx, cy = self.canvas.canvasx(event.x), self.canvas.canvasy(event.y)
        idx, handle = self.get_handle(cx, cy)
        if handle in ['nw', 'se']: self.canvas.config(cursor="size_nw_se")
        elif handle in ['ne', 'sw']: self.canvas.config(cursor="size_ne_sw")
        elif handle in ['n', 's']: self.canvas.config(cursor="size_ns")
        elif handle in ['e', 'w']: self.canvas.config(cursor="size_we")
        elif handle == 'move': self.canvas.config(cursor="fleur")
        else: self.canvas.config(cursor="crosshair")

    def on_press(self, event):
        if not self.tk_img:
            self.load_pdf()
            return

        cx, cy = self.canvas.canvasx(event.x), self.canvas.canvasy(event.y)
        self.start_x, self.start_y = cx, cy
        self.active_box, self.active_handle = self.get_handle(cx, cy)

        if self.active_box is not None:
            # 点中现有框，设为选中高亮
            self.selected_box_index = self.active_box
        else:
            # 点在空白处，新建框
            self.selected_box_index = None
            nx, ny = self.canvas_to_norm(cx, cy)
            nx = max(0.0, min(1.0, nx))
            ny = max(0.0, min(1.0, ny))
            self.boxes.append([nx, ny, nx, ny])
            self.active_box = len(self.boxes) - 1
            self.active_handle = 'se'

        self.redraw_boxes()

    def on_drag(self, event):
        if self.active_box is None: return
        cx, cy = self.canvas.canvasx(event.x), self.canvas.canvasy(event.y)
        nx, ny = self.canvas_to_norm(cx, cy)
        nx = max(0.0, min(1.0, nx))
        ny = max(0.0, min(1.0, ny))
        sx, sy = self.canvas_to_norm(self.start_x, self.start_y)
        x1, y1, x2, y2 = self.boxes[self.active_box]

        if self.active_handle == 'move':
            dx, dy = nx - sx, ny - sy
            self.boxes[self.active_box] = [x1+dx, y1+dy, x2+dx, y2+dy]
            self.start_x, self.start_y = cx, cy
        else:
            if 'n' in self.active_handle: y1 = ny
            if 's' in self.active_handle: y2 = ny
            if 'w' in self.active_handle: x1 = nx
            if 'e' in self.active_handle: x2 = nx
            self.boxes[self.active_box] = [x1, y1, x2, y2]

        self.redraw_boxes()

    def on_release(self, event):
        if self.active_box is not None:
            x1, y1, x2, y2 = self.boxes[self.active_box]
            # 规格化到左上-右下，并裁剪到页面范围内
            x1, x2 = max(0.0, min(x1, x2)), min(1.0, max(x1, x2))
            y1, y2 = max(0.0, min(y1, y2)), min(1.0, max(y1, y2))

            # 换算成屏幕像素判断是不是「只点了一下」
            w = (x2 - x1) * self.img_w
            h = (y2 - y1) * self.img_h

            if w < 5 and h < 5:
                if self.default_w and self.default_h:
                    sx, sy = self.canvas_to_norm(self.start_x, self.start_y)
                    sx = max(0.0, min(1.0, sx))
                    sy = max(0.0, min(1.0, sy))
                    ex = min(1.0, sx + self.default_w)
                    ey = min(1.0, sy + self.default_h)
                    self.boxes[self.active_box] = [sx, sy, ex, ey]
                    self.selected_box_index = self.active_box
                else:
                    self.boxes.pop()
                    self.selected_box_index = None
            else:
                self.boxes[self.active_box] = [x1, y1, x2, y2]
                self.default_w, self.default_h = x2 - x1, y2 - y1
                self.selected_box_index = self.active_box

        self.active_box = None
        self.redraw_boxes()

    def redraw_boxes(self):
        self.canvas.delete("box")
        for i, box in enumerate(self.boxes):
            x1, y1, x2, y2 = self.box_to_canvas(box)
            is_selected = (i == self.selected_box_index)

            # 选中为实线粗蓝框，未选中为虚线橙框
            outline_color = "#2196F3" if is_selected else "#FF5722"
            line_width = 3 if is_selected else 2
            dash_pattern = () if is_selected else (5, 5)

            self.canvas.create_rectangle(x1, y1, x2, y2, outline=outline_color,
                                         width=line_width, dash=dash_pattern, tags="box")

            # 选中时绘制四角拉伸锚点
            if is_selected:
                r = 4
                for px, py in [(x1, y1), (x2, y1), (x1, y2), (x2, y2)]:
                    self.canvas.create_rectangle(px-r, py-r, px+r, py+r, fill="white",
                                                 outline=outline_color, tags="box")

            # 绘制序号
            self.canvas.create_oval(x1-15, y1-15, x1+15, y1+15, fill=outline_color,
                                    outline="white", tags="box")
            self.canvas.create_text(x1, y1, text=str(i+1), fill="white",
                                    font=("Arial", 11, "bold"), tags="box")

    def delete_selected_box(self, event=None):
        if self.selected_box_index is not None and 0 <= self.selected_box_index < len(self.boxes):
            self.boxes.pop(self.selected_box_index)
            self.selected_box_index = None
            self.redraw_boxes()

    def clear_boxes(self):
        self.boxes.clear()
        self.selected_box_index = None
        self.redraw_boxes()

    # ================= 快捷操作与导出 =================
    def auto_split(self, n):
        if not self.tk_img: return
        self.boxes.clear()
        self.selected_box_index = None
        step = 1.0 / n
        for i in range(n):
            self.boxes.append([i * step, 0.0, (i + 1) * step, 1.0])
        self.redraw_boxes()

    def crop_margins(self):
        if not self.doc: return
        page = self.doc[self.current_page]

        # 用文字块的并集包围盒求内容区域
        # （旧写法 page.get_text("bbox") 在新版 PyMuPDF 会抛 AssertionError）
        blocks = [b for b in page.get_text("blocks") if b[4].strip()]
        if not blocks:
            messagebox.showinfo("提示", "这一页没有可识别的文字，无法自动裁切边框。\n请手动框选。")
            return

        pw, ph = page.rect.width, page.rect.height
        pad = 10.0  # PDF 点单位的留白

        nx0 = max(0.0, (min(b[0] for b in blocks) - pad) / pw)
        ny0 = max(0.0, (min(b[1] for b in blocks) - pad) / ph)
        nx1 = min(1.0, (max(b[2] for b in blocks) + pad) / pw)
        ny1 = min(1.0, (max(b[3] for b in blocks) + pad) / ph)

        self.boxes = [[nx0, ny0, nx1, ny1]]
        self.selected_box_index = 0
        self.redraw_boxes()

    def export_pdf(self):
        if not self.doc or not self.boxes:
            messagebox.showwarning("警告", "请先加载PDF并至少框选一个区域！")
            return

        out_path = filedialog.asksaveasfilename(
            title="保存拆分后的PDF",
            initialfile="拆分完成.pdf",
            defaultextension=".pdf",
            filetypes=[("PDF Files", "*.pdf")]
        )
        if not out_path: return

        try:
            out_pdf = fitz.open()

            for page_num in range(len(self.doc)):
                src = self.doc[page_num]
                pw, ph = src.rect.width, src.rect.height

                for box in self.boxes:
                    # 归一化坐标 -> 该页实际 PDF 坐标
                    x0 = max(0.0, box[0]) * pw
                    y0 = max(0.0, box[1]) * ph
                    x1 = min(1.0, box[2]) * pw
                    y1 = min(1.0, box[3]) * ph
                    if x1 - x0 < 1 or y1 - y0 < 1:
                        continue

                    out_pdf.insert_pdf(self.doc, from_page=page_num, to_page=page_num)
                    new_page = out_pdf[-1]
                    new_page.set_cropbox(fitz.Rect(x0, y0, x1, y1))

            if len(out_pdf) == 0:
                messagebox.showwarning("警告", "框选区域无效，请重新框选后再导出。")
                return

            out_pdf.save(out_path)
            messagebox.showinfo("成功", f"🎉 导出成功！\n共生成 {len(out_pdf)} 页。\n已保存至：{out_path}")

        except Exception as e:
            messagebox.showerror("错误", f"导出失败:\n{str(e)}")


if __name__ == "__main__":
    root = BaseTk()
    app = PDFCropperApp(root)
    root.mainloop()
