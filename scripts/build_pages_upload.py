"""Build a self-contained JS snippet that deploys site/ to Cloudflare Pages via the Direct Upload API.

Used when only an API-proxy (e.g. an MCP Cloudflare connector exposing cloudflare.request) is available instead of wrangler.
Usage: python scripts/build_pages_upload.py PROJECT OUT.js   (contains no credentials)
The snippet uses the `accountId` supplied by the connector; no account ID is stored in this repository.
"""
import base64
import json
import mimetypes
import sys
from pathlib import Path

from blake3 import blake3

ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / "site"
SPECIAL = {"_headers", "_redirects", "_routes.json"}


def main(project: str, out: str) -> None:
    files, manifest, special = [], {}, {}
    for p in sorted(SITE.rglob("*")):
        if not p.is_file():
            continue
        rel = "/" + p.relative_to(SITE).as_posix()
        data = p.read_bytes()
        if p.name in SPECIAL and p.parent == SITE:
            special[p.name] = data.decode()
            continue
        b64 = base64.b64encode(data).decode()
        h = blake3((b64 + p.suffix.lstrip(".")).encode()).hexdigest()[:32]
        ctype = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
        if p.suffix == ".svg":
            ctype = "image/svg+xml"
        files.append({"key": h, "value": b64, "metadata": {"contentType": ctype}, "base64": True})
        manifest[rel] = h
    js = """async () => {
  const project = %s; const files = %s; const manifest = %s; const special = %s;
  const base = "/accounts/" + accountId + "/pages/projects";
  let exists = true;
  try { await cloudflare.request({method: "GET", path: base + "/" + project}); } catch (e) { exists = false; }
  if (!exists) await cloudflare.request({method: "POST", path: base, body: {name: project, production_branch: "main"}});
  const tok = await cloudflare.request({method: "GET", path: base + "/" + project + "/upload-token"});
  const auth = {Authorization: "Bearer " + tok.result.jwt};
  const hashes = files.map(f => f.key);
  const miss = await cloudflare.request({method: "POST", path: "/pages/assets/check-missing", headers: auth, body: {hashes}});
  const missing = new Set(miss.result || []);
  const todo = files.filter(f => missing.has(f.key));
  for (let i = 0; i < todo.length; i += 10) {
    await cloudflare.request({method: "POST", path: "/pages/assets/upload", headers: auth, body: todo.slice(i, i + 10)});
  }
  await cloudflare.request({method: "POST", path: "/pages/assets/upsert-hashes", headers: auth, body: {hashes}});
  const form = new FormData();
  form.append("manifest", JSON.stringify(manifest));
  form.append("branch", "main");
  for (const [name, text] of Object.entries(special)) form.append(name, new Blob([text], {type: "text/plain"}), name);
  const dep = await cloudflare.request({method: "POST", path: base + "/" + project + "/deployments", body: form});
  return {created: !exists, uploaded: todo.length, total: files.length, url: dep.result.url, id: dep.result.id,
          stage: dep.result.latest_stage && dep.result.latest_stage.name, subdomain: dep.result.project_name};
}""" % (json.dumps(project), json.dumps(files), json.dumps(manifest), json.dumps(special))
    Path(out).write_text(js, encoding="utf-8")
    print(len(files), "files,", len(js) // 1024, "KB snippet")


def chunked(project: str, prefix: str, max_kb: int = 1400) -> None:
    """Same deploy, split into several smaller snippets (for connectors that cap the code size).
    Writes PREFIX.partN.js (asset uploads) and PREFIX.final.js (hash upsert + deployment). Run them in order."""
    files, manifest, special = [], {}, {}
    for p in sorted(SITE.rglob("*")):
        if not p.is_file():
            continue
        rel = "/" + p.relative_to(SITE).as_posix()
        data = p.read_bytes()
        if p.name in SPECIAL and p.parent == SITE:
            special[p.name] = data.decode()
            continue
        b64 = base64.b64encode(data).decode()
        h = blake3((b64 + p.suffix.lstrip(".")).encode()).hexdigest()[:32]
        ctype = "application/manifest+json" if p.suffix == ".webmanifest" else "image/svg+xml" if p.suffix == ".svg" else (mimetypes.guess_type(p.name)[0] or "application/octet-stream")
        files.append({"key": h, "value": b64, "metadata": {"contentType": ctype}, "base64": True})
        manifest[rel] = h
    head = """async () => {
  const project = %s; const base = "/accounts/" + accountId + "/pages/projects";
  let exists = true;
  try { await cloudflare.request({method: "GET", path: base + "/" + project}); } catch (e) { exists = false; }
  if (!exists) await cloudflare.request({method: "POST", path: base, body: {name: project, production_branch: "main"}});
  const tok = await cloudflare.request({method: "GET", path: base + "/" + project + "/upload-token"});
  const auth = {Authorization: "Bearer " + tok.result.jwt};
""" % json.dumps(project)
    parts, cur, size = [], [], 0
    for f in files:
        if cur and size + len(f["value"]) > max_kb * 1024:
            parts.append(cur); cur, size = [], 0
        cur.append(f); size += len(f["value"])
    if cur:
        parts.append(cur)
    for i, part in enumerate(parts):
        js = head + """  const files = %s;
  const miss = await cloudflare.request({method: "POST", path: "/pages/assets/check-missing", headers: auth, body: {hashes: files.map(f => f.key)}});
  const missing = new Set(miss.result || []);
  const todo = files.filter(f => missing.has(f.key));
  for (let i = 0; i < todo.length; i += 10) await cloudflare.request({method: "POST", path: "/pages/assets/upload", headers: auth, body: todo.slice(i, i + 10)});
  return {part: %d, files: files.length, uploaded: todo.length};
}""" % (json.dumps(part), i)
        Path(f"{prefix}.part{i}.js").write_text(js, encoding="utf-8")
    final = head + """  const manifest = %s; const special = %s;
  await cloudflare.request({method: "POST", path: "/pages/assets/upsert-hashes", headers: auth, body: {hashes: Object.values(manifest)}});
  const form = new FormData();
  form.append("manifest", JSON.stringify(manifest));
  form.append("branch", "main");
  for (const [name, text] of Object.entries(special)) form.append(name, new Blob([text], {type: "text/plain"}), name);
  const dep = await cloudflare.request({method: "POST", path: base + "/" + project + "/deployments", body: form});
  return {url: dep.result.url, id: dep.result.id, stage: dep.result.latest_stage && dep.result.latest_stage.name};
}""" % (json.dumps(manifest), json.dumps(special))
    Path(f"{prefix}.final.js").write_text(final, encoding="utf-8")
    print(len(parts), "parts + final;", len(files), "files")


if __name__ == "__main__":
    if len(sys.argv) > 3 and sys.argv[3] == "--chunked":
        chunked(sys.argv[1], sys.argv[2])
    else:
        main(sys.argv[1], sys.argv[2])
