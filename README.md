# akaire

Markdownファイルに、ブラウザで行単位の赤入れをするローカルツール。
コメントはJSONで残るので、Claude Codeなどに修正指示として渡せる。

## セットアップ

必要なものは、Python 3.9以降と、LinuxまたはmacOS（WindowsはWSL）。
追加のインストールやビルドは不要で、このディレクトリを置けばそのまま使える。

## 主なコマンド

| コマンド | 内容 |
|---|---|
| `python3 akaire.py serve 文書.md` | 赤入れ画面を開く。`--port` でポートを指定できる |
| `python3 akaire.py list 文書.md` | 未対応のコメントを表示する。`--all` で対応済みも含め、`--json` でJSON形式にする |
| `python3 akaire.py done 文書.md ID --reply "直し方"` | コメントを対応済みにして、返信を残す |

コメントの保存先は `文書.md.comments.json`。どのコマンドでも `--comments` で変えられる。

## 使い方

### 赤入れする

`serve` を実行し、表示されたURLをブラウザで開く。ポートは8765から空きを探すので、複数の文書を同時に開ける。

- 行の左の「+」でコメントを書く。「修正文も書く」を押すと、原文を直接書き換えられる。
- 入力欄を開いたまま、別の行の「+」をShiftを押しながらクリックすると、範囲を指定できる。

### Claudeに反映させる

次のように頼む（パスは環境に合わせる）。

> `python3 akaire.py list 文書.md` で未対応の赤入れを読み、`文書.md` に反映して。
> 1件直すごとに `python3 akaire.py done 文書.md ID --reply "どう直したか"` を実行して。
> 判断に迷うものは対応済みにせず、質問して。

開いている画面には、返信と対応状況が数秒で反映される。本文が変わったときは、再読み込みを促す表示が出る。

## コメントの形式

| 項目 | 内容 |
|---|---|
| `id`、`status` | 識別子と状態（`open`、`done`） |
| `start_line`、`end_line` | コメントした時点の行番号。文書全体へのコメントは0 |
| `section`、`original` | 見出しの経路と、対象行の原文 |
| `comment`、`suggestion` | 指摘と、置き換える文。片方が空の場合がある |
| `reply` | 対応内容の返信 |

本文の編集で行がずれても、`original` と一致する行を探して付け直す。`list` は付け直した後の行番号を表示する。

## 制限

- Markdownの変換は簡易版。生のHTML、脚注、数式は文字のまま表示する。外部の画像は読み込まない。
- 接続できるのは同じPCの中からだけで、利用者の区別はない。

## ディレクトリ構成

```
akaire.py              本体（Markdownの変換、コメントの保存、サーバー、コマンド）
page.html              赤入れ画面（HTML、CSS、JavaScript）
tests/test_akaire.py   akaire.py のテスト
CLAUDE.md              Claude Code向けの開発ガイド
```

## 開発ルール

- Pythonの標準ライブラリだけで書き、依存パッケージを増やさない。
- `akaire.py` を変更したら、テストを実行する。動作中のサーバーには、再起動すると反映される。
- `page.html` には自動テストがない。変更したら、`serve` で開いた画面を再読み込みして動作を確かめる。

```
python3 -m unittest discover tests                                        # 全テスト
python3 -m unittest tests.test_akaire.ServerTest.test_cli_list_and_done   # 1件だけ
```
