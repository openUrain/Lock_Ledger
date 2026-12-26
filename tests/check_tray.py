"""用 WinForms 自己的事件分发验证真实托盘控件，不移动用户鼠标。"""
import os,sys,uuid,traceback
from pathlib import Path
root=Path(__file__).resolve().parent.parent
data=root/'evidence'/('tray-'+uuid.uuid4().hex[:8])
data.mkdir(parents=True)
os.environ.update(APPDATA=str(data),LOCKLEDGER_TEST_PORT='random')
sys.path.insert(0,str(root))
import desktop,db
from window_host import WindowHost
assert Path(db.DB_PATH).is_relative_to(data)
original=WindowHost.attach
done=[]
def attach(self,window):
    try:
        original(self,window)
    except BaseException:
        traceback.print_exc()
        os._exit(4)
    from System.Drawing import Bitmap, Rectangle, Point
    from System.Drawing.Imaging import ImageFormat
    from System.Windows.Forms import Application
    def failed(sender, args):
        print(str(args.Exception)[:560],flush=True)
        os._exit(5)
    Application.ThreadException += failed
    import System
    from System.Reflection import BindingFlags
    from System.Windows.Forms import Timer
    timer=self.test_timer=Timer()
    timer.Interval=1200
    def tick(*_):
        timer.Stop()
        try:
            assert self.tray.Visible and self.form.Visible
            assert self.tray.Text=='Lock账本'
            assert self.menu.Items.Count==2
            assert self.menu.Items[0].Text=='打开账本' and self.menu.Items[1].Text=='退出'
            for theme in (True,False):
                self.preferences(True,theme)
                menu=self.menu
                menu.Show(Point(self.form.Left+75,self.form.Top+100))
                Application.DoEvents()
                assert menu.Visible
                menu.Items[0 if theme else 1].Select()
                menu.Refresh()
                Application.DoEvents()
                print("state",menu.Padding,menu.Items[0].Margin,menu.Items[0].Selected, menu.Items[1].Selected,flush=True)
                frame=Bitmap(menu.Width,menu.Height)
                try:
                    menu.DrawToBitmap(frame,Rectangle(0,0,menu.Width,menu.Height))
                    frame.Save(str(data/('浅色托盘.png' if theme else '深色托盘.png')),ImageFormat.Png)
                    print(self.form.DeviceDpi,menu.Size,menu.Items[0].Bounds,menu.Items[1].Bounds, menu.BackColor,flush=True)
                    assert not menu.Region.IsVisible(0,0) and menu.Region.IsVisible(10,10)
                    assert menu.Items[0].Bounds.Left == menu.Width-menu.Items[0].Bounds.Right
                    assert menu.Items[0].Bounds.Top == menu.Height-menu.Items[1].Bounds.Bottom
                    assert menu.Items[0].Bounds.Top>=6
                    selected=menu.Items[0 if theme else 1].Bounds
                    plain=menu.Items[1 if theme else 0].Bounds
                    assert frame.GetPixel(selected.Right-15,selected.Top+15).Name[-6:]==('dfe9f5' if theme else '334053')
                    assert frame.GetPixel(plain.Right-15,plain.Top+15).Name[-6:]==('eef1f6' if theme else '202734')
                finally:
                    frame.Dispose()
                    menu.Close()
            self.preferences(True, True)
            self.form.Close()
            assert not self.exiting and not self.form.Visible and self.tray.Visible
            method=self.tray.GetType().GetMethod('OnDoubleClick',BindingFlags.Instance|BindingFlags.NonPublic)
            method.Invoke(self.tray,System.Array[System.Object]([System.EventArgs.Empty]))
            assert self.form.Visible and self.tray.Visible
            done.append('DoubleClick')
            self.form.Close()
            assert not self.form.Visible
            self.menu.Items[0].PerformClick()
            assert self.form.Visible
            done.append('Open')
            self.form.Close()
            assert not self.form.Visible
            self.menu.Items[1].PerformClick()
            assert self.exiting and self.tray is None
            done.append('Exit')
        except BaseException:
            traceback.print_exc()
            if not self.exiting: self.exit_app()
    timer.Tick += tick
    timer.Start()
WindowHost.attach=attach
print(data.name,flush=True)
desktop.main()
assert done==['DoubleClick','Open','Exit']
print("PASS",done)
