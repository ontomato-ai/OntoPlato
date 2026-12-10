"""Editable PowerPoint primitives using only the Python standard library.

Coordinates use inches; font sizes use hundredths of a point.
Compose report-specific slides in work/, then call pack(deck, output_path, title).
"""

import html
import math
import os
import posixpath
import unicodedata
import zipfile
import xml.etree.ElementTree as ET

EMU = 914400
def E(inch): return int(round(inch * EMU))
FONT = "WenQuanYi Micro Hei"
INK, SUB, LINE = "1F2A44", "5B6478", "E4E8F0"
BLUE, BLUE_SOFT, WARN, WARN_SOFT = "3B6FE0", "EDF2FE", "B45309", "FFF7ED"
WHITE, BG_SOFT, GREY = "FFFFFF", "F9FAFD", "8A93A6"

_ns = ('xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
       'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
       'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"')
DECL = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'

def esc(s): return html.escape("".join(c for c in str(s) if c in "\t\n\r" or 0x20 <= ord(c) <= 0xD7FF or 0xE000 <= ord(c) <= 0xFFFD or 0x10000 <= ord(c) <= 0x10FFFF), quote=True)

def run(text, sz=1100, b=False, color=INK, font=FONT, italic=False):
    return (f'<a:r><a:rPr lang="zh-CN" altLang="en-US" sz="{sz}" b="{1 if b else 0}" '
            f'i="{1 if italic else 0}" dirty="0"><a:solidFill><a:srgbClr val="{color}"/></a:solidFill>'
            f'<a:latin typeface="{font}"/><a:ea typeface="{font}"/></a:rPr>'
            f'<a:t>{esc(text)}</a:t></a:r>')

def para(runs, algn="l", lnspc=None, spcBef=0, spcAft=0):
    ppr = f'<a:pPr algn="{algn}"'
    inner = ""
    if lnspc: inner += f'<a:lnSpc><a:spcPct val="{int(lnspc*100000)}"/></a:lnSpc>'
    if spcBef: inner += f'<a:spcBef><a:spcPts val="{int(spcBef*100)}"/></a:spcBef>'
    if spcAft: inner += f'<a:spcAft><a:spcPts val="{int(spcAft*100)}"/></a:spcAft>'
    if inner: ppr += ">" + inner + "</a:pPr>"
    else: ppr += "/>"
    return f'<a:p>{ppr}{"".join(runs)}</a:p>'

def txbody(paras, anchor="t", ins=(0.05, 0.03, 0.05, 0.03), wrap=True):
    l, t, r, b = ins
    return (f'<p:txBody><a:bodyPr wrap="{"square" if wrap else "none"}" lIns="{E(l)}" tIns="{E(t)}" '
            f'rIns="{E(r)}" bIns="{E(b)}" anchor="{anchor}" rtlCol="0"><a:noAutofit/></a:bodyPr>'
            f'<a:lstStyle/>{"".join(paras)}</p:txBody>')

class Deck:
    def __init__(self):
        self.slides = []
        self._id = 100
    def nid(self):
        self._id += 1
        return self._id

    def shape(self, x, y, w, h, paras=None, fill=None, line=None, line_w=1.0,
              geom="rect", adj=None, shadow=False, flipH=False, flipV=False, name="shape"):
        sid = self.nid()
        geom_xml = f'<a:prstGeom prst="{geom}"><a:avLst>{adj or ""}</a:avLst></a:prstGeom>'
        fill_xml = (f'<a:solidFill><a:srgbClr val="{fill}"/></a:solidFill>' if fill
                    else '<a:noFill/>')
        if line:
            line_xml = (f'<a:ln w="{int(line_w*12700)}"><a:solidFill><a:srgbClr val="{line}"/>'
                        f'</a:solidFill><a:prstDash val="solid"/></a:ln>')
        else:
            line_xml = '<a:ln><a:noFill/></a:ln>'
        eff = ('<a:effectLst><a:outerShdw blurRad="38100" dist="19050" dir="5400000" '
               'algn="t" rotWithShape="0"><a:srgbClr val="1F2A44"><a:alpha val="8000"/>'
               '</a:srgbClr></a:outerShdw></a:effectLst>') if shadow else ''
        fl = (' flipH="1"' if flipH else '') + (' flipV="1"' if flipV else '')
        body = txbody(paras, anchor=getattr(self, "_text_anchor", "t")) if paras is not None else '<p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:endParaRPr lang="zh-CN"/></a:p></p:txBody>'
        cnv = '<p:cNvSpPr txBox="1"/>' if paras is not None else '<p:cNvSpPr/>'
        return (f'<p:sp><p:nvSpPr><p:cNvPr id="{sid}" name="{esc(name)}{sid}"/>{cnv}<p:nvPr/>'
                f'</p:nvSpPr><p:spPr><a:xfrm{fl}><a:off x="{E(x)}" y="{E(y)}"/><a:ext cx="{E(w)}" cy="{E(h)}"/>'
                f'</a:xfrm>{geom_xml}{fill_xml}{line_xml}{eff}</p:spPr>{body}</p:sp>')

    def text(self, x, y, w, h, paras, anchor="t", name="text", fill=None, line=None):
        self._text_anchor = anchor
        try:
            return self.shape(x, y, w, h, paras, fill=fill, line=line, name=name, geom="rect")
        finally:
            self._text_anchor = "t"

    def seg(self, x1, y1, x2, y2, color=BLUE, w=1.5, dash=None):
        sid = self.nid()
        ox, oy = min(x1, x2), min(y1, y2)
        cx, cy = abs(x2 - x1), abs(y2 - y1)
        fl = (' flipH="1"' if x2 < x1 else '') + (' flipV="1"' if y2 < y1 else '')
        d = f'<a:prstDash val="{dash}"/>' if dash else '<a:prstDash val="solid"/>'
        return (f'<p:sp><p:nvSpPr><p:cNvPr id="{sid}" name="line{sid}"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr>'
                f'<p:spPr><a:xfrm{fl}><a:off x="{E(ox)}" y="{E(oy)}"/><a:ext cx="{E(cx)}" cy="{E(cy)}"/></a:xfrm>'
                f'<a:prstGeom prst="line"><a:avLst/></a:prstGeom><a:ln w="{int(w*12700)}">'
                f'<a:solidFill><a:srgbClr val="{color}"/></a:solidFill>{d}<a:round/></a:ln></p:spPr>'
                f'<p:txBody><a:bodyPr/><a:lstStyle/><a:p><a:endParaRPr lang="zh-CN"/></a:p></p:txBody></p:sp>')

    def table(self, x, y, w, col_w, rows, row_h=0.4, head_h=0.36, sz=1000, head_sz=950):
        sid = self.nid()
        grid = "".join(f'<a:gridCol w="{E(c)}"/>' for c in col_w)
        if not rows or any(len(row) != len(col_w) for row in rows):
            raise ValueError("Every table row must match the column widths")
        heights = []
        for i, row in enumerate(rows):
            size = head_sz if i == 0 else sz
            required = head_h if i == 0 else row_h
            for j, cell in enumerate(row):
                text = cell[0] if isinstance(cell, tuple) else cell
                available = col_w[j] - 0.14
                if available <= 0:
                    raise ValueError("Table column is too narrow")
                lines = sum(max(1, math.ceil(sum(
                    1 if unicodedata.east_asian_width(c) in ("W", "F") else 0.55
                    for c in line) * size / 7200 / available))
                    for line in str(text).split("\n"))
                required = max(required, lines * size / 7200 * 1.25 + 0.06)
            heights.append(required)
        if y + sum(heights) > 6.9:
            raise ValueError("Table extends into the footer; split rows across more slides")
        trs = []
        for i, row in enumerate(rows):
            h = heights[i]
            tcs = []
            for j, cell in enumerate(row):
                if isinstance(cell, tuple):
                    txt, algn = cell
                else:
                    txt, algn = cell, ("l" if j == 0 else "r")
                b = i == 0
                p = para([run(txt, sz=head_sz if b else sz, b=b, color=SUB if b else INK)],
                         algn="l" if b else algn)
                fill = (f'<a:solidFill><a:srgbClr val="{BG_SOFT}"/></a:solidFill>' if b
                        else ('<a:solidFill><a:srgbClr val="FFFFFF"/></a:solidFill>'))
                ln = (f'<a:lnT w="6350"><a:solidFill><a:srgbClr val="{LINE}"/></a:solidFill></a:lnT>'
                      f'<a:lnB w="6350"><a:solidFill><a:srgbClr val="{LINE}"/></a:solidFill></a:lnB>')
                tcs.append(f'<a:tc><a:txBody><a:bodyPr lIns="{E(0.07)}" rIns="{E(0.07)}" '
                           f'tIns="{E(0.03)}" bIns="{E(0.03)}" anchor="ctr"><a:noAutofit/></a:bodyPr>'
                           f'<a:lstStyle/>{p}</a:txBody><a:tcPr anchor="ctr">'
                           f'{ln}{fill}</a:tcPr></a:tc>')
            trs.append(f'<a:tr h="{E(h)}">{"".join(tcs)}</a:tr>')
        tbl = (f'<a:tbl><a:tblPr firstRow="1" bandRow="0"/><a:tblGrid>{grid}</a:tblGrid>{"".join(trs)}</a:tbl>')
        return (f'<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="{sid}" name="table{sid}"/>'
                f'<p:cNvGraphicFramePr><a:graphicFrameLocks noGrp="1"/></p:cNvGraphicFramePr><p:nvPr/>'
                f'</p:nvGraphicFramePr><p:xfrm><a:off x="{E(x)}" y="{E(y)}"/><a:ext cx="{E(w)}" cy="{E(sum(heights))}"/>'
                f'</p:xfrm><a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/table">'
                f'{tbl}</a:graphicData></a:graphic></p:graphicFrame>')

    def page(self, shapes):
        self.slides.append(list(shapes))

def page_title(d, title, kicker=None):
    out = []
    if kicker:
        out.append(d.text(0.72, 0.34, 11.8, 0.26,
                          [para([run(kicker, 1000, color=BLUE, b=True)])]))
    out.append(d.text(0.72, 0.58, 11.9, 0.55, [para([run(title, 2100, b=True)])]))
    out.append(d.shape(0.74, 1.18, 1.1, 0.045, fill=BLUE, geom="rect", name="rule"))
    return out

def bullet(d, x, y, w, h, head, body, num=None, accent=BLUE):
    out = []
    if num:
        out.append(d.shape(x, y + 0.02, 0.34, 0.34, [para([run(num, 1150, b=True, color=WHITE)], algn="ctr")],
                           fill=accent, geom="ellipse", name="num"))
        tx = x + 0.46
        tw = w - 0.46
    else:
        out.append(d.shape(x, y + 0.09, 0.09, 0.09, fill=accent, geom="ellipse", name="dot"))
        tx = x + 0.24
        tw = w - 0.24
    ps = [para([run(head, 1150, b=True)], lnspc=1.15)]
    if body:
        ps.append(para([run(body, 1000, color=SUB)], lnspc=1.2, spcBef=2))
    out.append(d.text(tx, y, tw, h, ps))
    return out


def theme_xml():
    return DECL + f'''<a:theme xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" name="Onto">
<a:themeElements>
<a:clrScheme name="Onto"><a:dk1><a:srgbClr val="1F2A44"/></a:dk1><a:lt1><a:srgbClr val="FFFFFF"/></a:lt1>
<a:dk2><a:srgbClr val="3B6FE0"/></a:dk2><a:lt2><a:srgbClr val="EDF2FE"/></a:lt2>
<a:accent1><a:srgbClr val="3B6FE0"/></a:accent1><a:accent2><a:srgbClr val="5B6478"/></a:accent2>
<a:accent3><a:srgbClr val="B45309"/></a:accent3><a:accent4><a:srgbClr val="274A9E"/></a:accent4>
<a:accent5><a:srgbClr val="8A93A6"/></a:accent5><a:accent6><a:srgbClr val="E4E8F0"/></a:accent6>
<a:hlink><a:srgbClr val="274A9E"/></a:hlink><a:folHlink><a:srgbClr val="5B6478"/></a:folHlink></a:clrScheme>
<a:fontScheme name="Onto"><a:majorFont><a:latin typeface="{FONT}"/><a:ea typeface="{FONT}"/><a:cs typeface=""/></a:majorFont>
<a:minorFont><a:latin typeface="{FONT}"/><a:ea typeface="{FONT}"/><a:cs typeface=""/></a:minorFont></a:fontScheme>
<a:fmtScheme name="Onto">
<a:fillStyleLst><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:fillStyleLst>
<a:lnStyleLst><a:ln w="6350"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln><a:ln w="12700"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln><a:ln w="19050"><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:ln></a:lnStyleLst>
<a:effectStyleLst><a:effectStyle><a:effectLst/></a:effectStyle><a:effectStyle><a:effectLst/></a:effectStyle><a:effectStyle><a:effectLst/></a:effectStyle></a:effectStyleLst>
<a:bgFillStyleLst><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:solidFill><a:schemeClr val="phClr"/></a:solidFill><a:solidFill><a:schemeClr val="phClr"/></a:solidFill></a:bgFillStyleLst>
</a:fmtScheme></a:themeElements><a:objectDefaults/><a:extraClrSchemeLst/></a:theme>'''

def master_xml():
    return DECL + f'''<p:sldMaster {_ns}><p:cSld><p:bg><p:bgRef idx="1001"><a:schemeClr val="bg1"/></p:bgRef></p:bg>
<p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>
<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>
</p:spTree></p:cSld><p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/>
<p:sldLayoutIdLst><p:sldLayoutId id="2147483649" r:id="rId1"/></p:sldLayoutIdLst>
<p:txStyles><p:titleStyle><a:lvl1pPr algn="l"><a:defRPr sz="2100" b="1"><a:solidFill><a:schemeClr val="tx1"/></a:solidFill><a:latin typeface="{FONT}"/><a:ea typeface="{FONT}"/></a:defRPr></a:lvl1pPr></p:titleStyle>
<p:bodyStyle><a:lvl1pPr algn="l"><a:defRPr sz="1100"><a:solidFill><a:schemeClr val="tx1"/></a:solidFill><a:latin typeface="{FONT}"/><a:ea typeface="{FONT}"/></a:defRPr></a:lvl1pPr></p:bodyStyle>
<p:otherStyle><a:lvl1pPr algn="l"><a:defRPr sz="1100"><a:solidFill><a:schemeClr val="tx1"/></a:solidFill><a:latin typeface="{FONT}"/><a:ea typeface="{FONT}"/></a:defRPr></a:lvl1pPr></p:otherStyle></p:txStyles></p:sldMaster>'''

def layout_xml():
    return DECL + f'''<p:sldLayout {_ns} type="blank" preserve="1"><p:cSld name="Blank">
<p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>
<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>
</p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sldLayout>'''

def slide_xml(shapes):
    return DECL + f'''<p:sld {_ns}><p:cSld><p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>
<p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>
{"".join(shapes)}</p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sld>'''

def pack(d, path, title="Report", description=""):
    n = len(d.slides)
    if not n:
        raise ValueError("A presentation must contain at least one slide")
    ct = [DECL + '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
          '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
          '<Default Extension="xml" ContentType="application/xml"/>'
          '<Override PartName="/ppt/presentation.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>'
          '<Override PartName="/ppt/slideMasters/slideMaster1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideMaster+xml"/>'
          '<Override PartName="/ppt/slideLayouts/slideLayout1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml"/>'
          '<Override PartName="/ppt/theme/theme1.xml" ContentType="application/vnd.openxmlformats-officedocument.theme+xml"/>'
          '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
          '<Override PartName="/docProps/app.xml" ContentType="application/vnd.openxmlformats-officedocument.extended-properties+xml"/>']
    for i in range(1, n + 1):
        ct.append(f'<Override PartName="/ppt/slides/slide{i}.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>')
    ct.append('</Types>')

    pres = [DECL + f'<p:presentation {_ns} saveSubsetFonts="1"><p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst><p:sldIdLst>']
    for i in range(1, n + 1):
        pres.append(f'<p:sldId id="{255 + i}" r:id="rId{i + 1}"/>')
    pres.append('</p:sldIdLst><p:sldSz cx="12192000" cy="6858000"/><p:notesSz cx="6858000" cy="9144000"/></p:presentation>')

    pres_rels = [DECL + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                 '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster" Target="slideMasters/slideMaster1.xml"/>']
    for i in range(1, n + 1):
        pres_rels.append(f'<Relationship Id="rId{i + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="slides/slide{i}.xml"/>')
    pres_rels.append(f'<Relationship Id="rId{n + 2}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme" Target="theme/theme1.xml"/></Relationships>')

    root_rels = DECL + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">' \
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="ppt/presentation.xml"/>' \
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>' \
        '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties" Target="docProps/app.xml"/></Relationships>'

    master_rels = DECL + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">' \
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" Target="../slideLayouts/slideLayout1.xml"/>' \
        '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme" Target="../theme/theme1.xml"/></Relationships>'
    layout_rels = DECL + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">' \
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster" Target="../slideMasters/slideMaster1.xml"/></Relationships>'
    slide_rels = DECL + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">' \
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" Target="../slideLayouts/slideLayout1.xml"/></Relationships>'

    core = DECL + (
        '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/">'
        f'<dc:title>{esc(title)}</dc:title><dc:creator>OntoPlato</dc:creator>'
        f'<dc:description>{esc(description)}</dc:description></cp:coreProperties>'
    )
    app = DECL + (
        '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties">'
        f'<Application>OntoPlato</Application><Slides>{n}</Slides>'
        '<PresentationFormat>Widescreen</PresentationFormat></Properties>'
    )

    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", "".join(ct))
        z.writestr("_rels/.rels", root_rels)
        z.writestr("docProps/core.xml", core)
        z.writestr("docProps/app.xml", app)
        z.writestr("ppt/presentation.xml", "".join(pres))
        z.writestr("ppt/_rels/presentation.xml.rels", "".join(pres_rels))
        z.writestr("ppt/slideMasters/slideMaster1.xml", master_xml())
        z.writestr("ppt/slideMasters/_rels/slideMaster1.xml.rels", master_rels)
        z.writestr("ppt/slideLayouts/slideLayout1.xml", layout_xml())
        z.writestr("ppt/slideLayouts/_rels/slideLayout1.xml.rels", layout_rels)
        z.writestr("ppt/theme/theme1.xml", theme_xml())
        for i, sh in enumerate(d.slides, 1):
            z.writestr(f"ppt/slides/slide{i}.xml", slide_xml(sh))
            z.writestr(f"ppt/slides/_rels/slide{i}.xml.rels", slide_rels)
    validate(path)



def footer(deck, shapes, source):
    """Add the evidence path and page number without changing the report."""
    shapes.append(deck.seg(0.72, 7.02, 12.62, 7.02, color=LINE, w=0.5))
    shapes.append(deck.text(0.72, 7.08, 11.2, 0.23, [para([run(source, 750, color=GREY)])]))
    shapes.append(deck.text(12.05, 7.08, 0.57, 0.23,
                           [para([run(len(deck.slides) + 1, 750, color=GREY)], algn="r")]))


def bars(deck, x, y, w, h, labels, values, unit=""):
    """Draw editable horizontal bars with a shared zero baseline and exact values."""
    if not labels or len(labels) != len(values):
        raise ValueError("Bar labels and values must have the same nonzero length")
    if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in values):
        raise ValueError("Bar values must be finite numbers")
    low, high = min(0, min(values)), max(0, max(values))
    span = high - low or 1
    label_w, value_w = min(2.9, w * 0.28), 0.85
    plot_x, plot_w = x + label_w, w - label_w - value_w
    zero_x = plot_x + (0 - low) / span * plot_w
    out = [deck.seg(zero_x, y, zero_x, y + h, color=LINE, w=0.7)]
    rh = h / len(values)
    for i, (label, value) in enumerate(zip(labels, values)):
        cy = y + rh * (i + 0.5)
        end_x = plot_x + (value - low) / span * plot_w
        out.append(deck.text(x, cy - rh * 0.4, label_w - 0.12, rh * 0.8,
                             [para([run(label, 1050)], algn="r")], anchor="ctr"))
        if value:
            out.append(deck.shape(min(zero_x, end_x), cy - min(0.12, rh * 0.25),
                                  abs(end_x - zero_x), min(0.24, rh * 0.5), fill=BLUE))
        out.append(deck.text(plot_x + plot_w + 0.07, cy - 0.12, value_w, 0.24,
                             [para([run(f"{value:g}{unit}", 950, b=True)])]))
    return out


def validate(path):
    """Check XML, package relationships, slide count and duplicate shape IDs."""
    ns = {"p": "http://schemas.openxmlformats.org/presentationml/2006/main",
          "r": "http://schemas.openxmlformats.org/package/2006/relationships"}
    with zipfile.ZipFile(path) as archive:
        if archive.testzip():
            raise ValueError("Corrupt ZIP member")
        names = set(archive.namelist())
        for name in names:
            if not name.endswith((".xml", ".rels")):
                continue
            root = ET.fromstring(archive.read(name))
            if name.endswith(".rels"):
                base = "" if name == "_rels/.rels" else name.rsplit("/_rels/", 1)[0]
                for rel in root:
                    if rel.get("TargetMode") == "External":
                        continue
                    target = posixpath.normpath(posixpath.join(base, rel.get("Target", "")))
                    if target not in names:
                        raise ValueError(f"Missing relationship target: {target}")
            if name.startswith("ppt/slides/slide") and name.endswith(".xml"):
                ids = [n.get("id") for n in root.findall(".//p:cNvPr", ns)]
                if len(ids) != len(set(ids)):
                    raise ValueError(f"Duplicate shape IDs in {name}")
        presentation = ET.fromstring(archive.read("ppt/presentation.xml"))
        return len(presentation.findall(".//p:sldId", ns))
