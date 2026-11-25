"""Independent drawing projects with configurable table geometry and identifiers."""

from pathlib import Path

import pymupdf

from comparison.bom_pdf_inventory import build_bom_inventory
from comparison.bom_outline import attach_outline_tree
from comparison.material_bom import compare_rows, parse_material_rows
from comparison.part_discovery import build_part_tree, read_nameplates
from input.pdf_dimensions import file_digest

DEFAULT_COLUMNS = [
    ("item", "Item No.", 55),
    ("quantity", "Quantity", 75),
    ("description", "Description", 210),
    ("part_number", "Part No.", 150),
    ("location", "Device Tag", 95),
    ("manufacturer_info", "Manufacturer's Ref.", 210),
]


def write_bom(
    path,
    rows,
    *,
    columns=None,
    offset=(35, 105),
    scale=1,
    ruled=False,
    centered=False,
    rotation=0,
    pages=1,
    footer=False,
):
    columns = columns or DEFAULT_COLUMNS
    x0, y0 = offset
    width = sum(c[2] for c in columns) * scale
    with pymupdf.open() as doc:
        for page_index in range(pages):
            page = doc.new_page(
                width=max(850, x0 + width + 45),
                height=max(650, y0 + (len(rows) + 4) * 40 * scale),
            )
            page.insert_text(
                (30, 35), f"OTHER PROJECT / PARTS REGISTER / {page_index + 1}"
            )
            x = x0
            for field, label, cell_width in columns:
                cell_width *= scale
                text_width = pymupdf.get_text_length(label, fontsize=8 * scale)
                header_x = (
                    x + (cell_width - text_width) / 2
                    if centered
                    else x + 7 * scale
                )
                page.insert_text((header_x, y0), label, fontsize=8 * scale)
                for index, row in enumerate(rows):
                    value = str(row.get(field, ""))
                    if value:
                        page.insert_text(
                            (x + 7 * scale, y0 + (index + 1) * 40 * scale),
                            value,
                            fontsize=8 * scale,
                        )
                if ruled:
                    page.draw_rect(
                        pymupdf.Rect(
                            x,
                            y0 - 18 * scale,
                            x + cell_width,
                            y0 + (len(rows) + 1) * 40 * scale,
                        )
                    )
                x += cell_width
            if footer:
                page.insert_text(
                    (x0 + 7 * scale, y0 + (len(rows) + 2) * 40 * scale),
                    "NOTES:",
                    fontsize=8 * scale,
                )
                page.insert_text(
                    (x0 + 7 * scale, y0 + (len(rows) + 3) * 40 * scale),
                    "2027",
                    fontsize=8 * scale,
                )
            page.set_rotation(rotation)
        doc.save(path)


def native_items(path, page_number=1):
    from input.bom_tables import _lines

    with pymupdf.open(path) as doc:
        lines = _lines(doc[page_number - 1].get_text("words"))
    items = []
    for line in lines:
        chunks = []
        for word in line:
            if chunks and word[0] - chunks[-1][-1][2] < (word[3] - word[1]) * 2:
                chunks[-1].append(word)
            else:
                chunks.append([word])
        for chunk in chunks:
            items.append(
                {
                    "text": " ".join(w[4] for w in chunk),
                    "confidence": 1.0,
                    "bbox": {
                        "x0": min(w[0] for w in chunk) * 1.5,
                        "y0": min(w[1] for w in chunk) * 1.5,
                        "x1": max(w[2] for w in chunk) * 1.5,
                        "y1": max(w[3] for w in chunk) * 1.5,
                    },
                }
            )
    return items


def write_mounting(path, width="8.13", height="4.27", *, identity=""):
    with pymupdf.open() as doc:
        page = doc.new_page()
        if identity:
            page.insert_text((25, 60), identity)
        for x, y, value in (
            (25, 40, "ALL DIMENSIONS IN INCHES"),
            (115, 180, width),
            (108, 193, "CUTOUT"),
            (310, 290, height),
            (303, 303, "CUTOUT"),
        ):
            page.insert_text((x, y), value)
        doc.save(path)


def foreign_project(directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    bom = directory / "Ridge-Station-BOM.pdf"
    row = {
        "item": "1042",
        "quantity": "3",
        "description": "CONTROL SWITCH",
        "part_number": "91-842-316-005",
        "location": "S401",
        "manufacturer_info": "NOVA - NX45700",
    }
    write_bom(
        bom,
        [row],
        columns=[DEFAULT_COLUMNS[i] for i in (0, 3, 5, 2, 4, 1)],
        offset=(145, 420),
        scale=1.1,
        ruled=True,
        centered=True,
        rotation=90,
    )
    library = directory / "Independent Library"
    library.mkdir(exist_ok=True)
    pdfs = [
        library / f"91-842-316-005 Revision {rev} Mounting.pdf"
        for rev in ("A", "B")
    ]
    for path in pdfs:
        write_mounting(path, identity=row['manufacturer_info'])
    wrong = library / "91-842-316-005 Different Dimensions.pdf"
    write_mounting(wrong, height="4.97", identity=row['manufacturer_info'])
    material = directory / "Ridge-Material-List.pdf"
    with pymupdf.open() as doc:
        page = doc.new_page(width=850, height=650)
        for x, y, value in (
            (40, 95, "DEVICE"),
            (170, 95, "DESCRIPTION"),
            (470, 95, "MANUFACTURER'S REF."),
            (40, 140, "S401"),
            (170, 140, "CONTROL SWITCH"),
            (470, 140, "NOVA NX45700"),
        ):
            page.insert_text((x, y), value, fontsize=10)
        doc.save(material)
    outline = directory / "Ridge-Outline.pdf"
    with pymupdf.open() as doc:
        doc.new_page()
        doc.new_page()
        page = doc.new_page(width=1000, height=750)
        for x, y, text in (
            (500, 70, "NAME PLATE SCHEDULE"),
            (410, 180, "CONTROL SWITCH S401"),
            (472, 215, "N1005"),
            (80, 400, "N1005"),
        ):
            page.insert_text((x, y), text, fontsize=11)
        doc.save(outline)
    outline_items = native_items(outline, 3)
    plates = read_nameplates(
        outline,
        page_number=3,
        cache_dir=directory / "outline-cache",
        recognize=lambda image: outline_items,
    )
    project = build_bom_inventory(bom, [library], automatic_text=False)
    report = {
        "material_list": {
            "path": str(material),
            "sha256": file_digest(material),
            "pages": [1],
        },
        "actual_bom": project["bom"],
        "results": compare_rows(
            parse_material_rows(native_items(material)),
            [item["bom"] for item in project["items"]],
        ),
    }
    tree = build_part_tree(plates, report)
    project = attach_outline_tree(project, tree)
    panel = directory / "Ridge-Panel.dxf"
    import ezdxf

    drawing = ezdxf.new("R2010", setup=True)
    drawing.units = 1
    model = drawing.modelspace()
    model.add_text("DETAIL Q", dxfattribs={"height": 0.9, "insert": (320, 90)})
    model.add_line((320, 89.95), (326, 89.95))
    model.add_lwpolyline(
        [(320, 93), (328, 93), (328, 100), (320, 100)], close=True
    )
    for index, value in enumerate(("8.13 CUTOUT", "4.27 CUTOUT")):
        model.add_text(
            value,
            dxfattribs={"height": 0.3, "insert": (321, 99 - index * 0.55)},
        )
    drawing.saveas(panel)
    return project, panel, pdfs, wrong
