"""
S-99 bindings on the server: the 'S-99 Bindings' page and its API.

    GET    /bindings                                 the page
    POST   /api/bindings/stations                    multipart: contacts -> upload id + locations / loggers
    POST   /api/bindings/run                         multipart: upload | contacts, station, dl?, sip?, templates?,
                                                     overrides?, page? -> summary + output files
    GET    /api/bindings/runs                        recent runs (own runs; admin: all)
    GET    /api/bindings/runs/{id}/files/{name}      one output file
    GET    /api/bindings/runs/{id}/download          all outputs as a zip
    DELETE /api/bindings/runs/{id}

Files live in <data_dir>/bindings/uploads/<id>/ and <data_dir>/bindings/runs/<id>/, apart from
the dispensation jobs, and are removed after keep_days like the jobs.
"""

import json
import os
import shutil
import time
import uuid
import zipfile
from typing import Optional

from fastapi import Depends, File, Form, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, HTMLResponse

from .manager import safe_name

_HERE = os.path.dirname(os.path.abspath(__file__))


def register(app, cfg, auth, read_upload, version: str, login_required):
    root = os.path.join(cfg.data_dir, 'bindings')
    up_dir, run_dir = os.path.join(root, 'uploads'), os.path.join(root, 'runs')
    os.makedirs(up_dir, exist_ok=True)
    os.makedirs(run_dir, exist_ok=True)

    def tidy():
        if cfg.keep_days <= 0:
            return
        limit = time.time() - cfg.keep_days * 86400
        for base in (up_dir, run_dir):
            for d in os.listdir(base):
                p = os.path.join(base, d)
                try:
                    if os.path.getmtime(p) < limit:
                        shutil.rmtree(p, ignore_errors=True)
                except OSError:
                    pass

    def owned(path: str, who: dict) -> dict:
        try:
            with open(os.path.join(path, 'meta.json'), encoding='utf-8') as f:
                meta = json.load(f)
        except (OSError, ValueError):
            raise HTTPException(404, 'No such upload or run')
        if not who['admin'] and meta.get('user', '') != who['uid']:
            raise HTTPException(404, 'No such upload or run')
        return meta

    def save(folder: str, val, default: str) -> Optional[str]:
        if not val:
            return None
        p = os.path.join(folder, safe_name(val[0], default))
        with open(p, 'wb') as f:
            f.write(val[1])
        return p

    def _rid(x: str) -> str:
        if not x or safe_name(x) != x or len(x) > 40:
            raise HTTPException(404, 'No such upload or run')
        return x

    @app.get('/bindings', response_class=HTMLResponse, include_in_schema=False)
    def page():
        with open(os.path.join(_HERE, 'static', 'bindings.html'), encoding='utf-8') as f:
            return f.read().replace('{{VERSION}}', version).replace('{{LOGIN}}', 'true' if login_required() else 'false')

    @app.post('/api/bindings/stations')
    async def stations(who: dict = Depends(auth), contacts: UploadFile = File(...)):
        from ..bindings.pipeline import list_stations
        val = await read_upload(contacts, 'Contact sheet')
        if not val:
            raise HTTPException(400, 'Contact sheet file is required')
        uid = uuid.uuid4().hex[:12]
        folder = os.path.join(up_dir, uid)
        os.makedirs(folder)
        path = save(folder, val, 'contacts.csv')
        try:
            found = await run_in_threadpool(list_stations, path)
        except Exception as e:
            shutil.rmtree(folder, ignore_errors=True)
            raise HTTPException(400, f'Could not read the contact sheet: {type(e).__name__}: {e}')
        with open(os.path.join(folder, 'meta.json'), 'w', encoding='utf-8') as f:
            json.dump({'user': who['uid'], 'file': os.path.basename(path), 'created': time.time()}, f)
        tidy()
        return {'upload': uid, 'file': val[0], 'stations': found}

    @app.post('/api/bindings/run')
    async def run(who: dict = Depends(auth),
                  station: str = Form(...), dl: str = Form(''), upload: str = Form(''), page: int = Form(1),
                  contacts: Optional[UploadFile] = File(None), sip: Optional[UploadFile] = File(None),
                  templates: Optional[UploadFile] = File(None), overrides: Optional[UploadFile] = File(None)):
        from ..bindings.pipeline import run as run_pipeline
        rid = uuid.uuid4().hex[:12]
        folder = os.path.join(run_dir, rid)
        inp = os.path.join(folder, 'input')
        os.makedirs(inp)
        try:
            if upload:
                src = os.path.join(up_dir, _rid(upload))
                meta = owned(src, who)
                cpath = os.path.join(inp, meta['file'])
                shutil.copy(os.path.join(src, meta['file']), cpath)
            else:
                cpath = save(inp, await read_upload(contacts, 'Contact sheet'), 'contacts.csv')
                if not cpath:
                    raise HTTPException(400, 'Send the contact sheet, or the upload id from /api/bindings/stations')
            spath = save(inp, await read_upload(sip, 'Mini diagram'), 'sip.pdf')
            tpath = save(inp, await read_upload(templates, 'Fault templates'), 'templates.csv')
            opath = save(inp, await read_upload(overrides, 'Overrides'), 'overrides.csv')
            out = os.path.join(folder, 'output')
            try:
                summ = await run_in_threadpool(run_pipeline, cpath, station.strip(), out, dl.strip() or None, spath, tpath, opath, max(1, page))
            except ValueError as e:
                raise HTTPException(422, str(e))
            except Exception as e:
                raise HTTPException(400, f'Could not build the bindings: {type(e).__name__}: {e}')
        except HTTPException:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        summ.update({'id': rid, 'created': time.time(), 'user': who['uid']})
        with open(os.path.join(folder, 'meta.json'), 'w', encoding='utf-8') as f:
            json.dump(summ, f)
        tidy()
        return summ

    @app.get('/api/bindings/runs')
    def runs(limit: int = 50, who: dict = Depends(auth)):
        out = []
        for d in os.listdir(run_dir):
            try:
                with open(os.path.join(run_dir, d, 'meta.json'), encoding='utf-8') as f:
                    m = json.load(f)
            except (OSError, ValueError):
                continue
            if who['admin'] or m.get('user', '') == who['uid']:
                out.append(m)
        out.sort(key=lambda m: -m.get('created', 0))
        return out[:max(1, limit)]

    @app.get('/api/bindings/runs/{rid}/files/{name}')
    def run_file(rid: str, name: str, who: dict = Depends(auth)):
        folder = os.path.join(run_dir, _rid(rid))
        meta = owned(folder, who)
        if name not in meta.get('files', []):
            raise HTTPException(404, 'No such file')
        return FileResponse(os.path.join(folder, 'output', name), filename=name)

    @app.get('/api/bindings/runs/{rid}/download')
    def run_zip(rid: str, who: dict = Depends(auth)):
        folder = os.path.join(run_dir, _rid(rid))
        meta = owned(folder, who)
        zp = os.path.join(folder, f'{safe_name(meta.get("station", "STN"))}_bindings_{rid}.zip')
        if not os.path.exists(zp):
            with zipfile.ZipFile(zp, 'w', zipfile.ZIP_DEFLATED) as z:
                for n in meta.get('files', []):
                    z.write(os.path.join(folder, 'output', n), n)
        return FileResponse(zp, media_type='application/zip', filename=os.path.basename(zp))

    @app.delete('/api/bindings/runs/{rid}', status_code=204)
    def run_delete(rid: str, who: dict = Depends(auth)):
        folder = os.path.join(run_dir, _rid(rid))
        owned(folder, who)
        shutil.rmtree(folder, ignore_errors=True)
