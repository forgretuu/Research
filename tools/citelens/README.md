# citelens — 共通参考文献ファインダー

複数の論文（PDF / URL / arXiv ID / DOI）を入れると、**共通して引用されている参考文献**と、各論文がそれを
**どの文で・どの節/ページで・参考文献のどこ（Thm 3.1, §26, p.45 など）を・何の目的で**引用しているかを一覧します。

## 起動

```bash
./run.sh
```

GROBID（Docker）を起動し、`http://127.0.0.1:8790` をブラウザで開きます。操作はすべてブラウザで完結します。

- 引用目的の分類を使うときは ollama を起動しておく（`ollama serve`、既定モデル `gemma3:12b`、画面で変更可）
- 停止: Ctrl+C、GROBID も止めるなら `docker compose stop`

## ローカル性

- Webサーバーも GROBID も `127.0.0.1` のみで待ち受け
- GROBID の CrossRef 照会（consolidation）は無効、LLM はローカルの ollama
- 外部通信は「貼り付けたURLからPDFを取ってくる」ことだけ

## 仕組み

| ファイル | 役割 |
|-|-|
| `citelens/grobid.py` | GROBID で PDF → TEI XML |
| `citelens/tei.py` | 参考文献・本文中の引用文・節・ページ・位置指定の抽出 |
| `citelens/labels.py` | `[H 4, §26]` のような英字ラベル式の参考文献（数学系に多い）の補正 |
| `citelens/match.py` | 論文をまたいだ同一文献の同定（DOI → arXiv ID → タイトル類似度） |
| `citelens/classify.py` | ollama で引用目的を分類 |
| `citelens/app.py` | FastAPI サーバー |

誤って統合/分離された文献は、画面の「別文献と統合」「この論文の分を分離」で直せます。

## テスト

```bash
.venv/bin/python -m pytest -q tests
```
