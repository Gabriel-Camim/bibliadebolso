"""Envia a pasta biblia-audio para um bucket Cloudflare R2 (ou qualquer S3 compatível). Retoma de onde parou.

Variáveis (coloque no seu PC, nunca no chat): R2_ACCOUNT_ID, R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY, R2_BUCKET
Uso:  pip install boto3   e depois   python tools/enviar_audio_r2.py biblia-audio
Depois, na Render, defina BIBLE_AUDIO_BASE_URL com o endereço público do bucket (https://audio.seudominio.com) e faça deploy.
Lembre de liberar CORS no bucket para https://bibliadebolso.com (GET), porque o leitor busca index.json e os tempos (.json).
"""
import mimetypes
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import boto3

folder = Path(sys.argv[1] if len(sys.argv) > 1 else "biblia-audio")
need = ("R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY", "R2_BUCKET")
if any(not os.getenv(k) for k in need):
    raise SystemExit("Defina " + ", ".join(need))
s3 = boto3.client("s3", endpoint_url=f"https://{os.environ['R2_ACCOUNT_ID']}.r2.cloudflarestorage.com",
                  aws_access_key_id=os.environ["R2_ACCESS_KEY_ID"], aws_secret_access_key=os.environ["R2_SECRET_ACCESS_KEY"],
                  region_name="auto")
bucket = os.environ["R2_BUCKET"]
have = {}
for page in s3.get_paginator("list_objects_v2").paginate(Bucket=bucket):
    for obj in page.get("Contents", []):
        have[obj["Key"]] = obj["Size"]
files = [p for p in sorted(folder.rglob("*")) if p.is_file() and not p.name.endswith(".tmp") and p.name != "narracao.json"]
todo = [p for p in files if have.get(p.relative_to(folder).as_posix()) != p.stat().st_size or p.name == "index.json"]
print(f"{len(todo)} arquivos para enviar de {len(files)}")


def send(path):
    key = path.relative_to(folder).as_posix()
    kind = "audio/mpeg" if path.suffix == ".mp3" else (mimetypes.guess_type(path.name)[0] or "application/json")
    s3.upload_file(str(path), bucket, key, ExtraArgs={"ContentType": kind, "CacheControl": "public, max-age=86400" if path.name != "index.json" else "public, max-age=300"})
    return key


with ThreadPoolExecutor(max_workers=8) as pool:
    for i, key in enumerate(pool.map(send, todo), 1):
        if i % 50 == 0 or i == len(todo):
            print(f"{i}/{len(todo)} {key}", flush=True)
print("Pronto.")
