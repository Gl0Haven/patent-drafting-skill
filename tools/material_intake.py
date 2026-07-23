#!/usr/bin/env python3
"""Inventory patent materials, convert Office files to PDF, and render every PDF page.

Rendered pages remain PENDING until an agent or human visually inspects them.
Original source files are never modified.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import mimetypes
import os
import re
import shutil
import subprocess
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable


PDF_EXTENSIONS = {".pdf"}
WORD_EXTENSIONS = {".doc", ".docx", ".docm", ".rtf", ".odt"}
POWERPOINT_EXTENSIONS = {".ppt", ".pptx", ".pptm", ".odp"}
IMAGE_EXTENSIONS = {".bmp", ".gif", ".jpeg", ".jpg", ".png", ".tif", ".tiff", ".webp"}
TEXT_EXTENSIONS = {
    ".c", ".cc", ".cfg", ".cpp", ".csv", ".go", ".h", ".hpp", ".ini",
    ".java", ".js", ".json", ".log", ".m", ".md", ".mmd", ".py", ".r",
    ".rst", ".toml", ".ts", ".txt", ".xml", ".yaml", ".yml",
}
SPREADSHEET_EXTENSIONS = {".csv", ".xls", ".xlsx", ".xlsm", ".ods"}
MACRO_ENABLED_EXTENSIONS = {".docm", ".pptm", ".xlsm"}


class IntakeError(RuntimeError):
    """Expected material-processing failure."""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def safe_name(value: str, limit: int = 48) -> str:
    value = re.sub(r"[^0-9A-Za-z._\-\u4e00-\u9fff]+", "-", value).strip("-._")
    return (value or "material")[:limit]


def source_id(path: Path, source_sha256: str) -> str:
    resolved = os.path.normcase(str(path.resolve()))
    identity = f"{resolved}\0{source_sha256.lower()}"
    digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:12]
    return f"{safe_name(path.stem)}-{digest}"


def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(chunk_size), b""):
            digest.update(chunk)
    return digest.hexdigest()


def atomic_write_json(path: Path, value: Any) -> None:
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temporary.write_text(
            json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        temporary.replace(path)
    finally:
        if temporary.exists():
            temporary.unlink()


def is_relative_to(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def collect_files(inputs: Iterable[Path], output_dir: Path) -> list[Path]:
    collected: list[Path] = []
    seen: set[str] = set()
    for raw in inputs:
        path = raw.expanduser().resolve()
        if not path.exists():
            raise IntakeError(f"输入不存在: {path}")
        candidates = [path] if path.is_file() else sorted(p for p in path.rglob("*") if p.is_file())
        for candidate in candidates:
            if is_relative_to(candidate, output_dir):
                continue
            key = os.path.normcase(str(candidate.resolve()))
            if key not in seen:
                seen.add(key)
                collected.append(candidate)
    return collected


def command_path(name: str) -> str | None:
    found = shutil.which(name)
    if found and Path(found).suffix.lower() in {".cmd", ".bat"}:
        for folder in os.environ.get("PATH", "").split(os.pathsep):
            candidate = Path(folder) / f"{name}.exe"
            if candidate.is_file():
                return str(candidate)
    return found


def convert_with_word(source: Path, target: Path) -> None:
    if sys.platform != "win32":
        raise IntakeError("Word COM 仅适用于 Windows")
    try:
        import pythoncom  # type: ignore
        import win32com.client  # type: ignore
    except ImportError as exc:
        raise IntakeError("缺少 pywin32，无法调用 Word 导出 PDF") from exc
    pythoncom.CoInitialize()
    app = None
    document = None
    try:
        app = win32com.client.DispatchEx("Word.Application")
        app.Visible = False
        app.DisplayAlerts = 0
        try:
            app.AutomationSecurity = 3
        except Exception as exc:
            if source.suffix.lower() in MACRO_ENABLED_EXTENSIONS:
                raise IntakeError(f"无法确认 Word 宏已禁用，拒绝打开宏文件: {exc}") from exc
        document = app.Documents.Open(
            FileName=str(source), ConfirmConversions=False, ReadOnly=True, UpdateLinks=0,
            AddToRecentFiles=False, OpenAndRepair=True,
        )
        document.ExportAsFixedFormat(
            OutputFileName=str(target), ExportFormat=17, OpenAfterExport=False,
            OptimizeFor=0, Range=0, Item=0, IncludeDocProps=True, KeepIRM=True,
            CreateBookmarks=1, DocStructureTags=True, BitmapMissingFonts=True,
            UseISO19005_1=False,
        )
    except Exception as exc:
        raise IntakeError(f"Word 导出失败: {exc}") from exc
    finally:
        if document is not None:
            try:
                document.Close(False)
            except Exception:
                pass
        if app is not None:
            try:
                app.Quit()
            except Exception:
                pass
        pythoncom.CoUninitialize()


def convert_with_powerpoint(source: Path, target: Path) -> None:
    if sys.platform != "win32":
        raise IntakeError("PowerPoint COM 仅适用于 Windows")
    try:
        import pythoncom  # type: ignore
        import win32com.client  # type: ignore
    except ImportError as exc:
        raise IntakeError("缺少 pywin32，无法调用 PowerPoint 导出 PDF") from exc
    pythoncom.CoInitialize()
    app = None
    presentation = None
    try:
        app = win32com.client.DispatchEx("PowerPoint.Application")
        try:
            app.AutomationSecurity = 3
        except Exception as exc:
            if source.suffix.lower() in MACRO_ENABLED_EXTENSIONS:
                raise IntakeError(f"无法确认 PowerPoint 宏已禁用，拒绝打开宏文件: {exc}") from exc
        presentation = app.Presentations.Open(str(source), True, False, False)
        presentation.SaveAs(str(target), 32)
    except Exception as exc:
        raise IntakeError(f"PowerPoint 导出失败: {exc}") from exc
    finally:
        if presentation is not None:
            try:
                presentation.Close()
            except Exception:
                pass
        if app is not None:
            try:
                app.Quit()
            except Exception:
                pass
        pythoncom.CoUninitialize()


def convert_with_libreoffice(source: Path, target_dir: Path) -> Path:
    executable = command_path("soffice") or command_path("libreoffice")
    if not executable:
        raise IntakeError("未找到 Microsoft Office COM 或 LibreOffice 转换器")
    process = subprocess.run(
        [executable, "--headless", "--convert-to", "pdf", "--outdir", str(target_dir), str(source)],
        check=False, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=180,
    )
    generated = target_dir / f"{source.stem}.pdf"
    if process.returncode != 0 or not generated.is_file():
        detail = (process.stderr or process.stdout).strip()
        raise IntakeError(f"LibreOffice 导出失败: {detail or '未生成 PDF'}")
    return generated


def convert_office(source: Path, target: Path) -> tuple[str, list[str]]:
    failures: list[str] = []
    converters = []
    if source.suffix.lower() in WORD_EXTENSIONS:
        converters.append(("Microsoft Word COM", convert_with_word))
    elif source.suffix.lower() in POWERPOINT_EXTENSIONS:
        converters.append(("Microsoft PowerPoint COM", convert_with_powerpoint))
    for label, converter in converters:
        try:
            converter(source, target)
            if target.is_file() and target.stat().st_size > 0:
                return label, failures
        except IntakeError as exc:
            failures.append(str(exc))
    if source.suffix.lower() in MACRO_ENABLED_EXTENSIONS:
        failures.append(
            "宏文件在 Office 安全转换不可用时不回退到 LibreOffice，"
            "因为无法从本工具证明宏未执行"
        )
        raise IntakeError("；".join(failures))
    try:
        generated = convert_with_libreoffice(source, target.parent)
        if generated.resolve() != target.resolve():
            generated.replace(target)
        return "LibreOffice", failures
    except IntakeError as exc:
        failures.append(str(exc))
    raise IntakeError("；".join(failures))


def render_pdf(pdf_path: Path, material_dir: Path, dpi: int) -> dict[str, Any]:
    try:
        import fitz  # type: ignore
    except ImportError as exc:
        raise IntakeError("缺少 PyMuPDF；请安装 tools/requirements.txt") from exc
    pages_dir = material_dir / "pages"
    pages_dir.mkdir(parents=True, exist_ok=True)
    document = fitz.open(str(pdf_path))
    page_rows: list[dict[str, Any]] = []
    text_parts: list[str] = []
    try:
        for index, page in enumerate(document):
            page_no = index + 1
            text = page.get_text("text").strip()
            png_name = f"page-{page_no:04d}.png"
            pixmap = page.get_pixmap(matrix=fitz.Matrix(dpi / 72.0, dpi / 72.0), alpha=False)
            render_path = pages_dir / png_name
            pixmap.save(str(render_path))
            try:
                image_count = len(page.get_images(full=True))
            except Exception:
                image_count = None
            flags: list[str] = []
            if len(text) < 40:
                flags.append("LOW_TEXT_OR_SCANNED_PAGE")
            if page.rotation:
                flags.append("ROTATED_PAGE")
            page_rows.append({
                "page": page_no, "render": f"pages/{png_name}",
                "render_sha256": sha256_file(render_path),
                "width_points": round(page.rect.width, 2), "height_points": round(page.rect.height, 2),
                "rotation": page.rotation, "text_characters": len(text),
                "embedded_image_count": image_count, "flags": flags,
                "visual_review_status": "PENDING", "review_notes": [],
                "formula_presence": "PENDING", "formula_refs": [],
            })
            text_parts.append(f"## Page {page_no}\n\n{text}\n")
    finally:
        document.close()
    page_index_path = material_dir / "page_index.json"
    page_index_path.write_text(
        json.dumps(page_rows, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (material_dir / "extracted_text.md").write_text("\n".join(text_parts), encoding="utf-8")
    return {
        "page_count": len(page_rows), "rendered_page_count": len(page_rows),
        "visually_reviewed_page_count": 0, "visual_review_required": True,
        "visual_review_complete": False if page_rows else None,
        "pdf_sha256": sha256_file(pdf_path), "render_dpi": dpi,
        "renderer": "PyMuPDF", "renderer_version": getattr(fitz, "__version__", None),
        "low_text_or_scanned_pages": [
            row["page"] for row in page_rows
            if "LOW_TEXT_OR_SCANNED_PAGE" in row["flags"]
        ],
        "page_index": "page_index.json", "page_index_sha256": sha256_file(page_index_path),
        "extracted_text": "extracted_text.md",
        "render_directory": "pages",
    }


def inspect_image(path: Path, material_dir: Path) -> dict[str, Any]:
    try:
        from PIL import Image, ImageOps, __version__ as pillow_version
    except ImportError as exc:
        raise IntakeError("缺少 Pillow；请安装 tools/requirements.txt") from exc
    pages_dir = material_dir / "pages"
    pages_dir.mkdir(parents=True, exist_ok=True)
    rows: list[dict[str, Any]] = []
    with Image.open(path) as image:
        source_width, source_height, source_mode = image.width, image.height, image.mode
        frame_count = int(getattr(image, "n_frames", 1))
        for index in range(frame_count):
            image.seek(index)
            frame = ImageOps.exif_transpose(image.copy()).convert("RGBA")
            flattened = Image.new("RGB", frame.size, "white")
            flattened.paste(frame, mask=frame.getchannel("A"))
            png_name = f"image-{index + 1:04d}.png"
            render_path = pages_dir / png_name
            flattened.save(render_path, format="PNG")
            rows.append({
                "page": index + 1,
                "visual_item_type": "image_frame" if frame_count > 1 else "image",
                "render": f"pages/{png_name}",
                "render_sha256": sha256_file(render_path),
                "width_pixels": flattened.width,
                "height_pixels": flattened.height,
                "flags": ["ANIMATED_IMAGE_FRAME"] if frame_count > 1 else [],
                "visual_review_status": "PENDING",
                "review_notes": [],
                "formula_presence": "PENDING",
                "formula_refs": [],
            })
    page_index_path = material_dir / "page_index.json"
    page_index_path.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "width_pixels": source_width, "height_pixels": source_height,
        "mode": source_mode, "frames": frame_count,
        "page_count": len(rows), "rendered_page_count": len(rows),
        "visually_reviewed_page_count": 0, "visual_review_required": True,
        "visual_review_complete": False if rows else None,
        "renderer": "Pillow", "renderer_version": pillow_version,
        "page_index": "page_index.json", "page_index_sha256": sha256_file(page_index_path),
        "render_directory": "pages",
    }


def inspect_text(path: Path) -> dict[str, Any]:
    raw = path.read_bytes()
    text = raw.decode("utf-8-sig", errors="replace")
    return {
        "bytes": len(raw), "characters": len(text),
        "lines": text.count("\n") + (1 if text else 0),
        "replacement_characters": text.count("\ufffd"),
    }


def prepare_staging_material_dir(
    output_dir: Path, sid: str, overwrite: bool
) -> tuple[Path, Path]:
    materials_root = output_dir / "materials"
    materials_root.mkdir(parents=True, exist_ok=True)
    material_dir = materials_root / sid
    if material_dir.exists() and not overwrite:
        raise IntakeError(f"输出已存在，使用 --overwrite 重新生成: {material_dir}")
    staging_dir = materials_root / f".{sid}.staging-{uuid.uuid4().hex}"
    staging_dir.mkdir(parents=False, exist_ok=False)
    return staging_dir, material_dir


def publish_material_dir(staging_dir: Path, material_dir: Path, overwrite: bool) -> str | None:
    if not is_relative_to(staging_dir, material_dir.parent):
        raise IntakeError(f"拒绝发布不安全暂存路径: {staging_dir}")
    backup_dir: Path | None = None
    if material_dir.exists():
        if not overwrite:
            raise IntakeError(f"输出已存在，使用 --overwrite 重新生成: {material_dir}")
        backup_dir = material_dir.parent / f".{material_dir.name}.backup-{uuid.uuid4().hex}"
        material_dir.replace(backup_dir)
    try:
        staging_dir.replace(material_dir)
    except Exception:
        if backup_dir is not None and backup_dir.exists() and not material_dir.exists():
            backup_dir.replace(material_dir)
        raise
    if backup_dir is not None and backup_dir.exists():
        try:
            shutil.rmtree(backup_dir)
        except OSError:
            return str(backup_dir)
    return None


def process_file(path: Path, output_dir: Path, dpi: int, overwrite: bool) -> dict[str, Any]:
    sid = source_id(path, "UNREADABLE")
    row: dict[str, Any] = {
        "source_id": sid, "source_path": str(path), "extension": path.suffix.lower(),
        "mime_type": mimetypes.guess_type(path.name)[0],
        "status": "PENDING", "warnings": [],
    }
    staging_dir: Path | None = None
    try:
        source_stat = path.stat()
        source_hash = sha256_file(path)
        sid = source_id(path, source_hash)
        row.update({
            "source_id": sid,
            "size_bytes": source_stat.st_size,
            "source_sha256": source_hash,
            "modified_utc": datetime.fromtimestamp(
                source_stat.st_mtime, timezone.utc
            ).isoformat(timespec="seconds"),
        })
        staging_dir, material_dir = prepare_staging_material_dir(output_dir, sid, overwrite)
        suffix = path.suffix.lower()
        if suffix in PDF_EXTENSIONS:
            row["kind"] = "pdf"
            row["pdf"] = str(path)
            row["pdf_analysis"] = render_pdf(path, staging_dir, dpi)
        elif suffix in WORD_EXTENSIONS | POWERPOINT_EXTENSIONS:
            row["kind"] = "word" if suffix in WORD_EXTENSIONS else "powerpoint"
            if suffix in MACRO_ENABLED_EXTENSIONS:
                row["warnings"].append(
                    "宏已在 Office 自动化中禁用；宏生成或更新的可见内容需在可信环境中另行核验"
                )
            staging_target = staging_dir / "converted.pdf"
            target = material_dir / "converted.pdf"
            converter, failures = convert_office(path, staging_target)
            row["conversion"] = {
                "status": "SUCCESS", "converter": converter,
                "pdf": str(target), "pdf_sha256": sha256_file(staging_target),
                "converted_utc": utc_now(),
                "external_links_update_requested": False,
                "external_links_updated": (
                    False if converter == "Microsoft Word COM" else None
                ),
                "macro_execution_policy": (
                    "FORCE_DISABLED"
                    if suffix in MACRO_ENABLED_EXTENSIONS
                    else "NOT_APPLICABLE"
                ),
                "prior_failures": failures,
            }
            row["pdf_analysis"] = render_pdf(staging_target, staging_dir, dpi)
        elif suffix in IMAGE_EXTENSIONS:
            row["kind"] = "image"
            row["image_analysis"] = inspect_image(path, staging_dir)
        elif suffix in TEXT_EXTENSIONS:
            row["kind"] = "spreadsheet_text" if suffix in SPREADSHEET_EXTENSIONS else "text_or_code"
            row["text_analysis"] = inspect_text(path)
            row["content_review_required"] = True
            row["content_review_status"] = "PENDING"
            row["formula_presence"] = "PENDING"
            row["formula_refs"] = []
        elif suffix in SPREADSHEET_EXTENSIONS:
            row["kind"] = "spreadsheet"
            if suffix in MACRO_ENABLED_EXTENSIONS:
                row["warnings"].append(
                    "未执行或评估工作簿宏；宏生成或更新的内容需在可信环境中另行核验"
                )
            row["warnings"].append("需使用电子表格工具检查工作表、公式、隐藏内容和显示值")
            row["content_review_required"] = True
            row["content_review_status"] = "PENDING"
            row["formula_presence"] = "PENDING"
            row["formula_refs"] = []
        else:
            row["kind"] = "unsupported"
            raise IntakeError("不支持的文件类型；请使用专用读取工具或先转换为 PDF")
        cleanup_backup = publish_material_dir(staging_dir, material_dir, overwrite)
        staging_dir = None
        if cleanup_backup:
            row["warnings"].append(f"新证据已发布，但旧证据备份未能清理: {cleanup_backup}")
        row["status"] = "SUCCESS"
    except Exception as exc:
        if staging_dir is not None and staging_dir.exists():
            try:
                shutil.rmtree(staging_dir)
            except OSError:
                row["warnings"].append(f"暂存目录未能清理: {staging_dir}")
        row["status"] = "ERROR"
        row["error"] = str(exc)
        row["warnings"].append("不得声称已完整审阅此来源")
    return row


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="建立专利材料清单；Office 转 PDF；PDF 全页渲染并生成待审阅页面索引。"
    )
    parser.add_argument("inputs", nargs="+", type=Path, help="文件或目录，可提供多个")
    parser.add_argument("--output-dir", required=True, type=Path, help="独立输出目录；不会修改源文件")
    parser.add_argument("--dpi", type=int, default=144, help="PDF 渲染 DPI，默认 144")
    parser.add_argument("--overwrite", action="store_true", help="重建同 source_id 的已有输出")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if not 72 <= args.dpi <= 600:
        print("错误: --dpi 必须在 72 到 600 之间", file=sys.stderr)
        return 2
    output_dir = args.output_dir.expanduser().resolve()
    try:
        files = collect_files(args.inputs, output_dir)
    except IntakeError as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 2
    if not files:
        print("错误: 没有找到可处理文件", file=sys.stderr)
        return 2
    try:
        identities = [(path, source_id(path, sha256_file(path))) for path in files]
    except OSError as exc:
        print(f"错误: 无法读取输入以建立内容身份: {exc}", file=sys.stderr)
        return 2
    if not args.overwrite:
        conflicts = [
            output_dir / "materials" / sid
            for path, sid in identities
            if (output_dir / "materials" / sid).exists()
        ]
        if conflicts:
            print("错误: 以下输出已存在；未写入任何结果。如需重建请显式使用 --overwrite:", file=sys.stderr)
            for conflict in conflicts:
                print(f"  {conflict}", file=sys.stderr)
            return 2
    output_dir.mkdir(parents=True, exist_ok=True)
    rows = [process_file(path, output_dir, args.dpi, args.overwrite) for path in files]
    pdf_pages = sum(row.get("pdf_analysis", {}).get("page_count", 0) for row in rows)
    image_items = sum(row.get("image_analysis", {}).get("page_count", 0) for row in rows)
    visual_items = pdf_pages + image_items
    content_review_sources = sum(
        row.get("status") == "SUCCESS" and row.get("content_review_required") is True
        for row in rows
    )
    formula_triage_items = visual_items + content_review_sources
    manifest = {
        "schema_version": 5, "created_utc": utc_now(), "output_directory": str(output_dir),
        "generator": {"name": "material_intake.py", "python": sys.version.split()[0], "render_dpi": args.dpi},
        "source_count": len(rows),
        "successful_source_count": sum(row["status"] == "SUCCESS" for row in rows),
        "error_source_count": sum(row["status"] == "ERROR" for row in rows),
        "pdf_page_count": pdf_pages, "visual_item_count": visual_items,
        "visually_reviewed_page_count": 0, "visually_reviewed_item_count": 0,
        "visual_review_complete": False if visual_items else None,
        "content_review_required_source_count": content_review_sources,
        "content_reviewed_source_count": 0,
        "content_review_complete": False if content_review_sources else None,
        "formula_triage_item_count": formula_triage_items,
        "formula_triaged_item_count": 0,
        "formula_present_item_count": 0,
        "formula_uncertain_item_count": 0,
        "formula_reference_count": 0,
        "formula_triage_complete": False if formula_triage_items else None,
        "formula_chain_review_required": None if formula_triage_items else False,
        "material_review_complete": False,
        "notice": (
            "PDF 页面或独立图片已渲染不等于已视觉审阅，文本、代码或表格已接入也不等于已内容审阅。"
            "每个待审阅项还必须逐项标注公式存在性并枚举公式定位；完成相应检查后，使用 "
            "material_review.py apply 写入显式审阅账本，再用 check 校验哈希、来源状态与覆盖率；"
            "不要手工改完成标记。"
        ),
        "sources": rows,
    }
    manifest_path = output_dir / "material_manifest.json"
    atomic_write_json(manifest_path, manifest)
    print(json.dumps({
        "manifest": str(manifest_path), "sources": len(rows),
        "errors": manifest["error_source_count"], "pdf_pages_rendered": pdf_pages,
        "image_items_rendered": image_items, "visual_items_rendered": visual_items,
        "content_review_sources": content_review_sources,
        "formula_triage_items": formula_triage_items,
        "visual_review_complete": manifest["visual_review_complete"],
        "material_review_complete": manifest["material_review_complete"],
    }, ensure_ascii=False, indent=2))
    return 1 if manifest["error_source_count"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
