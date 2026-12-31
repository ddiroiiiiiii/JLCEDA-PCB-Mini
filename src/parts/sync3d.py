"""Refresh overseas/legacy or missing 3D Model bindings from JLCEDA Pro by LCSC code."""
import argparse
import json
from pathlib import Path
import re

from src.parts.lcsc import Editor
from src.project.geometry import compact

LOOKUP_3D = """
const devs = await eda.lib_Device.getByLcscIds(__CLI__.args.codes, undefined, true);
return (devs || []).map(d => ({
  code: String(d.otherProperty?.['Supplier Part'] || d.supplierId || '').trim().toUpperCase(),
  mpn: String(d.otherProperty?.['Manufacturer Part'] || d.manufacturerId || '').trim(),
  uuid: d.model3D?.uuid || d.model3DUuid || '',
  libraryUuid: d.model3D?.libraryUuid || d.libraryUuid || '',
  title: d.model3D?.name || d.model3DName || d.otherProperty?.['3D Model Title'] || '',
  transform: d.otherProperty?.['3D Model Transform'] || '',
}));
"""

LCSC_RE = re.compile(r'^C\d+$', re.I)


def _needs_sync(attrs, force=False):
    code = str(attrs.get('Supplier Part') or '').strip().upper()
    if not LCSC_RE.match(code):
        return None
    model = str(attrs.get('3D Model') or '').strip()
    if force or not model or '|' not in model:
        return code
    return None


def query_3d_models(codes, eda):
    """Query domestic JLCEDA Pro system library for 3D Model UUIDs and transforms."""
    unique = sorted({c.strip().upper() for c in codes if LCSC_RE.match(str(c).strip())})
    if not unique:
        return {}
    found = {}
    client = Editor(eda)
    try:
        client.open()
        for i in range(0, len(unique), 50):
            batch = unique[i:i + 50]
            rows = client.run(LOOKUP_3D, codes=batch) or []
            for row in rows:
                code = str(row.get('code') or '').strip().upper()
                uuid = str(row.get('uuid') or '').strip()
                lib = str(row.get('libraryUuid') or '').strip()
                if not code or not uuid:
                    continue
                model = f'{uuid}|{lib}' if lib and '|' not in uuid else uuid
                if code not in found:
                    found[code] = dict(
                        model=model,
                        title=str(row.get('title') or '').strip(),
                        transform=str(row.get('transform') or '').strip(),
                        mpn=str(row.get('mpn') or '').strip(),
                    )
    finally:
        client.close()
    return found


def _apply_3d(attrs, entry):
    old_model = str(attrs.get('3D Model') or '').strip()
    old_title = str(attrs.get('3D Model Title') or '').strip()
    old_xform = str(attrs.get('3D Model Transform') or '').strip()
    changed = False
    if old_model != entry['model']:
        attrs['3D Model'] = entry['model']
        changed = True
    if entry['title'] and old_title != entry['title']:
        attrs['3D Model Title'] = entry['title']
        changed = True
    # Use domestic transform if missing or if the 3D model title changed (e.g. different origin/orientation).
    if entry['transform'] and (not old_xform or (entry['title'] and old_title and old_title != entry['title'])):
        if old_xform != entry['transform']:
            attrs['3D Model Transform'] = entry['transform']
            changed = True
    return changed


def sync_docs_3d(docs, eda, *, force=False, lookup=None):
    """Update 3D Model attributes in-place across parsed project documents."""
    targets = []
    codes = set()
    for (kind, doc_id), rows in docs.items():
        if kind != 'DEVICE':
            continue
        meta = next((v for h, v in rows if h.get('type') == 'META' and isinstance(v, dict)), None)
        if not meta:
            continue
        attrs = meta.get('attributes')
        if not isinstance(attrs, dict):
            continue
        code = _needs_sync(attrs, force=force)
        if code:
            targets.append((doc_id, attrs, code))
            codes.add(code)

    catalog = (lookup or query_3d_models)(sorted(codes), eda) if codes else {}
    updated_codes, missing_codes, updated_devices = set(), set(), 0
    for _, attrs, code in targets:
        entry = catalog.get(code)
        if not entry:
            missing_codes.add(code)
            continue
        if _apply_3d(attrs, entry):
            updated_devices += 1
            updated_codes.add(code)

    # Also update inline COMPONENT attrs if they already carry an outdated '3D Model' field.
    updated_instances = 0
    if catalog:
        for (kind, _), rows in docs.items():
            if kind not in ('PCB', 'SCH_PAGE'):
                continue
            for h, v in rows:
                if h.get('type') != 'COMPONENT' or not isinstance(v, dict):
                    continue
                attrs = v.get('attrs')
                if not isinstance(attrs, dict) or '3D Model' not in attrs:
                    continue
                code = _needs_sync(attrs, force=force)
                if code and code in catalog and _apply_3d(attrs, catalog[code]):
                    updated_instances += 1

    return dict(
        scannedDevices=len(targets),
        updatedDevices=updated_devices,
        updatedInstances=updated_instances,
        updatedCodes=sorted(updated_codes),
        stillMissing3dCodes=sorted(missing_codes),
    )


def _rewrite_doc_file(path, catalog, force=False):
    lines = path.read_text('utf-8-sig').splitlines()
    out = []
    current_type = None
    file_changed = False
    updated_devices = 0
    updated_instances = 0
    updated_codes = set()
    for line in lines:
        if not line.strip() or '||' not in line:
            out.append(line)
            continue
        h_raw, v_raw = line.split('||', 1)
        head = json.loads(h_raw)
        kind = head.get('type')
        suffix = '|' if v_raw.endswith('|') else ''
        body = json.loads((v_raw[:-1] if suffix else v_raw) or 'null')
        if kind == 'DOCHEAD' and isinstance(body, dict):
            current_type = body.get('docType')
        elif current_type == 'DEVICE' and kind == 'META' and isinstance(body, dict):
            attrs = body.get('attributes')
            if isinstance(attrs, dict):
                code = _needs_sync(attrs, force=force)
                if code and code in catalog and _apply_3d(attrs, catalog[code]):
                    updated_devices += 1
                    updated_codes.add(code)
                    file_changed = True
                    line = f'{h_raw}||{compact(body)}{suffix}'
        elif current_type in ('PCB', 'SCH_PAGE') and kind == 'COMPONENT' and isinstance(body, dict):
            attrs = body.get('attrs')
            if isinstance(attrs, dict) and '3D Model' in attrs:
                code = _needs_sync(attrs, force=force)
                if code and code in catalog and _apply_3d(attrs, catalog[code]):
                    updated_instances += 1
                    updated_codes.add(code)
                    file_changed = True
                    line = f'{h_raw}||{compact(body)}{suffix}'
        out.append(line)
    if file_changed:
        path.write_text('\n'.join(out) + '\n', encoding='utf-8')
    return file_changed, updated_devices, updated_instances, updated_codes


def sync_project_3d(project_path, eda, *, force=False, lookup=None):
    """Refresh 3D Model bindings across all .epcb2 and .esch2 files of a .eprj3 project."""
    path = Path(project_path)
    root = path.parent if path.is_file() else path
    if not root.is_dir():
        raise ValueError(f'工程目录不存在：{root}')
    files = sorted([*root.glob('pcb/*.epcb2'), *root.glob('sch/**/*.esch2')])
    if not files:
        raise ValueError(f'工程目录缺少 .epcb2 / .esch2 文件：{root}')

    # Pass 1: collect all unique LCSC codes that need 3D refresh.
    codes = set()
    scanned = 0
    for file in files:
        current_type = None
        for line in file.read_text('utf-8-sig').splitlines():
            if not line.strip() or '||' not in line:
                continue
            h_raw, v_raw = line.split('||', 1)
            head = json.loads(h_raw)
            kind = head.get('type')
            body = json.loads(v_raw.removesuffix('|') or 'null')
            if kind == 'DOCHEAD' and isinstance(body, dict):
                current_type = body.get('docType')
            elif current_type == 'DEVICE' and kind == 'META' and isinstance(body, dict):
                attrs = body.get('attributes')
                if isinstance(attrs, dict):
                    code = _needs_sync(attrs, force=force)
                    if code:
                        codes.add(code)
                        scanned += 1

    catalog = (lookup or query_3d_models)(sorted(codes), eda) if codes else {}
    updated_files, updated_devices, updated_instances = [], 0, 0
    updated_codes = set()
    for file in files:
        changed, devs, insts, cset = _rewrite_doc_file(file, catalog, force=force)
        if changed:
            updated_files.append(str(file.relative_to(root)))
            updated_devices += devs
            updated_instances += insts
            updated_codes.update(cset)
    missing_codes = sorted(codes - set(catalog))
    return dict(
        project=str(root),
        scannedDevices=scanned,
        uniqueCodesQueried=len(codes),
        updatedFiles=updated_files,
        updatedDevices=updated_devices,
        updatedInstances=updated_instances,
        updatedCodes=sorted(updated_codes),
        stillMissing3dCodes=missing_codes,
    )


def main(argv=None):
    parser = argparse.ArgumentParser(prog='pcb_mini.py sync-3d',
        description='按 LCSC 编号向国内嘉立创库同步海外/旧版工程缺失或失效的 3D 模型绑定（不改焊盘与走线）')
    parser.add_argument('project', type=Path, help='.eprj3 文件或工程目录')
    parser.add_argument('--eda', default='lceda-pro', help='嘉立创专业版客户端路径')
    parser.add_argument('--force', action='store_true', help='强制刷新全部带 LCSC 编号的器件 3D 模型')
    args = parser.parse_args(argv)
    try:
        result = sync_project_3d(args.project, args.eda, force=args.force)
        print(json.dumps(result, ensure_ascii=False, separators=(',', ':')))
        return 0
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.error(str(exc))
