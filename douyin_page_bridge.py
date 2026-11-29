"""Browser-backed transport adapter for the upstream page_bridge interface."""
import asyncio
import json
from types import SimpleNamespace
from urllib.parse import urlparse, parse_qsl

class PageBridge:
    def __init__(self, target, cookies):
        self.target = target
        self.cookies = cookies
        self.runtime = None
        self.browser = None
        self.templates = {}
        self.post_pages = {}
        self.tasks = []

    async def start(self):
        from playwright.async_api import async_playwright
        self.runtime = await async_playwright().start()
        try:
            self.browser = await self.runtime.chromium.launch(channel='chrome', headless=False)
            self.context = await self.browser.new_context(locale='zh-CN', viewport={'width': 1440, 'height': 900})
            await self.context.add_cookies([{'name': k, 'value': str(v), 'url': 'https://www.douyin.com/'} for k, v in self.cookies.items() if v])
            self.page = await self.context.new_page()
            def observe(request):
                parsed = urlparse(request.url)
                if parsed.path.startswith('/aweme/v1/web/'):
                    self.templates[parsed.path] = dict(parse_qsl(parsed.query))
            self.page.on('request', observe)
            async def remember(response):
                parsed = urlparse(response.url)
                if parsed.path != '/aweme/v1/web/aweme/post/':
                    return
                try:
                    payload = await response.json()
                    if isinstance(payload, dict) and isinstance(payload.get('aweme_list'), list):
                        cursor = str(dict(parse_qsl(parsed.query)).get('max_cursor', '0'))
                        self.post_pages[cursor] = payload
                except Exception:
                    pass
            self.page.on('response', lambda response: self.tasks.append(asyncio.create_task(remember(response))))
            await self.page.goto(self.target, wait_until='domcontentloaded', timeout=60000)
            await asyncio.sleep(5)
        except BaseException:
            await self.close()
            raise

    async def fetch(self, path, params, *, method='GET', data=None):
        if not path.startswith('/aweme/v1/web/'):
            raise ValueError('Unsupported browser request path')
        if path == '/aweme/v1/web/aweme/post/':
            cursor = str(params.get('max_cursor', 0))
            for _ in range(30):
                if cursor in self.post_pages:
                    payload = self.post_pages[cursor]
                    return SimpleNamespace(http_status=200, body=payload, text='')
                await self.page.mouse.wheel(0, 3500)
                await asyncio.sleep(1)
        params = {**self.templates.get(path, {}), **params}
        template_uifid = self.templates.get(path, {}).get('uifid')
        if not template_uifid:
            template_uifid = next((v.get('uifid') for v in self.templates.values() if v.get('uifid')), None)
        if not template_uifid:
            template_uifid = next((c['value'] for c in await self.context.cookies() if c['name'] == 'UIFID'), '')
        if template_uifid:
            params['uifid'] = template_uifid
        result = await self.page.evaluate('''async ({path, params, method, data}) => {
            const url = new URL(path, location.origin);
            for (const [key,value] of Object.entries(params)) {
                if (value !== null && value !== undefined && !['a_bogus','X-Bogus'].includes(key)) url.searchParams.set(key,String(value));
            }
            return await new Promise((resolve,reject) => {
                const xhr = new XMLHttpRequest();
                xhr.open(method,url.href);xhr.withCredentials=true;xhr.timeout=45000;
                xhr.onload=()=>resolve({http_status:xhr.status,text:xhr.responseText});
                xhr.onerror=()=>reject(new Error('网页请求网络失败'));
                xhr.ontimeout=()=>reject(new Error('网页请求超时'));
                if (method !== 'GET' && data) xhr.setRequestHeader('Content-Type','application/json');
                xhr.send(method !== 'GET' && data ? JSON.stringify(data) : null);
            });
        }''', dict(path=path, params=params, method=method, data=data))
        try:
            body = json.loads(result['text'])
        except ValueError:
            body = None
        return SimpleNamespace(**result, body=body)

    async def close(self):
        try:
            if self.tasks:
                await asyncio.gather(*self.tasks, return_exceptions=True)
            if self.browser:
                await self.browser.close()
        finally:
            if self.runtime:
                await self.runtime.stop()
