"""
Movements on the server: the 'Movements' page and its API.

    GET    /movements                                  the page
    GET    /api/movements/info                         whether reading a scanned SIP with Claude is on
    POST   /api/movements/run                          multipart: source=mini|model|sip, pdf?, model?, chainage?,
                                                       page?, station?, send_to_ai? -> summary + output files
    GET    /api/movements/runs                         recent runs (own; admin: all)
    GET    /api/movements/runs/{id}/files/{name}       one output file
    GET    /api/movements/runs/{id}/download           all outputs as a zip
    DELETE /api/movements/runs/{id}

Files live in <data_dir>/movements/runs/<id>/ and are removed after keep_days like the jobs.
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
    run_dir = os.path.join(cfg.data_dir, 'movements', 'runs')
    os.makedirs(run_dir, exist_ok=True)

    def tidy():
        if cfg.keep_days <= 0:
            return
        limit = time.time() - cfg.keep_days * 86400
        for d in os.listdir(run_dir):
            p = os.path.join(run_dir, d)
            try:
                if os.path.getmtime(p) < limit:
                    shutil.rmtree(p, ignore_errors=True)
            except OSError:
                pass

    def owned(rid: str, who: dict):
        if not rid or safe_name(rid) != rid or len(rid) > 40:
            raise HTTPException(404, 'No such run')
        folder = os.path.join(run_dir, rid)
        try:
            with open(os.path.join(folder, 'meta.json'), encoding='utf-8') as f:
                meta = json.load(f)
        except (OSError, ValueError):
            raise HTTPException(404, 'No such run')
        if not who['admin'] and meta.get('user', '') != who['uid']:
            raise HTTPException(404, 'No such run')
        return folder, meta

    def save(folder: str, val, default: str) -> Optional[str]:
        if not val:
            return None
        p = os.path.join(folder, safe_name(val[0], default))
        with open(p, 'wb') as f:
            f.write(val[1])
        return p

    @app.get('/movements', response_class=HTMLResponse, include_in_schema=False)
    def page():
        with open(os.path.join(_HERE, 'static', 'movements.html'), encoding='utf-8') as f:
            return f.read().replace('{{VERSION}}', version).replace('{{LOGIN}}', 'true' if login_required() else 'false')

    @app.get('/api/movements/info')
    def info(who: dict = Depends(auth)):
        from ..movements.sip_ai import MODEL, enabled, why_disabled
        on = enabled()
        return {'ai': on, 'ai_model': MODEL if on else '', 'ai_note': '' if on else why_disabled()}

    @app.post('/api/movements/run')
    async def run(who: dict = Depends(auth), source: str = Form(...), page: int = Form(1), station: str = Form(''),
                  send_to_ai: str = Form(''), pdf: Optional[UploadFile] = File(None), model: Optional[UploadFile] = File(None),
                  chainage: Optional[UploadFile] = File(None)):
        from ..movements.pipeline import run as run_pipeline
        if source not in ('mini', 'model', 'sip'):
            raise HTTPException(422, 'source must be mini, model or sip')
        rid = uuid.uuid4().hex[:12]
        folder = os.path.join(run_dir, rid)
        inp = os.path.join(folder, 'input')
        os.makedirs(inp)
        try:
            ppath = save(inp, await read_upload(pdf, 'Drawing'), 'drawing.pdf')
            mpath = save(inp, await read_upload(model, 'Station model'), 'model.json')
            cpath = save(inp, await read_upload(chainage, 'Chainage'), 'chainage.csv')
            if source in ('mini', 'sip') and not ppath:
                raise HTTPException(400, 'Send the drawing (PDF)')
            if source == 'model' and not mpath:
                raise HTTPException(400, 'Send the station model (JSON)')
            if source == 'sip':
                from ..movements.sip_ai import enabled, why_disabled
                if not enabled():
                    raise HTTPException(403, why_disabled())
                if send_to_ai.lower() not in ('1', 'yes', 'true', 'on'):
                    raise HTTPException(400, 'Confirm that the drawing may be sent to Anthropic\'s API')
            try:
                summ = await run_in_threadpool(
                    run_pipeline, os.path.join(folder, 'output'),
                    mpath if source == 'model' else None, ppath if source == 'mini' else None, max(1, page),
                    ppath if source == 'sip' else None, cpath, station.strip())
            except (ValueError, RuntimeError) as e:
                raise HTTPException(422, str(e))
            except Exception as e:
                raise HTTPException(400, f'Could not work out the movements: {type(e).__name__}: {e}')
        except HTTPException:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        summ.update({'id': rid, 'created': time.time(), 'user': who['uid'], 'source': source})
        with open(os.path.join(folder, 'meta.json'), 'w', encoding='utf-8') as f:
            json.dump(summ, f)
        tidy()
        return summ

    @app.get('/api/movements/runs')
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

    @app.get('/api/movements/runs/{rid}/files/{name}')
    def run_file(rid: str, name: str, who: dict = Depends(auth)):
        folder, meta = owned(rid, who)
        if name not in meta.get('files', []):
            raise HTTPException(404, 'No such file')
        return FileResponse(os.path.join(folder, 'output', name), filename=name)

    @app.get('/api/movements/runs/{rid}/download')
    def run_zip(rid: str, who: dict = Depends(auth)):
        folder, meta = owned(rid, who)
        zp = os.path.join(folder, f'{safe_name(meta.get("station") or "STN")}_movements_{rid}.zip')
        if not os.path.exists(zp):
            with zipfile.ZipFile(zp, 'w', zipfile.ZIP_DEFLATED) as z:
                for n in meta.get('files', []):
                    z.write(os.path.join(folder, 'output', n), n)
        return FileResponse(zp, media_type='application/zip', filename=os.path.basename(zp))

    @app.delete('/api/movements/runs/{rid}', status_code=204)
    def run_delete(rid: str, who: dict = Depends(auth)):
        folder, _ = owned(rid, who)
        shutil.rmtree(folder, ignore_errors=True)
