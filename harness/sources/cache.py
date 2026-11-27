"""Content-addressed source versions, indexed by normalized URL."""
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from harness import util
from harness.models.slots import FileMutex


def normalize_url(url):
    parts = urlsplit(url.strip())
    if parts.scheme.lower() not in {"http", "https"} or not parts.hostname or parts.username or parts.password:
        raise ValueError("A public HTTP(S) URL without credentials is required")
    host = parts.hostname.encode("idna").decode("ascii").lower()
    if ":" in host:
        host = "[" + host + "]"
    port = parts.port
    if port and (parts.scheme.lower(), port) not in {("http", 80), ("https", 443)}:
        host += ":" + str(port)
    return urlunsplit((parts.scheme.lower(), host, parts.path or "/", parts.query, ""))


class SourceCache:
    def __init__(self, data_dir, *, now=util.now_iso):
        self.root = Path(data_dir) / "cache"
        self.now = now

    def _directory(self, sv_id):
        if not util.is_valid_id(sv_id, "source_version"):
            raise ValueError("Invalid source version ID")
        return self.root / sv_id

    def put(self, url, raw, text, *, final_url=None, content_type="", version_label="",
            published_date="", page_count=None, retrieved_at=None, **metadata):
        normalized = normalize_url(url)
        final = normalize_url(final_url or url)
        digest = util.sha256_bytes(raw)
        sv_id = util.new_id("source_version", normalized, digest)
        directory = self._directory(sv_id)
        with FileMutex(self.root / "index.lock"):
            if not (directory / "meta.json").exists():
                util.atomic_write_bytes(directory / "raw.bin", raw)
                util.atomic_write_text(directory / "text.txt", text)
                util.atomic_write_json(directory / "meta.json", {
                    **metadata, "id": sv_id, "url": normalized, "final_url": final,
                    "content_type": content_type, "retrieved_at": retrieved_at or self.now(),
                    "content_hash": digest, "version_label": version_label,
                    "published_date": published_date, "page_count": page_count,
                    "cache_ref": sv_id})
            index_path = self.root / "url_index.json"
            index = util.read_json(index_path) if index_path.exists() else {}
            index[normalized] = index[final] = sv_id
            util.atomic_write_json(index_path, index)
        return sv_id

    def get_text(self, source_version_id):
        path = self._directory(source_version_id) / "text.txt"
        return path.read_text(encoding="utf-8") if path.exists() else None

    def get_meta(self, source_version_id):
        path = self._directory(source_version_id) / "meta.json"
        return util.read_json(path) if path.exists() else None

    def lookup_url(self, url):
        normalized = normalize_url(url)
        with FileMutex(self.root / "index.lock"):
            path = self.root / "url_index.json"
            sv_id = (util.read_json(path) if path.exists() else {}).get(normalized)
            if sv_id and (self._directory(sv_id) / "meta.json").exists() and (
                    self._directory(sv_id) / "text.txt").exists():
                return sv_id
        return None
