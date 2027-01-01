"""Personal & orchestra custom symbol dictionary for messy handwritten / regional symbols."""

from __future__ import annotations

import json
import os
import re
import threading
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

_write_lock = threading.Lock()


class SymbolConflict(ValueError):
    """An abbreviation already maps to a different or previously saved entry."""


def _default_dict_dir() -> Path:
    data_dir = os.environ.get("SYMSCORE_DATA_DIR")
    if data_dir:
        return Path(data_dir) / "custom_symbols"
    here = Path(__file__).resolve()
    for parent in here.parents:
        k = parent / "knowledge"
        if k.is_dir():
            return k
    return Path.cwd() / "knowledge"


class SymbolDictionary:
    """Stores user-tagged rare/handwritten symbols along with original scan crops."""

    def __init__(self, base_dir: Path | None = None) -> None:
        self.base_dir = Path(base_dir) if base_dir else _default_dict_dir()
        self.db_path = self.base_dir / "custom_symbols.json"
        self.crops_dir = self.base_dir / "custom_symbol_crops"
        self.base_dir.mkdir(parents=True, exist_ok=True)

    @contextmanager
    def _writer(self) -> Iterator[None]:
        # Lock a stable file across the entire read/modify/replace transaction.
        # The Qt controller uses the same byte on Windows and flock on Unix.
        with _write_lock, self.db_path.with_suffix(".json.lock").open("a+b") as lock:
            lock.seek(0)
            try:
                if os.name == "nt":
                    import msvcrt

                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as error:
                raise SymbolConflict("个人词典正由其他窗口保存，请稍后重试") from error
            yield

    def _document(self) -> dict[str, Any]:
        if not self.db_path.exists():
            return {"schema_version": "1.0.0", "entries": []}
        with self.db_path.open("r", encoding="utf-8-sig") as f:
            data = json.load(f)
        entries = data.get("entries") if isinstance(data, dict) else None
        if not isinstance(entries, list) or any(
            not isinstance(item, dict)
            or any(not isinstance(item.get(key), str) or not item[key].strip() for key in ("id", "raw_label", "canonical"))
            or any(not isinstance(item.get(key, ""), str) for key in ("zh_meaning", "origin_style"))
            or (item.get("crop_path") is not None and not isinstance(item["crop_path"], str))
            for item in entries
        ):
            raise ValueError("个人词典格式错误，已保留原文件")
        if len({item["id"].strip() for item in entries}) != len(entries):
            raise ValueError("个人词典有重复编号，已保留原文件")
        return data

    def _load(self) -> list[dict[str, Any]]:
        return self._document()["entries"]

    def _save(self, payload: dict[str, Any]) -> None:
        staged = self.db_path.with_suffix(f".{uuid.uuid4().hex}.tmp")
        staged.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        staged.replace(self.db_path)

    def list_entries(self) -> list[dict[str, Any]]:
        return self._load()

    def add_entry(
        self,
        *,
        raw_label: str,
        canonical: str,
        zh_meaning: str,
        category: str = "custom",
        origin_style: str = "",
        notes: str = "",
        source_image: Path | str | None = None,
        bbox: tuple[int, int, int, int] | None = None,
    ) -> dict[str, Any]:
        raw_label, canonical = raw_label.strip(), canonical.strip()
        if not raw_label or not canonical:
            raise ValueError("请填写原稿记号和标准术语")
        with self._writer():
            document = self._document()
            entries = document["entries"]
            for item in entries:
                if item.get("raw_label", "").strip().casefold() != raw_label.casefold():
                    continue
                prior = item.get("canonical", "").strip()
                if not source_image or prior != canonical:
                    raise SymbolConflict(f"「{raw_label}」已对应「{prior}」，未重复录入")
            entry_id = uuid.uuid4().hex[:10]
            crop_rel = None
            if source_image and bbox:
                from symscore.pdf_prep import crop_scan_region

                crop_file = self.crops_dir / f"{entry_id}.png"
                crop_scan_region(source_image, bbox, crop_file)
                crop_rel = str(crop_file.relative_to(self.base_dir))

            record = {
                "id": entry_id,
                "raw_label": raw_label.strip(),
                "canonical": canonical.strip(),
                "zh_meaning": zh_meaning.strip() or canonical,
                "category": category.strip(),
                "origin_style": origin_style.strip(),
                "notes": notes.strip(),
                "crop_path": crop_rel,
                "created_at": datetime.now(UTC).isoformat(),
            }
            entries.append(record)
            self._save(document)
            return record

    def delete_entry(self, entry_id: str) -> bool:
        with self._writer():
            document = self._document()
            entries = document["entries"]
            kept = [e for e in entries if e.get("id") != entry_id]
            if len(kept) == len(entries):
                return False
            document['entries'] = kept
            self._save(document)
            return True

    def apply_to_musicxml(
        self, xml_bytes: bytes, *, entries: list[dict[str, Any]] | None = None
    ) -> tuple[bytes, int]:
        """Apply a single snapshot of the personal dictionary to MusicXML words."""
        if entries is None:
            entries = self._load()
        if not entries:
            return xml_bytes, 0
        from symscore.ops import serialize_musicxml
        from symscore.validator import parse_musicxml

        # Match the original words once. Never feed a replacement through a second rule.
        mapping: dict[str, str] = {}
        for entry in entries:
            label = (entry.get("raw_label") or "").strip()
            target = (entry.get("canonical") or "").strip()
            if label and target:
                mapping.setdefault(label.casefold(), target)
        if not mapping:
            return xml_bytes, 0
        labels = "|".join(re.escape(label) for label in sorted(mapping, key=len, reverse=True))
        pattern = re.compile(r"(?<!\w)(?:" + labels + r")(?!\w)", re.IGNORECASE)
        replaced = 0

        def substitute(match: re.Match[str]) -> str:
            nonlocal replaced
            original = match.group()
            target = mapping.get(original.casefold(), original)
            if target != original:
                replaced += 1
            return target

        root = parse_musicxml(xml_bytes)
        for words in root.findall(".//direction-type/words"):
            if words.text:
                updated = pattern.sub(substitute, words.text)
                if updated != words.text:
                    words.text = updated
        return (serialize_musicxml(root) if replaced else xml_bytes), replaced

    def lookup(self, query: str) -> list[dict[str, Any]]:
        q = query.strip().lower()
        if not q:
            return self._load()
        return [
            e
            for e in self._load()
            if q in e["raw_label"].lower()
            or q in e["canonical"].lower()
            or q in e.get("zh_meaning", "").lower()
            or q in e.get("origin_style", "").lower()
        ]
