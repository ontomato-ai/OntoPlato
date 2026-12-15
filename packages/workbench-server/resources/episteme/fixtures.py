"""Generate fictional parser acceptance documents in a caller-owned temporary directory."""

import sys
from pathlib import Path
from docx import Document
from openpyxl import Workbook
from pptx import Presentation
from pptx.util import Inches
from PIL import Image, ImageDraw, ImageFont
from reportlab.pdfgen import canvas

root = Path(sys.argv[1])
root.mkdir(parents=True, exist_ok=True)
text = "PUMP MAINTENANCE"
document = Document()
document.add_heading(text, 1)
document.add_paragraph("Inspect pump P-100 every week.")
document.save(root / "manual.docx")
presentation = Presentation()
slide = presentation.slides.add_slide(presentation.slide_layouts[6])
slide.shapes.add_textbox(Inches(1), Inches(1), Inches(7), Inches(1)).text = text
presentation.save(root / "manual.pptx")
workbook = Workbook()
workbook.active.append([text, "P-100"])
workbook.save(root / "manual.xlsx")
pdf = canvas.Canvas(str(root / "manual.pdf"))
pdf.setFont("Helvetica", 24)
pdf.drawString(50, 750, text)
pdf.save()
image = Image.new("RGB", (1200, 300), "white")
draw = ImageDraw.Draw(image)
font = ImageFont.load_default(size=60)
draw.text((40, 100), text, fill="black", font=font)
image.save(root / "manual.png")
pdf = canvas.Canvas(str(root / "scan.pdf"), pagesize=(1200, 300))
pdf.drawImage(str(root / "manual.png"), 0, 0, width=1200, height=300)
pdf.save()
pdf = canvas.Canvas(str(root / "mixed.pdf"), pagesize=(800, 400))
pdf.drawString(50, 350, "Inspection reference")
pdf.drawImage(str(root / "manual.png"), 100, 100, width=600, height=150)
pdf.save()
document.add_picture(str(root / "manual.png"))
document.save(root / "mixed.docx")
(root / "manual.html").write_text("<h1>" + text + "</h1><p>Inspect weekly.</p><script>secret()</script>")

workbook = Workbook()
overview = workbook.active
overview.title = "Overview"
for row in range(1, 42):
    overview.append([f"Column {column}" if row == 1 else f"Row {row}, column {column}" for column in range(1, 13)])
overview["L41"] = "OUTSIDE PRINT AREA"
overview.print_area = "A1:C5"
details = workbook.create_sheet("Details")
details.append(["Item", "Description"])
details.append(["Second sheet", "All worksheet cells remain available"])
workbook.save(root / "wide.xlsx")
