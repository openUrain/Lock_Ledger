"""沿用原生 WinForms 菜单的键盘、定位和退出行为，自绘与应用下拉菜单一致的外观。"""


def create(host):
    from System.Drawing import ColorTranslator, Font, FontStyle, GraphicsUnit, Pen, Rectangle, Region, Size, SolidBrush
    from System.Drawing.Drawing2D import GraphicsPath, SmoothingMode
    from System.Windows.Forms import ContextMenuStrip, Padding, TextFormatFlags, TextRenderer, ToolStripProfessionalRenderer

    def color(value):
        return ColorTranslator.FromHtml(value)

    def px(value):
        return round(value * host.form.DeviceDpi / 96)

    def rounded(width, height, radius):
        diameter = min(width, height, 2 * radius)
        path = GraphicsPath()
        path.AddArc(0, 0, diameter, diameter, 180, 90)
        path.AddArc(width - diameter, 0, diameter, diameter, 270, 90)
        path.AddArc(width - diameter, height - diameter, diameter, diameter, 0, 90)
        path.AddArc(0, height - diameter, diameter, diameter, 90, 90)
        path.CloseFigure()
        return path

    def background(_, e):
        e.Graphics.Clear(e.ToolStrip.BackColor)

    def border(_, e):
        pen = Pen(color("#dce3eb" if host.light else "#2a3342"), 1.0)
        outline = rounded(e.ToolStrip.Width - 1, e.ToolStrip.Height - 1, px(10))
        try:
            e.Graphics.SmoothingMode = SmoothingMode.AntiAlias
            e.Graphics.DrawPath(pen, outline)
        finally:
            pen.Dispose()
            outline.Dispose()

    def draw_item(_, e):
        item = e.Item
        bounds = Rectangle(0, 0, item.Width, item.Height)
        bg = SolidBrush(menu.BackColor)
        try:
            e.Graphics.FillRectangle(bg, bounds)
        finally:
            bg.Dispose()
        if item.Selected:
            shape = rounded(item.Width, item.Height, px(7))
            brush = SolidBrush(color("#dfe9f5" if host.light else "#334053"))
            try:
                e.Graphics.SmoothingMode = SmoothingMode.AntiAlias
                e.Graphics.FillPath(brush, shape)
            finally:
                shape.Dispose()
                brush.Dispose()
        area = Rectangle(px(12), 0, item.Width - 2 * px(12), item.Height)
        flags = (TextFormatFlags.Left | TextFormatFlags.VerticalCenter |
                 TextFormatFlags.SingleLine | TextFormatFlags.NoPadding)
        TextRenderer.DrawText(e.Graphics, item.Text, item.Font, area, menu.ForeColor, flags)

    menu = ContextMenuStrip()
    menu.ShowImageMargin = menu.ShowCheckMargin = False
    menu.AutoSize = False
    renderer = ToolStripProfessionalRenderer()
    renderer.RoundedEdges = False
    renderer.RenderToolStripBackground += background
    renderer.RenderToolStripBorder += border
    renderer.RenderItemText += draw_item
    menu.Renderer = renderer
    last_family = None
    inset = px(7)
    width, height = px(146), px(36)
    menu.Size = Size(width + 2 * inset, 2 * (height + inset))
    for name, action in (("打开账本", host.restore_window), ("退出", host.exit_app)):
        item = menu.Items.Add(name)
        item.Click += action
        item.AutoSize = False
        top = max(0, inset - menu.Padding.Top) if menu.Items.Count == 1 else 0
        item.Margin = Padding(inset, top, inset, 0)
        item.Size = Size(width, height)

    def prepare(*_):
        nonlocal last_family
        prefs = host.appearance
        family = (prefs.get("separate") and prefs.get("chinese")) or prefs.get("unified") or "Microsoft YaHei UI"
        if family != last_family:
            previous = menu.Font
            menu.Font = Font(family, float(px(13)), FontStyle.Regular, GraphicsUnit.Pixel)
            if last_family is not None:
                previous.Dispose()
            last_family = family
        menu.BackColor = color("#eef1f6" if host.light else "#202734")
        menu.ForeColor = color("#1b2530" if host.light else "#e7ecf3")
        path = rounded(menu.Width, menu.Height, px(10))
        try:
            menu.Region = Region(path)
        finally:
            path.Dispose()

    menu.Opening += prepare
    return menu
