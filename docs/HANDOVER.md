# 引継ぎ仕様書 — Krita SAM3 Magic Wand

最終更新: 2026-12-13 / ブランチ: `claude/beautiful-brown-j7u07z`

このリポジトリは「GIMP SAM3 Magic Wand」として始まり、途中で **Krita 向けに方針転換**した。
この文書は、作業を引き継ぐ人(または次の Claude セッション)が、経緯・決定事項・現状・残作業を
これ一つで把握できるようにまとめたもの。

---

## 1. 要求(ユーザーの指示と決定事項)

| # | 要求 | 出典 |
|---|------|------|
| R1 | モデルは `sam3.1_multiplex.pt`(SAM 3.1)を使う | 初回依頼 |
| R2 | 標準のマジックワンドのような使用感、かつそれより優れたもの | 初回依頼 |
| R3 | **別ウィンドウは不可**。キャンバス上で直接操作する | フィードバック |
| R4 | **サーバーを立ち上げない**(HTTP サーバー・ポート待ち受けは不可) | フィードバック |
| R5 | 対象 OS は **Windows(公式インストーラ版)** | 質問への回答 |
| R6 | モデルは **アプリ起動中は常駐**(初回クリック時に読み込み、以後は保持) | 質問への回答 |
| R7 | 入力方法は「独自ツールを追加する方法」を探る | 質問への回答 |
| R8 | **対象アプリを GIMP から Krita に変更** | 最新の指示「Kritaに変更!」 |

R3/R4/R7 は GIMP では実現不可能だった(§6)ため R8 に至った。以後の設計はすべて Krita 前提。

---

## 2. 現在のリポジトリ状態

### 2.1 構成(このコミット時点)

```
engine/                      推論・合成エンジン(Krita 非依存、純 Python + numpy/scipy)
  pyproject.toml             ※ name/description/scripts がまだ旧サーバー名のまま(要更新)
  sam3_wand_engine/
    __init__.py              __version__ = "1.0.0"
    __main__.py              ※ 削除済みの app.py(HTTP)を import しているため現在動かない(要書き換え)
    service.py               Service: 画像キャッシュ・オブジェクト合成・ロジットキャッシュ(再利用する中核)
    imaging.py               リサイズ・後処理(穴埋め/島除去/拡縮/平滑/エッジ補正/ぼかし)
    protocol.py              image_id(sha1), encode_plane/decode_plane(zlib+base64), decode_image_body
    engines/
      base.py                Engine インターフェース、PointPrompt/ConceptPrompt/Instance
      mock.py                モデル不要のテスト用エンジン(色の塗りつぶし)
      sam31.py               SAM 3.1 multiplex エンジン(CUDA 必須)
krita/
  sam3_magic_wand/
    document.py              SelectionDocument(プロンプト履歴・undo/redo)— GIMP 版から移設、Qt 非依存
    i18n.py                  英→日翻訳テーブル — GIMP 版から移設、文言は GIMP 前提のものが残る(要整理)
tests/                       pytest(33 passed, 1 skipped: torch が無いため補間同等性テストのみ skip)
docs/protocol.md             旧 HTTP プロトコル文書 ※ 削除または stdio 版に書き換え
README.md                    ※ GIMP 版の内容のまま(要全面書き換え)
LICENSE                      MIT + SAM License の注記
```

### 2.2 削除済み(GIMP/HTTP 関連)

`plugin/`(GIMP 3 プラグイン、GTK ダイアログ)、`engine/.../app.py`(HTTP サーバー)、
`scripts/*`(GIMP 用インストーラ・サーバー起動スクリプト)、`docs/dialog-mock.png`、
`tests/test_gimp_plugin_stub.py`、`tests/test_http_client.py`。
必要なら初回コミット `f86d439` から取り出せる(例: `git show f86d439:plugin/sam3-magic-wand/sam3wand/ui.py`)。
特に旧 `ui.py` のキャンバス操作(点・矩形・ズーム・プレビュー描画)と `client.py` の
設定保存(`config_dir` / `load_config` / `save_config`)はロジックの参考になる。

### 2.3 検証済み / 未検証

- 検証済み: エンジンの単体テスト(mock エンジン、偽 torch / 偽 sam3 を使った sam31 の接着コード)、
  `SelectionDocument`、旧 GTK UI の操作(Xvfb 上)。
- **未検証**: 実 GPU・実モデルでの推論、実 Krita 上での動作(この開発環境には GPU も Krita も無い)。
  `download.pytorch.org` がプロキシで遮断されており torch もインストールできない。

---

## 3. 目標アーキテクチャ(Krita)

```
Krita (Windows, 公式インストーラ)
 └─ Python プラグイン sam3_magic_wand  (%APPDATA%\krita\pykrita\)
     ├─ Extension: アクション「SAM3 マジックワンド」(トグル、ショートカット割当可)
     ├─ CanvasTool: キャンバス widget に eventFilter を装着 → クリック/ドラッグを横取り
     │    ├─ 画面座標 → 画像ピクセル座標の変換(View の変換行列)
     │    └─ オーバーレイ widget(点・矩形・ホバー表示)
     ├─ Docker(ツールオプション相当、Krita 本体ウィンドウ内にドッキング)
     │    操作モード、感度、テキストプロンプト、オブジェクト一覧、仕上げ設定
     ├─ SelectionDocument(プロンプト履歴、undo/redo)
     └─ Backend
          ├─ (A) インプロセス: Krita の Python に torch/sam3 を読み込み Service を直接呼ぶ
          └─ (B) 子プロセス: python -m sam3_wand_engine --stdio
                 stdin/stdout のパイプのみ(ポート無し)。Krita 終了で自動終了
```

- 選択結果は **Krita ネイティブの選択範囲**(`Document.setSelection`)に反映 → 蟻の行進表示、
  Krita の undo 履歴、他の選択ツールとの併用がそのまま使える。別ウィンドウは一切出さない(R3)。
- HTTP サーバーは作らない(R4)。(B) の子プロセスはプラグインの内部実装であり、
  ポートを開かずパイプでのみ通信する。ユーザーが起動・停止を意識することはない。
- モデルは最初の使用時に読み込み、Krita 終了まで保持(R6)。

### 3.1 Backend の選択方針

1. Krita 同梱 Python のバージョンとビルド(`sys.version` に `MSC` を含むか)を起動時に確認。
2. 設定された venv(セットアップスクリプトが作成)の Python バージョンが一致すれば
   `site-packages` を `sys.path` に追加して (A) を試す。
3. import 失敗・バージョン不一致なら (B) にフォールバック。
   **Windows では (B) を既定にするのが安全**(Krita の Qt/DLL と torch の CUDA DLL の衝突、
   Krita の GUI スレッドでの GIL 競合を避けられる)。(A) は設定で選べるオプション扱いが妥当。

> 未確認事項: Windows 版 Krita 同梱 Python の正確なバージョン(3.10 系と推定)。
> 依存は別リポジトリ(krita-deps-management)にあり、この環境では確認できなかった。
> `sam3` のソースは Python 3.10 の構文で問題なくパースできることは確認済み。

### 3.2 stdio ワーカープロトコル(案)

- フレーム: `uint32 LE ヘッダ長` + `JSON ヘッダ(UTF-8)` + `uint32 LE ペイロード長` + `バイナリペイロード`。
- リクエスト: `{"id": n, "method": "health"|"add_image"|"compose"|"hittest"|"release"|"shutdown", "params": {...}}`
  - `add_image`: ペイロード = 生 RGBA/RGB バイト(`width/height/channels` はヘッダ)。
    `image_id` は `protocol.image_id()` と同じ sha1。既にあれば再送不要(`has_image` 相当)。
  - `compose`: `Service.compose()` の引数をそのまま渡す。マスクは base64 ではなく
    **ペイロードに生バイト**で返す(JSON 内 base64 はやめて効率化)。
- レスポンス: `{"id": n, "ok": true, "result": {...}}` / `{"id": n, "ok": false, "error": "...", "code": 400|404|500}`。
- ワーカーは単一スレッドで順次処理(`Service` 内部の executor がもともと単一スレッド)。
- プラグイン側は QProcess または `subprocess.Popen` + 読み取りスレッドで非同期処理。
  連続クリック時は **最新のリクエストだけ残して古いものは捨てる**(コアレス)。
- stdout はプロトコル専用。ログは stderr → プラグインがファイルに保存。
- 親プロセス監視: stdin が EOF になったら即終了(Krita 強制終了時の孤児化防止)。

---

## 4. Krita API 調査結果(KDE/krita master, libkis)

| 用途 | API | 備考 |
|------|-----|------|
| メインウィンドウ | `Krita.instance().activeWindow().qwindow()` | QMainWindow |
| アクティブビュー | `Window.activeView()`、シグナル `activeViewChanged` | |
| アクション登録 | `Window.createAction(id, text, menuLocation="tools/scripts")` | Extension.createActions 内で |
| 座標変換 | `View.flakeToCanvasTransform()`、`View.flakeToImageTransform()`、`View.flakeToDocumentTransform()` | **Krita 5.2 以降**。回転・反転は含まない |
| 回転/反転/ズーム | `View.canvas().rotation()`、`.mirror()`、`.zoomLevel()` | 回転・反転時は自前で補正が必要 |
| 画像取得 | `Document.projection(x, y, w, h) -> QImage`、`Document.pixelData(...)`、`Node.projectionPixelData(...)` | 結合サンプリング=projection、アクティブレイヤー=Node |
| 色空間 | `Document.colorModel()`、`colorDepth()` | RGBA/U8 以外は projection(QImage)経由で 8bit 化するのが簡単 |
| 選択範囲取得 | `Document.selection()` | 無ければ None |
| 選択範囲設定 | `Document.setSelection(Selection)` | Krita の undo コマンドとして積まれる |
| 選択範囲生成 | `Selection()` → `setPixelData(QByteArray, x, y, w, h)` | 8bit 1ch のマスクを書き込む |
| 選択演算 | `Selection.add/subtract/intersect/replace/symmetricDifference`、`grow/shrink/feather/smooth/invert` | Krita 側でも後処理可能 |

座標変換(ウィジェット座標 `p` → 画像ピクセル):

```python
f2c = view.flakeToCanvasTransform()
f2i = view.flakeToImageTransform()
inv, ok = f2c.inverted()
img_pt = f2i.map(inv.map(QPointF(p)))
```

キャンバス widget の探し方: `qwindow()` 内の `QMdiArea.activeSubWindow()` の子孫から
`QOpenGLWidget`(KisOpenGLCanvas2)または `KisQPainterCanvas` を探す。ビュー切替
(`activeViewChanged`)・サブウィンドウ切替のたびに eventFilter を付け直す。

### 4.1 Krita の慣習に合わせた操作仕様

| 操作 | 動作 |
|------|------|
| クリック | 前景点(現在のオブジェクトに追加、無ければ新規) |
| 右クリック / Ctrl+クリック | 背景点(除外) |
| ドラッグ | 矩形プロンプト |
| Shift + 操作 | 新規オブジェクト(追加) — Krita の「選択に追加」と同じ修飾キー |
| Alt + 操作 | 新規オブジェクト(減算) |
| Shift+Alt + 操作 | 新規オブジェクト(交差) |
| Backspace | 最後のプロンプトを取り消し(`remove_last_prompt`) |
| Ctrl+Z / Ctrl+Shift+Z | ツール有効中はセッション内 undo/redo、確定後は Krita 本体の undo |
| Enter | 確定(セッション終了、Krita 選択範囲として残す) |
| Esc | キャンセル(セッション開始前の選択範囲に戻す) |
| ホイール・Space ドラッグ・中ボタン | **横取りしない**(Krita のパン/ズームをそのまま使う) |
| ペンタブレット | `QTabletEvent` も横取りし、押下=クリックとして扱う |

- ツール有効中は点・矩形をオーバーレイに描画、選択範囲は Krita の蟻の行進でライブ表示。
- 推論中もキャンバス操作は止めない(非同期)。最新の結果だけを反映。
- Docker の「説明で選択」欄にテキスト(英語)を入れると SAM 3.1 の概念検出で全インスタンスを選択。
  インスタンスはオーバーレイ上のクリックでオン/オフ(`toggle_instance` / `hittest`)。

---

## 5. SAM 3.1 実装メモ(`engines/sam31.py` に反映済み)

- ビルダ: `sam3.model_builder.build_sam3_multiplex_video_predictor(checkpoint_path, bpe_path,
  max_num_objects, multiplex_count, use_fa3, use_rope_real, compile, warm_up,
  session_expiration_sec, default_output_prob_thresh, async_loading_frames)`。
  `async_loading_frames=False`、`image_only_det_thresh = concept_threshold`。
- `.cuda()` がハードコードされているため **CUDA 必須**(CPU 不可)。
- `handle_request` の型: `start_session`(`resource_path=[PIL.Image]` で画像専用モード)、
  `add_prompt`(点は相対座標 + `obj_id` → tracker、テキスト/矩形 → detector の概念検出でセッションがリセットされる)、
  `remove_object`、`close_session`。そのため画像ごとに **対話用・概念用の 2 セッション** を開いている。
- tracker 用の矩形は角の 2 点(ラベル 2/3)として渡す。
- 出力: `out_obj_ids`, `out_probs`, `out_binary_masks`, `out_boxes_xywh`。
- multiplex の `add_new_points` は低解像度ロジットを返さない(`low_res_masks=None`)ので、
  `object.__setattr__(tracker_model, "add_new_points", hook)` でフックしてフル解像度ロジットを取得し、
  長辺 1536 に縮小、float16 でキャッシュ。取得できない場合は二値マスクを ±8 のロジットとして代用。
- 推論は bf16 autocast。FlashAttention 3 は `flash_attn_interface` があれば使用(`--fa3 auto`)。
- 追加依存: `einops psutil pycocotools scipy "setuptools<81"`(pkg_resources)、
  `triton`(Windows は `triton-windows`)、opencv は任意。
- チェックポイント探索順: `SAM3_CHECKPOINT` 環境変数 → `./models/` → `~/.cache/sam3-magic-wand/`。

---

## 6. GIMP を断念した理由(再検討不要)

- GIMP 3.x の libgimp には **プラグインがツールを追加する API、キャンバスのクリックを受け取る API、
  表示の座標変換を得る API が存在しない**(master 3.3.1 のソースで確認)。→ R3/R7 不可。
- Windows 版 GIMP のプラグイン用 Python は MSYS2 ビルドで、PyTorch(MSVC ビルド)を読み込めない。
  → インプロセス推論不可。
- 以前「GIMP の Python を torch 対応の Python に差し替えられる」と説明したのは誤りで、訂正済み。

---

## 7. 残作業(優先順)

1. **エンジンの CLI を stdio ワーカーに書き換え**: `engine/sam3_wand_engine/worker.py` を新設し §3.2 を実装。
   `__main__.py` は `--stdio`(既定)・`--check`(CUDA/モデル/依存の診断)・`--engine mock` を持つ形に。
   `pyproject.toml` の name を `sam3-wand-engine` に、`[project.scripts]` を更新。
2. **Krita プラグイン本体**(`krita/`):
   - `sam3_magic_wand.desktop`(`X-KDE-Library=sam3_magic_wand`、`X-Python-2-Compatible=false` 等)
   - `__init__.py`: `Krita.instance().addExtension(...)`、`addDockWidgetFactory(...)`
   - `qt_compat.py`: PyQt5(Krita 5.x)/ PyQt6(Krita 6 系)両対応
   - `extension.py`: トグルアクション、ビュー切替追従
   - `canvas_tool.py`: eventFilter、座標変換、オーバーレイ、§4.1 の操作
   - `docker.py`: 設定 UI(日本語化は `i18n.py`)
   - `backend.py`: §3.1 の (A)/(B) 切替、非同期・コアレス、エラー表示(Docker 内のステータス行)
   - `config.py`: venv パス、チェックポイント、Backend 方式、後処理設定の保存
     (`Krita.instance().readSetting/writeSetting` を使うのが Krita 流)
   - 画像取得: 既定は「結合サンプリング」= `Document.projection`。アクティブレイヤーのみも選択可。
     画像サイズが大きい場合は `image_id` で再送を省く(ドキュメント変更検知は `modified` やハッシュで)。
   - 選択反映: `compose(output.mode="full")` の結果を `Selection.setPixelData` → `Document.setSelection`。
     ライブ更新時に Krita の undo 履歴が膨らむのを避けるため、
     **ツール有効中の更新は 1 つの undo 単位にまとめる**方法を要調査
     (候補: 確定時のみ `setSelection`、それまではオーバーレイでプレビュー表示)。
3. **Windows セットアップスクリプト** `scripts/setup_windows.ps1`:
   Krita のインストール先と同梱 Python のバージョン検出 → 同バージョンの Python で venv 作成 →
   torch(CUDA 版、`download.pytorch.org` のインデックス)・sam3(git)・追加依存・`triton-windows` を導入 →
   `engine` を `pip install` → プラグインを `%APPDATA%\krita\pykrita\` にコピー →
   Krita の「Python プラグインマネージャー」で有効化する手順を表示。
   チェックポイント(`sam3.1_multiplex.pt`)は Hugging Face の利用規約同意が必要なため手動配置を案内。
4. **テスト**: worker のフレーミング(mock エンジンで往復)、座標変換の純関数部分、
   backend のコアレス動作。Qt 部分は可能なら PyQt5 + Xvfb で eventFilter を合成イベントで確認。
5. **README.md**(日本語)を Krita 版として全面書き換え。`docs/protocol.md` を stdio 版に置換。
6. `i18n.py` の GIMP/サーバー前提の文言を削除・置換。

---

## 8. リスク・未確定事項

- Krita 同梱 Python のバージョン・ビルド(§3.1)。(B) を既定にすれば影響は限定的。
- `flakeTo*Transform` は Krita 5.2 未満に無い → 5.2 未満は非対応と明記。
- キャンバス回転・反転時の座標補正(変換に含まれない)。最初は「回転/反転中は警告」でも可。
- Krita の undo 履歴との統合方法(§7-2)。
- GPU メモリ: SAM 3.1 + 画像 4 枚 LRU。8GB 未満の GPU では `max_images` を下げる設定が必要かも。
- SAM 3 のモデル利用は SAM License に従う(LICENSE に注記済み)。

---

## 9. 開発環境・運用ルール

- 作業ブランチ: `claude/beautiful-brown-j7u07z`(ここにコミット・push)。PR はユーザーの指示があるまで作らない。
- コミットメッセージ末尾:
  ```
  Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
  Claude-Session: https://claude.ai/code/session_014sG5XK2YbKEApP1aPYGf78
  ```
- テスト実行: `python3 -m pytest -q`(`tests/conftest.py` が `engine/` と `krita/` を `sys.path` に追加)。
- 開発コンテナのネットワーク制限: `download.pytorch.org` は不可(torch 導入不可)。
  `git clone` で公開リポジトリ(facebookresearch/sam3、KDE/krita)は取得可能。
- ユーザーとのやり取りは日本語。
