# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## 概要

Markdownファイルに、ブラウザで行単位の赤入れをするローカルツール。コメントは `文書.md.comments.json` に残り、Claude CodeなどがCLIで読んで文書に反映する。使い方とコメントの各項目は `README.md` にある。

Python 3.9以降の標準ライブラリだけで動かす。依存パッケージもビルド手順もない。`fcntl` を使うので、対象はLinux、macOS、WSL。

## コマンド

```
python3 akaire.py serve 文書.md                      # 赤入れ画面を開く（8765から空きポートを探す）
python3 akaire.py list 文書.md [--all] [--json]      # 未対応のコメントを表示する
python3 akaire.py done 文書.md ID --reply "直し方"    # 対応済みにして返信を残す

python3 -m unittest discover tests                   # 全テスト
python3 -m unittest tests.test_akaire.ServerTest.test_cli_list_and_done   # 1件だけ
```

テストの対象は `akaire.py` だけ。`page.html` のJavaScriptには自動テストがないので、変更したら `serve` で開いて確かめる。

## 構成

`akaire.py` に、Markdownの変換（`inline`、`render`）、保存（`Store`）、HTTPサーバー（`make_handler`）、CLI（`main`）がある。`page.html` は、CSSとJavaScriptを含む1枚の画面。サーバーは `{{TITLE}}`、`{{TOC}}`、`{{SAVE}}`、`{{BODY}}` を置き換えて返す。リクエストごとに読むので、`page.html` の変更はブラウザの再読み込みで反映される。`akaire.py` の変更にはサーバーの再起動が要る。

### 行番号が全体をつなぐ

- `render` は `(行番号, 文字列)` の列を受け取り、各行の要素に `class="ln"` と `data-l="行番号"` を付ける。`page.html` はこれを頼りに、ボタン、強調、コメントの差し込み位置を決める。記法を追加するときも、空行と記号だけの行を除く全行に、重複なく `data-l` を付ける（`test_every_content_line_is_commentable` が検査する）。
- 引用は `render` の再帰で処理するので、元の行番号が保たれる。
- `render` が返す見出しの一覧は、目次と `Store.section` の両方で使う。

### コメントの位置

- 保存する `start_line`、`end_line` は、コメントした時点の行番号のまま更新しない。現在の位置は、`Store.located` が `original` と完全に一致する行を探し、`at`、`at_end` として読み出しのたびに計算する。この2つはファイルに保存しない。
- `at` は、文書全体へのコメントなら `0`、元の行が見つからなければ `None`。真偽値で判定すると、この2つを区別できない。
- `Store.add` は、画面が送った `original` が現在の本文と違えば拒否する。古い画面から、ずれた行にコメントが付くのを防ぐため。

### 同時書き込み

画面とCLIは別プロセスから同じJSONを書く。変更は必ず `Store.edit()` の中で行う。ここで排他し、一時ファイルからの置き換えで保存する。JSON自体は置き換わるので、ロックは親ディレクトリに掛けている。

### APIと画面の同期

- 変更系のAPI（POST、PUT、DELETE）は、成功すると `GET /api/doc` と同じ全状態を返し、画面はそれで描き直す。
- 画面は4秒ごとに `/api/doc` を取得する。本文が変わっていれば再読み込みを促すだけにし、入力欄が開いている間はコメントも更新しない。入力中の内容を守るため。

### 安全性の前提

- 認証がないので、`127.0.0.1` だけで待ち受け、`handle_request` で `Host` と `Origin` を検査する。新しい経路も `handle_request` を通す。
- 文書中の生のHTMLは文字として表示する。`inline` では、生成したタグを `keep` で退避してから、残りをエスケープする。リンクは `http(s)` と `mailto` だけを有効にする。
- `/files/` が返すのは、文書のディレクトリ以下にある画像だけ。
