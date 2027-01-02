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


THREE_D_KEYS = ('3D Model', '3D Model Title', '3D Model Transform')


def _sync_doc_rows_3d(rows, dev_attrs_by_id, catalog, force=False):
    """Update inline COMPONENT.attrs and child ATTR rows for 3D Model keys in a PCB/SCH_PAGE doc."""
    comps = {}
    children = {}
    for h, v in rows:
        t = h.get('type')
        if t == 'COMPONENT' and isinstance(v, dict):
            comps[h.get('id')] = v
        elif t == 'ATTR' and isinstance(v, dict) and v.get('parentId'):
            children.setdefault(v['parentId'], []).append((h, v))
    updated_instances = 0
    updated_codes = set()
    for cid, body in comps.items():
        attrs = body.get('attrs') if isinstance(body.get('attrs'), dict) else {}
        child_list = children.get(cid, ())
        child_map = {av['key']: av for _, av in child_list if av.get('key')}
        dev_id = (attrs.get('Device') or (child_map.get('Device') or {}).get('value')
                  or body.get('deviceUuid'))
        dev_attrs = dev_attrs_by_id.get(dev_id, {})
        code = str(attrs.get('Supplier Part')
                   or (child_map.get('Supplier Part') or {}).get('value')
                   or dev_attrs.get('Supplier Part') or '').strip().upper()
        if not LCSC_RE.match(code) or code not in catalog:
            continue
        entry = catalog[code]
        inst_changed = False
        if isinstance(body.get('attrs'), dict) and '3D Model' in body['attrs']:
            if force or not str(body['attrs'].get('3D Model') or '').strip() or '|' not in str(body['attrs'].get('3D Model') or ''):
                if _apply_3d(body['attrs'], entry):
                    inst_changed = True
        if '3D Model' in child_map:
            cur_model = str(child_map['3D Model'].get('value') or '').strip()
            if force or not cur_model or '|' not in cur_model:
                virtual = {k: str(child_map[k].get('value') or '') for k in THREE_D_KEYS if k in child_map}
                if _apply_3d(virtual, entry):
                    for k in THREE_D_KEYS:
                        if k in child_map and k in virtual:
                            child_map[k]['value'] = virtual[k]
                    inst_changed = True
        if inst_changed:
            updated_instances += 1
            updated_codes.add(code)
    return updated_instances, updated_codes


def _collect_doc_codes(rows, dev_attrs_by_id, force=False):
    """Collect LCSC codes whose PCB/SCH_PAGE inline attrs or ATTR rows carry outdated 3D Model values."""
    comps = {}
    children = {}
    for h, v in rows:
        t = h.get('type')
        if t == 'COMPONENT' and isinstance(v, dict):
            comps[h.get('id')] = v
        elif t == 'ATTR' and isinstance(v, dict) and v.get('parentId'):
            children.setdefault(v['parentId'], []).append((h, v))
    codes = set()
    for cid, body in comps.items():
        attrs = body.get('attrs') if isinstance(body.get('attrs'), dict) else {}
        child_map = {av['key']: av for _, av in children.get(cid, ()) if av.get('key')}
        dev_id = (attrs.get('Device') or (child_map.get('Device') or {}).get('value')
                  or body.get('deviceUuid'))
        dev_attrs = dev_attrs_by_id.get(dev_id, {})
        code = str(attrs.get('Supplier Part')
                   or (child_map.get('Supplier Part') or {}).get('value')
                   or dev_attrs.get('Supplier Part') or '').strip().upper()
        if not LCSC_RE.match(code):
            continue
        for val in (attrs.get('3D Model') if '3D Model' in attrs else None,
                    child_map['3D Model'].get('value') if '3D Model' in child_map else None):
            if val is None:
                continue
            s = str(val).strip()
            if force or not s or '|' not in s:
                codes.add(code)
    return codes


def sync_docs_3d(docs, eda, *, force=False, lookup=None):
    """Update 3D Model attributes in-place across parsed project documents."""
    targets = []
    codes = set()
    dev_attrs_by_id = {}
    for (kind, doc_id), rows in docs.items():
        if kind != 'DEVICE':
            continue
        meta = next((v for h, v in rows if h.get('type') == 'META' and isinstance(v, dict)), None)
        if not meta:
            continue
        attrs = meta.get('attributes')
        if not isinstance(attrs, dict):
            continue
        dev_attrs_by_id[doc_id] = attrs
        code = _needs_sync(attrs, force=force)
        if code:
            targets.append((doc_id, attrs, code))
            codes.add(code)
    for (kind, _), rows in docs.items():
        if kind in ('PCB', 'SCH_PAGE'):
            codes.update(_collect_doc_codes(rows, dev_attrs_by_id, force=force))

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

    # Also update inline COMPONENT attrs and child ATTR rows (e.g. SCH_PAGE .esch2) in lockstep.
    updated_instances = 0
    if catalog:
        for (kind, _), rows in docs.items():
            if kind not in ('PCB', 'SCH_PAGE'):
                continue
            n_inst, cset = _sync_doc_rows_3d(rows, dev_attrs_by_id, catalog, force=force)
            updated_instances += n_inst
            updated_codes.update(cset)

    return dict(
        scannedDevices=len(targets),
        updatedDevices=updated_devices,
        updatedInstances=updated_instances,
        updatedCodes=sorted(updated_codes),
        stillMissing3dCodes=sorted(missing_codes),
    )


def _parse_doc_blocks(lines):
    """Parse raw .epcb2/.esch2 lines into per-DOCHEAD blocks preserving line indices."""
    blocks = []
    cur = None
    for idx, line in enumerate(lines):
        if not line.strip() or '||' not in line:
            continue
        h_raw, v_raw = line.split('||', 1)
        head = json.loads(h_raw)
        kind = head.get('type')
        suffix = '|' if v_raw.endswith('|') else ''
        body = json.loads((v_raw[:-1] if suffix else v_raw) or 'null')
        if kind == 'DOCHEAD' and isinstance(body, dict):
            cur = (body.get('docType'), body.get('uuid'), [])
            blocks.append(cur)
        if cur is not None:
            cur[2].append((idx, h_raw, suffix, head, body))
    return blocks


def _rewrite_doc_file(path, catalog, force=False):
    lines = path.read_text('utf-8-sig').splitlines()
    blocks = _parse_doc_blocks(lines)
    dev_attrs_by_id = {}
    file_changed = False
    updated_devices = 0
    updated_instances = 0
    updated_codes = set()
    for doc_type, doc_id, entries in blocks:
        if doc_type != 'DEVICE':
            continue
        for idx, h_raw, suffix, head, body in entries:
            if head.get('type') == 'META' and isinstance(body, dict):
                attrs = body.get('attributes')
                if isinstance(attrs, dict):
                    dev_attrs_by_id[doc_id] = attrs
                    code = _needs_sync(attrs, force=force)
                    if code and code in catalog and _apply_3d(attrs, catalog[code]):
                        updated_devices += 1
                        updated_codes.add(code)
                        file_changed = True
                        lines[idx] = f'{h_raw}||{compact(body)}{suffix}'
    for doc_type, _, entries in blocks:
        if doc_type not in ('PCB', 'SCH_PAGE'):
            continue
        rows = [(head, body) for _, _, _, head, body in entries]
        snapshots = {idx: compact(body) for idx, _, _, _, body in entries}
        n_inst, cset = _sync_doc_rows_3d(rows, dev_attrs_by_id, catalog, force=force)
        if n_inst:
            updated_instances += n_inst
            updated_codes.update(cset)
            for idx, h_raw, suffix, _, body in entries:
                encoded = compact(body)
                if encoded != snapshots[idx]:
                    file_changed = True
                    lines[idx] = f'{h_raw}||{encoded}{suffix}'
    if file_changed:
        path.write_text('\n'.join(lines) + '\n', encoding='utf-8')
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

    # Pass 1: collect all unique LCSC codes that need 3D refresh (DEVICE META + COMPONENT/ATTR).
    codes = set()
    scanned = 0
    for file in files:
        blocks = _parse_doc_blocks(file.read_text('utf-8-sig').splitlines())
        dev_attrs_by_id = {}
        for doc_type, doc_id, entries in blocks:
            if doc_type != 'DEVICE':
                continue
            for _, _, _, head, body in entries:
                if head.get('type') == 'META' and isinstance(body, dict):
                    attrs = body.get('attributes')
                    if isinstance(attrs, dict):
                        dev_attrs_by_id[doc_id] = attrs
                        code = _needs_sync(attrs, force=force)
                        if code:
                            codes.add(code)
                            scanned += 1
        for doc_type, _, entries in blocks:
            if doc_type in ('PCB', 'SCH_PAGE'):
                rows = [(head, body) for _, _, _, head, body in entries]
                codes.update(_collect_doc_codes(rows, dev_attrs_by_id, force=force))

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
