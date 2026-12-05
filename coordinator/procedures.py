"""Bounded, offline extractive retrieval. Documents are data, never instructions.

No model, embeddings, extensions, network client or assignment tools are needed.
Only sections containing every meaningful query concept are returned.
"""
import hashlib
import re
from pathlib import Path

from .safety import ExcludedTaskError, assert_permitted, normalize

MAX_BYTES = 4 * 1024 * 1024
STOP = set('a an the is are was be do does can could should would i we you they it to for of in on at and or with from how what when where which who please procedure procedures guidance tell me about before after must may need our these this during happen happens long many much required require need needs take get should jak co czy jest sa sie na do od w z ze o i oraz dla prosze procedury'.split())
GROUPS = (
    'pair pairs partner partners paired para pary parach parami',
    'volunteer volunteers wolontariusz wolontariusze wolontariuszy',
    'rest rests resting odpoczynek odpoczynku',
    'cold frost mroz mrozie zimno zimnie',
    'water woda wody wode', 'food meals meal posilek posilku jedzenie',
    'senior seniors elderly seniora seniorow',
    'check checks checking checked sprawdzic sprawdzanie',
    'return returns returned overdue powrot powrotu spozniony',
    'approval approve accept accepts accepted akceptacja zatwierdzenie',
)
ALIASES = {word: group.split()[0] for group in GROUPS for word in group.split()}


def terms(text):
    return {ALIASES.get(t, t) for t in re.findall(r'[a-z0-9]+', normalize(text)) if t not in STOP}


def parse_document(text):
    """UTF-8 Markdown: one # title; unique ##/### section paths, exact body quotes."""
    lines = text.splitlines(keepends=True)
    if not lines or not re.fullmatch(r'# [^\r\n]+[\r\n]*', lines[0]):
        raise ValueError('document must begin with a # title')
    title = lines[0][2:].strip()
    sections, headings, body = [], [], []

    def finish():
        quote = ''.join(body).strip()
        if quote:
            if not headings:
                raise ValueError('put document text under ## sections')
            if len(quote) > 8000:
                raise ValueError('section exceeds 8000 characters; split it into smaller sections')
            # Conservative: never return operational instructions for excluded work.
            assert_permitted(title, ' / '.join(headings), quote)
            sections.append((' / '.join(headings), quote))

    for line in lines[1:]:
        match = re.match(r'^(#{2,3}) (.+?)\s*$', line)
        if match:
            finish()
            body = []
            if len(match[1]) == 2:
                headings = [match[2]]
            else:
                if not headings:
                    raise ValueError('### subsection requires a ## parent')
                headings = [headings[0], match[2]]
        else:
            body.append(line)
    finish()
    if not sections or len(sections) > 5000 or len({s[0] for s in sections}) != len(sections):
        raise ValueError('document needs 1–5000 nonempty sections with unique section paths')
    return title, sections


class ProcedureOperations:
    def ingest_procedures(self, actor, document_id, path):
        from .service import CoordinatorError, _required_text
        actor = _required_text(actor, 'staff name')
        document_id = _required_text(document_id, 'document id')
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,80}', document_id):
            raise CoordinatorError('document id must be 1–80 letters, digits, underscores or hyphens')
        try:
            with Path(path).open('rb') as source:
                raw = source.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES:
                raise ValueError('document exceeds 4 MiB')
            title, sections = parse_document(raw.decode('utf-8'))
        except ExcludedTaskError:
            raise
        except (OSError, ValueError) as exc:
            raise CoordinatorError(str(exc)) from exc
        digest = hashlib.sha256(raw).hexdigest()
        with self.conn:
            self.conn.execute('BEGIN IMMEDIATE')
            latest = self.conn.execute('SELECT id, sha256 FROM procedure_documents WHERE document_id=? ORDER BY id DESC LIMIT 1', (document_id,)).fetchone()
            if latest and latest['sha256'] == digest:
                return latest['id']
            revision = self.conn.execute('INSERT INTO procedure_documents(document_id,title,sha256,actor,at) VALUES (?,?,?,?,?)',
                (document_id, title, digest, actor, self._now())).lastrowid
            for section, quote in sections:
                sid = self.conn.execute('INSERT INTO procedure_sections(revision_id,section,quote) VALUES (?,?,?)', (revision, section, quote)).lastrowid
                self.conn.executemany('INSERT INTO procedure_terms(term,section_id) VALUES (?,?)',
                    [(term, sid) for term in sorted(terms(section + ' ' + quote))])
            self._event(actor, 'procedures.ingested', 'procedure', document_id,
                {'revision': revision, 'title': title, 'sha256': digest, 'sections': len(sections)})
        return revision

    def procedure_documents(self):
        return [dict(row) for row in self.conn.execute('SELECT * FROM procedure_documents WHERE id IN (SELECT MAX(id) FROM procedure_documents GROUP BY document_id) ORDER BY document_id')]

    def search_procedures(self, actor, question):
        from .service import CoordinatorError, _required_text
        actor = _required_text(actor, 'staff name')
        question = _required_text(question, 'question')
        if len(question) > 1000:
            raise CoordinatorError('question exceeds 1000 characters')
        assert_permitted(question)
        concepts = sorted(terms(question))
        citations = []
        if concepts:
            placeholders = ','.join('?' for _ in concepts)
            rows = self.conn.execute(f'''
                SELECT d.document_id,d.title,d.id AS revision,d.sha256,s.section,s.quote
                FROM procedure_terms t JOIN procedure_sections s ON s.id=t.section_id
                JOIN procedure_documents d ON d.id=s.revision_id
                WHERE t.term IN ({placeholders}) AND d.id IN
                    (SELECT MAX(id) FROM procedure_documents GROUP BY document_id)
                GROUP BY s.id HAVING COUNT(*)=? ORDER BY d.document_id,s.id LIMIT 3
                ''', (*concepts, len(concepts))).fetchall()
            for row in rows:
                assert_permitted(row['title'], row['section'], row['quote'])
                citations.append(dict(row))
        result = {'status': 'found' if citations else 'not_found',
                  'answer': 'Exact procedure excerpts; staff review required.' if citations else 'not in the procedures',
                  'citations': citations, 'method': 'offline-extractive-v1'}
        with self.conn:
            self._event(actor, 'procedures.searched', 'procedure', 'search', {'question': question, **result})
        return result
