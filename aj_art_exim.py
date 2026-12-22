#!/usr/bin/env python3
"""Export and import local Art Studio (2D) and MasterBlocks (3D) drafts for Animal Jam (Play Wild).

Standard library only. Supports macOS source exports and Windows targets via winreg
(or a JSON registry file for testing / offline inspection).
"""

import argparse
import base64
import datetime
import hashlib
import io
import json
import os
import plistlib
import re
import shutil
import struct
import sys
import tempfile
import time
import zipfile
import zlib

CRYPTO_KEY_PREF_NAME = "9978e9f39c218d674463dab9dc728bd6"
WIN_COMPANY_PRODUCT_KEY = r"Software\WildWorks\Animal Jam"
PREF_MARKERS = b"\x0f\x03\x00"
VERSION_PREFIX = "ArtStudioPainting__v2_"

MASK32 = 0xFFFFFFFF
_P1 = 0x9E3779B1
_P2 = 0x85EBCA77
_P3 = 0xC2B2AE3D
_P4 = 0x27D4EB2F
_P5 = 0x165667B1


def _rotl32(x, r):
    return ((x << r) | (x >> (32 - r))) & MASK32


def xxhash32(data, seed=0):
    n = len(data)
    i = 0
    if n >= 16:
        v1 = (seed + _P1 + _P2) & MASK32
        v2 = (seed + _P2) & MASK32
        v3 = seed & MASK32
        v4 = (seed - _P1) & MASK32
        limit = n - 16
        while i <= limit:
            d1, d2, d3, d4 = struct.unpack_from("<4I", data, i)
            i += 16
            v1 = (_rotl32((v1 + d1 * _P2) & MASK32, 13) * _P1) & MASK32
            v2 = (_rotl32((v2 + d2 * _P2) & MASK32, 13) * _P1) & MASK32
            v3 = (_rotl32((v3 + d3 * _P2) & MASK32, 13) * _P1) & MASK32
            v4 = (_rotl32((v4 + d4 * _P2) & MASK32, 13) * _P1) & MASK32
        h = (_rotl32(v1, 1) + _rotl32(v2, 7) + _rotl32(v3, 12) + _rotl32(v4, 18)) & MASK32
    else:
        h = (seed + _P5) & MASK32
    h = (h + n) & MASK32
    while i + 4 <= n:
        (k,) = struct.unpack_from("<I", data, i)
        i += 4
        h = (_rotl32((h + k * _P3) & MASK32, 17) * _P4) & MASK32
    while i < n:
        h = (_rotl32((h + data[i] * _P5) & MASK32, 11) * _P1) & MASK32
        i += 1
    h ^= h >> 15
    h = (h * _P2) & MASK32
    h ^= h >> 13
    h = (h * _P3) & MASK32
    h ^= h >> 16
    return h


def ck_chars_from_b64(ck_b64):
    raw = base64.b64decode(ck_b64)
    return [ord(c) for c in raw.decode("utf-8", errors="replace")]


def enc_key(name, ck_b64):
    ck_chars = ck_chars_from_b64(ck_b64)
    s = "".join(chr(ord(ch) ^ ck_chars[i % len(ck_chars)]) for i, ch in enumerate(name))
    return base64.b64encode(s.encode("utf-8")).decode("ascii")


def dec_key(pk, ck_b64):
    ck_chars = ck_chars_from_b64(ck_b64)
    s = base64.b64decode(pk + "=" * (-len(pk) % 4)).decode("utf-8")
    return "".join(chr(ord(ch) ^ ck_chars[i % len(ck_chars)]) for i, ch in enumerate(s))


def value_key_low_bytes(kn, ck_b64):
    ck_chars = ck_chars_from_b64(ck_b64)
    total_chars = len(kn) + len(ck_chars)
    buf = bytearray(2 * total_chars)
    ck_le = b"".join(struct.pack("<H", c) for c in ck_chars)
    k_le = kn.encode("utf-16-le")
    buf[0:len(ck_chars)] = ck_le[:len(ck_chars)]
    dst_off = len(ck_chars) + 1
    buf[dst_off:dst_off + len(kn)] = k_le[:len(kn)]
    return bytes(buf[2 * i] for i in range(total_chars))


def enc_value(pt_bytes, kn, ck_b64):
    ka = value_key_low_bytes(kn, ck_b64)
    L = len(ka)
    enc = bytes(pt_bytes[i] ^ ka[i % L] for i in range(len(pt_bytes)))
    trailer = PREF_MARKERS + xxhash32(pt_bytes).to_bytes(4, "little")
    return base64.b64encode(enc + trailer).decode("ascii")


def dec_value(pv, kn, ck_b64):
    raw = base64.b64decode(pv + "=" * (-len(pv) % 4))
    if len(raw) < 7:
        raise ValueError("preference value too short")
    ka = value_key_low_bytes(kn, ck_b64)
    L = len(ka)
    n = len(raw) - 7
    pt = bytes(raw[i] ^ ka[i % L] for i in range(n))
    tr = raw[n:]
    if tr[:3] != PREF_MARKERS:
        raise ValueError("unexpected trailer header (not a plain string value)")
    if xxhash32(pt).to_bytes(4, "little") != tr[3:]:
        raise ValueError("xxhash32 mismatch")
    return pt


class JsonPrefs:
    def __init__(self, path, readonly=False):
        self.path = path
        self.readonly = readonly
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                self.data = json.load(f)
        else:
            self.data = {"strings": {}}
        self.data.setdefault("strings", {})

    def get_str(self, name):
        return self.data["strings"].get(name)

    def set_str(self, name, val):
        if self.readonly:
            raise PermissionError("registry backend is read-only")
        self.data["strings"][name] = val

    def string_items(self):
        return list(self.data["strings"].items())

    def flush(self):
        if self.readonly:
            return
        with open(self.path, "w", encoding="utf-8") as f:
            json.dump(self.data, f, indent=2, sort_keys=True)


class WinRegPrefs:
    def __init__(self):
        import winreg
        self.winreg = winreg
        self.hkey = winreg.OpenKey(winreg.HKEY_CURRENT_USER, WIN_COMPANY_PRODUCT_KEY, 0, winreg.KEY_ALL_ACCESS)
        self._dirty = False

    def get_str(self, name):
        try:
            val, vtype = self.winreg.QueryValueEx(self.hkey, name)
        except FileNotFoundError:
            return None
        if vtype == self.winreg.REG_SZ and isinstance(val, str):
            return val
        return None

    def set_str(self, name, val):
        self.winreg.SetValueEx(self.hkey, name, 0, self.winreg.REG_SZ, val)
        self._dirty = True

    def string_items(self):
        nvals = self.winreg.QueryInfoKey(self.hkey)[1]
        out = []
        for i in range(nvals):
            name, val, vtype = self.winreg.EnumValue(self.hkey, i)
            if vtype == self.winreg.REG_SZ and isinstance(val, str):
                out.append((name, val))
        return out

    def flush(self):
        self.winreg.FlushKey(self.hkey)
        self.hkey.Close()

    def close(self):
        if self.hkey:
            self.winreg.CloseKey(self.hkey)
            self.hkey = None


def default_data_dir():
    if sys.platform == "win32":
        return os.path.join(os.environ.get("USERPROFILE", os.path.expanduser("~")),
                           "AppData", "LocalLow", "WildWorks", "Animal Jam")
    return os.path.expanduser("~/Library/Application Support/com.WildWorks.AnimalJam")


def default_mac_plist():
    return os.path.expanduser("~/Library/Preferences/com.WildWorks.AnimalJam.plist")


def painting_names(source_id, slot):
    base = f"{VERSION_PREFIX}{source_id}_{slot}"
    return base, f"{VERSION_PREFIX}{source_id}_Thumb_{slot}"


def checksum_key_for_filename(fname):
    return fname + "_CheckSum"


def find_source_crypto_key(prefs):
    ck = prefs.get_str(CRYPTO_KEY_PREF_NAME)
    if ck:
        try:
            base64.b64decode(ck)
            return ck
        except Exception:
            pass
    for name, val in prefs.string_items():
        if re.fullmatch(r"[0-9a-f]{32}", name or ""):
            try:
                if len(base64.b64decode(val)) == 8:
                    return val
            except Exception:
                pass
    raise RuntimeError(f"could not find ObscuredPrefs cryptoKey pref ({CRYPTO_KEY_PREF_NAME})")


def read_mac_plist_strings(plist_path):
    with open(plist_path, "rb") as f:
        pl = plistlib.load(f)
    return {k: v for k, v in pl.items() if isinstance(k, str) and isinstance(v, str)}


class DictPrefsSource:
    def __init__(self, mapping):
        self.mapping = mapping

    def string_items(self):
        return list(self.mapping.items())

    def get_str(self, name):
        return self.mapping.get(name)


def detect_source_id(data_dir, source_strings):
    candidates = {}
    ck = find_source_crypto_key(DictPrefsSource(source_strings))
    id_re = re.compile(rf"^{re.escape(VERSION_PREFIX)}(\d+)_(\d+)$")
    if os.path.isdir(data_dir):
        for fn in os.listdir(data_dir):
            m = id_re.match(fn)
            if m:
                candidates.setdefault(m.group(1), [0, 0])[0] += 1
    for pk in source_strings:
        try:
            kn = dec_key(pk, ck)
        except Exception:
            continue
        if kn.endswith("MasterblockSaveList"):
            sid = kn[:-len("MasterblockSaveList")]
            if sid.isdigit():
                candidates.setdefault(sid, [0, 0])[1] += 1
    if not candidates:
        raise RuntimeError("no local ArtStudio or MasterBlocks saves found to auto-detect source ID")
    best = sorted(candidates.items(), key=lambda kv: (kv[1][0], kv[1][1]), reverse=True)[0]
    return best[0]


def decode_key_map(source_strings, ck_b64):
    out = {}
    for pk, val in source_strings.items():
        try:
            kn = dec_key(pk, ck_b64)
        except Exception:
            continue
        if kn and all(32 <= ord(c) < 127 for c in kn):
            out[kn] = (pk, val)
    return out


def collect_source_export(data_dir, source_strings, source_id, all_drafts=True):
    ck = find_source_crypto_key(DictPrefsSource(source_strings))
    key_map = decode_key_map(source_strings, ck)
    id_re = re.compile(rf"^{re.escape(VERSION_PREFIX)}{re.escape(source_id)}_(\d+)$")

    paintings = []
    slot_nums = set()
    if os.path.isdir(data_dir):
        for fn in os.listdir(data_dir):
            m = id_re.match(fn)
            if m:
                slot_nums.add(int(m.group(1)))
    for slot in sorted(slot_nums):
        fname, tname = painting_names(source_id, slot)
        fpath = os.path.join(data_dir, fname)
        tpath = os.path.join(data_dir, tname)
        if not os.path.isfile(fpath):
            continue
        with open(fpath, "rb") as f:
            fbytes = f.read()
        tbytes = None
        if os.path.isfile(tpath):
            with open(tpath, "rb") as f:
                tbytes = f.read()
        with zipfile.ZipFile(io.BytesIO(fbytes)) as z:
            bad = z.testzip()
            if bad:
                raise RuntimeError(f"corrupt painting zip {fname}: bad entry {bad}")
            layer_count = len(z.infolist())
            if layer_count == 0:
                raise RuntimeError(f"painting {fname} has no layers")

        md5 = hashlib.md5(fbytes).hexdigest()
        thumb_md5 = hashlib.md5(tbytes).hexdigest() if tbytes is not None else None
        ck_rec = key_map.get(checksum_key_for_filename(fname))
        if ck_rec:
            stored_md5 = dec_value(ck_rec[1], checksum_key_for_filename(fname), ck).decode("ascii")
            if stored_md5.lower() != md5.lower():
                raise RuntimeError(f"MD5 mismatch against game checksum for {fname}: stored={stored_md5} actual={md5}")
        if tbytes is not None:
            tck_rec = key_map.get(checksum_key_for_filename(tname))
            if tck_rec:
                stored_tmd5 = dec_value(tck_rec[1], checksum_key_for_filename(tname), ck).decode("ascii")
                if stored_tmd5.lower() != thumb_md5.lower():
                    raise RuntimeError(f"thumbnail MD5 mismatch for {tname}")

        paintings.append({
            "slot": slot,
            "filename": fname,
            "thumb_filename": tname if tbytes is not None else None,
            "layers": layer_count,
            "md5": md5,
            "thumb_md5": thumb_md5,
            "size": len(fbytes),
            "data": fbytes,
            "thumb_data": tbytes,
        })

    listed_names = []
    sl_kn = f"{source_id}MasterblockSaveList"
    sl_rec = key_map.get(sl_kn)
    if sl_rec:
        sl_text = dec_value(sl_rec[1], sl_kn, ck).decode("utf-8")
        listed_names = [n for n in sl_text.split(",") if n]

    drafts_by_name = {}
    mb_prefix = f"{source_id}Masterblocks_"
    for kn, (pk, val) in key_map.items():
        if kn.startswith(mb_prefix):
            name = kn[len(mb_prefix):]
            pt = dec_value(val, kn, ck)
            obj = json.loads(pt.decode("utf-8"))
            reser = json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
            if reser != pt:
                obj_name = obj.get("name", name)
                drafts_by_name[name] = {"name": name, "json_obj": obj, "raw_pt": reser}
            else:
                drafts_by_name[name] = {"name": name, "json_obj": obj, "raw_pt": pt}

    ordered_names = [n for n in listed_names if n in drafts_by_name]
    for n in sorted(drafts_by_name):
        if n not in ordered_names:
            ordered_names.append(n)

    masterblocks = []
    for n in ordered_names:
        rec = drafts_by_name[n]
        masterblocks.append({
            "name": n,
            "in_save_list": n in listed_names,
            "block_count": len(rec["json_obj"].get("positions", [])),
            "json_bytes": json.dumps(rec["json_obj"], separators=(",", ":"), ensure_ascii=False).encode("utf-8"),
        })

    manifest = {
        "format": "aj-art-exim/1",
        "exported_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "source_id": source_id,
        "paintings": [
            {k: v for k, v in p.items() if k not in ("data", "thumb_data")}
            for p in paintings
        ],
        "masterblocks": [
            {k: v for k, v in mb.items() if k != "json_bytes"}
            for mb in masterblocks
        ],
        "source_save_list_count": len(listed_names),
    }
    return manifest, paintings, masterblocks


def write_bundle(out_path, manifest, paintings, masterblocks):
    def write_to_root(root):
        os.makedirs(os.path.join(root, "paintings"), exist_ok=True)
        os.makedirs(os.path.join(root, "masterblocks"), exist_ok=True)
        with open(os.path.join(root, "manifest.json"), "w", encoding="utf-8") as f:
            json.dump(manifest, f, indent=2, ensure_ascii=False)
        for p in paintings:
            with open(os.path.join(root, "paintings", p["filename"]), "wb") as f:
                f.write(p["data"])
            if p["thumb_data"] is not None:
                with open(os.path.join(root, "paintings", p["thumb_filename"]), "wb") as f:
                    f.write(p["thumb_data"])
        for i, mb in enumerate(masterblocks):
            fname = f"{i:03d}.json"
            with open(os.path.join(root, "masterblocks", fname), "wb") as f:
                f.write(mb["json_bytes"])
            manifest["masterblocks"][i]["file"] = fname
        with open(os.path.join(root, "manifest.json"), "w", encoding="utf-8") as f:
            json.dump(manifest, f, indent=2, ensure_ascii=False)

    if out_path.endswith(".zip"):
        tmp = tempfile.mkdtemp(prefix="aj_export_")
        try:
            write_to_root(tmp)
            with zipfile.ZipFile(out_path, "w", compression=zipfile.ZIP_DEFLATED) as z:
                for base, _, files in os.walk(tmp):
                    for fn in files:
                        full = os.path.join(base, fn)
                        z.write(full, os.path.relpath(full, tmp).replace(os.sep, "/"))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    else:
        write_to_root(out_path)


def read_bundle(bundle_path):
    tmp = None
    if bundle_path.endswith(".zip"):
        tmp = tempfile.mkdtemp(prefix="aj_import_")
        with zipfile.ZipFile(bundle_path) as z:
            z.extractall(tmp)
        root = tmp
    else:
        root = bundle_path
    try:
        with open(os.path.join(root, "manifest.json"), "r", encoding="utf-8") as f:
            manifest = json.load(f)
        paintings = []
        for pm in manifest["paintings"]:
            with open(os.path.join(root, "paintings", pm["filename"]), "rb") as f:
                data = f.read()
            thumb_data = None
            if pm.get("thumb_filename"):
                with open(os.path.join(root, "paintings", pm["thumb_filename"]), "rb") as f:
                    thumb_data = f.read()
            paintings.append({**pm, "data": data, "thumb_data": thumb_data})
        masterblocks = []
        for i, mm in enumerate(manifest["masterblocks"]):
            fname = mm.get("file") or f"{i:03d}.json"
            with open(os.path.join(root, "masterblocks", fname), "rb") as f:
                jb = f.read()
            masterblocks.append({**mm, "json_bytes": jb})
        return manifest, paintings, masterblocks
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)


def plan_and_run_import(manifest, paintings, masterblocks, prefs, data_dir, target_id=None,
                        on_collision="rename", all_drafts=False, overwrite_paintings=False,
                        dry_run=False, create_crypto_key=False, backup_dir=None, crypto_key=None):
    source_id = str(manifest["source_id"])
    target_id = str(target_id or source_id)

    ck_b64 = crypto_key or prefs.get_str(CRYPTO_KEY_PREF_NAME)
    if ck_b64:
        ck_b64 = ck_b64.strip()
        ck_chars_from_b64(ck_b64)
    else:
        if not create_crypto_key:
            raise RuntimeError(
                f"target has no {CRYPTO_KEY_PREF_NAME} cryptoKey in registry. "
                "Launch Play Wild on Windows and reach the main screen at least once, "
                "or pass --create-crypto-key (fresh profiles only) or --crypto-key."
            )
        ck_b64 = base64.b64encode(os.urandom(8)).decode("ascii")

    if enc_key(dec_key(enc_key("aj-self-test", ck_b64), ck_b64), ck_b64) != enc_key("aj-self-test", ck_b64):
        raise RuntimeError("crypto self-test failed")

    used_names = set()
    for name, _ in prefs.string_items():
        used_names.add(name)

    def reg_occupied(kn):
        return enc_key(kn, ck_b64) in used_names or prefs.get_str(enc_key(kn, ck_b64)) is not None

    occupied_slots = set()
    for fn in (os.listdir(data_dir) if os.path.isdir(data_dir) else []):
        m = re.match(rf"^{re.escape(VERSION_PREFIX)}{re.escape(target_id)}_(?:Thumb_)?(\d+)$", fn)
        if m:
            occupied_slots.add(int(m.group(1)))
    if reg_occupied(f"{VERSION_PREFIX}{target_id}_0_CheckSum"):
        for s in range(64):
            fn, tfn = painting_names(target_id, s)
            if reg_occupied(checksum_key_for_filename(fn)) or reg_occupied(checksum_key_for_filename(tfn)):
                occupied_slots.add(s)

    src_max_slot = max((int(p["slot"]) for p in paintings), default=-1)
    slot_plan = []
    used_target_slots = set(occupied_slots)
    for p in sorted(paintings, key=lambda x: int(x["slot"])):
        s_src = int(p["slot"])
        if overwrite_paintings:
            t_slot = s_src
        else:
            t_slot = None
            if s_src not in used_target_slots and s_src <= max(src_max_slot, 16):
                t_slot = s_src
            else:
                for cand in range(0, max(src_max_slot, 16) + 1):
                    if cand not in used_target_slots:
                        t_slot = cand
                        break
                if t_slot is None:
                    raise RuntimeError(
                        f"no free painting slots within 0..{max(src_max_slot, 16)} for slot {s_src}. "
                        "Target slots appear full; pass --overwrite-paintings (overwrites matching slots) "
                        "or clear slots on the target machine first."
                    )
        used_target_slots.add(t_slot)
        slot_plan.append((p, t_slot))

    sl_kn = f"{target_id}MasterblockSaveList"
    target_list = []
    sl_enc_name = enc_key(sl_kn, ck_b64)
    existing_sl_val = prefs.get_str(sl_enc_name)
    if existing_sl_val is not None:
        sl_plain = dec_value(existing_sl_val, sl_kn, ck_b64).decode("utf-8")
        target_list = [n for n in sl_plain.split(",") if n]

    existing_mb_names = set(target_list)
    for name in list(used_names):
        try:
            dk = dec_key(name, ck_b64)
        except Exception:
            continue
        if dk.startswith(f"{target_id}Masterblocks_"):
            existing_mb_names.add(dk[len(f"{target_id}Masterblocks_"):])

    mb_plan = []
    planned_names = set(existing_mb_names)
    selected_mb = [m for m in masterblocks if all_drafts or m.get("in_save_list", True)]
    for mb in selected_mb:
        orig_name = mb["name"]
        obj = json.loads(mb["json_bytes"].decode("utf-8"))
        if orig_name in planned_names:
            if on_collision == "skip":
                continue
            elif on_collision == "rename":
                base_new = f"{orig_name} (Mac)"
                cand = base_new
                n = 2
                while cand in planned_names:
                    cand = f"{base_new} {n}"
                    n += 1
                new_name = cand
            elif on_collision == "overwrite":
                new_name = orig_name
            else:
                raise ValueError(f"unknown collision policy {on_collision}")
        else:
            new_name = orig_name
        if new_name != orig_name:
            obj["name"] = new_name
            jb = json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        else:
            jb = mb["json_bytes"]
        kn = f"{target_id}Masterblocks_{new_name}"
        pv = enc_value(jb, kn, ck_b64)
        if dec_value(pv, kn, ck_b64) != jb:
            raise RuntimeError("internal round-trip verification failed for MasterBlocks value")
        mb_plan.append((orig_name, new_name, kn, pv))
        planned_names.add(new_name)

    merged_sl = list(target_list)
    for _, new_name, _, _ in mb_plan:
        if new_name not in merged_sl:
            merged_sl.append(new_name)
    sl_bytes = ",".join(merged_sl).encode("utf-8")
    sl_pv = enc_value(sl_bytes, sl_kn, ck_b64)
    if dec_value(sl_pv, sl_kn, ck_b64) != sl_bytes:
        raise RuntimeError("internal round-trip verification failed for MasterblockSaveList")

    writes_reg = []
    for p, t_slot in slot_plan:
        fname, tname = painting_names(target_id, t_slot)
        fpath = os.path.join(data_dir, fname)
        fmd5 = hashlib.md5(p["data"]).hexdigest()
        f_ck_kn = checksum_key_for_filename(fname)
        f_ck_pv = enc_value(fmd5.encode("ascii"), f_ck_kn, ck_b64)
        assert dec_value(f_ck_pv, f_ck_kn, ck_b64).decode("ascii") == fmd5
        writes_reg.append((enc_key(f_ck_kn, ck_b64), f_ck_pv))
        t_fname = None
        tpath = None
        if p.get("thumb_data") is not None:
            tpath = os.path.join(data_dir, tname)
            t_fname = tname
            tmd5 = hashlib.md5(p["thumb_data"]).hexdigest()
            t_ck_kn = checksum_key_for_filename(tname)
            t_ck_pv = enc_value(tmd5.encode("ascii"), t_ck_kn, ck_b64)
            writes_reg.append((enc_key(t_ck_kn, ck_b64), t_ck_pv))
        writes_reg.append(("__FILE__" + fpath, p["data"]))
        if tpath:
            writes_reg.append(("__FILE__" + tpath, p["thumb_data"]))

    writes_reg_mb = [(enc_key(kn, ck_b64), pv) for _, _, kn, pv in mb_plan]
    non_list_reg = [(pk, pv) for pk, pv in writes_reg if not pk.startswith("__FILE__")] + writes_reg_mb
    sl_write = (sl_enc_name, sl_pv) if sl_pv != existing_sl_val else None

    summary = {
        "target_id": target_id,
        "paintings_to_write": len(slot_plan),
        "masterblocks_to_write": len(mb_plan),
        "target_saves_list_length": len(merged_sl),
        "paintings_mapping": [(int(p["slot"]), t_slot) for p, t_slot in slot_plan],
        "masterblocks_renamed": [(o, n) for o, n, _, _ in mb_plan if o != n],
    }
    if dry_run:
        summary["dry_run"] = True
        return summary

    os.makedirs(data_dir, exist_ok=True)

    if backup_dir is None:
        backup_dir = os.path.join(os.path.dirname(os.path.abspath(data_dir.rstrip(os.sep))),
                                  f"aj-import-backup-{time.strftime('%Y%m%d-%H%M%S')}")
    os.makedirs(backup_dir, exist_ok=True)
    backup_manifest = {"registry_strings": {}, "files": {}}

    reg_items_all = non_list_reg + ([sl_write] if sl_write else [])
    if create_crypto_key and not prefs.get_str(CRYPTO_KEY_PREF_NAME) and not crypto_key:
        reg_items_all.append((CRYPTO_KEY_PREF_NAME, ck_b64))
        summary["created_crypto_key"] = True

    for pk, _ in reg_items_all:
        if pk not in backup_manifest["registry_strings"]:
            backup_manifest["registry_strings"][pk] = prefs.get_str(pk)
    for pk, data in writes_reg:
        if pk.startswith("__FILE__"):
            fpath = pk[len("__FILE__"):]
            if fpath not in backup_manifest["files"]:
                if os.path.exists(fpath):
                    bname = f"file_{len(backup_manifest['files']):04d}.bin"
                    shutil.copy2(fpath, os.path.join(backup_dir, bname))
                    backup_manifest["files"][fpath] = bname
                else:
                    backup_manifest["files"][fpath] = None

    with open(os.path.join(backup_dir, "undo-manifest.json"), "w", encoding="utf-8") as f:
        json.dump(backup_manifest, f, indent=2)

    for pk, data in writes_reg:
        if pk.startswith("__FILE__"):
            fpath = pk[len("__FILE__"):]
            with open(fpath, "wb") as f:
                f.write(data)
    for pk, pv in non_list_reg:
        prefs.set_str(pk, pv)
    if sl_write:
        prefs.set_str(sl_write[0], sl_write[1])
    if create_crypto_key and not prefs.get_str(CRYPTO_KEY_PREF_NAME) and not crypto_key:
        prefs.set_str(CRYPTO_KEY_PREF_NAME, ck_b64)
    prefs.flush()

    summary["backup_dir"] = backup_dir
    return summary


def _png_chunk(ctype, data):
    return (struct.pack(">I", len(data)) + ctype + data +
            struct.pack(">I", zlib.crc32(ctype + data) & MASK32))


def read_png_rgba(data):
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG")
    pos = 8
    idat = bytearray()
    w = h = ct = None
    while pos + 8 <= len(data):
        (length,) = struct.unpack_from(">I", data, pos)
        ctype = data[pos + 4:pos + 8]
        chunk = data[pos + 8:pos + 8 + length]
        pos += 12 + length
        if ctype == b"IHDR":
            w, h, bd, ct = struct.unpack_from(">IIBB", chunk, 0)
            if bd != 8 or ct not in (2, 6):
                raise ValueError(f"unsupported PNG bitdepth/color type {bd}/{ct}")
        elif ctype == b"IDAT":
            idat.extend(chunk)
        elif ctype == b"IEND":
            break
    bpp = 4 if ct == 6 else 3
    raw = zlib.decompress(bytes(idat))
    stride = w * bpp
    out = bytearray(w * h * 4)
    prev = bytearray(stride)
    idx = 0
    for y in range(h):
        ftype = raw[idx]
        idx += 1
        row = bytearray(raw[idx:idx + stride])
        idx += stride
        if ftype == 1:
            for i in range(bpp, stride):
                row[i] = (row[i] + row[i - bpp]) & 255
        elif ftype == 2:
            for i in range(stride):
                row[i] = (row[i] + prev[i]) & 255
        elif ftype == 3:
            for i in range(stride):
                left = row[i - bpp] if i >= bpp else 0
                row[i] = (row[i] + ((left + prev[i]) >> 1)) & 255
        elif ftype == 4:
            for i in range(stride):
                a = row[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                row[i] = (row[i] + pr) & 255
        prev = row
        if bpp == 4:
            out[y * stride:(y + 1) * stride] = row
        else:
            for x in range(w):
                out[(y * w + x) * 4:(y * w + x) * 4 + 4] = row[x * 3:x * 3 + 3] + b"\xff"
    return w, h, out


def write_png_rgba(w, h, rgba):
    raw = bytearray()
    stride = w * 4
    for y in range(h):
        raw.append(0)
        raw.extend(rgba[y * stride:(y + 1) * stride])
    ihdr = struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + _png_chunk(b"IHDR", ihdr) +
            _png_chunk(b"IDAT", zlib.compress(bytes(raw), 6)) + _png_chunk(b"IEND", b""))


def composite_layers(layers_bytes):
    base = None
    w = h = None
    stride = 0
    for lb in layers_bytes:
        lw, lh, px = read_png_rgba(lb)
        if base is None:
            base = px
            w, h = lw, lh
            stride = w * 4
            continue
        if (lw, lh) != (w, h):
            raise ValueError("layer size mismatch")
        for y in range(h):
            rs = y * stride
            if not any(px[rs + 3:rs + stride:4]):
                continue
            for i in range(rs, rs + stride, 4):
                sa = px[i + 3]
                if sa == 255:
                    base[i] = px[i]
                    base[i + 1] = px[i + 1]
                    base[i + 2] = px[i + 2]
                    base[i + 3] = 255
                elif sa:
                    da = base[i + 3]
                    out_a = sa + da - (sa * da + 127) // 255
                    if out_a:
                        base[i] = (px[i] * sa + (base[i] * da * (255 - sa) + 127) // 255) // out_a
                        base[i + 1] = (px[i + 1] * sa + (base[i + 1] * da * (255 - sa) + 127) // 255) // out_a
                        base[i + 2] = (px[i + 2] * sa + (base[i + 2] * da * (255 - sa) + 127) // 255) // out_a
                    base[i + 3] = out_a
    return write_png_rgba(w, h, base)


def flatten_bundle(bundle_path, out_dir):
    manifest, paintings, _ = read_bundle(bundle_path)
    os.makedirs(out_dir, exist_ok=True)
    written = []
    for p in paintings:
        with zipfile.ZipFile(io.BytesIO(p["data"])) as z:
            names = sorted(z.namelist(), reverse=True)
            layers = [z.read(n) for n in names]
        flat = composite_layers(layers)
        out_file = os.path.join(out_dir, f"painting_{p['slot']}_{p['filename']}.png")
        with open(out_file, "wb") as f:
            f.write(flat)
        written.append(out_file)
    return written


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    ep = sub.add_parser("export", help="export local drafts on macOS to a portable bundle (dir or .zip)")
    ep.add_argument("--out", required=True)
    ep.add_argument("--data-dir", default=default_data_dir())
    ep.add_argument("--plist", default=default_mac_plist(), help="macOS PlayerPrefs plist path (read-only)")
    ep.add_argument("--source-id", default=None)
    ep.add_argument("--all-drafts", action="store_true", default=True)

    vp = sub.add_parser("verify", help="verify an export bundle's CRCs, MD5s, and JSON")
    vp.add_argument("bundle")

    fp = sub.add_parser("flatten", help="render paintings to flattened PNG images outside the game")
    fp.add_argument("bundle")
    fp.add_argument("--out-dir", required=True)

    ip = sub.add_parser("import", help="import an export bundle into Windows Play Wild")
    ip.add_argument("bundle")
    ip.add_argument("--target-id", default=None)
    ip.add_argument("--data-dir", default=default_data_dir())
    ip.add_argument("--registry-json", default=None,
                    help="use a JSON registry file instead of winreg (for testing/non-Windows use)")
    ip.add_argument("--on-collision", choices=["rename", "overwrite", "skip"], default="rename")
    ip.add_argument("--all-drafts", action="store_true",
                    help="also import drafts not in the source MasterblockSaveList")
    ip.add_argument("--overwrite-paintings", action="store_true",
                    help="keep source slot indices and overwrite target paintings in those slots")
    ip.add_argument("--dry-run", action="store_true")
    ip.add_argument("--create-crypto-key", action="store_true")
    ip.add_argument("--crypto-key", default=None)
    ip.add_argument("--backup-dir", default=None)

    args = ap.parse_args()

    if args.cmd == "export":
        src_strings = read_mac_plist_strings(args.plist)
        sid = args.source_id or detect_source_id(args.data_dir, src_strings)
        manifest, paintings, masterblocks = collect_source_export(
            args.data_dir, src_strings, sid, all_drafts=args.all_drafts
        )
        write_bundle(args.out, manifest, paintings, masterblocks)
        n_p = len(manifest["paintings"])
        n_mb_listed = sum(1 for m in manifest["masterblocks"] if m["in_save_list"])
        n_mb_extra = len(manifest["masterblocks"]) - n_mb_listed
        print(json.dumps({
            "out": args.out, "source_id": sid, "paintings": n_p,
            "masterblocks_in_save_list": n_mb_listed,
            "masterblocks_unlisted_also_exported": n_mb_extra,
        }, indent=2))

    elif args.cmd == "verify":
        manifest, paintings, masterblocks = read_bundle(args.bundle)
        for p in paintings:
            assert hashlib.md5(p["data"]).hexdigest() == p["md5"]
            with zipfile.ZipFile(io.BytesIO(p["data"])) as z:
                assert z.testzip() is None
        for mb in masterblocks:
            obj = json.loads(mb["json_bytes"].decode("utf-8"))
            assert isinstance(obj, dict)
        print(json.dumps({
            "ok": True,
            "paintings": len(paintings),
            "masterblocks": len(masterblocks),
            "source_id": manifest["source_id"],
        }))

    elif args.cmd == "flatten":
        files = flatten_bundle(args.bundle, args.out_dir)
        print(f"wrote {len(files)} PNG files to {args.out_dir}")

    elif args.cmd == "import":
        manifest, paintings, masterblocks = read_bundle(args.bundle)
        if args.registry_json:
            prefs = JsonPrefs(args.registry_json)
        elif sys.platform == "win32":
            prefs = WinRegPrefs()
        else:
            raise RuntimeError("winreg is only available on Windows; use --registry-json for offline tests")
        try:
            summary = plan_and_run_import(
                manifest, paintings, masterblocks, prefs, args.data_dir,
                target_id=args.target_id, on_collision=args.on_collision,
                all_drafts=args.all_drafts, overwrite_paintings=args.overwrite_paintings,
                dry_run=args.dry_run, create_crypto_key=args.create_crypto_key,
                backup_dir=args.backup_dir, crypto_key=args.crypto_key,
            )
            print(json.dumps(summary, indent=2, default=str))
        finally:
            if hasattr(prefs, "close"):
                prefs.close()


if __name__ == "__main__":
    main()
