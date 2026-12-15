"""RapidOCR PDF 提取脚本（在独立 venv 内运行，供主后端 subprocess 调用）。

把 PDF 逐页渲染成图片后交给 RapidOCR 做离线 OCR，输出带页码标记的纯文本。
适用于扫描件/图片型 PDF（无文本层）。RapidOCR 模型随包内置，无需联网下载。
"""
import sys

import pypdfium2 as pdfium
from rapidocr_onnxruntime import RapidOCR


def _run(path: str) -> str:
    engine = RapidOCR()
    pdf = pdfium.PdfDocument(path)
    lines: list[str] = []
    for page_index in range(len(pdf)):
        page = pdf[page_index]
        bitmap = page.render(scale=2.0)
        result, _elapse = engine(bitmap.to_pil())
        page_lines = [
            str(item[1]).strip()
            for item in (result or [])
            if len(item) > 1 and str(item[1]).strip()
        ]
        if page_lines:
            lines.append(f"=== 第 {page_index + 1} 页 ===")
            lines.extend(page_lines)
    return "\n".join(lines)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.stderr.write("用法: rapidocr_pdf_script.py <pdf_path>\n")
        sys.exit(2)
    print(_run(sys.argv[1]))
