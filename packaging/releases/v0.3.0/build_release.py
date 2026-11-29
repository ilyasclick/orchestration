#!/usr/bin/env python3
from pathlib import Path
import hashlib,json,shutil,subprocess,sys,tempfile,zipfile
ROOT=Path(__file__).resolve().parents[3]
HERE=Path(__file__).resolve().parent
M=json.loads((HERE/'SOURCE-MANIFEST.json').read_text())
OUT=ROOT/'dist-orchestration-v0.3.0'

def digest(b): return hashlib.sha256(b).hexdigest()

def archive(path,entries):
    with zipfile.ZipFile(path,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=9) as z:
        for name,data in sorted(entries):
            item=zipfile.ZipInfo(name,date_time=(2026,11,29,0,0,0)); item.create_system=3; item.external_attr=0o100644<<16; item.compress_type=zipfile.ZIP_DEFLATED
            z.writestr(item,data,compresslevel=9)
    with zipfile.ZipFile(path) as z:
        assert z.testzip() is None
        assert {n: z.read(n) for n in z.namelist()}==dict(entries)

def main():
    data={}
    with tempfile.TemporaryDirectory() as d:
        tmp=Path(d); (tmp/'package').mkdir()
        for r in M['files']:
            p=Path(r['path']); assert not p.is_absolute() and '..' not in p.parts and p.as_posix() not in data
            b=(ROOT/p).read_bytes(); assert len(b)==r['bytes'] and digest(b)==r['sha256'], p
            assert hashlib.sha1(f'blob {len(b)}\0'.encode()+b).hexdigest()==r['git_blob_sha1'],p
            data[p.as_posix()]=b; dest=tmp/'package'/p; dest.parent.mkdir(parents=True,exist_ok=True);dest.write_bytes(b)
        for f in ('SOURCE-MANIFEST.json','verify.py'): shutil.copy2(HERE/f,tmp/f)
        subprocess.run([sys.executable,str(tmp/'verify.py')],check=True)
    OUT.mkdir(exist_ok=True)
    plugin=OUT/'orchestration-plugin-v0.3.0.zip'; skill=OUT/'orchestration-skill-v0.3.0.zip'
    archive(plugin,list(data.items())+[('SOURCE-MANIFEST.json',(HERE/'SOURCE-MANIFEST.json').read_bytes())])
    archive(skill,[(k.removeprefix('skills/'),v) for k,v in data.items() if k.startswith('skills/orchestration/')])
    shutil.copy2(HERE/'SOURCE-MANIFEST.json',OUT/'SOURCE-MANIFEST.json')
    files=[plugin,skill,OUT/'SOURCE-MANIFEST.json']; (OUT/'SHA256SUMS.txt').write_text(''.join(f'{digest(p.read_bytes())}  {p.name}\n' for p in files))
    print((OUT/'SHA256SUMS.txt').read_text())
if __name__=='__main__':main()
