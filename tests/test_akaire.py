import contextlib, io, json, re, sys, tempfile, threading, unittest
import urllib.error, urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import akaire

DOC = '''---
title: 試験
---
# 章 1
本文 **太字** と `a|b` と <script>alert(1)</script>
続きの行

- [x] 済み
  - 子項目
1. 番号

| 列A | 列B |
|---|---|
| 1 | 2 |

列C | 列D
--- | ---
3 | 4

> 引用
> | q |
> |---|
> | r |

~~~~
# 見出しではない
```
~~~~
<!-- 注記 --> 注記の後の文
## 節
[外部](https://example.com/a_(b)) [危険](javascript:alert(1)) ![図](img/a.png)
'''


class RenderTest(unittest.TestCase):
    def setUp(self):
        self.lines = DOC.splitlines()
        self.html, self.toc = akaire.render(list(enumerate(self.lines, 1)))

    def test_every_content_line_is_commentable(self):
        got = [int(x) for x in re.findall(r'data-l="(\d+)"', self.html)]
        self.assertEqual(len(got), len(set(got)))
        missing = [l for i, l in enumerate(self.lines, 1) if i not in got]
        for l in missing:
            self.assertRegex(l, r'^[>\s|~-]*$')

    def test_headings_ignore_code(self):
        self.assertEqual([t for _, _, t in self.toc], ['章 1', '節'])

    def test_html_and_unsafe_links_are_inert(self):
        self.assertNotIn('<script>', self.html)
        self.assertNotIn('href="javascript', self.html)
        self.assertIn('href="https://example.com/a_(b)"', self.html)
        self.assertIn('src="/files/img/a.png"', self.html)
        self.assertNotIn('" onerror="', akaire.inline('[a](https://x/"onerror="y) ![b" onerror="z](a.png)'))

    def test_empty(self):
        self.assertEqual(akaire.render([]), ('', []))


class ServerTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.md = self.dir / 'doc.md'
        self.md.write_text(DOC, encoding='utf-8')
        self.store = akaire.Store(self.md)
        srv = akaire.make_server(self.store, 0)
        self.base = f'http://localhost:{srv.server_address[1]}'
        threading.Thread(target=srv.serve_forever, kwargs={'poll_interval': .01}, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)

    def req(self, method, path, body=None, headers={}):
        r = urllib.request.Request(self.base + path, method=method, headers=headers,
                                   data=None if body is None else json.dumps(body).encode())
        try:
            with urllib.request.urlopen(r) as x:
                return x.status, x.read()
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.read()

    def add(self, a, b=None, **k):
        b = b or a
        orig = '\n'.join(DOC.splitlines()[a - 1:b]) if a else ''
        return self.req('POST', '/api/comments', {'start_line': a, 'end_line': b, 'original': orig, 'comment': '直す', **k})

    def cli(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            akaire.main([args[0], str(self.md), *args[1:]])
        return out.getvalue()

    def test_add_follow_and_lose_line(self):
        self.assertEqual(self.add(5, 6)[0], 200)
        self.assertTrue((self.dir / 'doc.md.comments.json').exists())
        self.md.write_text('追加\n' + DOC, encoding='utf-8')
        c, = self.store.located()
        self.assertEqual((c['at'], c['at_end'], c['section']), (6, 7, '章 1'))
        self.md.write_text(DOC.replace('続きの行', '別'), encoding='utf-8')
        self.assertIsNone(self.store.located()[0]['at'])

    def test_rejects_bad_input(self):
        self.assertEqual(self.add(5, original='古い')[0], 400)
        self.assertEqual(self.add(5, comment=' ')[0], 400)
        self.assertEqual(self.add(5, end_line=9999)[0], 400)
        self.assertEqual(self.req('DELETE', '/api/comments/none')[0], 400)
        self.assertEqual(self.store.load(), [])

    def test_rejects_other_origins(self):
        self.assertEqual(self.req('GET', '/', headers={'Host': 'evil.test'})[0], 403)
        self.assertEqual(self.req('POST', '/api/comments', {}, {'Origin': 'http://evil.test'})[0], 403)

    def test_images_stay_inside_directory(self):
        (self.dir / 'a b.png').write_bytes(b'png')
        self.assertEqual(self.req('GET', '/files/a%20b.png'), (200, b'png'))
        self.assertEqual(self.req('GET', '/files/doc.md')[0], 404)
        out = Path(tempfile.gettempdir()) / f'{self.dir.name}-out.png'
        out.write_bytes(b'x')
        self.addCleanup(out.unlink)
        self.assertEqual(self.req('GET', f'/files/%2e%2e/{out.name}')[0], 404)

    def test_cli_list_and_done(self):
        self.add(0)
        cid = self.store.load()[0]['id']
        self.assertIn(cid, self.cli('list'))
        self.cli('done', cid, '--reply', '直した')
        self.assertNotIn(cid, self.cli('list'))
        self.assertEqual(json.loads(self.cli('list', '--all', '--json'))[0]['reply'], '直した')

    def test_concurrent_writers_lose_nothing(self):
        def work():
            st = akaire.Store(self.md)  # 別プロセスと同じく、Storeを共有しない
            for _ in range(10):
                st.add({'start_line': 0, 'end_line': 0, 'original': '', 'comment': 'x'})
        ts = [threading.Thread(target=work) for _ in range(5)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(len(self.store.load()), 50)

    def test_page(self):
        code, b = self.req('GET', '/')
        self.assertEqual(code, 200)
        self.assertNotIn(b'{{', b)


if __name__ == '__main__':
    unittest.main()
