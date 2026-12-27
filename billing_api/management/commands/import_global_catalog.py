import os
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from billing_api.models import GlobalProduct

MAIN_NS = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
DRAW_NS = 'http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing'
ART_NS = 'http://schemas.openxmlformats.org/drawingml/2006/main'
REL_NS = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
PKG_REL_NS = 'http://schemas.openxmlformats.org/package/2006/relationships'

COL_MAP = {
    'A': 'barcode',
    'B': 'name',
    'D': 'brand',
    'E': 'quantity_label',
    'F': 'department',
    'G': 'sub_category',
    'H': 'market',
    'I': 'countries',
}


def _safe_filename(barcode: str, ext: str) -> str:
    cleaned = re.sub(r'[^a-zA-Z0-9._-]', '_', barcode.strip())[:100]
    if not cleaned:
        cleaned = 'item'
    return f'{cleaned}{ext}'


def _cell_col(ref: str) -> str:
    m = re.match(r'^([A-Z]+)', ref)
    return m.group(1) if m else ''


def _read_cell_text(cell_elem) -> str:
    t = cell_elem.attrib.get('t', '')
    if t == 'inlineStr':
        is_el = cell_elem.find(f'{{{MAIN_NS}}}is')
        return ''.join(is_el.itertext()).strip() if is_el is not None else ''
    v_el = cell_elem.find(f'{{{MAIN_NS}}}v')
    return (v_el.text or '').strip() if v_el is not None else ''


class Command(BaseCommand):
    help = (
        'Import global master product catalog and embedded images from an XLSX file.'
    )

    def add_arguments(self, parser):
        parser.add_argument('xlsx_path', type=str, help='Path to the catalog .xlsx file')
        parser.add_argument(
            '--batch-size',
            type=int,
            default=1000,
            help='Bulk insert/update batch size',
        )
        parser.add_argument(
            '--skip-existing-images',
            action='store_true',
            default=True,
            help='Skip rewriting image files that already exist on disk',
        )

    def handle(self, *args, **options):
        xlsx_path = Path(options['xlsx_path'])
        batch_size = max(100, options['batch_size'])
        skip_existing_images = options['skip_existing_images']

        if not xlsx_path.exists():
            raise CommandError(f'File not found: {xlsx_path}')

        media_dir = Path(settings.MEDIA_ROOT) / 'global_products'
        media_dir.mkdir(parents=True, exist_ok=True)

        self.stdout.write(f'Opening {xlsx_path} ...')
        with zipfile.ZipFile(xlsx_path, 'r') as zf:
            names = set(zf.namelist())

            # 1. Build rId -> xl/media/... map from drawing rels
            rid_to_media = {}
            rels_path = 'xl/drawings/_rels/drawing1.xml.rels'
            if rels_path in names:
                rels_root = ET.fromstring(zf.read(rels_path))
                for rel in rels_root.findall(f'{{{PKG_REL_NS}}}Relationship'):
                    rid = rel.attrib.get('Id', '')
                    target = rel.attrib.get('Target', '').lstrip('/')
                    if target and target in names:
                        rid_to_media[rid] = target

            # 2. Build 1-indexed Excel row number -> zip media path map from drawing1.xml
            row_to_media = {}
            drawing_path = 'xl/drawings/drawing1.xml'
            if drawing_path in names and rid_to_media:
                with zf.open(drawing_path) as df:
                    for _, elem in ET.iterparse(df, events=('end',)):
                        if elem.tag in (
                            f'{{{DRAW_NS}}}oneCellAnchor',
                            f'{{{DRAW_NS}}}twoCellAnchor',
                        ):
                            row_el = elem.find(
                                f'{{{DRAW_NS}}}from/{{{DRAW_NS}}}row'
                            )
                            blip_el = elem.find(
                                f'.//{{{ART_NS}}}blip'
                            )
                            if row_el is not None and blip_el is not None:
                                try:
                                    excel_row = int(row_el.text) + 1
                                except (TypeError, ValueError):
                                    excel_row = None
                                rid = blip_el.attrib.get(f'{{{REL_NS}}}embed', '')
                                media_target = rid_to_media.get(rid)
                                if excel_row and media_target:
                                    row_to_media[excel_row] = media_target
                            elem.clear()

            self.stdout.write(
                f'Mapped {len(row_to_media)} embedded images to rows.'
            )

            # 3. Stream worksheet rows, extract images, and bulk upsert GlobalProduct
            seen_barcodes = {}
            total_rows = 0
            extracted_images = 0
            skipped_no_barcode = 0
            duplicates = 0

            with zf.open('xl/worksheets/sheet1.xml') as sf:
                for _, elem in ET.iterparse(sf, events=('end',)):
                    if elem.tag != f'{{{MAIN_NS}}}row':
                        continue
                    try:
                        excel_row = int(elem.attrib.get('r', '0'))
                    except ValueError:
                        elem.clear()
                        continue

                    if excel_row == 1:
                        # Header row
                        elem.clear()
                        continue

                    total_rows += 1
                    row_data = {}
                    for cell in elem:
                        col = _cell_col(cell.attrib.get('r', ''))
                        field = COL_MAP.get(col)
                        if field:
                            row_data[field] = _read_cell_text(cell)
                    elem.clear()

                    barcode = (row_data.get('barcode') or '').strip()[:128]
                    if not barcode:
                        skipped_no_barcode += 1
                        continue

                    if barcode in seen_barcodes:
                        duplicates += 1

                    # Extract embedded image for this row (if present)
                    rel_image_path = ''
                    media_member = row_to_media.get(excel_row)
                    if media_member:
                        ext = os.path.splitext(media_member)[1].lower() or '.jpg'
                        if ext == '.jpeg':
                            ext = '.jpg'
                        fname = _safe_filename(barcode, ext)
                        dest = media_dir / fname
                        if not (skip_existing_images and dest.exists()):
                            with zf.open(media_member) as src, open(dest, 'wb') as out:
                                out.write(src.read())
                            extracted_images += 1
                        rel_image_path = f'global_products/{fname}'

                    seen_barcodes[barcode] = GlobalProduct(
                        barcode=barcode,
                        name=(row_data.get('name') or barcode)[:500],
                        image=rel_image_path,
                        brand=(row_data.get('brand') or '')[:200],
                        quantity_label=(row_data.get('quantity_label') or '')[:120],
                        department=(row_data.get('department') or '')[:150],
                        sub_category=(row_data.get('sub_category') or '')[:200],
                        market=(row_data.get('market') or '')[:120],
                        countries=(row_data.get('countries') or '')[:300],
                    )

                    if total_rows % 5000 == 0:
                        self.stdout.write(
                            f'  Parsed {total_rows} rows '
                            f'({len(seen_barcodes)} unique barcodes, '
                            f'{extracted_images} new images) ...'
                        )

        objs = list(seen_barcodes.values())
        self.stdout.write(
            f'Upserting {len(objs)} unique global products '
            f'(rows={total_rows}, duplicates={duplicates}, no_barcode={skipped_no_barcode}) ...'
        )

        update_fields = [
            'name',
            'image',
            'brand',
            'quantity_label',
            'department',
            'sub_category',
            'market',
            'countries',
        ]
        for i in range(0, len(objs), batch_size):
            chunk = objs[i : i + batch_size]
            GlobalProduct.objects.bulk_create(
                chunk,
                batch_size=batch_size,
                update_conflicts=True,
                unique_fields=['barcode'],
                update_fields=update_fields,
            )

        self.stdout.write(
            self.style.SUCCESS(
                f'Done! GlobalProduct count: {GlobalProduct.objects.count()}, '
                f'new images extracted: {extracted_images}.'
            )
        )
