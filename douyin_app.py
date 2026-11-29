"""Local Windows UI; upstream downloader remains unmodified."""
import asyncio
import json
import os
from pathlib import Path
import queue
import re
import subprocess
import sys
import signal
import threading
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

ROOT = Path(__file__).resolve().parent
ENGINE = ROOT / 'work' / 'douyin-downloader'
DATA = ROOT / 'douyin-data'
PYTHON = ENGINE / '.venv' / 'Scripts' / 'python.exe' if sys.platform == 'win32' else Path(sys.executable)
TARGET = ''

def normalize_url(value):
    match = re.fullmatch(r'https://www\.douyin\.com/user/([A-Za-z0-9_-]+)(?:\?[^\s]*)?', value.strip())
    if not match:
        raise ValueError('请粘贴 https://www.douyin.com/user/ 开头的博主主页链接')
    return 'https://www.douyin.com/user/' + match.group(1)

def emit(**values):
    print('@UI@' + json.dumps(values, ensure_ascii=False), flush=True)

async def login():
    from playwright.async_api import async_playwright
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=False, channel='chrome')
        context = await browser.new_context(locale='zh-CN')
        page = await context.new_page()
        emit(status='请在浏览器扫码登录，登录成功后自动保存')
        try:
            await page.goto('https://www.douyin.com/', wait_until='domcontentloaded', timeout=60000)
        except Exception:
            emit(status='页面加载较慢，可以在浏览器刷新后继续登录')
        for _ in range(600):
            if page.is_closed():
                break
            cookies = {c['name']: c['value'] for c in await context.cookies() if c['domain'].lstrip('.').endswith('douyin.com')}
            if cookies.get('sessionid') or cookies.get('sid_guard'):
                (DATA / 'cookies.json').write_text(json.dumps(cookies), encoding='utf-8')
                emit(status='登录态已保存，可以开始下载', done=True)
                await browser.close()
                return
            await asyncio.sleep(1)
        await browser.close()
        raise RuntimeError('登录未完成，请重新点击扫码登录')

class Reporter:
    def __init__(self):
        self.stats = dict(success=0, failed=0, skipped=0)
    def update_step(self, step, detail=''):
        emit(status=step + ' · ' + detail)
    advance_step = update_step
    def set_item_total(self, total, detail=''):
        emit(total=total, status=detail or '正在下载作品')
    def advance_item(self, status, detail='', **kwargs):
        key = 'success' if status in ('ok', 'success', 'succeeded') else ('skipped' if status in ('skip', 'skipped') else 'failed')
        self.stats[key] += 1
        emit(**self.stats, status=detail, reason=kwargs.get('reason', ''))

async def download(settings):
    # Use the installed Chrome for upstream's optional browser fallback as well.
    from playwright.async_api import BrowserType
    original_launch = BrowserType.launch
    async def launch_installed(browser_type, **kwargs):
        if browser_type.name == 'chromium':
            kwargs.setdefault('channel', 'chrome')
        return await original_launch(browser_type, **kwargs)
    BrowserType.launch = launch_installed
    sys.path.insert(0, str(ENGINE))
    from config import ConfigLoader
    from auth import CookieManager
    from storage import Database
    from cli.main import download_url
    import cli.main as engine_cli
    from douyin_page_bridge import PageBridge
    cookies = json.loads((DATA / 'cookies.json').read_text(encoding='utf-8')) if (DATA / 'cookies.json').exists() else {}
    base_client = engine_cli.DouyinAPIClient
    class BrowserClient(base_client):
        async def __aenter__(self):
            await super().__aenter__()
            self.bridge_adapter = PageBridge(settings['url'], self.cookies)
            try:
                emit(status='正在打开已登录网页，建立下载通道')
                await self.bridge_adapter.start()
                self.page_bridge = self.bridge_adapter
            except BaseException:
                await super().__aexit__(None, None, None)
                raise
            return self
        async def __aexit__(self, *args):
            try:
                await self.bridge_adapter.close()
            finally:
                await super().__aexit__(*args)
    engine_cli.DouyinAPIClient = BrowserClient
    config = ConfigLoader()
    config.config.update(dict(path=settings['path'], mode=['post'], number={'post': settings['limit']},
        increase={'post': True}, download_pinned=True, cookies=cookies, thread=2,
        author_dir='nickname_uid', folderstyle=False, group_by_mode=False,
        database=True, video=True, music=False, cover=False,
        avatar=False, json=False, start_time=settings.get('start', ''), end_time=settings.get('end', ''),
        browser_fallback={'enabled': True, 'headless': False, 'max_scrolls': 1000, 'idle_rounds': 12, 'wait_timeout_seconds': 180}))
    manager = CookieManager(str(DATA / 'cookies.json'))
    manager.set_cookies(cookies)
    db = Database(str(DATA / 'downloads.db'))
    await db.initialize()
    try:
        result = await download_url(settings['url'], config, manager, db, Reporter())
        summary = dict(total=result.total, success=result.success, failed=result.failed, skipped=result.skipped) if result else {}
        incomplete = getattr(result, 'incomplete_reason', None)
        status = ('本次下载结束，作品列表完整性未独立核验' if result and result.total else '没有获取到作品，请查看日志中的接口或验证错误；已登录时无需反复登录')
        if incomplete:
            status = '作品列表未取全：' + incomplete
        if result and result.failed:
            status = '部分作品下载失败，可再次开始以补下失败作品'
        report = dict(**summary, status=status, incomplete_reason=incomplete)
        (DATA / 'last-result.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        emit(**summary, status=status, done=True)
    finally:
        await db.close()

class App:
    def __init__(self):
        if sys.platform == 'win32':
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('LaoZhuang.DouyinDownloader')
        self.root = tk.Tk()
        icon_path = ROOT / 'douyin-icon.ico'
        if sys.platform == 'win32' and icon_path.exists():
            self.root.iconbitmap(str(icon_path))
        elif (ROOT / 'douyin-logo.png').exists():
            self.logo_image = tk.PhotoImage(file=str(ROOT / 'douyin-logo.png'))
            self.root.iconphoto(True, self.logo_image)
        self.root.title('抖音批量下载')
        self.root.geometry('850x650')
        self.root.minsize(700, 540)
        self.process = None
        self.events = queue.Queue()
        self.total = 0
        self.stats = dict(success=0, failed=0, skipped=0)
        style = ttk.Style()
        style.theme_use('vista' if sys.platform == 'win32' else ('aqua' if 'aqua' in style.theme_names() else 'clam'))
        self.ui_font = 'PingFang SC' if sys.platform == 'darwin' else 'Microsoft YaHei UI'
        style.configure('.', font=(self.ui_font, 10))
        box = ttk.Frame(self.root, padding=24)
        box.pack(fill='both', expand=True)
        ttk.Label(box, text='保存一位博主的作品', font=(self.ui_font, 22, 'bold')).pack(anchor='w')
        ttk.Label(box, text='自动跳过已下载作品 · 包含置顶 · 支持失败后补下').pack(anchor='w', pady=(6, 20))
        try:
            saved = json.loads((DATA / 'settings.json').read_text(encoding='utf-8'))
        except (OSError, ValueError):
            saved = {}
        self.url = tk.StringVar(value=saved.get('url', TARGET))
        saved_path = saved.get('path', str(ROOT / 'output' / '抖音视频'))
        if sys.platform != 'win32' and re.match(r'^[A-Za-z]:[\\/]', saved_path):
            saved_path = str(ROOT / 'Videos')
        if not Path(saved_path).is_absolute():
            saved_path = str(ROOT / saved_path)
        self.path = tk.StringVar(value=saved_path)
        self.limit = tk.StringVar(value=str(saved.get('limit', 0)))
        self.start = tk.StringVar(value=saved.get('start', ''))
        self.end = tk.StringVar(value=saved.get('end', ''))
        for label, variable in [('博主主页链接', self.url), ('保存文件夹', self.path)]:
            ttk.Label(box, text=label).pack(anchor='w', pady=(8, 4))
            row = ttk.Frame(box)
            row.pack(fill='x')
            ttk.Entry(row, textvariable=variable).pack(side='left', fill='x', expand=True)
            if variable is self.path:
                ttk.Button(row, text='选择', command=self.choose).pack(side='right', padx=(8, 0))
        filters = ttk.Frame(box)
        filters.pack(fill='x', pady=14)
        for title, var, width in [('数量（0 为全部）', self.limit, 8), ('开始日期', self.start, 12), ('结束日期', self.end, 12)]:
            ttk.Label(filters, text=title).pack(side='left', padx=(0, 6))
            ttk.Entry(filters, textvariable=var, width=width).pack(side='left', padx=(0, 14))
        ttk.Label(box, text='日期可留空；填写格式 2026-11-25。私密、删除及无权访问的作品无法保证获取。').pack(anchor='w')
        buttons = ttk.Frame(box)
        buttons.pack(fill='x', pady=16)
        self.login_button = ttk.Button(buttons, text='扫码登录', command=lambda: self.spawn('login'))
        self.login_button.pack(side='left')
        self.run_button = ttk.Button(buttons, text='开始下载', command=self.start_download)
        self.run_button.pack(side='left', padx=8)
        ttk.Button(buttons, text='停止', command=self.stop).pack(side='left')
        ttk.Button(buttons, text='打开保存位置', command=self.open_folder).pack(side='right')
        self.status = tk.StringVar(value='就绪，建议先下载 1 条验证，然后将数量设为 0 下载全部')
        ttk.Label(box, textvariable=self.status, wraplength=760).pack(anchor='w')
        self.count = tk.StringVar(value='成功 0　跳过 0　失败 0')
        ttk.Label(box, textvariable=self.count).pack(anchor='w', pady=8)
        self.bar = ttk.Progressbar(box, maximum=100)
        self.bar.pack(fill='x')
        self.log = tk.Text(box, height=9, wrap='word', font=(self.ui_font, 9))
        self.log.pack(fill='both', expand=True, pady=(12, 0))
        self.root.protocol('WM_DELETE_WINDOW', self.close)
        self.root.after(200, self.poll)
    def choose(self):
        value = filedialog.askdirectory()
        if value:
            self.path.set(value)
    def open_folder(self):
        path = Path(self.path.get()).expanduser().resolve()
        path.mkdir(parents=True, exist_ok=True)
        if sys.platform == 'win32':
            os.startfile(str(path))
        else:
            subprocess.Popen(['open' if sys.platform == 'darwin' else 'xdg-open', str(path)])
    def start_download(self):
        try:
            from datetime import datetime
            url = normalize_url(self.url.get())
            limit = int(self.limit.get())
            if limit < 0:
                raise ValueError('数量不能小于 0')
            dates = [self.start.get().strip(), self.end.get().strip()]
            for value in dates:
                if value:
                    datetime.strptime(value, '%Y-%m-%d')
            if all(dates) and dates[0] > dates[1]:
                raise ValueError('开始日期不能晚于结束日期')
            settings = dict(url=url, path=str(Path(self.path.get()).expanduser().resolve()), limit=limit, start=dates[0], end=dates[1])
            (DATA / 'settings.json').write_text(json.dumps(settings, ensure_ascii=False), encoding='utf-8')
            self.spawn('download')
        except ValueError as exc:
            messagebox.showerror('请检查输入', str(exc))
    def spawn(self, mode):
        if self.process and self.process.poll() is None:
            return
        self.total = 0
        self.stats = dict(success=0, failed=0, skipped=0)
        self.status.set('正在启动…')
        self.run_button.configure(state='disabled')
        self.login_button.configure(state='disabled')
        options = {'creationflags': subprocess.CREATE_NO_WINDOW} if sys.platform == 'win32' else {'start_new_session': True}
        self.process = subprocess.Popen([str(PYTHON), '-u', str(Path(__file__).resolve()), '--worker', mode], cwd=DATA,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding='utf-8', errors='replace',
            env={**os.environ, 'PYTHONIOENCODING': 'utf-8'}, **options)
        process = self.process
        def reader():
            with (DATA / 'last-run.log').open('w', encoding='utf-8') as log:
                for line in process.stdout:
                    log.write(line)
                    log.flush()
                    self.events.put(line)
            self.events.put(dict(exit=process.wait()))
        threading.Thread(target=reader, daemon=True).start()
    def poll(self):
        while not self.events.empty():
            line = self.events.get_nowait()
            if isinstance(line, dict):
                self.run_button.configure(state='normal')
                self.login_button.configure(state='normal')
                if line['exit']:
                    self.status.set('任务未完成，请查看下方原因；可扫码登录后重试')
                continue
            if line.startswith('@UI@'):
                event = json.loads(line[4:])
                if 'status' in event:
                    self.status.set(event['status'])
                    self.log.insert('end', event['status'] + '\n')
                self.total = event.get('total', self.total)
                self.stats.update({k: event[k] for k in self.stats if k in event})
                self.count.set('成功 {success}　跳过 {skipped}　失败 {failed}'.format(**self.stats))
                self.bar['value'] = min(100, sum(self.stats.values()) / self.total * 100) if self.total else 0
            else:
                self.log.insert('end', line)
            self.log.see('end')
            if int(self.log.index('end-1c').split('.')[0]) > 600:
                self.log.delete('1.0', '100.0')
        self.root.after(200, self.poll)
    def stop(self):
        if self.process and self.process.poll() is None:
            if sys.platform == 'win32':
                subprocess.run(['taskkill', '/PID', str(self.process.pid), '/T', '/F'], creationflags=subprocess.CREATE_NO_WINDOW, capture_output=True)
            else:
                try:
                    os.killpg(self.process.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
            self.status.set('已停止；再次开始会跳过已完成作品')
    def close(self):
        self.stop()
        self.root.destroy()

if __name__ == '__main__':
    if sys.stdout:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    if sys.stderr:
        sys.stderr.reconfigure(encoding='utf-8', errors='replace')
    DATA.mkdir(exist_ok=True)
    if '--worker' in sys.argv:
        try:
            asyncio.run(login() if sys.argv[-1] == 'login' else download(json.loads((DATA / 'settings.json').read_text(encoding='utf-8'))))
        except Exception as exc:
            emit(status='任务中断：' + str(exc), done=True)
            sys.exit(1)
    else:
        App().root.mainloop()
