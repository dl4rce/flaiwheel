#!/usr/bin/env python3
"""Local-only v1.7 preparation and deferred PDF/visual-QA pipeline. No downloads."""
import argparse
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
from pathlib import Path
import shutil
import subprocess
from zipfile import ZipFile

from docx import Document
from lxml import etree

ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / 'flaiwheel_whitepaper_volker_geith_v1.6.docx'
TARGET = ROOT / 'flaiwheel_whitepaper_volker_geith_v1.7.docx'
OUTPUT = ROOT / 'v1.7_conversion'
NS = {'w': 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'}
W = '{' + NS['w'] + '}'
SOURCE_HASH = 'b5f0d828bffe76658e6ac47f0f9e868237e0303c436c6dbaadef7305dbb10bb9'


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def text(element):
    return ''.join(element.xpath('.//w:t/text()', namespaces=NS))


def replace(paragraph, old, new):
    # Replace only the matching text span; preserve surrounding runs and fields.
    nodes = paragraph.xpath('.//w:t', namespaces=NS)
    joined = ''.join(n.text or '' for n in nodes)
    assert joined.count(old) == 1, (old, joined)
    start = joined.index(old)
    end = start + len(old)
    offset = 0
    for node in nodes:
        value = node.text or ''
        left, right = offset, offset + len(value)
        if left <= start < right:
            node.text = value[:start-left] + new + value[max(0, end-left):]
        elif left < end and right > start:
            node.text = value[max(0, end-left):]
        offset = right


def inserted(template, content):
    result = deepcopy(template)
    for child in list(result):
        if child.tag != W + 'pPr':
            result.remove(child)
    run = etree.SubElement(result, W + 'r')
    props = template.find('.//' + W + 'rPr')
    if props is not None:
        run.append(deepcopy(props))
    etree.SubElement(run, W + 't').text = content
    return result


def prepare():
    assert digest(SOURCE) == SOURCE_HASH, 'Source changed: review rather than overwrite'
    if TARGET.exists():
        raise SystemExit('v1.7 already exists; edit that working copy, do not regenerate over it.')
    source = Document(SOURCE)  # Deliberately inspect with python-docx, preserve via ZIP patching.
    assert (len(source.paragraphs), len(source.tables), len(source.inline_shapes)) == (198, 2, 1)
    with ZipFile(SOURCE) as archive:
        parts = {info.filename: archive.read(info.filename) for info in archive.infolist()}
        body = etree.fromstring(parts['word/document.xml'])
        paragraphs = body.xpath('./w:body/w:p', namespaces=NS)
        footer = etree.fromstring(parts['word/footer1.xml'])
        replace(paragraphs[196], source.paragraphs[196].text,
                'Flaiwheel is available at flaiwheel.app and serves as the practical reference implementation for the concepts described here. The v3.17.0 software is source-available under Business Source License 1.1, not currently an Open Source licence. Its Additional Use Grant permits specified production uses, including non-commercial use and use by organisations with no more than ten individuals; a separate beta grant is time-limited through 31 December 2026. Other production use requires an appropriate commercial licence. The applicable release LICENSE governs; this summary is not legal advice. Feedback, criticism, and collaboration are welcome.')
        version = body.xpath('.//w:tbl', namespaces=NS)[1].xpath('.//w:p', namespaces=NS)[-1]
        replace(version, 'v1.6  ·  2026', 'v1.7 WORKING DRAFT  ·  1 December 2026  ·  Not for publication')
        replace(footer.xpath('.//w:p', namespaces=NS)[0], 'v1.6', 'v1.7 WORKING DRAFT')
        paragraphs[20].addprevious(inserted(paragraphs[31],
            'Editorial status — v1.7 working draft, not for publication. The incremental implementation update below is limited to released Flaiwheel v3.17.0. Earlier observations and measurements remain historical evidence, not newly replicated benchmarks. Pending topics are proposals only and must not be read as shipped capabilities.'))
        anchor = paragraphs[161]
        additions = [
            (paragraphs[156], 'Released Update — GitLab alongside GitHub (v3.17.0)'),
            (paragraphs[159], 'Released on 1 December 2026, Flaiwheel v3.17.0 adds GitLab.com and self-managed GitLab knowledge repositories alongside existing GitHub support, including nested groups, provider selection, and optional HTTPS usernames. GitLab onboarding uses authenticated glab and creates a private knowledge repository in the source namespace. GitHub onboarding and the public software download source remain unchanged.'),
            (paragraphs[159], 'Explicit token authentication uses repository-scoped Git subprocess settings rather than credentials embedded in newly cloned remote URLs. Global credential fallback is restricted to the same repository origin (scheme, hostname and port); projects on other origins need their own token. Project credential updates reach the active watcher without restart. Existing credential-bearing remotes are not automatically migrated. Provider selection is not evidence of tenant authorisation or cross-project sharing.'),
            (paragraphs[156], 'Pending Topics — Evidence Required Before Publication'),
            (paragraphs[159], 'Connection guidance — PENDING; not claimed shipped. A guided local/remote connection workflow, secure exposure defaults and client trust instructions await parent-supplied release and test evidence. GitLab repository HTTPS testing below is not validation of a remote MCP connection guide.'),
            (paragraphs[159], 'Knowledge lifecycle — PENDING; not claimed shipped. Review states, revision-bound confirmations, drift triage and lifecycle automation await parent-supplied release and test evidence. Existing quality gates must not be described as proof that knowledge is current.'),
            (paragraphs[159], 'Cross-project sharing — PENDING; not claimed shipped. Opt-in directional, read-only bugfix sharing, provenance and access boundaries await parent-supplied release and isolation-test evidence. GitLab/GitHub provider support does not establish sharing capability.'),
            (paragraphs[159], 'Temporal facts — PENDING; not claimed shipped. Time-valid infrastructure facts, validity windows and historical/current retrieval semantics await parent-supplied release and test evidence. Git history or session recollections alone do not establish present factual validity.'),
        ]
        for template, content in additions:
            anchor.addprevious(inserted(template, content))
        paragraphs[175].addprevious(inserted(paragraphs[167], 'Released Implementation Validation — v3.17.0'))
        paragraphs[175].addprevious(inserted(paragraphs[168],
            'Recorded release validation reports two passing production-image/GitLab end-to-end tests in 263.02 seconds with GitLab CE 18.6.1 and glab 1.134.0. The Docker scenarios exercise verified GitLab HTTPS, real embeddings, MCP and Web operations, restart persistence, and PTY-driven onboarding using actual glab commands. The ordinary suite recorded 550 passed and six opt-in tests skipped, with one existing Pydantic warning. These are historical release-test results, not tests rerun for this whitepaper update, and not productivity or retrieval-quality benchmarks. They do not establish live GitHub transport coverage or coverage of the installer fresh-service Docker build branch; production image build and service startup were exercised separately.'))
        core = etree.fromstring(parts['docProps/core.xml'])
        core_ns = {'dc': 'http://purl.org/dc/elements/1.1/', 'cp': 'http://schemas.openxmlformats.org/package/2006/metadata/core-properties', 'dcterms': 'http://purl.org/dc/terms/'}
        for prefix, tag, value in [
            ('dc', 'title', 'Beyond Code Generation — v1.7 Working Draft'),
            ('dc', 'creator', 'Volker Christopher Geith'),
            ('dc', 'subject', 'Local working draft; not for publication; released baseline v3.17.0'),
            ('cp', 'version', '1.7-working-draft'),
            ('cp', 'revision', '2'),
            ('cp', 'lastModifiedBy', 'Local v1.7 preparation workflow'),
            ('dcterms', 'modified', datetime.now(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')),
        ]:
            node = core.find('{' + core_ns[prefix] + '}' + tag)
            if node is None:
                node = etree.SubElement(core, '{' + core_ns[prefix] + '}' + tag)
            node.text = value
        modified = {'word/document.xml': body, 'word/footer1.xml': footer, 'docProps/core.xml': core}
        for name, element in modified.items():
            parts[name] = etree.tostring(element, xml_declaration=True, encoding='UTF-8', standalone=True)
        with ZipFile(TARGET, 'x') as out:
            for info in archive.infolist():
                out.writestr(info, parts[info.filename])
    verify()


def verify():
    assert digest(SOURCE) == SOURCE_HASH, 'v1.6 DOCX changed'
    pdf = ROOT / 'flaiwheel_whitepaper_volker_geith_v1.6.pdf'
    assert digest(pdf) == 'f14273bf8bbbc7d1613ebd62e3b2568377603abb6ccd9d34d2172cf274bded0c', 'v1.6 PDF changed'
    with ZipFile(SOURCE) as old, ZipFile(TARGET) as new:
        assert set(old.namelist()) == set(new.namelist())
        changed = [name for name in old.namelist() if old.read(name) != new.read(name)]
        assert set(changed) <= {'word/document.xml', 'word/footer1.xml', 'docProps/core.xml'}, changed
    d = Document(TARGET)
    assert len(d.inline_shapes) == 1 and len(d.tables) == 2 and len(d.sections) == 1
    assert d.core_properties.version in {'1.7-working-draft', '1.7'}
    print('Verified originals, package preservation, figure, tables and version.')
    print('Changed ZIP parts:', ', '.join(changed))
    print('Working copy:', TARGET)


def convert(final_facts_approved):
    if not final_facts_approved:
        raise SystemExit('Deferred: use --final-facts-approved only after final facts review; PDF remains a draft pending visual QA.')
    verify()
    converter = shutil.which('libreoffice') or shutil.which('soffice')
    native = Path('/Applications/LibreOffice.app/Contents/MacOS/soffice')
    if not converter and native.is_file():
        converter = str(native)
    if not converter:
        raise SystemExit('Missing LibreOffice command; no automatic installation permitted.')
    OUTPUT.mkdir(exist_ok=True)
    pdf = OUTPUT / (TARGET.stem + '.pdf')
    if pdf.exists():
        raise SystemExit('PDF exists: review/archive it explicitly before reconversion.')
    profile = (OUTPUT / 'libreoffice-profile').as_uri()
    subprocess.run([converter, '-env:UserInstallation=' + profile, '--headless', '--convert-to', 'pdf:writer_pdf_Export', '--outdir', str(OUTPUT), str(TARGET)], check=True)
    assert pdf.is_file() and pdf.stat().st_size > 0, 'Converter did not create PDF'
    print('PDF generated locally. Visual QA still required:', pdf)


def qa():
    renderer = shutil.which('pdftoppm')
    if not renderer:
        raise SystemExit('Missing pdftoppm command; no automatic installation permitted.')
    pdf = OUTPUT / (TARGET.stem + '.pdf')
    if not pdf.exists():
        raise SystemExit('No PDF yet; finalize facts and convert first.')
    pages = OUTPUT / 'pages'
    pages.mkdir(exist_ok=True)
    subprocess.run([renderer, '-png', '-scale-to', '1600', str(pdf), str(pages / 'page')], check=True)
    print('Rendered locally. Manually inspect every page, figure, tables, footer, breaks and pending labels; this command does not approve visual QA.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['prepare', 'verify', 'convert', 'qa'])
    parser.add_argument('--final-facts-approved', action='store_true')
    args = parser.parse_args()
    if args.action == 'convert':
        convert(args.final_facts_approved)
    else:
        {'prepare': prepare, 'verify': verify, 'qa': qa}[args.action]()
