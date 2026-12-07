"""Validate the Vite bundle used by both the installer and the release ZIP."""

from html.parser import HTMLParser
import json
from pathlib import PurePosixPath
from urllib.parse import urlsplit


class EntryAssets(HTMLParser):
    def __init__(self):
        super().__init__()
        self.scripts = set()
        self.styles = set()
        self.preloads = set()

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        if tag == 'script' and attrs.get('type') == 'module' and attrs.get('src'):
            self.scripts.add(attrs['src'])
        if tag == 'link' and attrs.get('href'):
            relations = (attrs.get('rel') or '').lower().split()
            if 'stylesheet' in relations:
                self.styles.add(attrs['href'])
            if 'modulepreload' in relations:
                self.preloads.add(attrs['href'])


def verify_bundle(read, exists):
    def require(name):
        path = PurePosixPath(name)
        if (not path.parts or path.is_absolute() or '..' in path.parts or '\\' in name
                or ':' in name or not exists(name)):
            raise ValueError('前端资源缺失或路径无效：' + name + '；请使用同一版本的完整 app/dist。')

    def local_paths(urls):
        paths = set()
        for url in urls:
            parsed = urlsplit(url)
            if not parsed.scheme and not parsed.netloc:
                path = parsed.path.removeprefix('/')
                require(path)
                paths.add(path)
        return paths

    for name in ('index.html', '.vite/manifest.json', 'unsupported-browser.html'):
        require(name)

    try:
        manifest = json.loads(read('.vite/manifest.json'))
        entry = manifest['index.html']
        for item in manifest.values():
            for name in (item['file'], *item.get('css', []), *item.get('assets', [])):
                require(name)
            for reference in (*item.get('imports', []), *item.get('dynamicImports', [])):
                if reference not in manifest:
                    raise ValueError('前端构建清单缺少分块：' + reference)
        assets = EntryAssets()
        assets.feed(read('index.html').decode('utf-8-sig'))
        assets.close()
        missing_scripts = {entry['file']} - local_paths(assets.scripts)
        missing_styles = set(entry.get('css', [])) - local_paths(assets.styles)
        local_paths(assets.preloads)
    except (AttributeError, KeyError, TypeError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError('前端构建清单无效，请使用同一版本的完整 app/dist。') from exc

    missing = missing_scripts | missing_styles
    if missing:
        raise ValueError('前端入口与构建清单不匹配：' + ', '.join(sorted(missing)) + '；请使用同一版本的完整 app/dist。')
