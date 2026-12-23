#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
PDF 解锁小站 · 后端（Flask）

同一份代码既能在本机双击运行，也能直接部署到 Render。

本地运行：
    python pdf_unlock_app.py            # 自动打开 http://127.0.0.1:8765
部署到 Render：
    gunicorn pdf_unlock_app:app --bind 0.0.0.0:$PORT --timeout 300

接口：
    POST /api/decrypt            多文件上传，返回逐项结果
    GET  /api/download/<t>/<i>   下载单个解密后的 PDF
    GET  /api/zip/<t>            打包下载本批全部成功项
"""

import atexit
import io
import os
import shutil
import tempfile
import threading
import time
import uuid
import webbrowser
import zipfile
from pathlib import Path

import pymupdf
from flask import Flask, jsonify, request, send_file, send_from_directory

# ===== 配置（可用环境变量覆盖）=====
WEB_DIR = Path(__file__).resolve().parent / "web"
DEFAULT_PASSWORD = os.environ.get("PDF_UNLOCK_PASSWORD", "")
OUT_SUFFIX = "_解密"
JOB_TTL = int(os.environ.get("PDF_UNLOCK_TTL", 6 * 3600))          # 结果保留秒数
MAX_UPLOAD_MB = int(os.environ.get("PDF_UNLOCK_MAX_MB", 300))      # 单请求上限
# ================================

base_tmp = Path(tempfile.mkdtemp(prefix="pdf_unlock_"))
jobs = {}          # token -> {"dir": Path, "items": [...], "ts": float}
jobs_lock = threading.Lock()

app = Flask(__name__, static_folder=None)
app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_MB * 1024 * 1024


# ---------- 工具 ----------

def normalize_name(raw):
    """清洗浏览器传来的相对路径（文件夹上传会带子路径）。"""
    raw = (raw or "").replace("\\", "/").strip()
    parts = [p for p in raw.split("/") if p not in ("", ".", "..")]
    return "/".join(parts) or "unnamed.pdf"


def unique_name(name, used):
    if name not in used:
        used.add(name)
        return name
    stem, suffix = Path(name).stem, Path(name).suffix
    i = 1
    while f"{stem}_{i}{suffix}" in used:
        i += 1
    final = f"{stem}_{i}{suffix}"
    used.add(final)
    return final


def gc_jobs():
    now = time.time()
    with jobs_lock:
        dead = [t for t, j in jobs.items() if now - j["ts"] > JOB_TTL]
        for t in dead:
            shutil.rmtree(jobs[t]["dir"], ignore_errors=True)
            jobs.pop(t, None)


@atexit.register
def _cleanup():
    shutil.rmtree(base_tmp, ignore_errors=True)


# ---------- 静态页面 ----------

@app.after_request
def add_cors(resp):
    """允许 Netlify 上的前端跨域调用本后端。"""
    resp.headers["Access-Control-Allow-Origin"] = os.environ.get("PDF_UNLOCK_ORIGIN", "*")
    resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
    resp.headers["Access-Control-Expose-Headers"] = "Content-Disposition"
    return resp


@app.route("/api/<path:_any>", methods=["OPTIONS"])
def cors_preflight(_any):
    return ("", 204)


@app.get("/")
def index():
    return send_from_directory(WEB_DIR, "index.html")


@app.get("/config.js")
def config_js():
    """本地运行时动态注入配置；Netlify 上是同名的静态文件。"""
    pw = DEFAULT_PASSWORD.replace('"', '\\"')
    body = (
        "window.PDFUNLOCK_CONFIG = {\n"
        '  apiBase: "",\n'
        f'  defaultPassword: "{pw}",\n'
        '  privacyNote: "本地运行，文件不离开这台电脑。结果在临时目录，停止服务即清理。"\n'
        "};\n"
    )
    return app.response_class(body, mimetype="application/javascript")


@app.get("/<path:fname>")
def static_files(fname):
    if (WEB_DIR / fname).is_file():
        return send_from_directory(WEB_DIR, fname)
    return ("Not Found", 404)


# ---------- 接口 ----------

@app.post("/api/decrypt")
def api_decrypt():
    gc_jobs()
    password = (request.form.get("password") or "").strip() or DEFAULT_PASSWORD
    if not password:
        return jsonify({"error": "缺少打开密码"}), 400

    files = request.files.getlist("files")
    if not files:
        return jsonify({"error": "没有收到任何文件"}), 400

    token = uuid.uuid4().hex
    workdir = base_tmp / token
    outdir = workdir / "out"
    outdir.mkdir(parents=True, exist_ok=True)

    items, used = [], set()

    for f in files:
        rel = normalize_name(f.filename)

        if not rel.lower().endswith(".pdf"):
            items.append({"name": rel, "status": "ignored", "msg": "非 PDF，已忽略"})
            continue

        try:
            data = f.read()
        except Exception as e:
            items.append({"name": rel, "status": "fail", "msg": f"读取失败：{e}"})
            continue

        if not data:
            items.append({"name": rel, "status": "fail", "msg": "空文件"})
            continue

        try:
            doc = pymupdf.open(stream=data, filetype="pdf")
        except Exception as e:
            items.append({"name": rel, "status": "fail", "msg": f"打不开：{e}"})
            continue

        if not doc.needs_pass:
            doc.close()
            items.append({"name": rel, "status": "no_password", "msg": "文件本身未加密，已跳过"})
            continue

        try:
            unlocked = doc.authenticate(password) != 0
        except Exception:
            unlocked = False

        if not unlocked:
            doc.close()
            items.append({"name": rel, "status": "fail", "msg": "密码错误或文件损坏"})
            continue

        out_name = unique_name(Path(rel).stem + OUT_SUFFIX + ".pdf", used)
        dst = outdir / out_name
        try:
            doc.save(str(dst), garbage=4, deflate=True)
            pages = doc.page_count
            doc.close()
            items.append({
                "name": rel,
                "status": "ok",
                "msg": f"已解密，共 {pages} 页",
                "out": out_name,
                "size": dst.stat().st_size,
            })
        except Exception as e:
            doc.close()
            items.append({"name": rel, "status": "fail", "msg": f"保存失败：{e}"})

    with jobs_lock:
        jobs[token] = {"dir": workdir, "items": items, "ts": time.time()}

    return jsonify({"token": token, "items": items})


@app.get("/api/download/<token>/<int:index>")
def api_download(token, index):
    with jobs_lock:
        job = jobs.get(token)
    if not job:
        return "结果已过期，请重新处理", 404
    oks = [i for i in job["items"] if i.get("status") == "ok"]
    if index < 0 or index >= len(oks):
        return "文件不存在", 404
    path = job["dir"] / "out" / oks[index]["out"]
    if not path.exists():
        return "文件已被清理", 404
    return send_file(path, as_attachment=True, download_name=path.name,
                     mimetype="application/pdf")


@app.get("/api/zip/<token>")
def api_zip(token):
    with jobs_lock:
        job = jobs.get(token)
    if not job:
        return "结果已过期，请重新处理", 404
    oks = [i for i in job["items"] if i.get("status") == "ok"]
    if not oks:
        return "没有可下载的文件", 404

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for item in oks:
            p = job["dir"] / "out" / item["out"]
            if p.exists():
                zf.write(p, arcname=item["out"])
    buf.seek(0)
    name = f"PDF解密结果_{time.strftime('%Y%m%d_%H%M%S')}.zip"
    return send_file(buf, as_attachment=True, mimetype="application/zip", download_name=name)


@app.get("/api/health")
def api_health():
    return jsonify({"ok": True, "pymupdf": pymupdf.version[0]})


# ---------- 本地启动 ----------

def main():
    import argparse
    parser = argparse.ArgumentParser(description="PDF 解锁小站（本地网页版）")
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", 8765)))
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    url = f"http://{'127.0.0.1' if args.host in ('0.0.0.0', '') else args.host}:{args.port}"
    print("=" * 56)
    print("  PDF 解锁小站已启动")
    print(f"  浏览器打开：  {url}")
    print("  关闭本窗口即停止（Ctrl+C 也可以）")
    print("=" * 56)

    if not args.no_browser and args.host == "127.0.0.1":
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()

    app.run(host=args.host, port=args.port, debug=False, threaded=True)


if __name__ == "__main__":
    main()
