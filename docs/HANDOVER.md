# 引継ぎ仕様書 — Krita SAM3 Magic Wand

最終更新: 2026-12-13 / ブランチ: `claude/inspiring-feynman-uqg7n7`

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

## 2. 現在のリポジトリ状態(実装完了・実機未検証)

### 2.1 構成

```
engine/                      推論エンジン(Krita 非依存、Python 3.12 + numpy/scipy/pillow (+ torch/sam3))
  pyproject.toml             sam3-wand-engine 2.0.0、スクリプト sam3-wand-engine
  sam3_wand_engine/
    __main__.py              --stdio(既定、Krita の子プロセス)/ --check(診断)/ --engine mock
    worker.py                stdin/stdout ワーカー(stdout 保護、EOF で終了)
    wire.py                  フレーミング(純 Python)※ krita/sam3_magic_wand/wire.py と同一内容(テストで検査)
    service.py               画像 LRU・ロジット/概念キャッシュ・object_mask(物体単位・外接矩形で切り抜き)
                             ・縮小入力(full_size)・類似選択(seed_points)・旧 compose
    imaging.py               リサイズ(切り抜き付きバイリニア)・後処理
    protocol.py              image_id / plane エンコード(compose 用)/ decode_image_body
    engines/base.py, mock.py, sam31.py   sam31: prepare(埋め込みの先行計算)・セッション失効時の再作成
krita/
  sam3_magic_wand.desktop    Python プラグイン定義
  sam3_magic_wand/
    __init__.py, extension.py  アクション(ツール>スクリプト、トグル)・Docker 登録
    tool.py                  キャンバス操作の中核(アプリ全体 eventFilter、セッション、選択反映)
    overlay.py               キャンバスに重ねる透明 widget(ホバー・点・矩形・状態バブル)
    backend.py               エンジン子プロセス管理(パイプ、読み書きスレッド、slot によるコアレス)
    kritaglue.py             libkis ヘルパ(キャンバス検出・座標変換・画像取得・Selection)
    docker.py                Docker UI(WandPanel)
    config.py                設定(kritarc)、venv 自動検出、子プロセス用環境変数の掃除
    document.py              SelectionDocument(プロンプト履歴・undo/redo、seed_points)
    qt_compat.py             PyQt5/PyQt6 両対応
    i18n.py                  日本語 UI
    Manual.html
scripts/setup_windows.ps1    venv 作成・PyTorch(CUDA)/sam3/triton-windows/engine 導入・プラグイン配置・チェックポイント配置・診断
scripts/setup_linux.sh       同 Linux 版(--mock で GPU 無し確認用)
tests/                       pytest 60 passed / 1 skipped(torch 無しの補間同等性のみ skip)
  fake_krita.py              libkis 同名 API の代替(Qt イベントで通し試験するため)
  test_krita_tool.py         オフスクリーン Qt + 実子プロセス(mock エンジン)で操作を通し試験
  test_worker.py / test_service.py / test_sam31_glue.py / test_document.py / test_imaging.py / test_no_server.py
docs/protocol.md             stdio プロトコル仕様
```

### 2.2 検証済み / 未検証

- 検証済み(この環境): 全テスト。setup_linux.sh --mock による venv 作成 → インストール済みプラグインが venv を
  自動検出 → 子プロセス起動 → クリックで選択、まで通しで確認。オーバーレイ描画をオフスクリーンで画像化して目視確認。
- 網羅チェック(2 回目)で追加検証: SAM 3 実ソースとの突き合わせ(handle_request の各フィールド、矩形=ラベル 2/3、
  出力キー、remove_object、オブジェクト上限時の挙動)、Krita ソースとの突き合わせ(ツールアクション名=ツール ID、
  flakeTo*Transform、Document.thumbnail/projection)、ランダムイベント列ファズ(30 系列 x 250 イベント)、
  エンジン強制終了→再起動、巨大画像(16000x12000 相当)の処理時間、PyQt6 での読み込み、setup_windows.ps1 の構文解析(pwsh 7.4)。
- **未検証**: 実 Krita(5.2 / 6.x)上での動作、実 GPU・実モデル(sam3.1_multiplex.pt)での推論、
  setup_windows.ps1 の実行(この環境は Windows・GPU・Krita 無し、download.pytorch.org 不可)。

---

## 3. アーキテクチャ(実装済み)

```
Krita (Windows, 公式インストーラ)
 └─ Python プラグイン sam3_magic_wand  (%APPDATA%\krita\pykrita\) — PyQt のみ使用、numpy 不要
     ├─ Extension: アクション sam3_magic_wand_toggle(ツール>スクリプト、チェック式、ショートカット割当可)
     ├─ MagicWandTool(tool.py)
     │    ├─ オン中だけ QApplication に eventFilter を装着(Krita はフォーカス毎に canvas の filter を
     │    │   付け直すので、canvas 自体への装着では先頭を保てない)
     │    ├─ キャンバス上の左/右ボタン・ドラッグ・タブレット・一部キーのみ横取り。他は素通し
     │    ├─ 座標: image→widget = flakeToImageTransform().inverted() * flakeToCanvasTransform()
     │    │   (flakeToWidget は回転・反転を含むので補正不要。旧版の記述は誤り)
     │    └─ Overlay(canvas の子 widget、マウス透過)
     ├─ Docker(WandPanel): モード・感度・ホバー・サンプル・説明で選択・オブジェクト一覧・仕上げ・エンジン設定
     └─ EngineClient(backend.py) ─ パイプ ─ python -m sam3_wand_engine --stdio(venv の Python 3.12)
```

- 選択: クリック毎に `object_mask(mode=full)` で **その物体だけ** を推論し、外接矩形に切り抜いたアルファを受信 →
  `Selection.setPixelData` → セッション開始時の選択範囲(置換なら空)に `add/subtract/intersect` で合成 →
  `Document.setSelection`(Undo 1 ステップ)。変更の無い物体はプラグイン側の Selection キャッシュを再利用。
- セッション: 普通のクリックで開始(置換)。Shift/Alt 付きクリックはセッション内に物体を追加(セッションが無ければ
  現在の選択範囲を土台に開始)。右/Ctrl クリックは直前の物体を修正。Enter で確定、Esc で開始前に戻す。
  ドキュメント・画像・選択範囲が外部で変わった(他ツール・Ctrl 系ショートカット)と判定したらセッションを終了。
- 画像: 96px サムネイルの CRC で変更検知し、変わったときだけ全体を取得(結合=Document.projection、
  アクティブレイヤー=Node.projectionPixelData(BGRA))。最大辺 4096 px 超は縮小して送り、結果は元解像度で返す。
- ホバー: マウス停止 30ms 後に `object_mask(mode=preview, ephemeral)` を最低優先度で送る(slot で最新のみ)。
- 「類似をすべて」: クリック→その物体の bbox を SAM 3.1 の概念プロンプト(見本矩形)にして全インスタンス。
- ツール切替: オン時に Krita の標準マジックワンド(KisToolSelectContiguous)をアクティブにし、
  他ツールのアクション(名前が CamelCase で "Tool" を含む)発火やツールボックスのクリックで自動オフ。
- エンジン: 初回オン時に起動しモデルを読み込み、Krita 終了まで常駐(R6)。Krita の PYTHONHOME/PYTHONPATH と
  Krita フォルダを PATH から除いた環境で起動、Windows は CREATE_NO_WINDOW。stdin EOF で自動終了。
  SAM のセッション失効(既定 20 分)は 30 日に延長し、失効時は自動で作り直す。

---

## 4. Krita API 調査結果(KDE/krita master, libkis)

| 用途 | API | 備考 |
|------|-----|------|
| メインウィンドウ | `Krita.instance().activeWindow().qwindow()` | QMainWindow |
| アクティブビュー | `Window.activeView()`、シグナル `activeViewChanged` | |
| アクション登録 | `Window.createAction(id, text, menuLocation="tools/scripts")` | Extension.createActions 内で |
| 座標変換 | `View.flakeToCanvasTransform()`、`View.flakeToImageTransform()` | **Krita 5.2 以降**。回転・反転・ズームを含む |
| 画像取得 | `Document.projection(x, y, w, h) -> QImage`、`Node.projectionPixelData(...)` | U8 RGBA はメモリ上 BGRA |
| 変更検知 | `Document.thumbnail(w, h)`、`Node.thumbnail(w, h)` | |
| 選択範囲 | `Document.selection()`、`Document.setSelection(Selection)` | setSelection は KisSetGlobalSelectionCommand(Undo 可) |
| 選択範囲生成 | `Selection()` → `setPixelData(QByteArray, x, y, w, h)` | |
| 選択演算 | `Selection.add/subtract/intersect/duplicate`、`x/y/width/height` | width 等は selectedExactRect |
| アクション | `Krita.instance().actions()`、`action(name)` | ツールのアクション名 = ツール ID |

キャンバス widget: `qwindow()` 内 `QMdiArea.activeSubWindow()` の子孫で、クラス名が
`KisOpenGLCanvas2` / `KisQPainterCanvas` のもの(無ければ Kis*Canvas* の QOpenGLWidget)。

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
- `max_num_objects` に達すると multiplex の `add_sam2_new_points` は警告を出して `outputs=None` を返す
  (tracker は呼ばれない)。黙って空の選択にならないよう、エンジンはこれをエラーにしてセッションを作り直す。
- `sam3_tracker_utils` が `sam3.model.edt`(`import triton`)を読み込み時に import するので triton は必須。
  setup_windows.ps1 は torch 2.N に合う `triton-windows>=3.(N-4),<3.(N-3)` を入れる。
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

## 7. 残作業(実機での確認が中心)

1. **実 Krita での確認**(Windows 公式版 5.2.x、可能なら 6.x):
   - アプリ全体 eventFilter でクリックが Krita の標準ワンドに届かないこと、パン/ズーム/回転が妨げられないこと
   - Windows Ink / WinTab のペン入力(TabletPress が来るか、合成マウスイベントの抑止)
   - OpenGL キャンバス上の子 widget オーバーレイが正しく合成されるか(駄目なら canvas の親に兄弟として置く)
   - ツールボックスのクリック・ツールショートカットで自動オフになるか(アクション名の判定)
   - `Selection()` を新規作成して `setSelection` した選択範囲の境界・Undo の挙動
2. **実 GPU での確認**: `python -m sam3_wand_engine --check`、初回読み込み時間、クリック応答時間、
   ホバーの負荷、GPU メモリ(8GB 以下なら `--max-images 1` を extra_args に)。
   `sam31.py` のロジット取得フック(add_new_points)が実モデルで機能するか(失敗時は二値マスクに自動フォールバック)。
3. setup_windows.ps1 の実行確認(py ランチャ検出、triton-windows、sam3 の zip インストール)。
4. 必要なら: オブジェクト一覧から個別の感度・演算変更、インスタンス単位のオン/オフ(service.hittest は実装済み)。

---

## 8. リスク・未確定事項

- Krita 5.2 未満は非対応(flakeTo*Transform が無い)。キャンバス上にエラー表示される。
- Krita がキャンバス widget のクラス名を変えた場合は検出に失敗する(kritaglue.CANVAS_CLASSES)。
- 画像の変更検出は 96px サムネイルの CRC。`Document.thumbnail` が遅い(>50ms)巨大文書では Krita が
  キャッシュしているレイヤーのサムネイル(256px)に切り替えるため、ごく小さな編集は検出されないことがある
  (その場合もモデルが見る画像が少し古いだけで、選択範囲は現在の文書に作られる)。
- 複数ウィンドウ: アクティブでないビューのキャンバス上のイベントには反応しない。別ウィンドウのビューを
  アクティブにしてからクリックすると、そちらに付け替わる。
- アンチエイリアスされた選択から同じ物体を減算すると縁にごく薄い選択が残る(Krita 標準ツールと同じ挙動)。
- GPU メモリ: SAM 3.1 + 画像 3 枚 LRU。
- SAM 3 のモデル利用は SAM License に従う(LICENSE に注記済み)。

---

## 9. 開発環境・運用ルール

- リリース: `python scripts/build_release.py` で `dist/` に 2 つの zip(プラグインのみ / 一式)と SHA256SUMS.txt を作り、
  GitHub Releases にタグ `v<版>` で添付する。プラグイン zip は Krita の plugin_importer.py が要求する
  ディレクトリエントリ(`sam3_magic_wand/`)付き(tests/test_release.py で検査)。版は 3 か所で揃える。
- 作業ブランチ: `claude/inspiring-feynman-uqg7n7`(ここにコミット・push)。PR はユーザーの指示があるまで作らない。
- テスト実行: `python3 -m pytest -q`(`pip install numpy scipy pillow pytest PyQt5`。
  `tests/conftest.py` が `engine/`・`krita/`・`tests/` を `sys.path` に追加)。
- 開発コンテナのネットワーク制限: `download.pytorch.org` は不可(torch 導入不可)。
  `git clone` で公開リポジトリ(facebookresearch/sam3、KDE/krita)は取得可能。
- ユーザーとのやり取りは日本語。
