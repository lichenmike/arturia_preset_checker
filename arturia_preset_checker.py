import argparse
from pathlib import Path
import logging
import xml.etree.ElementTree as ET
import re
import json
import shutil


logFmt = '%(name)16s | %(lineno)4d | %(levelname)8s | %(message)s'
logging.basicConfig(level=logging.INFO, format=logFmt)

log = logging.getLogger(__name__)


def find_preset(parent: Path, name: str, max_depth: int = 3) -> Path | None:
    if max_depth == 0 or not parent.is_dir():
        return None
    for subdir in parent.iterdir():
        if not subdir.is_dir():
            continue
        candidate = subdir / name
        if candidate.exists():
            return candidate
        found = find_preset(subdir, name, max_depth - 1)
        if found:
            return found
    return None


def parse_args():
    parser = argparse.ArgumentParser(description='Checking Arturia plugins for broken presets')
    parser.add_argument('-d', '--directory', required=True, dest='plugin_dir', type=str, default=None,
                        help='Arturia Plugin Directory')
    parser.add_argument('-v', '--verbose', action='store_true', default=False,
                        help='Print each missing or out-of-place preset')
    parser.add_argument('-f', '--file', dest='report_file', type=str, default=None,
                        help='Write results to a JSON file')
    parser.add_argument('--fix-oop', action='store_true', default=False,
                        help='Move out-of-place presets to their expected locations')
    return parser.parse_args()


if __name__ == '__main__':
    args = parse_args()
    plugin_dir = Path(args.plugin_dir)
    
    if not plugin_dir.is_dir():
        raise NotADirectoryError('Provided path is not a directory.')
    
    preset_path = plugin_dir / 'Presets'
    instrument_list = [d for d in preset_path.iterdir() if d.is_dir()]

    log.debug(f'instrument_list: {instrument_list}')

    # rel_path -> {'status': 'missing'|'out_of_place', 'found': str|None}
    checked_presets: dict[str, dict] = {}

    for instrument_dir in instrument_list:
        xml_file = instrument_dir / 'presets.featured.xml'
        if not xml_file.exists():
            log.warning(f'No presets.featured.xml found for {instrument_dir.name}')
            continue

        try:
            raw = xml_file.read_text(encoding='utf-8', errors='replace')
            cleaned = re.sub(r'&(?!(?:amp|lt|gt|apos|quot|#\d+|#x[\da-fA-F]+);)', '&amp;', raw)
            root = ET.fromstring(cleaned)
        except ET.ParseError as e:
            log.warning(f'Could not parse XML for {instrument_dir.name}: {e}')
            continue

        for item in root.findall('item'):
            rel_path = item.get('path').lstrip('/')
            if rel_path in checked_presets:
                continue
            preset_file = preset_path / rel_path
            if preset_file.exists():
                continue

            found = find_preset(preset_file.parent, preset_file.name)
            if found:
                checked_presets[rel_path] = {
                    'status': 'out_of_place',
                    'found': str(found.relative_to(preset_path)),
                }
            else:
                checked_presets[rel_path] = {'status': 'missing', 'found': None}

    if args.fix_oop:
        for rel_path, info in checked_presets.items():
            if info['status'] != 'out_of_place':
                continue
            src = preset_path / info['found']
            dst = preset_path / rel_path
            shutil.move(src, dst)
            info['status'] = 'relocated'
            log.info(f'Relocated: {info["found"]} -> {rel_path}')

    missing_report: dict[str, dict] = {}
    for rel_path, info in checked_presets.items():
        instrument_name = Path(rel_path).parts[0]
        entry = missing_report.setdefault(instrument_name, {'missing': [], 'out_of_place': [], 'relocated': []})
        if info['status'] == 'out_of_place':
            entry['out_of_place'].append({'expected': rel_path, 'found': info['found']})
        elif info['status'] == 'relocated':
            entry['relocated'].append({'expected': rel_path, 'found': info['found']})
        else:
            entry['missing'].append(rel_path)

    print('\n--- Missing Preset Report ---')
    if not missing_report:
        print('All featured presets accounted for.')
    else:
        for instrument, lists in sorted(missing_report.items()):
            parts = []
            if lists['missing']:
                parts.append(f"{len(lists['missing'])} missing")
            if lists['out_of_place']:
                parts.append(f"{len(lists['out_of_place'])} out of place")
            if lists['relocated']:
                parts.append(f"{len(lists['relocated'])} relocated")
            print(f'{instrument}: {", ".join(parts)}')
            if args.verbose:
                for p in lists['missing']:
                    print(f'  [missing]      {p}')
                for p in lists['out_of_place']:
                    print(f'  [out of place] expected: {p["expected"]}')
                    print(f'                    found: {p["found"]}')
                for p in lists['relocated']:
                    print(f'  [relocated]    from: {p["found"]}')
                    print(f'                   to: {p["expected"]}')

    if args.report_file:
        report_path = Path(args.report_file)
        json_report = {
            instrument: {
                'missing': lists['missing'],
                'out_of_place': lists['out_of_place'],
                'relocated': lists['relocated'],
            }
            for instrument, lists in sorted(missing_report.items())
        }
        report_path.write_text(json.dumps(json_report, indent=2))
        print(f'\nReport written to {report_path}')

