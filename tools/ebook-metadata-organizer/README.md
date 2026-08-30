# 電子書籍メタデータ整理ツール

自分が**正規に購入・入手したDRMフリーのPDF / EPUBファイル**に、タイトル・著者・
出版社・出版日・版(第◯版/第◯刷など)をファイル自体のメタデータとして埋め込み、
わかりやすいファイル名にリネームして指定フォルダへ保存するローカルWebアプリです。

テキスト層を持たない(スキャン画像のみの)PDFに対しては、OCR(`ocrmypdf` +
Tesseract、日本語・英語対応)でテキスト層を追加し検索・コピー可能にします。

## 対象外の用途について

このツールは **Kindleなど配信アプリのDRMを回避する目的では使用できません**。
入力は最初からDRMがかかっていないPDF/EPUBファイルのみを想定しています。

## 必要なもの

- Python 3.9以上
- OCRを使う場合: Tesseract OCR、Ghostscript(`ocrmypdf`の実行に必要)

### Tesseract / Ghostscript のインストール

- macOS (Homebrew): `brew install tesseract tesseract-lang ghostscript`
- Windows: [Tesseract公式インストーラ](https://github.com/UB-Mannheim/tesseract/wiki)を導入し、
  インストール時に日本語(jpn)データを追加。Ghostscriptは
  [公式サイト](https://ghostscript.com/releases/gsdnld.html)からインストールし、PATHを通す。
- Ubuntu/Debian: `sudo apt install tesseract-ocr tesseract-ocr-jpn ghostscript`

OCRを使わない(EPUBのみ、またはPDFにOCRをかけない)場合はこの手順は不要です。

## セットアップ

```bash
cd tools/ebook-metadata-organizer
python3 -m venv .venv

# macOS/Linux
./.venv/bin/pip install -r requirements.txt

# Windows (PowerShell)
.venv\Scripts\pip install -r requirements.txt
```

## 起動

```bash
# macOS/Linux
./.venv/bin/python app.py

# Windows
.venv\Scripts\python app.py
```

起動後、ブラウザで **http://127.0.0.1:5000** を開いてください。
このアプリはローカル(自分のPC)でのみ動作し、外部にファイルを送信しません。

## 使い方

1. ブラウザにPDF/EPUBファイルをドラッグ&ドロップ(複数可)
2. 自動で読み取れたタイトル・著者・出版社・出版日・版が表示されるので、
   不足分や誤りを手動で修正・入力する(**タイトル・著者・出版社は必ず入力**)
3. スキャン画像のみのPDFには「OCRをかける」チェックが自動で表示されるので、
   必要に応じてチェックを入れる
4. 保存先フォルダ(このPC上の絶対パス)を入力
5. 「このファイルを処理」または「全てのファイルを処理」をクリック
6. メタデータが埋め込まれ、`タイトル_著者_出版社_出版日_版.拡張子` という
   ファイル名で指定フォルダに保存される

## メタデータの埋め込み先

- **PDF**: 標準のDocInfo(Title/Author/Publisher/PublicationDate/Edition/Keywords)と
  XMP(dc:title/dc:creator/dc:publisher/dc:date)の両方に書き込みます。
  多くのPDFビューア(Adobe Acrobat、Preview、各種PDFリーダー)のプロパティ画面で
  確認できます。
- **EPUB**: OPFファイル内の`dc:title` / `dc:creator` / `dc:publisher` / `dc:date`
  および版情報用の`<meta name="edition">`を書き換えます。

## 制限事項

- 出版日・版(第◯版/第◯刷)は、ファイル自体に元々含まれていないことが多いため、
  自動抽出できない場合は空欄になります。奥付などを見ながら手動で入力してください。
- OCRは処理に時間がかかります(ページ数・PC性能に依存)。
- アップロードしたファイルは一時フォルダ(OS標準の一時ディレクトリ)に保存され、
  処理完了後もサーバーを再起動するまで残ります。機密性の高い書籍を扱う場合は
  処理後に一時フォルダを手動で確認・削除してください。
