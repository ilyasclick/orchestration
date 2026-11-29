from pathlib import Path
import hashlib,json,re,unittest
ROOT=Path(__file__).resolve().parent
PKG=ROOT/'package'; REL=PKG/'Orchestration/protocol/releases/v0.5.0-rc.1'; REFS=PKG/'skills/orchestration/references'
def digest(b):return hashlib.sha256(b).hexdigest()
def select_active(active_ids,open_transitions=(),writers=1,case_conflict=False):
    # Reference model only; this does not implement a Library lock.
    if open_transitions or writers!=1 or case_conflict or len(active_ids)!=1:return 'BLOCKED'
    return active_ids[0]
def select_head(events):
    # Accepted chain model, rejects forks, cycles, gaps and unaccepted heads.
    if not events or len({x[0] for x in events})!=len(events):return 'BLOCKED'
    ids={x[0]:x for x in events}; roots=[x for x in events if x[1] is None]
    if len(roots)!=1 or any(not x[2] or (x[1] is not None and x[1] not in ids) for x in events):return 'BLOCKED'
    cur=roots[0][0]; seen={cur}
    while True:
        child=[x[0] for x in events if x[1]==cur]
        if len(child)>1:return 'BLOCKED'
        if not child:return cur if len(seen)==len(events) else 'BLOCKED'
        cur=child[0]
        if cur in seen:return 'BLOCKED'
        seen.add(cur)
class Package(unittest.TestCase):
    def test_source_manifest(self):
        m=json.loads((ROOT/'SOURCE-MANIFEST.json').read_text()); rows=m['files']; self.assertEqual({r['path'] for r in rows},{str(p.relative_to(PKG)) for p in PKG.rglob('*') if p.is_file()});
        for r in rows:
            b=(PKG/r['path']).read_bytes();self.assertEqual(len(b),r['bytes']);self.assertEqual(digest(b),r['sha256']);self.assertEqual(hashlib.sha1(f'blob {len(b)}\0'.encode()+b).hexdigest(),r['git_blob_sha1'])
        self.assertEqual(digest(''.join(r['path']+'\t'+r['sha256']+'\n' for r in rows).encode()),m['digest_sha256'])
    def test_bundle(self):
        m=json.loads((REL/'MANIFEST.json').read_text()); b=(PKG/m['bundled_copy_path']).read_text();self.assertEqual(digest((PKG/m['bundled_copy_path']).read_bytes()),m['bundled_copy_sha256']);self.assertEqual(len(m['protocol_files']),12); ids=[]
        for r in m['protocol_files']:
            p=PKG/r['path'];self.assertEqual(digest(p.read_bytes()),r['sha256']); self.assertIn(f'<!-- BEGIN {p.relative_to(REL)} sha256={r["sha256"]} -->\n{p.read_text().rstrip(chr(10))}\n<!-- END {p.relative_to(REL)} -->',b); ids.extend(re.findall(r'^R-[A-Z]+-\d{3}\.',p.read_text(),re.M))
        self.assertEqual(len(ids),128);self.assertEqual(len(set(ids)),128)
    def test_historical(self):
        m=json.loads((REL/'MANIFEST.json').read_text());self.assertEqual(len(m['historical_files']),8)
        for r in m['historical_files']:self.assertEqual(digest((PKG/r['path']).read_bytes()),r['sha256'])
    def test_candidate_status_versions(self):
        m=json.loads((REL/'MANIFEST.json').read_text());self.assertEqual(m['status'],'RELEASE_CANDIDATE_NOT_READY');self.assertFalse(m['production_pointer_changed']);self.assertEqual(m['target_version'],'0.5.0')
        for p in ['plugin.json','.codex-plugin/plugin.json']:self.assertEqual(json.loads((PKG/p).read_text())['version'],m['skill_version'])
        self.assertIn('version: "0.3.0-rc.1"',(PKG/'skills/orchestration/SKILL.md').read_text())
    def test_links(self):
        for p in (PKG/'skills/orchestration').rglob('*.md'):
            if 'history' in p.parts or p.name=='BUNDLED-PROTOCOL.md':continue
            for x in re.findall(r'\[[^\]]+\]\(([^)]+)\)',p.read_text()):
                if '://' not in x and not x.startswith('#'):self.assertTrue((p.parent/x).exists(),(p,x))
    def test_14_intents(self):
        text=(REFS/'COMMANDS.md').read_text(); ids=re.findall(r'^\| ([A-Z_]+) \|',text,re.M); self.assertEqual(len(ids),14);self.assertEqual(len(set(ids)),14);self.assertNotIn('BRANCH_COMPLETE',ids); self.assertIn('архивируй себя',text); self.assertIn('закрой ветку',text)
    def test_folder_first(self):
        for x in ['project/identity','instructions/core/bootstrap','instructions/core/safety','instructions/core/outcome','instructions/local/roles/default','instructions/local/safety/default']:self.assertEqual(len(list((PKG/'project-template'/x).glob('*.md'))),1)
    def test_core_route(self):
        t=(REL/'PROTOCOL.md').read_text();self.assertIn('01, 02, 03, 10',t); self.assertIn('при неизвестном намерении',t); self.assertIn('07, 05, 06',t)
class SelectorModel(unittest.TestCase):
    def test_single(self):self.assertEqual(select_active(['a']),'a')
    def test_gap(self):self.assertEqual(select_active([],['p']),'BLOCKED')
    def test_new_uncommitted(self):self.assertEqual(select_active(['b'],['p']),'BLOCKED')
    def test_collision(self):self.assertEqual(select_active(['a','b']),'BLOCKED')
    def test_writers(self):self.assertEqual(select_active(['a'],writers=2),'BLOCKED')
    def test_case(self):self.assertEqual(select_active(['a'],case_conflict=True),'BLOCKED')
    def test_chain(self):self.assertEqual(select_head([('a',None,True),('b','a',True)]),'b')
    def test_fork(self):self.assertEqual(select_head([('a',None,True),('b','a',True),('c','a',True)]),'BLOCKED')
    def test_unknown_predecessor(self):self.assertEqual(select_head([('a',None,True),('b','z',True)]),'BLOCKED')
    def test_unaccepted(self):self.assertEqual(select_head([('a',None,True),('b','a',False)]),'BLOCKED')
    def test_disconnected_cycle(self):self.assertEqual(select_head([('a',None,True),('b','c',True),('c','b',True)]),'BLOCKED')
if __name__=='__main__':unittest.main(verbosity=2)
