"""PDF / EPUB のメタデータ抽出・埋め込みユーティリティ。

対象は DRM フリーで正規入手した PDF / EPUB ファイル。
タイトル・著者・出版社・出版日・版(第◯版/第◯刷など)を
ファイル自体のメタデータとして読み書きする。
"""
from __future__ import annotations

import re
import shutil
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

import pikepdf
from lxml import etree
from pypdf import PdfReader

OPF_NS = "http://www.idpf.org/2007/opf"
DC_NS = "http://purl.org/dc/elements/1.1/"
CONTAINER_NS = "urn:oasis:names:tc:opendocument:xmlns:container"

NSMAP_OPF = {"opf": OPF_NS, "dc": DC_NS}


@dataclass
class BookMetadata:
    title: str = ""
    author: str = ""
    publisher: str = ""
    pub_date: str = ""
    edition: str = ""

    def is_empty(self) -> bool:
        return not any([self.title, self.author, self.publisher, self.pub_date, self.edition])


@dataclass
class InspectResult:
    file_type: str  # "pdf" or "epub"
    metadata: BookMetadata
    needs_ocr: bool = False
    page_count: int | None = None
    sample_text_chars: int = 0
    warnings: list[str] = field(default_factory=list)


# ---------------------------------------------------------------------------
# PDF
# ---------------------------------------------------------------------------

def _pdf_needs_ocr(reader: PdfReader, sample_pages: int = 5) -> tuple[bool, int]:
    """テキスト層がほぼ無いPDF(スキャン画像のみ)かどうかを判定する。"""
    total_chars = 0
    checked = 0
    for page in reader.pages[:sample_pages]:
        try:
            text = page.extract_text() or ""
        except Exception:
            text = ""
        total_chars += len(text.strip())
        checked += 1
    avg = total_chars / max(checked, 1)
    return avg < 20, total_chars


def inspect_pdf(path: Path) -> InspectResult:
    warnings: list[str] = []
    try:
        reader = PdfReader(str(path))
    except Exception as exc:  # noqa: BLE001
        return InspectResult(
            file_type="pdf",
            metadata=BookMetadata(),
            warnings=[f"PDFを読み込めませんでした: {exc}"],
        )

    info = reader.metadata or {}

    def get(key: str) -> str:
        val = info.get(key)
        return str(val) if val else ""

    meta = BookMetadata(
        title=get("/Title"),
        author=get("/Author"),
        publisher=get("/Publisher") or get("/Subject"),
        pub_date=get("/PublicationDate") or _clean_pdf_date(get("/CreationDate")),
        edition=get("/Edition"),
    )

    needs_ocr, sample_chars = _pdf_needs_ocr(reader)
    if reader.is_encrypted:
        warnings.append("PDFが暗号化されています。先にパスワードを解除してください。")

    return InspectResult(
        file_type="pdf",
        metadata=meta,
        needs_ocr=needs_ocr,
        page_count=len(reader.pages),
        sample_text_chars=sample_chars,
        warnings=warnings,
    )


def _clean_pdf_date(raw: str) -> str:
    """PDFの D:YYYYMMDDHHmmSS 形式を YYYY-MM-DD に変換(可能な場合)。"""
    m = re.match(r"D:(\d{4})(\d{2})(\d{2})", raw or "")
    if not m:
        return ""
    return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"


def embed_pdf_metadata(src: Path, dst: Path, meta: BookMetadata) -> None:
    keywords = " / ".join(
        filter(
            None,
            [
                f"出版社: {meta.publisher}" if meta.publisher else "",
                f"出版日: {meta.pub_date}" if meta.pub_date else "",
                f"版: {meta.edition}" if meta.edition else "",
            ],
        )
    )

    with pikepdf.open(str(src)) as pdf:
        di = pdf.docinfo
        if meta.title:
            di["/Title"] = meta.title
        if meta.author:
            di["/Author"] = meta.author
        if meta.publisher:
            di["/Publisher"] = meta.publisher
        if meta.pub_date:
            di["/PublicationDate"] = meta.pub_date
        if meta.edition:
            di["/Edition"] = meta.edition
        if keywords:
            di["/Keywords"] = keywords

        with pdf.open_metadata() as xmp:
            if meta.title:
                xmp["dc:title"] = meta.title
            if meta.author:
                xmp["dc:creator"] = [meta.author]
            if meta.publisher:
                xmp["dc:publisher"] = [meta.publisher]
            if meta.pub_date:
                xmp["dc:date"] = [meta.pub_date]

        pdf.save(str(dst))


# ---------------------------------------------------------------------------
# EPUB
# ---------------------------------------------------------------------------

def _find_opf_path(zf: zipfile.ZipFile) -> str:
    container = zf.read("META-INF/container.xml")
    root = etree.fromstring(container)
    rootfile = root.find(f".//{{{CONTAINER_NS}}}rootfile")
    if rootfile is None:
        raise ValueError("container.xml に rootfile が見つかりません")
    return rootfile.get("full-path")


def inspect_epub(path: Path) -> InspectResult:
    warnings: list[str] = []
    try:
        with zipfile.ZipFile(path) as zf:
            opf_path = _find_opf_path(zf)
            opf_xml = zf.read(opf_path)
    except Exception as exc:  # noqa: BLE001
        return InspectResult(
            file_type="epub",
            metadata=BookMetadata(),
            warnings=[f"EPUBを読み込めませんでした: {exc}"],
        )

    root = etree.fromstring(opf_xml)
    md = root.find(f"{{{OPF_NS}}}metadata")

    def dc_text(tag: str) -> str:
        if md is None:
            return ""
        el = md.find(f"{{{DC_NS}}}{tag}")
        return (el.text or "").strip() if el is not None else ""

    def custom_meta(name: str) -> str:
        if md is None:
            return ""
        for el in md.findall(f"{{{OPF_NS}}}meta"):
            if el.get("name") == name or el.get("property") == name:
                return (el.get("content") or el.text or "").strip()
        return ""

    meta = BookMetadata(
        title=dc_text("title"),
        author=dc_text("creator"),
        publisher=dc_text("publisher"),
        pub_date=dc_text("date"),
        edition=custom_meta("edition") or custom_meta("dcterms:hasVersion"),
    )

    return InspectResult(file_type="epub", metadata=meta, needs_ocr=False, warnings=warnings)


def embed_epub_metadata(src: Path, dst: Path, meta: BookMetadata) -> None:
    shutil.copyfile(src, dst)

    with zipfile.ZipFile(src) as zf:
        opf_path = _find_opf_path(zf)
        opf_xml = zf.read(opf_path)
        names = zf.namelist()
        infos = zf.infolist()

    root = etree.fromstring(opf_xml)
    md = root.find(f"{{{OPF_NS}}}metadata")
    if md is None:
        raise ValueError("EPUBのOPFに<metadata>要素が見つかりません")

    def set_dc(tag: str, value: str) -> None:
        if not value:
            return
        el = md.find(f"{{{DC_NS}}}{tag}")
        if el is None:
            el = etree.SubElement(md, f"{{{DC_NS}}}{tag}")
        el.text = value

    set_dc("title", meta.title)
    set_dc("creator", meta.author)
    set_dc("publisher", meta.publisher)
    set_dc("date", meta.pub_date)

    if meta.edition:
        for el in list(md.findall(f"{{{OPF_NS}}}meta")):
            if el.get("name") == "edition":
                md.remove(el)
        meta_el = etree.SubElement(md, f"{{{OPF_NS}}}meta")
        meta_el.set("name", "edition")
        meta_el.set("content", meta.edition)

    new_opf_bytes = etree.tostring(root, xml_declaration=True, encoding="UTF-8", standalone=True)

    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(dst, "w") as zout:
        for info in zin.infolist():
            data = zin.read(info.filename)
            if info.filename == opf_path:
                data = new_opf_bytes
            compress_type = zipfile.ZIP_STORED if info.filename == "mimetype" else zipfile.ZIP_DEFLATED
            zout.writestr(info, data, compress_type=compress_type)
