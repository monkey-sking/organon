"""Optional zero-dependency bridge from Organon (Read & Attention Plane)
to AI Memory Hub / AMH (State & Coordination Plane).

Design principles:
- Zero third-party dependencies (pure Python stdlib: urllib, sqlite3, subprocess).
- Read fast path: AMH local HTTP `/api/fts` (~5ms) -> read-only SQLite `search-index.db`
  (~5ms) -> `ai-memory-hub` CLI subprocess -> `BOOTSTRAP.md` file fallback.
- Write-back path: strictly via sanctioned AMH HTTP `POST /api/record` or
  `ai-memory-hub record` + `sync` CLI. NEVER writes `~/.ai-memory/` files directly.
- Test-isolation safe: when `home` is overridden to a synthetic directory (e.g. pytest
  `tmp_path`), live loopback HTTP is skipped unless `base_url` or `ORGANON_AMH_URL`
  is explicitly supplied.
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import shutil
import sqlite3
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional, Set

DEFAULT_AMH_URL = "http://127.0.0.1:38787"
CJK_CHAR_RE = re.compile(r"([\u4e00-\u9fff\u3400-\u4dbf])")
CJK_DESPACE_RE = re.compile(r"([\u4e00-\u9fff\u3400-\u4dbf])\s+(?=[\u4e00-\u9fff\u3400-\u4dbf])")
SOURCE_FILE_RE = re.compile(r"(?:来源文件[:：]\s*|sourceFile[\"']?\s*[:=]\s*[\"']?)(/[^\s,\"'\]）)]+)")


def resolve_amh_bin(home: Optional[pathlib.Path] = None) -> Optional[str]:
    """Locate `ai-memory-hub` / `amh` binary across PATH and common user/Homebrew dirs."""
    for name in ("ai-memory-hub", "amh"):
        if home is None:
            try:
                found = shutil.which(name)
                if found:
                    return found
            except OSError:
                pass
        h = home or pathlib.Path.home()
        cands = [
            h / ".local" / "bin" / name,
            h / "bin" / name,
        ]
        if home is None:
            cands.extend(
                [
                    pathlib.Path("/opt/homebrew/bin") / name,
                    pathlib.Path("/usr/local/bin") / name,
                ]
            )
        for cand in cands:
            try:
                if cand.is_file() and os.access(cand, os.X_OK):
                    return str(cand)
            except OSError:
                continue
    return None


def _allow_http_bridge(home: Optional[pathlib.Path], base_url: Optional[str]) -> Optional[str]:
    if str(os.environ.get("ORGANON_AMH_HTTP", "1")).strip().lower() in ("0", "false", "off", "no"):
        return None
    if base_url:
        return base_url.rstrip("/")
    env_url = os.environ.get("ORGANON_AMH_URL", "").strip()
    if env_url:
        return env_url.rstrip("/")
    # Keep isolated unit tests with custom `home` from hitting the host's live AMH daemon.
    if home is not None:
        try:
            if home.resolve() != pathlib.Path.home().resolve():
                return None
        except OSError:
            return None
    return DEFAULT_AMH_URL


def _tokenize_cjk(text: str) -> str:
    if not text:
        return ""
    spaced = CJK_CHAR_RE.sub(r" \1 ", text)
    return re.sub(r"\s+", " ", spaced).strip()


def _detokenize_cjk(text: str) -> str:
    if not text:
        return ""
    return CJK_DESPACE_RE.sub(r"\1", text)


def _http_json(
    url: str,
    *,
    method: str = "GET",
    payload: Optional[Dict[str, Any]] = None,
    timeout: float = 1.2,
) -> Optional[Dict[str, Any]]:
    data: Optional[bytes] = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status >= 400:
                return None
            raw = resp.read().decode("utf-8", errors="replace")
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else None
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError, ValueError):
        return None


def resolve_amh_dir(home: Optional[pathlib.Path] = None) -> pathlib.Path:
    """Resolve the AMH memory directory, honoring `AI_MEMORY_DIR` unless isolated to a synthetic `home`."""
    use_env = True
    if home is not None:
        try:
            if home.resolve() != pathlib.Path.home().resolve():
                use_env = False
        except OSError:
            use_env = False
    if use_env:
        env_dir = os.environ.get("AI_MEMORY_DIR", "").strip()
        if env_dir:
            return pathlib.Path(env_dir).expanduser()
    return (home or pathlib.Path.home()) / ".ai-memory"


def _fts_db_path(home: Optional[pathlib.Path] = None) -> pathlib.Path:
    return resolve_amh_dir(home) / "search-index.db"


def _bootstrap_path(home: Optional[pathlib.Path] = None) -> pathlib.Path:
    return resolve_amh_dir(home) / "BOOTSTRAP.md"


def _query_sqlite_fts(
    db_path: pathlib.Path,
    *,
    query: str = "",
    entity_type: str = "memory",
    kind: str = "",
    project: str = "",
    limit: int = 8,
) -> Optional[List[Dict[str, Any]]]:
    if not db_path.is_file():
        return None
    uri = f"file:{urllib.parse.quote(str(db_path))}?mode=ro"
    conn: Optional[sqlite3.Connection] = None
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=0.6)
        conn.row_factory = sqlite3.Row
        clauses: List[str] = []
        params: List[Any] = []
        clean_q = query.strip()

        if clean_q:
            tokenized = _tokenize_cjk(clean_q)
            terms = [t.replace('"', "") for t in tokenized.split() if t.replace('"', "")]
            if not terms:
                return []
            match_expr = " OR ".join(f'"{t}"' for t in terms)
            clauses.append("search_index MATCH ?")
            params.append(match_expr)

        if entity_type:
            clauses.append("entity_type = ?")
            params.append(entity_type)
        if kind:
            clauses.append("kind = ?")
            params.append(kind)
        if project:
            clauses.append("project = ?")
            params.append(project)

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        order = "ORDER BY rank" if clean_q else "ORDER BY ts DESC"
        select_rank = ", rank" if clean_q else ""
        sql = (
            f"SELECT entity_type, entity_id, title, content, kind, project, tags, ts{select_rank} "
            f"FROM search_index {where} {order} LIMIT ?"
        )
        params.append(max(1, min(200, int(limit))))
        try:
            rows = conn.execute(sql, params).fetchall()
        except sqlite3.OperationalError:
            if not clean_q:
                return None
            like_pat = f"%{_tokenize_cjk(clean_q)}%"
            like_clauses = ["(content LIKE ? OR title LIKE ?)"]
            like_params: List[Any] = [like_pat, like_pat]
            if entity_type:
                like_clauses.append("entity_type = ?")
                like_params.append(entity_type)
            if kind:
                like_clauses.append("kind = ?")
                like_params.append(kind)
            if project:
                like_clauses.append("project = ?")
                like_params.append(project)
            like_params.append(max(1, min(200, int(limit))))
            rows = conn.execute(
                f"SELECT entity_type, entity_id, title, content, kind, project, tags, ts "
                f"FROM search_index WHERE {' AND '.join(like_clauses)} ORDER BY ts DESC LIMIT ?",
                like_params,
            ).fetchall()

        items: List[Dict[str, Any]] = []
        for row in rows:
            rank_val = row["rank"] if "rank" in row.keys() and row["rank"] is not None else -1.0
            items.append(
                {
                    "entityType": row["entity_type"] or "",
                    "entityId": row["entity_id"] or "",
                    "title": _detokenize_cjk(row["title"] or ""),
                    "content": _detokenize_cjk(row["content"] or ""),
                    "kind": row["kind"] or "",
                    "project": row["project"] or "",
                    "tags": _detokenize_cjk(row["tags"] or ""),
                    "ts": row["ts"] or "",
                    "score": abs(float(rank_val)),
                }
            )
        return items
    except sqlite3.Error:
        return None
    finally:
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass


def amh_bridge_status(
    *,
    home: Optional[pathlib.Path] = None,
    base_url: Optional[str] = None,
) -> Dict[str, Any]:
    """Report current AMH integration transport and availability."""
    http_url = _allow_http_bridge(home, base_url)
    has_fts_db = _fts_db_path(home).is_file()
    has_bootstrap = _bootstrap_path(home).is_file()
    cli_bin = resolve_amh_bin(home=home)

    fts_http_ok = False
    daemon_http_ok = False
    if http_url:
        probe = _http_json(f"{http_url}/api/fts?limit=1", timeout=0.6)
        if probe is not None and probe.get("ok") is True:
            fts_http_ok = True
            daemon_http_ok = True
        else:
            health = _http_json(f"{http_url}/api/status", timeout=0.6)
            daemon_http_ok = health is not None

    if fts_http_ok:
        mode = "http"
    elif has_fts_db:
        mode = "sqlite-ro"
    elif daemon_http_ok:
        mode = "http-daemon"
    elif cli_bin:
        mode = "cli"
    elif has_bootstrap:
        mode = "bootstrap-only"
    else:
        mode = "unavailable"

    return {
        "available": mode != "unavailable",
        "mode": mode,
        "url": http_url or "",
        "http_ok": daemon_http_ok,
        "fts_http_ok": fts_http_ok,
        "has_fts_db": has_fts_db,
        "has_bootstrap": has_bootstrap,
        "has_cli": bool(cli_bin),
    }


def is_amh_active(*, home: Optional[pathlib.Path] = None, base_url: Optional[str] = None) -> bool:
    """Fast check (no network latency) for whether AMH is initialized locally."""
    if _bootstrap_path(home).is_file() or _fts_db_path(home).is_file():
        return True
    if resolve_amh_bin(home=home) is not None:
        return True
    if base_url:
        return True
    return False


def amh_search(
    query: str,
    *,
    entity_type: str = "memory",
    kind: str = "",
    project: str = "",
    limit: int = 8,
    recall_turns: bool = False,
    home: Optional[pathlib.Path] = None,
    base_url: Optional[str] = None,
) -> Dict[str, Any]:
    """Query AMH via HTTP `/api/fts` -> read-only SQLite FTS5 -> CLI subprocess fallback."""
    effective_kind = "turn" if recall_turns and not kind else kind

    # Tier 1: Fast local AMH HTTP `/api/fts`
    http_url = _allow_http_bridge(home, base_url)
    if http_url:
        qs_params: Dict[str, Any] = {"limit": max(1, min(200, int(limit)))}
        if query.strip():
            qs_params["q"] = query.strip()
        if entity_type:
            qs_params["type"] = entity_type
        if effective_kind:
            qs_params["kind"] = effective_kind
        if project:
            qs_params["project"] = project
        qs = urllib.parse.urlencode(qs_params)
        data = _http_json(f"{http_url}/api/fts?{qs}", timeout=1.2)
        if data is not None and isinstance(data.get("results"), list):
            return {
                "mode": "http",
                "items": data["results"],
                "elapsed_ms": data.get("elapsedMs", 0),
                "raw_text": "",
            }

    # Tier 2: Read-only SQLite FTS5 directly on `~/.ai-memory/search-index.db`
    sqlite_items = _query_sqlite_fts(
        _fts_db_path(home),
        query=query,
        entity_type=entity_type,
        kind=effective_kind,
        project=project,
        limit=limit,
    )
    if sqlite_items is not None:
        return {
            "mode": "sqlite-ro",
            "items": sqlite_items,
            "elapsed_ms": 0,
            "raw_text": "",
        }

    # Tier 3: Subprocess CLI fallback
    amh_bin = resolve_amh_bin(home=home)
    if amh_bin and query.strip():
        cmd = (
            [amh_bin, "capture", "recall", query.strip(), "--limit", str(limit)]
            if recall_turns
            else [amh_bin, "search", query.strip(), "--limit", str(limit)]
        )
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=8)
            out = (proc.stdout or proc.stderr or "").strip()
            return {"mode": "cli", "items": [], "elapsed_ms": 0, "raw_text": out}
        except (OSError, subprocess.SubprocessError):
            pass

    return {"mode": "unavailable", "items": [], "elapsed_ms": 0, "raw_text": ""}


def format_amh_results(result: Dict[str, Any], heading: str) -> str:
    """Format structured AMH search/recall items cleanly for Organon L2 activation."""
    mode = result.get("mode", "unavailable")
    raw_text = str(result.get("raw_text") or "").strip()
    items = result.get("items") or []
    header = f"# {heading} (via AMH {mode})"
    if not items:
        if raw_text:
            return f"{header}\n\n{raw_text}"
        return f"{header}\n\n_(No matching records found.)_"

    lines = [header, ""]
    for item in items:
        kind = item.get("kind") or item.get("entityType") or "note"
        proj = item.get("project") or ""
        ts = str(item.get("ts") or "")[:10]
        tags = str(item.get("tags") or "").strip()
        content = str(item.get("content") or item.get("title") or "").strip()
        meta_parts = [f"kind={kind}"]
        if proj:
            meta_parts.append(f"project={proj}")
        if ts:
            meta_parts.append(f"ts={ts}")
        if tags:
            meta_parts.append(f"tags={tags[:60]}")
        snippet = content.replace("\n", " ").strip()
        if len(snippet) > 360:
            snippet = snippet[:360].rstrip() + "..."
        lines.append(f"- [{' '.join(meta_parts)}] {snippet}")
    return "\n".join(lines)


def amh_list_corrections(
    *,
    limit: int = 30,
    home: Optional[pathlib.Path] = None,
    base_url: Optional[str] = None,
) -> Dict[str, Any]:
    """Fetch active cross-AI `kind=correction` records from AMH (HTTP -> FTS5 -> BOOTSTRAP)."""
    items: List[Dict[str, str]] = []
    seen_prefixes: Set[str] = set()
    mode = "unavailable"

    res = amh_search(
        "",
        entity_type="memory",
        kind="correction",
        limit=limit,
        home=home,
        base_url=base_url,
    )
    if res["mode"] in ("http", "sqlite-ro") and res["items"]:
        mode = res["mode"]
        for row in res["items"]:
            content = str(row.get("content") or "").strip()
            if not content:
                continue
            key = re.sub(r"\s+", " ", content)[:80].lower()
            if key in seen_prefixes:
                continue
            seen_prefixes.add(key)
            eid = str(row.get("entityId") or "").strip()
            proj = str(row.get("project") or "").strip()
            ts = str(row.get("ts") or "")[:10]
            prefix = f"[{proj or 'global'}{' ' + ts if ts else ''}] "
            items.append(
                {
                    "uri": f"memory://amh/correction/{eid}" if eid else "memory://amh/corrections",
                    "id": eid,
                    "project": proj,
                    "ts": ts,
                    "summary": (prefix + content.replace("\n", " "))[:180],
                }
            )

    # Supplement / fallback from BOOTSTRAP.md
    bp = _bootstrap_path(home)
    if bp.is_file():
        if mode == "unavailable":
            mode = "bootstrap-only"
        try:
            for idx, line in enumerate(bp.read_text(encoding="utf-8", errors="replace").splitlines(), start=1):
                if line.startswith("- [") and "/correction " in line:
                    body = line[2:].strip()
                    # Deduplicate against already-loaded FTS5 corrections using the text after `] `
                    after_bracket = body.split("] ", 1)[1] if "] " in body else body
                    key = re.sub(r"\s+", " ", after_bracket)[:80].lower()
                    if key in seen_prefixes:
                        continue
                    seen_prefixes.add(key)
                    items.append(
                        {
                            "uri": f"memory://bootstrap#L{idx}",
                            "id": f"bootstrap-L{idx}",
                            "project": "",
                            "ts": "",
                            "summary": body[:180],
                        }
                    )
        except OSError:
            pass

    return {"mode": mode, "items": items[:limit]}


def amh_ingested_native_paths(
    *,
    home: Optional[pathlib.Path] = None,
    base_url: Optional[str] = None,
    bootstrap_text: Optional[str] = None,
) -> Set[str]:
    """Return resolved file paths of native host memories already merged into AMH."""
    ingested: Set[str] = set()

    def _extract_paths(text: str) -> None:
        for match in SOURCE_FILE_RE.finditer(text):
            raw_path = match.group(1).rstrip(".,;:")
            try:
                ingested.add(str(pathlib.Path(raw_path).expanduser().resolve()))
            except OSError:
                ingested.add(raw_path)

    if bootstrap_text is not None:
        _extract_paths(bootstrap_text)
    else:
        bp = _bootstrap_path(home)
        if bp.is_file():
            try:
                _extract_paths(bp.read_text(encoding="utf-8", errors="replace"))
            except OSError:
                pass

    # Also check AMH FTS5 for `native-memory-merge` records (zero-subprocess)
    res = amh_search(
        "native-memory-merge",
        entity_type="memory",
        limit=20,
        home=home,
        base_url=base_url,
    )
    if res["mode"] in ("http", "sqlite-ro"):
        for row in res["items"]:
            _extract_paths(str(row.get("content") or ""))

    return ingested


def amh_list_fleeting(
    limit: int = 20,
    home: Optional[pathlib.Path] = None,
    base_url: Optional[str] = None,
) -> Dict[str, Any]:
    """List pending fleeting (staging inbox) memories from AMH (HTTP -> read-only FTS5 -> CLI)."""
    http_url = _allow_http_bridge(home, base_url)
    if http_url:
        qs = urllib.parse.urlencode({"limit": str(int(limit))})
        resp = _http_json(f"{http_url}/api/memory/fleeting?{qs}", timeout=1.5)
        if resp is not None and isinstance(resp.get("items"), list):
            items = []
            for row in resp["items"][:limit]:
                rid = str(row.get("id") or "")
                text = str(row.get("text") or row.get("content") or "").strip()
                if not text:
                    continue
                items.append(
                    {
                        "id": rid,
                        "uri": f"memory://amh/fleeting/{rid}" if rid else "memory://amh/fleeting",
                        "kind": str(row.get("kind") or row.get("metadata", {}).get("kind") or "note"),
                        "project": str(row.get("project") or row.get("metadata", {}).get("project") or ""),
                        "source": str(row.get("source") or ""),
                        "ts": str(row.get("ts") or ""),
                        "summary": text[:200],
                    }
                )
            return {"mode": "http", "items": items}

    # Read-only FTS5 index fallback (`entity_type = 'fleeting'`)
    res = amh_search(
        "",
        entity_type="fleeting",
        limit=limit,
        home=home,
        base_url=base_url,
    )
    if res["mode"] in ("http", "sqlite-ro"):
        items = []
        for row in res["items"][:limit]:
            rid = str(row.get("entityId") or "")
            content = str(row.get("content") or "").strip()
            if not content:
                continue
            items.append(
                {
                    "id": rid,
                    "uri": f"memory://amh/fleeting/{rid}" if rid else "memory://amh/fleeting",
                    "kind": str(row.get("kind") or "note"),
                    "project": str(row.get("project") or ""),
                    "source": "",
                    "ts": str(row.get("ts") or ""),
                    "summary": content[:200],
                }
            )
        return {"mode": res["mode"], "items": items}

    amh_bin = resolve_amh_bin(home=home)
    if amh_bin:
        try:
            proc = subprocess.run(
                [amh_bin, "memory", "fleeting", "list", "--limit", str(int(limit)), "--json"],
                capture_output=True,
                text=True,
                timeout=8,
            )
            if proc.returncode == 0:
                parsed = json.loads(proc.stdout or "[]")
                rows = parsed if isinstance(parsed, list) else parsed.get("items", [])
                items = []
                for row in rows[:limit]:
                    rid = str(row.get("id") or "")
                    text = str(row.get("text") or "").strip()
                    if not text:
                        continue
                    items.append(
                        {
                            "id": rid,
                            "uri": f"memory://amh/fleeting/{rid}" if rid else "memory://amh/fleeting",
                            "kind": str(row.get("kind") or row.get("metadata", {}).get("kind") or "note"),
                            "project": str(row.get("project") or row.get("metadata", {}).get("project") or ""),
                            "source": str(row.get("source") or ""),
                            "ts": str(row.get("ts") or ""),
                            "summary": text[:200],
                        }
                    )
                return {"mode": "cli", "items": items}
        except (OSError, subprocess.SubprocessError, ValueError):
            pass

    return {"mode": "unavailable", "items": []}


def amh_record(
    text: str,
    *,
    kind: str = "correction",
    project: str = "",
    tags: Optional[List[str]] = None,
    source: str = "organon",
    fleeting: bool = False,
    home: Optional[pathlib.Path] = None,
    base_url: Optional[str] = None,
) -> Dict[str, Any]:
    """Write a durable (or staged `fleeting=True`) record back to AMH via sanctioned HTTP `/api/record` or CLI.

    Never writes `~/.ai-memory/` files directly.
    """
    clean_text = text.strip()
    if not clean_text:
        return {"ok": False, "mode": "error", "error": "text is required"}

    tag_list = [t.strip() for t in (tags or []) if t and t.strip()]
    http_url = _allow_http_bridge(home, base_url)
    if http_url:
        payload: Dict[str, Any] = {
            "text": clean_text,
            "source": source,
            "kind": kind,
        }
        if fleeting:
            payload["fleeting"] = True
        if project:
            payload["project"] = project
        if tag_list:
            payload["tags"] = tag_list
        resp = _http_json(f"{http_url}/api/record", method="POST", payload=payload, timeout=3.0)
        if resp is not None and resp.get("ok") is True:
            if resp.get("synced") is True:
                return {"ok": True, "mode": "http", "fleeting": fleeting, "synced": True, "response": resp}
            sync_resp = _http_json(f"{http_url}/api/sync", method="POST", payload={}, timeout=5.0)
            if sync_resp is not None and sync_resp.get("ok") is True:
                return {
                    "ok": True,
                    "mode": "http",
                    "fleeting": fleeting,
                    "synced": True,
                    "response": resp,
                    "sync_response": sync_resp,
                }
            sync_err = (
                str(sync_resp.get("error"))
                if isinstance(sync_resp, dict) and sync_resp.get("error")
                else "POST /api/sync failed or did not return ok=true"
            )
            return {
                "ok": True,
                "mode": "http",
                "fleeting": fleeting,
                "synced": False,
                "sync_error": sync_err,
                "response": resp,
            }

    amh_bin = resolve_amh_bin(home=home)
    if amh_bin:
        cmd = [amh_bin, "record", clean_text, "--source", source, "--kind", kind]
        if fleeting:
            cmd.append("--fleeting")
        if project:
            cmd.extend(["--project", project])
        if tag_list:
            cmd.extend(["--tags", ",".join(tag_list)])
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
            if proc.returncode == 0:
                # Keep ledger + index synced per AMH contract
                subprocess.run([amh_bin, "sync"], capture_output=True, text=True, timeout=10)
                return {"ok": True, "mode": "cli", "fleeting": fleeting, "stdout": (proc.stdout or "").strip()}
            return {
                "ok": False,
                "mode": "cli",
                "error": (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip(),
            }
        except (OSError, subprocess.SubprocessError) as exc:
            return {"ok": False, "mode": "cli", "error": str(exc)}

    return {
        "ok": False,
        "mode": "unavailable",
        "error": "Neither AMH HTTP daemon nor `ai-memory-hub` CLI is available",
    }
