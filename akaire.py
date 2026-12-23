#!/usr/bin/env python3
"""任意のMarkdownファイルに、行単位で赤入れするローカルツール（標準ライブラリのみ）。

  akaire.py serve FILE.md                    赤入れ画面を開く
  akaire.py list  FILE.md [--all] [--json]   コメントを表示する
  akaire.py done  FILE.md ID [--reply 文]    対応済みにして返信を残す
"""
import argparse, contextlib, errno, fcntl, html, json, os, re, sys, threading, uuid
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

HERE = Path(__file__).resolve().parent
IMAGES = {'.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.gif': 'image/gif',
          '.webp': 'image/webp', '.svg': 'image/svg+xml'}


# ---------- Markdown → 行単位のHTML ----------
def inline(s):
    """行内の記法を変換する。生のHTMLは文字として表示する（<br>だけは改行にする）。"""
    kept = []

    def keep(h):
        kept.append(h)
        return f'\0{len(kept) - 1}\0'

    def image(m):
        alt, src = m[1], m[2]
        if urlsplit(src).scheme or src.startswith(('/', '#')):
            return keep(f'<span class="img">画像: {html.escape(alt or src)}</span>')
        return keep(f'<img src="/files/{html.escape(quote(unquote(src)))}" alt="{html.escape(alt)}">')

    def link(m):
        url = m[2]
        if not re.match(r'(https?://|mailto:)', url):
            return keep(f'<span class="lnk" title="{html.escape(url)}">') + m[1] + keep('</span>')
        return (keep(f'<a href="{html.escape(url)}" target="_blank" rel="noopener noreferrer">')
                + m[1] + keep('</a>'))

    s = s.replace('\0', '')
    s = re.sub(r'(`+)(.+?)(?<!`)\1(?!`)', lambda m: keep(f'<code>{html.escape(m[2])}</code>'), s)
    s = re.sub(r'\\([\\`*_{}\[\]()#+.!~|<>-])', lambda m: keep(html.escape(m[1])), s)
    target = r'\(<?([^()\s<>]*(?:\([^()\s]*\)[^()\s<>]*)*)>?(?:\s+"[^"]*")?\)'
    s = re.sub(r'!\[([^\]]*)\]' + target, image, s)
    s = re.sub(r'\[([^\]]+)\]' + target, link, s)
    s = html.escape(s)
    s = re.sub(r'\*\*(.+?)\*\*', r'<b>\1</b>', s)
    s = re.sub(r'(?<![*\w])\*(?![\s*])(.+?)(?<![\s*])\*(?![*\w])', r'<em>\1</em>', s)
    s = re.sub(r'~~(.+?)~~', r'<del>\1</del>', s)
    s = re.sub(r'&lt;br\s*/?&gt;', '<br>', s)
    return re.sub(r'\0(\d+)\0', lambda m: kept[int(m[1])], s)


def btn(n):
    return (f'<button type="button" class="add" data-add="{n}" '
            f'aria-label="{n}行目にコメント"><span class="no">{n}</span><span class="plus">+</span></button>')


def split_row(line):
    s = line.strip()
    s = s[1:] if s.startswith('|') else s
    s = s[:-1] if s.endswith('|') and not s.endswith('\\|') else s
    return [c.strip().replace('\\|', '|') for c in re.split(r'(?<!\\)\|', s)]


def is_sep(line):
    return '|' in line and all(re.fullmatch(r':?-+:?', c) for c in split_row(line))


def render(items):
    """items: [(行番号, 文字列)]。空行と記号だけの行を除く全行に data-l を付け、(HTML, 見出し) を返す。"""
    out, toc, i = [], [], 0

    def code(k, c):
        return f'<div class="ln" data-l="{k}">{btn(k)}{html.escape(c) or "&nbsp;"}</div>'

    def gap():
        if i < len(items) and not items[i][1].strip():
            out.append('<div class="gap"></div>')

    # 先頭のfront matterは、見出しや罫線と誤読しないようにコードとして表示する
    if items and items[0] == (1, '---'):
        end = next((j for j in range(1, len(items)) if items[j][1].strip() == '---'), 0)
        if end and all(re.match(r'[\w"\'-]+\s*:|\s|#|- |$', c) for _, c in items[1:end]):
            out.append('<div class="code">' + ''.join(code(*x) for x in items[1:end]) + '</div>')
            i = end + 1

    while i < len(items):
        n, l = items[i]
        s = l.strip()
        if not s:
            i += 1
        elif f := re.match(r'(`{3,}|~{3,})(?!.*`)', s):
            i += 1
            close = re.compile(re.escape(f[1][0]) + '{%d,}' % len(f[1]))
            out.append('<div class="code">')
            while i < len(items) and not close.fullmatch(items[i][1].strip()):
                out.append(code(*items[i]))
                i += 1
            out.append('</div>')
            i += 1
        elif s.startswith('>'):
            sub = []
            while i < len(items) and items[i][1].lstrip().startswith('>'):
                sub.append((items[i][0], re.sub(r'^\s*> ?', '', items[i][1])))
                i += 1
            h, t = render(sub)
            out.append(f'<div class="quote">{h}</div>')
            toc += t
        elif re.fullmatch(r'(-\s*){3,}|(\*\s*){3,}|(_\s*){3,}', s):
            out.append('<hr>')
            i += 1
        elif m := re.match(r'(#{1,6})\s+(.*?)(\s+#+)?$', s):
            d = len(m[1])
            toc.append((d, n, m[2]))
            out.append(f'<h{d} class="ln" data-l="{n}">{btn(n)}{inline(m[2])}</h{d}>')
            i += 1
        elif '|' in s and i + 1 < len(items) and is_sep(items[i + 1][1]):
            head = split_row(l)
            out.append(f'<table><thead><tr class="ln" data-l="{n}">')
            out += [f'<th>{btn(n) if j == 0 else ""}{inline(c)}</th>' for j, c in enumerate(head)]
            out.append('</tr></thead><tbody>')
            i += 2
            while i < len(items) and '|' in items[i][1]:
                k, r = items[i]
                row = split_row(r)
                row += [''] * (len(head) - len(row))
                out.append(f'<tr class="ln" data-l="{k}">')
                out += [f'<td>{btn(k) if j == 0 else ""}{inline(c)}</td>' for j, c in enumerate(row)]
                out.append('</tr>')
                i += 1
            out.append('</tbody></table>')
        elif m := re.match(r'(\s*)([-*+]|\d+[.)])\s+(.*)', l):
            depth = len(m[1].expandtabs(4)) // 2
            mark, body = ('•' if m[2] in '-*+' else m[2]), m[3]
            if t := re.match(r'\[([ xX])\]\s+(.*)', body):
                mark, body = ('☐' if t[1] == ' ' else '☑'), t[2]
            out.append(f'<div class="ln li" style="--d:{depth}" data-l="{n}">{btn(n)}'
                       f'<span class="mk">{mark}</span><span>{inline(body)}</span></div>')
            i += 1
            gap()
        else:
            out.append(f'<div class="ln p" data-l="{n}">{btn(n)}{inline(s)}</div>')
            i += 1
            gap()
    return ''.join(out), toc


# ---------- コメントの保存 ----------
class BadRequest(Exception):
    pass


def now():
    return datetime.now().astimezone().isoformat(timespec='seconds')


def text(d, k):
    v = d.get(k, '')
    if not isinstance(v, str) or len(v) > 20000:
        raise BadRequest(f'{k} が不正です')
    return v.strip('\n') if k == 'suggestion' else v.strip()


class Store:
    def __init__(self, md, path=None):
        self.md = Path(md).resolve()
        self.path = Path(path).resolve() if path else self.md.with_name(self.md.name + '.comments.json')
        self.mutex = threading.Lock()

    def lines(self):
        return self.md.read_text(encoding='utf-8-sig').splitlines()

    def load(self):
        if not self.path.exists():
            return []
        return json.loads(self.path.read_text(encoding='utf-8'))['comments']

    @contextlib.contextmanager
    def edit(self):
        """画面とコマンドが同時に書いても、片方の変更が消えないように排他する。"""
        # コメントのファイル自体は置き換えで更新するので、ロックは変わらないディレクトリに掛ける
        with self.mutex:
            fd = os.open(self.path.parent, os.O_RDONLY)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX)
                comments = self.load()
                yield comments
                comments.sort(key=lambda c: (c['start_line'], c['created_at']))
                tmp = self.path.with_name(self.path.name + '.tmp')
                tmp.write_text(json.dumps({'target': self.md.name, 'comments': comments},
                                          ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
                os.replace(tmp, self.path)
            finally:
                os.close(fd)

    def section(self, lines, n):
        path = {}
        for d, k, t in render(list(enumerate(lines, 1)))[1]:
            if k <= n:
                path = {**{x: v for x, v in path.items() if x < d}, d: t}
        return ' > '.join(path[d] for d in sorted(path))

    def located(self):
        """本文の編集で行がずれても、引用した原文から位置を求める。見つからなければ at は None。"""
        lines, res = self.lines(), []
        for c in self.load():
            q, at = c['original'].split('\n'), None
            if c['start_line'] == 0:
                at = 0
            else:
                hits = [i + 1 for i in range(len(lines) - len(q) + 1) if lines[i:i + len(q)] == q]
                if hits:
                    at = min(hits, key=lambda h: abs(h - c['start_line']))
            res.append({**c, 'at': at, 'at_end': at + len(q) - 1 if at else at})
        return res

    def add(self, d):
        a, b, lines = d.get('start_line'), d.get('end_line'), self.lines()
        if type(a) is not int or type(b) is not int or not (a == b == 0 or 1 <= a <= b <= len(lines)):
            raise BadRequest('行番号が不正です')
        orig = '\n'.join(lines[a - 1:b]) if a else ''
        if orig != d.get('original', ''):
            raise BadRequest('文書が更新されています。入力内容を控えてから、ページを再読み込みしてください')
        c, s = text(d, 'comment'), text(d, 'suggestion')
        if not c and not s:
            raise BadRequest('コメントか修正文を入力してください')
        t = now()
        with self.edit() as comments:
            comments.append({'id': uuid.uuid4().hex[:8], 'status': 'open', 'start_line': a, 'end_line': b,
                             'section': self.section(lines, a) if a else '（文書全体）', 'original': orig,
                             'comment': c, 'suggestion': s, 'reply': '', 'created_at': t, 'updated_at': t})

    @staticmethod
    def find(comments, cid):
        for c in comments:
            if c['id'] == cid:
                return c
        raise BadRequest(f'コメント {cid} が見つかりません')

    def update(self, cid, d):
        new = {k: text(d, k) for k in ('comment', 'suggestion', 'reply') if k in d}
        if 'status' in d:
            if d['status'] not in ('open', 'done'):
                raise BadRequest('status が不正です')
            new['status'] = d['status']
        with self.edit() as comments:
            c = self.find(comments, cid)
            if not ({**c, **new}['comment'] or {**c, **new}['suggestion']):
                raise BadRequest('コメントか修正文を入力してください')
            c.update(new, updated_at=now())

    def delete(self, cid):
        with self.edit() as comments:
            comments.remove(self.find(comments, cid))


# ---------- サーバー ----------
def make_handler(store):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def send(self, code, body, ctype='application/json; charset=utf-8', extra=()):
            b = (body if isinstance(body, bytes) else body.encode() if isinstance(body, str)
                 else json.dumps(body, ensure_ascii=False).encode())
            self.send_response(code)
            for k, v in (('Content-Type', ctype), ('Content-Length', str(len(b))), ('Cache-Control', 'no-store'),
                         ('X-Content-Type-Options', 'nosniff'), *extra):
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(b)

        def handle_request(self, fn):
            # ほかのサイトを開いたブラウザ経由で読み書きされるのを防ぐ
            port = self.server.server_address[1]
            hosts = {f'localhost:{port}', f'127.0.0.1:{port}'}
            o = self.headers.get('Origin')
            if self.headers.get('Host') not in hosts or not (o is None or o.removeprefix('http://') in hosts):
                return self.send(403, {'error': 'localhost からのみ利用できます'})
            try:
                fn()
            except (BadRequest, ValueError) as e:
                self.send(400, {'error': str(e)})
            except OSError as e:
                self.send(500, {'error': f'ファイルを読み書きできません: {e}'})

        def state(self):
            self.send(200, {'lines': store.lines(), 'comments': store.located()})

        def page(self):
            body, toc = render(list(enumerate(store.lines(), 1)))
            nav = ''.join(f'<a class="t{d}" href="#" data-go="{n}">{html.escape(t)}</a>' for d, n, t in toc if d <= 3)
            v = {'TITLE': html.escape(store.md.name), 'TOC': nav, 'SAVE': html.escape(str(store.path)), 'BODY': body}
            page = (HERE / 'page.html').read_text(encoding='utf-8')
            self.send(200, re.sub(r'\{\{(TITLE|TOC|SAVE|BODY)\}\}', lambda m: v[m[1]], page), 'text/html; charset=utf-8')

        def image(self):
            root = store.md.parent
            p = (root / unquote(urlsplit(self.path).path.removeprefix('/files/'))).resolve()
            if p.suffix.lower() not in IMAGES or not p.is_relative_to(root) or not p.is_file():
                return self.send(404, {'error': 'not found'})
            self.send(200, p.read_bytes(), IMAGES[p.suffix.lower()],
                      [('Content-Security-Policy', "default-src 'none'; style-src 'unsafe-inline'; sandbox")])

        def do_GET(self):
            self.handle_request(self.page if self.path == '/' else self.state if self.path == '/api/doc'
                                else self.image if self.path.startswith('/files/')
                                else lambda: self.send(404, {'error': 'not found'}))

        def change(self, fn):
            def run():
                size = int(self.headers.get('Content-Length') or 0)
                if not 0 <= size <= 1_000_000:
                    raise BadRequest('データが大きすぎます')
                d = json.loads(self.rfile.read(size) or b'{}')
                if not isinstance(d, dict):
                    raise BadRequest('形式が不正です')
                fn(d)
                self.state()
            self.handle_request(run)

        def do_POST(self):
            self.change(store.add)

        def do_PUT(self):
            self.change(lambda d: store.update(self.path.rsplit('/', 1)[-1], d))

        def do_DELETE(self):
            self.change(lambda d: store.delete(self.path.rsplit('/', 1)[-1]))

    return H


def make_server(store, port=None):
    """port を省略すると、8765から順に空いている番号を使う。"""
    for p in [port] if port is not None else range(8765, 8785):
        try:
            return ThreadingHTTPServer(('127.0.0.1', p), make_handler(store))
        except OSError as e:
            if e.errno != errno.EADDRINUSE:
                raise
    raise SystemExit('ポートが使用中です。--port で別の番号を指定してください')


# ---------- コマンド ----------
def show(c):
    where = ('文書全体' if c['at'] == 0 else '元の行は変更済み' if c['at'] is None
             else f"{c['at']}行目" if c['at'] == c['at_end'] else f"{c['at']}〜{c['at_end']}行目")
    print(f"## {c['id']} [{'対応済み' if c['status'] == 'done' else '未対応'}] {where} / {c['section']}")
    for k, label in (('original', '原文'), ('comment', 'コメント'), ('suggestion', '修正文'), ('reply', '返信')):
        if c[k]:
            print(f'{label}:\n' + '\n'.join('  ' + x for x in c[k].split('\n')))
    print()


def main(argv=None):
    ap = argparse.ArgumentParser(description='Markdownに行単位で赤入れするローカルツール')
    sub = ap.add_subparsers(dest='cmd', required=True)
    for name, h in (('serve', '赤入れ画面を開く'), ('list', 'コメントを表示する'), ('done', '対応済みにする')):
        p = sub.add_parser(name, help=h)
        p.add_argument('md', type=Path, metavar='FILE.md')
        p.add_argument('--comments', type=Path, help='コメントの保存先（省略時は FILE.md.comments.json）')
        if name == 'serve':
            p.add_argument('--port', type=int, help='省略時は8765から空きを探す')
        elif name == 'list':
            p.add_argument('--all', action='store_true', help='対応済みも含める')
            p.add_argument('--json', action='store_true')
        else:
            p.add_argument('id')
            p.add_argument('--reply', help='どう直したかの返信')
    a = ap.parse_args(argv)
    if not a.md.is_file():
        ap.error(f'ファイルがありません: {a.md}')
    st = Store(a.md, a.comments)
    try:
        if a.cmd == 'serve':
            srv = make_server(st, a.port)
            print(f'http://localhost:{srv.server_address[1]}/\n対象: {st.md}\n保存先: {st.path}', flush=True)
            with contextlib.suppress(KeyboardInterrupt):
                srv.serve_forever()
        elif a.cmd == 'list':
            cs = [c for c in st.located() if a.all or c['status'] == 'open']
            if a.json:
                print(json.dumps(cs, ensure_ascii=False, indent=2))
            elif not cs:
                print('該当するコメントはありません')
            else:
                for c in cs:
                    show(c)
        else:
            st.update(a.id, {'status': 'done', **({'reply': a.reply} if a.reply is not None else {})})
            print(f'{a.id} を対応済みにしました')
    except BadRequest as e:
        sys.exit(str(e))


if __name__ == '__main__':
    main()
