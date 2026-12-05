import hashlib, json, pathlib
r = pathlib.Path("own-loop-findings/2026-12-02")
m = {p.relative_to(r).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(r.rglob("*")) if p.is_file() and p.name != "MANIFEST.json"}
(r / "MANIFEST.json").write_text(json.dumps({"read": "2026-12-02", "sha256": m}, indent=1) + "\n", encoding="utf-8")
print(len(m))
