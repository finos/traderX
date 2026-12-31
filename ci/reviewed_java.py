#!/usr/bin/env python3
"""Prepare Dependency-Check rules only for reviewed libraries in a reviewed state build."""
import csv
import datetime as dt
import hashlib
import json
from pathlib import Path
import sys
from xml.etree import ElementTree as ET
import zipfile

STATE = '009-order-management-matcher'
SERVICES = {'account-service', 'order-matcher', 'position-service', 'trade-processor', 'trade-service'}
PREVIOUS_EXPIRY = dt.date(2026, 12, 30)
EXPIRES = dt.date(2027, 1, 30)
RENEWED_STATES = {
    "007-observability-lgtm-compose",
    "008-pricing-awareness-market-data",
    STATE,
}
NS = 'https://jeremylong.github.io/DependencyCheck/dependency-suppression.1.3.xsd'


def prepare(root, module, output, today=None):
    canonical = root / '.github/gradle-cve-ignore-list.xml'
    baseline = canonical.read_text()
    state = json.loads((root / 'ci/state-metadata.json').read_text())['stateId']
    today = today or dt.datetime.now(dt.timezone.utc).date()
    services = SERVICES if state == STATE else ()
    scopes = root / 'ci/reviewed-states.json'
    if state != STATE and scopes.is_file():
        review = json.loads(scopes.read_text())
        if review['expires'] != PREVIOUS_EXPIRY.isoformat() + 'T00:00:00Z':
            raise ValueError('reviewed Java expiry differs from the approved window')
        services = review['states'].get(state, {}).get('java', ())
    expires = EXPIRES if state in RENEWED_STATES else PREVIOUS_EXPIRY
    if module not in services or today >= expires:
        output.write_text(baseline)
        return

    with (root / 'ci/java-evidence.csv').open(newline='') as source:
        rows = {row['JAR']: row for row in csv.DictReader(source)}
    matched = set()
    for jar in (root / module / 'build/libs').glob('*.jar'):
        with zipfile.ZipFile(jar) as archive:
            for member in archive.infolist():
                name = member.filename.removeprefix('BOOT-INF/lib/')
                if name not in rows or member.filename != 'BOOT-INF/lib/' + name:
                    continue
                data = archive.read(member)
                if (hashlib.sha256(data).hexdigest() != rows[name]['SHA-256']
                        or hashlib.sha1(data).hexdigest() != rows[name]['SHA-1']):
                    raise ValueError('unreviewed Java artifact: ' + name)
                matched.add(name)

    # Keep the baseline unchanged if there is no eligible bootJar. Dependency-Check
    # still scans the entire module and applies its normal failure threshold.
    ET.register_namespace('', NS)
    rules = ET.fromstring(baseline)
    for name in sorted(matched):
        row = rows[name]
        rule = ET.SubElement(rules, 'suppress', until=expires.isoformat() + 'Z')
        ET.SubElement(rule, 'notes').text = (f'TraderX #486 {state} cross-language match. {name} '
                                             f'SHA256 {row["SHA-256"]}. See catalog/security/009.')
        ET.SubElement(rule, 'sha1').text = row['SHA-1']
        for cve in row['Advisories'].split(','):
            ET.SubElement(rule, 'cve').text = cve
    ET.ElementTree(rules).write(output, encoding='utf-8', xml_declaration=True)
    print(f'{module}: verified {len(matched)} {state} Java libraries, expires {expires} UTC')


if __name__ == '__main__':
    prepare(Path(__file__).resolve().parents[1], sys.argv[1], Path(sys.argv[2]))
