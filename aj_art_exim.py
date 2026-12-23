#!/usr/bin/env python3
"""Export and import local Art Studio (2D), MasterBlocks (3D), and Music Sequencer tracks for Animal Jam (Play Wild).

Standard library only. Supports macOS source exports and Windows targets via winreg
(or a JSON registry file for testing / offline inspection).
"""

import argparse
import array
import base64
import datetime
import hashlib
import html
import io
import json
import math
import os
import plistlib
import re
import shutil
import struct
import sys
import tempfile
import time
import urllib.parse
import wave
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


_NOTE_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")


def midi_note_name(midi):
    m = int(midi)
    return f"{_NOTE_NAMES[m % 12]}{m // 12 - 1}"


# Verified instrument catalog (track patch_def_id = BundleIDChart DefID). Sources: local ChartCache
# (decrypted via tools/chart_cache_reader.py), UnityFS prefab bundles, and IL2CPP disassembly.
# Full provenance, ID-namespace explanation, and open leads are in RESEARCH-NOTES.md.
INSTRUMENT_CATALOG = {'70391': {'name': 'Simple Piano',
           'localization_def_id': '70592',
           'bundle_id_def_name': 'MiniGames/MusicSequencer/Piano',
           'asset_path': 'Audio/Sequencers/Seq_Piano',
           'prefab_asset': 'Seq_Piano',
           'bundle_name': 'osx_audio_sequencers_seq_piano',
           'engine': 'helm_synth',
           'mixer_name': 'MultiSequencer',
           'mixer_group': 'Piano',
           'mixer_groups': [],
           'default_unlocked': True,
           'unlock': None,
           'is_test': False,
           'gm_program': 0,
           'gm_program_name': 'Acoustic Grand Piano',
           'keyzones': []},
 '70465': {'name': 'Drum Kit',
           'localization_def_id': '70593',
           'bundle_id_def_name': 'MiniGames/MusicSequencer/DrumKit1',
           'asset_path': 'Audio/Sequencers/Seq_DrumKit1',
           'prefab_asset': 'Seq_DrumKit1',
           'bundle_name': 'osx_audio_sequencers_seq_drumkit1',
           'engine': 'sampler',
           'mixer_name': 'MultiSequencer',
           'mixer_group': None,
           'mixer_groups': ['Kick', 'Snare', 'Toms', 'Miscellaneous', 'Cymbals'],
           'default_unlocked': False,
           'unlock': {'potion_def_id': '70562', 'uservar_def_id': '70542', 'uservar_bit': 2},
           'is_test': False,
           'gm_program': None,
           'gm_program_name': 'GM Percussion (channel 10)',
           'keyzones': [{'min_key': 0,
                         'max_key': 60,
                         'root_key': 60,
                         'clip_name': 'DrumKit01_BD',
                         'group': 'Kick '},
                        {'min_key': 61,
                         'max_key': 61,
                         'root_key': 61,
                         'clip_name': 'DrumKit01_SD',
                         'group': 'Snare'},
                        {'min_key': 62,
                         'max_key': 62,
                         'root_key': 62,
                         'clip_name': 'DrumKit01_HT',
                         'group': 'Snare'},
                        {'min_key': 63,
                         'max_key': 63,
                         'root_key': 63,
                         'clip_name': 'DrumKit01_MT',
                         'group': 'Toms'},
                        {'min_key': 64,
                         'max_key': 64,
                         'root_key': 64,
                         'clip_name': 'DrumKit01_LT',
                         'group': 'Toms'},
                        {'min_key': 65,
                         'max_key': 65,
                         'root_key': 65,
                         'clip_name': 'DrumKit01_CP',
                         'group': 'Miscellaneous'},
                        {'min_key': 66,
                         'max_key': 66,
                         'root_key': 66,
                         'clip_name': 'DrumKit01_RS',
                         'group': 'Miscellaneous'},
                        {'min_key': 67,
                         'max_key': 67,
                         'root_key': 67,
                         'clip_name': 'DrumKit01_CB',
                         'group': 'Miscellaneous'},
                        {'min_key': 68,
                         'max_key': 68,
                         'root_key': 68,
                         'clip_name': 'DrumKit01_CH',
                         'group': 'Cymbals'},
                        {'min_key': 69,
                         'max_key': 69,
                         'root_key': 69,
                         'clip_name': 'DrumKit01_OH',
                         'group': 'Cymbals'},
                        {'min_key': 70,
                         'max_key': 70,
                         'root_key': 70,
                         'clip_name': 'DrumKit01_RC',
                         'group': 'Cymbals'},
                        {'min_key': 71,
                         'max_key': 126,
                         'root_key': 71,
                         'clip_name': 'DrumKit01_CC',
                         'group': 'Cymbals'}]},
 '70466': {'name': 'Chip Synth',
           'localization_def_id': '70594',
           'bundle_id_def_name': 'MiniGames/MusicSequencer/ChipSynth',
           'asset_path': 'Audio/Sequencers/Seq_ChipSynth',
           'prefab_asset': 'Seq_ChipSynth',
           'bundle_name': 'osx_audio_sequencers_seq_chipsynth',
           'engine': 'helm_synth',
           'mixer_name': 'MultiSequencer',
           'mixer_group': 'ChipSynth',
           'mixer_groups': [],
           'default_unlocked': False,
           'unlock': {'potion_def_id': '70561', 'uservar_def_id': '70542', 'uservar_bit': 1},
           'is_test': False,
           'gm_program': 80,
           'gm_program_name': 'Lead 1 (Square)',
           'keyzones': []},
 '70467': {'name': 'Bass',
           'localization_def_id': '70591',
           'bundle_id_def_name': 'MiniGames/MusicSequencer/Bass',
           'asset_path': 'Audio/Sequencers/Seq_Bass',
           'prefab_asset': 'Seq_Bass',
           'bundle_name': 'osx_audio_sequencers_seq_bass',
           'engine': 'helm_synth',
           'mixer_name': 'MultiSequencer',
           'mixer_group': 'Bass',
           'mixer_groups': [],
           'default_unlocked': False,
           'unlock': {'potion_def_id': '70560', 'uservar_def_id': '70542', 'uservar_bit': 0},
           'is_test': False,
           'gm_program': 38,
           'gm_program_name': 'Synth Bass 1',
           'keyzones': []},
 '70470': {'name': 'Test (unlisted test patch)',
           'bundle_id_def_name': 'MiniGames/MusicSequencer/Test',
           'asset_path': 'Audio/Sequencers/Test',
           'prefab_asset': 'Test',
           'engine': 'unknown',
           'is_test': True,
           'gm_program': 0,
           'gm_program_name': 'Acoustic Grand Piano',
           'keyzones': []},
 '75398': {'name': 'Grand Piano',
           'localization_def_id': '75397',
           'bundle_id_def_name': 'MiniGames/MusicSequencer/GrandPiano',
           'asset_path': 'Audio/Sequencers/Seq_GrandPiano',
           'prefab_asset': 'Seq_GrandPiano',
           'bundle_name': 'osx_audio_sequencers_seq_grandpiano',
           'engine': 'sampler',
           'mixer_name': 'MultiSequencer',
           'mixer_group': 'GrandPiano',
           'mixer_groups': ['GrandPiano'],
           'default_unlocked': False,
           'unlock': {'potion_def_id': '75399', 'uservar_def_id': '70542', 'uservar_bit': 3},
           'is_test': False,
           'gm_program': 0,
           'gm_program_name': 'Acoustic Grand Piano',
           'keyzones': [{'min_key': 0,
                         'max_key': 31,
                         'root_key': 24,
                         'clip_name': 'piano_upright_c0',
                         'group': 'GrandPiano'},
                        {'min_key': 32,
                         'max_key': 43,
                         'root_key': 36,
                         'clip_name': 'piano_upright_c1',
                         'group': 'GrandPiano'},
                        {'min_key': 44,
                         'max_key': 55,
                         'root_key': 48,
                         'clip_name': 'piano_upright_c2',
                         'group': 'GrandPiano'},
                        {'min_key': 56,
                         'max_key': 67,
                         'root_key': 60,
                         'clip_name': 'piano_upright_c3',
                         'group': 'GrandPiano'},
                        {'min_key': 68,
                         'max_key': 126,
                         'root_key': 72,
                         'clip_name': 'piano_upright_c4',
                         'group': 'GrandPiano'}]},
 '75405': {'name': 'Chirping Bells',
           'localization_def_id': '75400',
           'bundle_id_def_name': 'MiniGames/MusicSequencer/Bells',
           'asset_path': 'Audio/Sequencers/Seq_Bells',
           'prefab_asset': 'Seq_Bells',
           'bundle_name': 'osx_audio_sequencers_seq_bells',
           'engine': 'helm_synth',
           'mixer_name': 'MultiSequencer',
           'mixer_group': 'Bells',
           'mixer_groups': [],
           'default_unlocked': False,
           'unlock': {'potion_def_id': '75404', 'uservar_def_id': '70542', 'uservar_bit': 4},
           'is_test': False,
           'gm_program': 10,
           'gm_program_name': 'Music Box',
           'keyzones': []},
 '75407': {'name': 'Gritty Brass',
           'localization_def_id': '75401',
           'bundle_id_def_name': 'MiniGames/MusicSequencer/GrittyBrass',
           'asset_path': 'Audio/Sequencers/Seq_GrittyBrass',
           'prefab_asset': 'Seq_GrittyBrass',
           'bundle_name': 'osx_audio_sequencers_seq_grittybrass',
           'engine': 'helm_synth',
           'mixer_name': 'MultiSequencer',
           'mixer_group': 'GrittyBrass',
           'mixer_groups': [],
           'default_unlocked': False,
           'unlock': {'potion_def_id': '75411', 'uservar_def_id': '70542', 'uservar_bit': 5},
           'is_test': False,
           'gm_program': 63,
           'gm_program_name': 'Synth Brass 2',
           'keyzones': []},
 '75408': {'name': 'Sunny Synth',
           'localization_def_id': '75402',
           'bundle_id_def_name': 'MiniGames/MusicSequencer/SunnySynth',
           'asset_path': 'Audio/Sequencers/Seq_SunnySynth',
           'prefab_asset': 'Seq_SunnySynth',
           'bundle_name': 'osx_audio_sequencers_seq_sunnysynth',
           'engine': 'helm_synth',
           'mixer_name': 'MultiSequencer',
           'mixer_group': 'SunnySynth',
           'mixer_groups': [],
           'default_unlocked': False,
           'unlock': {'potion_def_id': '75412', 'uservar_def_id': '70542', 'uservar_bit': 6},
           'is_test': False,
           'gm_program': 89,
           'gm_program_name': 'Pad 2 (Warm)',
           'keyzones': []},
 '75409': {'name': 'Harp',
           'localization_def_id': '75403',
           'bundle_id_def_name': 'MiniGames/MusicSequencer/Harp',
           'asset_path': 'Audio/Sequencers/Seq_Harp',
           'prefab_asset': 'Seq_Harp',
           'bundle_name': 'osx_audio_sequencers_seq_harp',
           'engine': 'helm_synth',
           'mixer_name': 'MultiSequencer',
           'mixer_group': 'Harp',
           'mixer_groups': [],
           'default_unlocked': False,
           'unlock': {'potion_def_id': '75413', 'uservar_def_id': '70542', 'uservar_bit': 7},
           'is_test': False,
           'gm_program': 46,
           'gm_program_name': 'Orchestral Harp',
           'keyzones': []},
 '75410': {'name': 'Gentle Brass',
           'localization_def_id': '75406',
           'bundle_id_def_name': 'MiniGames/MusicSequencer/SoftBrass',
           'asset_path': 'Audio/Sequencers/Seq_SoftBrass',
           'prefab_asset': 'Seq_SoftBrass',
           'bundle_name': 'osx_audio_sequencers_seq_softbrass',
           'engine': 'helm_synth',
           'mixer_name': 'MultiSequencer',
           'mixer_group': 'SoftBrass',
           'mixer_groups': [],
           'default_unlocked': False,
           'unlock': {'potion_def_id': '75414', 'uservar_def_id': '70542', 'uservar_bit': 8},
           'is_test': False,
           'gm_program': 61,
           'gm_program_name': 'Brass Section',
           'keyzones': []}}

TRACK_NAME_WORDS = {'57630': 'Fire',
 '57669': 'Dumpster',
 '72534': 'A',
 '72535': 'An',
 '72536': 'Best',
 '72537': 'Cool',
 '72538': 'DJ',
 '72539': 'Doctor',
 '72540': 'Great',
 '72541': 'Amazing',
 '72542': 'Stupendous',
 '72543': 'Junior',
 '72544': 'Lady',
 '72545': 'Legit',
 '72546': 'Mighty',
 '72547': 'Miss',
 '72548': 'Mister',
 '72549': 'Mysterious',
 '72550': 'New',
 '72551': 'Old',
 '72552': 'One',
 '72553': 'Spooky',
 '72554': 'Sir',
 '72555': 'Super',
 '72556': 'That',
 '72557': 'The',
 '72558': 'Loud',
 '72559': 'Totally',
 '72560': 'Very',
 '72561': 'This',
 '72562': 'Yonder',
 '72563': 'Soft',
 '72564': 'Alternative',
 '72565': 'Angry',
 '72566': 'Choir',
 '72567': 'Classical',
 '72568': 'Cool',
 '72569': 'Dance',
 '72570': 'Dancing',
 '72571': 'Dark',
 '72572': 'Dizzy',
 '72573': 'Electronic',
 '72574': 'Emotional',
 '72575': 'Fancy',
 '72576': 'Fantastical',
 '72577': 'Firey',
 '72578': 'Folk',
 '72579': 'Fun',
 '72580': 'Funky',
 '72581': 'Garage',
 '72582': 'Groovy',
 '72583': 'Grungy',
 '72584': 'Hip Hop',
 '72585': 'Holiday',
 '72586': 'Indie',
 '72587': 'J Pop',
 '72588': 'K Pop',
 '72589': 'Lit',
 '72590': 'Melancholy',
 '72591': 'Melodic',
 '72592': 'Metal',
 '72593': 'Moonlight',
 '72594': 'Orchestral',
 '72595': 'Poetic',
 '72596': 'Polka',
 '72597': 'Pop',
 '72598': 'Punk',
 '72599': 'Retro',
 '72600': 'Rhumba',
 '72601': 'Rock',
 '72602': 'Sad',
 '72603': 'Salsa',
 '72604': 'Samba',
 '72605': 'Ska',
 '72606': 'Sorrowful',
 '72607': 'Soul',
 '72608': 'Southern',
 '72609': 'Tango',
 '72610': 'Traditional',
 '72611': 'Twilight',
 '72612': 'Blues',
 '72613': 'Wacky',
 '72614': 'Aria',
 '72615': 'Arrangement',
 '72616': 'Ballad',
 '72617': 'Chorus',
 '72618': 'Composition',
 '72619': 'Dance',
 '72620': 'Disco',
 '72621': 'Dissonance',
 '72622': 'Duet',
 '72623': 'Encore',
 '72624': 'Harmony',
 '72625': 'Jam',
 '72626': 'Karaoke',
 '72627': 'Lament',
 '72628': 'Melody',
 '72629': 'Minuet',
 '72630': 'Mix',
 '72631': 'Music',
 '72632': 'Nocturne',
 '72633': 'Ode',
 '72634': 'Opera',
 '72635': 'Overture',
 '72636': 'Remix',
 '72637': 'Reprise',
 '72638': 'Rhapsody',
 '72639': 'Rhythm',
 '72640': 'Solo',
 '72641': 'Sonata',
 '72642': 'Song',
 '72643': 'Sound',
 '72644': 'Swing',
 '72645': 'Symphony',
 '72646': 'Theme',
 '72647': 'Time',
 '72648': 'Tune',
 '72649': 'Waltz'}


DRUM_CLIP_GM = {
    "BD": (36, "Kick (Bass Drum)"),
    "SD": (38, "Snare Drum"),
    "HT": (50, "High Tom"),
    "MT": (47, "Low-Mid Tom"),
    "LT": (45, "Low Tom"),
    "CP": (39, "Hand Clap"),
    "RS": (37, "Side Stick / Rimshot"),
    "CB": (56, "Cowbell"),
    "CH": (42, "Closed Hi-Hat"),
    "OH": (46, "Open Hi-Hat"),
    "RC": (51, "Ride Cymbal"),
    "CC": (49, "Crash Cymbal"),
}


def get_instrument_info(patch_def_id):
    return INSTRUMENT_CATALOG.get(str(patch_def_id))


def instrument_display_name(patch_def_id):
    inst = get_instrument_info(patch_def_id)
    return inst["name"] if inst else f"Unknown instrument (patch {patch_def_id})"


def track_display_title(name_def_ids):
    parts = [p for p in str(name_def_ids).split("/") if p]
    return " ".join(TRACK_NAME_WORDS.get(p, p) for p in parts)


def track_instrument_names(obj):
    out = []
    for layer in obj.get("layers", []):
        nm = instrument_display_name(layer["patch_def_id"])
        if nm not in out:
            out.append(nm)
    return out


def keyzone_for_note(inst, midi):
    m = int(midi)
    for kz in inst.get("keyzones", []):
        if int(kz["min_key"]) <= m <= int(kz["max_key"]):
            return kz
    return None


def _drum_gm_for_note(inst, midi):
    kz = keyzone_for_note(inst, midi) if inst else None
    if kz:
        code = kz["clip_name"].rsplit("_", 1)[-1]
        if code in DRUM_CLIP_GM:
            return DRUM_CLIP_GM[code]
    return DRUM_CLIP_GM["BD"]


def _is_percussion_inst(inst):
    return bool(inst and inst.get("gm_program") is None)


def _assign_midi_channels(obj):
    # GM percussion uses channel 10 (0-based 9); melodic layers skip channel 9.
    melodic = [0, 1, 2, 3, 4, 5, 6, 7, 8, 10, 11, 12, 13, 14, 15]
    out = []
    mi = 0
    for layer in obj.get("layers", []):
        inst = get_instrument_info(layer["patch_def_id"])
        if _is_percussion_inst(inst):
            out.append(9)
        else:
            out.append(melodic[mi % len(melodic)])
            mi += 1
    return out


def write_instrument_catalog_file(path):
    payload = {
        "format": "aj-instrument-catalog/1",
        "description": "Verified Animal Jam Play Wild Music Sequencer (Mastertracks) instrument definitions and auto-title words.",
        "id_namespaces_note": (
            "Track layer patch_def_id is a BundleIDChart DefID (BundleIDDef passed to DownloadPatchPrefab), "
            "which maps to a prefab Path (Audio/Sequencers/Seq_*). Each prefab also carries a "
            "SequencerPatchLocalizedName.PatchDefId component field that is a LocalizationChart DefID "
            "(localization_def_id here) giving the display name. These two ID numbers are different namespaces. "
            "Unlock state is an account-level server userVar bit (UserVarsChart 70542, "
            "Minigame/MusicSequencer/UnlockedPatches/Set1), set by instrument potions in PotionChart; "
            "Simple Piano has no potion and is the default unlocked instrument. "
            "keyzones are from AudioHelm Sampler components (min_key <= note <= max_key); keyzone_clip on a note "
            "uses that range rule. Re-import to AJ always uses the unchanged patch_def_id and notes."
        ),
        "instruments": INSTRUMENT_CATALOG,
        "track_name_words": TRACK_NAME_WORDS,
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)
        f.write("\n")



def track_step_seconds(bpm):
    # Game Song.GetSongLengthInSeconds = (SongLength / BPM) * 0.25 * 60.0
    # 1 grid step = 1 sixteenth note = 1/4 of a quarter-note beat; 16 steps per 4/4 bar.
    return 15.0 / float(bpm)


def format_gain(g):
    f = float(g)
    if f.is_integer():
        return str(int(f))
    return "%.9g" % f


def parse_track_csv(csv_text):
    toks = csv_text.split(",")
    if len(toks) < 5:
        raise ValueError("track CSV has fewer than 5 header tokens")
    version = int(toks[0])
    name_def_ids = toks[1]
    bpm = int(toks[2])
    num_tracks = int(toks[3])
    song_length = int(toks[4])
    if bpm <= 0:
        raise ValueError(f"invalid track BPM {bpm}")
    pos = 5
    layers = []
    for _ in range(num_tracks):
        if pos + 2 > len(toks):
            raise ValueError("truncated track layer header")
        note_count = int(toks[pos])
        patch_def_id = toks[pos + 1]
        pos += 2
        notes = []
        for _ in range(note_count):
            if pos + 4 > len(toks):
                raise ValueError("truncated note tokens")
            midi = int(toks[pos])
            gain = float(toks[pos + 1])
            start = int(toks[pos + 2])
            dur = int(toks[pos + 3])
            notes.append([midi, gain, start, dur])
            pos += 4
        layers.append({"patch_def_id": patch_def_id, "notes": notes})
    if pos != len(toks):
        raise ValueError(f"unexpected leftover track tokens: {len(toks) - pos}")
    return {
        "version": version,
        "name_def_ids": name_def_ids,
        "bpm": bpm,
        "num_tracks": num_tracks,
        "song_length": song_length,
        "layers": layers,
    }


def serialize_track_csv(obj):
    layers = obj["layers"]
    toks = [
        str(int(obj.get("version", 1))),
        str(obj["name_def_ids"]),
        str(int(obj["bpm"])),
        str(len(layers)),
        str(int(obj["song_length"])),
    ]
    for layer in layers:
        notes = layer["notes"]
        toks.append(str(len(notes)))
        toks.append(str(layer["patch_def_id"]))
        for n in notes:
            toks.extend([str(int(n[0])), format_gain(n[1]), str(int(n[2])), str(int(n[3]))])
    return ",".join(toks)


def decode_track_payload(payload_pt):
    # payload_pt is the plaintext string (bytes) of the ObscuredPrefs value:
    # base64( uint32LE(utf8_byte_length) + gzip(utf8_csv) )
    if isinstance(payload_pt, str):
        payload_pt = payload_pt.encode("ascii")
    raw = base64.b64decode(bytes(payload_pt))
    if len(raw) < 5:
        raise ValueError("track payload too short")
    (ulen,) = struct.unpack_from("<I", raw, 0)
    csv_bytes = zlib.decompress(raw[4:], 16 + zlib.MAX_WBITS)
    if len(csv_bytes) != ulen:
        raise ValueError(f"track uncompressed length mismatch: {len(csv_bytes)} != {ulen}")
    return csv_bytes.decode("utf-8")


def encode_track_payload(csv_text):
    # Returns the ASCII bytes of the base64 string stored by TextCompressor.Compress
    # (4-byte LE uncompressed length prefix + gzip level 6 with MTIME=0, OS byte 0x13).
    csv_bytes = csv_text.encode("utf-8")
    comp = zlib.compressobj(6, zlib.DEFLATED, 16 + zlib.MAX_WBITS)
    gz = bytearray(comp.compress(csv_bytes) + comp.flush())
    gz[9] = 0x13
    raw = struct.pack("<I", len(csv_bytes)) + bytes(gz)
    return base64.b64encode(raw)


def track_to_human_json(name, in_save_list, obj):
    bpm = int(obj["bpm"])
    step_s = track_step_seconds(bpm)
    midi_channels = _assign_midi_channels(obj)
    layers_out = []
    for li, layer in enumerate(obj["layers"]):
        pid = str(layer["patch_def_id"])
        inst = get_instrument_info(pid)
        is_perc = _is_percussion_inst(inst)
        notes_out = []
        for n in layer["notes"]:
            midi = min(127, max(0, int(n[0])))
            gain, start, dur = float(n[1]), int(n[2]), int(n[3])
            no = {
                "midi_note": midi,
                "note_name": midi_note_name(midi),
                "gain": gain,
                "start_step": start,
                "duration_steps": dur,
                "start_seconds": round(start * step_s, 6),
                "duration_seconds": round(dur * step_s, 6),
            }
            if inst:
                kz = keyzone_for_note(inst, midi) if inst.get("keyzones") else None
                if kz:
                    no["keyzone_clip"] = kz["clip_name"]
                    no["keyzone_group"] = kz["group"].strip()
                if is_perc:
                    gm_note, gm_label = _drum_gm_for_note(inst, midi)
                    no["gm_drum_note"] = gm_note
                    no["gm_drum_name"] = gm_label
            notes_out.append(no)
        layers_out.append({
            "layer_index": li,
            "patch_def_id": pid,
            "instrument_name": instrument_display_name(pid),
            "instrument_prefab": inst.get("prefab_asset") if inst else None,
            "instrument_bundle_name": inst.get("bundle_name") if inst else None,
            "instrument_engine": inst.get("engine") if inst else None,
            "default_unlocked": inst.get("default_unlocked") if inst else None,
            "unlock": inst.get("unlock") if inst else None,
            "gm_program": inst.get("gm_program") if inst else None,
            "gm_program_name": inst.get("gm_program_name") if inst else None,
            "midi_channel": midi_channels[li] + 1,
            "note_count": len(notes_out),
            "notes": notes_out,
        })
    return {
        "format": "aj-music-track-human/1",
        "name": name,
        "display_title": track_display_title(obj["name_def_ids"]),
        "in_game_save_list": bool(in_save_list),
        "bpm": bpm,
        "time_unit_note": "start_step and duration_steps are sixteenth-note steps (4 steps per quarter-note beat, 16 steps per 4/4 bar).",
        "song_length_steps": int(obj["song_length"]),
        "duration_seconds": round(int(obj["song_length"]) * step_s, 6),
        "name_def_ids": str(obj["name_def_ids"]),
        "name_def_id_list": [int(x) if x.isdigit() else x for x in str(obj["name_def_ids"]).split("/") if x != ""],
        "instruments_used": track_instrument_names(obj),
        "layer_count": len(layers_out),
        "total_notes": sum(l["note_count"] for l in layers_out),
        "layers": layers_out,
        "raw_csv": serialize_track_csv(obj),
    }

def _midi_varlen(value):
    value = int(value)
    out = [value & 0x7F]
    value >>= 7
    while value:
        out.append((value & 0x7F) | 0x80)
        value >>= 7
    return bytes(reversed(out))


def _midi_meta(meta_type, data):
    return b"\xff" + bytes([meta_type]) + _midi_varlen(len(data)) + data


def write_track_midi(obj, ppq=96):
    # Standard MIDI File format 1: tempo track + one MIDI track per Music Sequencer layer.
    # 1 game step = 16th note = ppq/4 ticks (24 ticks at ppq=96).
    bpm = max(1, int(obj["bpm"]))
    ticks_per_step = ppq // 4
    chunks = []

    tempo_list = [
        (0, 0, _midi_meta(0x58, bytes([4, 2, 24, 8]))),
        (0, 1, _midi_meta(0x51, int(round(60000000.0 / bpm)).to_bytes(3, "big"))),
    ]
    tempo_list.sort(key=lambda e: (e[0], e[1]))
    tdata = bytearray()
    last = 0
    for tick, _, ev in tempo_list:
        tdata += _midi_varlen(tick - last) + ev
        last = tick
    tdata += _midi_varlen(0) + _midi_meta(0x2F, b"")
    chunks.append(bytes(tdata))

    fallback_gm = (0, 24, 25, 32, 40, 56, 12, 80)
    midi_channels = _assign_midi_channels(obj)
    for li, layer in enumerate(obj["layers"]):
        inst = get_instrument_info(layer["patch_def_id"])
        is_perc = _is_percussion_inst(inst)
        ch = midi_channels[li]
        prog = (inst.get("gm_program") if inst else None)
        if prog is None and not is_perc:
            prog = fallback_gm[li % len(fallback_gm)]
        events = []
        for ni, n in enumerate(layer["notes"]):
            if is_perc:
                midi = _drum_gm_for_note(inst, int(n[0]))[0]
            else:
                midi = min(127, max(0, int(n[0])))
            gain = float(n[1])
            start = int(n[2])
            dur = int(n[3])
            if dur <= 0:
                continue
            vel = min(127, max(1, int(round(gain * 110.0))))
            t_on = max(0, start) * ticks_per_step
            t_off = max(0, start + dur) * ticks_per_step
            events.append((t_off, 0, ni, bytes([0x80 | ch, midi, 0])))
            events.append((t_on, 1, ni, bytes([0x90 | ch, midi, vel])))
        events.sort(key=lambda e: (e[0], e[1], e[2]))
        ch_name = f"Layer {li + 1} - {instrument_display_name(layer['patch_def_id'])} (patch {layer['patch_def_id']})".encode("utf-8")[:120]
        mdata = bytearray()
        mdata += _midi_varlen(0) + _midi_meta(0x03, ch_name)
        if not is_perc:
            mdata += _midi_varlen(0) + bytes([0xC0 | ch, int(prog) & 0x7F])
        last = 0
        for tick, _, _, ev in events:
            mdata += _midi_varlen(tick - last) + ev
            last = tick
        mdata += _midi_varlen(0) + _midi_meta(0x2F, b"")
        chunks.append(bytes(mdata))

    header = b"MThd" + struct.pack(">IHHH", 6, 1, len(chunks), ppq)
    return header + b"".join(b"MTrk" + struct.pack(">I", len(c)) + c for c in chunks)

def _hash_noise(seed):
    x = (seed * 1103515245 + 12345) & 0x7FFFFFFF
    return ((x >> 8) & 0xFFFF) / 32768.0 - 1.0


_DRUM_HIT_CACHE = {}


def _render_drum_hit(code, sample_rate):
    ck = (code, sample_rate)
    if ck in _DRUM_HIT_CACHE:
        return _DRUM_HIT_CACHE[ck]
    specs = {
        "BD": (0.24, 120.0, 46.0, 0.075),
        "SD": (0.17, 190.0, 110.0, 0.045),
        "HT": (0.20, 210.0, 125.0, 0.06),
        "MT": (0.22, 170.0, 95.0, 0.065),
        "LT": (0.25, 135.0, 72.0, 0.07),
        "CP": (0.13, 0.0, 0.0, 0.025),
        "RS": (0.07, 420.0, 260.0, 0.02),
        "CB": (0.11, 800.0, 540.0, 0.05),
        "CH": (0.045, 0.0, 0.0, 0.012),
        "OH": (0.20, 0.0, 0.0, 0.06),
        "RC": (0.45, 620.0, 520.0, 0.12),
        "CC": (0.70, 0.0, 0.0, 0.2),
    }
    dur_s, f0, f1, tau = specs.get(code, specs["BD"])
    n = max(64, int(dur_s * sample_rate))
    out = []
    ph = 0.0
    for j in range(n):
        t = j / float(sample_rate)
        frac = t / dur_s
        freq = f0 + (f1 - f0) * min(1.0, frac * 2.0) if f0 else 0.0
        ph += 2.0 * math.pi * freq / sample_rate
        noise = _hash_noise(j + int(f0) * 7 + code.encode()[0] * 13)
        env = math.exp(-t / tau) if tau > 0 else 1.0
        if code == "BD":
            v = math.sin(ph) * env
        elif code in ("SD", "RS"):
            v = (0.65 * noise + 0.5 * math.sin(ph)) * env
        elif code == "CP":
            burst = 1.0 if (j % int(0.01 * sample_rate)) < int(0.004 * sample_rate) else 0.4
            v = noise * burst * env
        elif code == "CB":
            sq = 1.0 if math.sin(ph) >= 0 else -1.0
            sq2 = 1.0 if math.sin(ph * 1.48) >= 0 else -1.0
            v = (0.5 * sq + 0.4 * sq2) * env
        elif code in ("CH", "OH"):
            # crude high-pass via first difference of deterministic noise
            v = (noise - _hash_noise(j - 1 + int(f0) * 7 + code.encode()[0] * 13)) * 0.6 * env
        else:
            v = (0.7 * noise + 0.25 * math.sin(ph)) * env
        out.append(v)
    _DRUM_HIT_CACHE[ck] = out
    return out


def render_track_wav(obj, sample_rate=22050):
    # Instrument-informed preview: distinct oscillator timbres for synth families and
    # percussive one-shots for Drum Kit. Approximation only (not AJ's AudioHelm patches/samples).
    bpm = max(1, int(obj["bpm"]))
    step_s = track_step_seconds(bpm)
    max_end = max((int(n[2]) + int(n[3]) for l in obj["layers"] for n in l["notes"]), default=0)
    total_steps = max(int(obj["song_length"]), max_end, 1)
    dur_total = total_steps * step_s + 0.9
    n_total = int(dur_total * sample_rate)
    mix = array.array("d", [0.0]) * n_total

    tables = []
    tsize = 2048
    for kind in range(4):
        tbl = []
        for i in range(tsize):
            ph = i / tsize
            if kind == 0:  # warm triangle-ish sine
                v = math.sin(2 * math.pi * ph) + 0.25 * math.sin(4 * math.pi * ph) + 0.1 * math.sin(6 * math.pi * ph)
            elif kind == 1:  # soft saw/brass
                v = sum(math.sin(2 * math.pi * k * ph) / k for k in range(1, 7)) * 0.7
            elif kind == 2:  # bell / pluck harmonics
                v = math.sin(2 * math.pi * ph) + 0.45 * math.sin(2 * math.pi * 2 * ph) + 0.3 * math.sin(2 * math.pi * 3 * ph) + 0.15 * math.sin(2 * math.pi * 5 * ph)
            else:  # mellow square/chip
                v = sum(math.sin(2 * math.pi * k * ph) / k for k in range(1, 10, 2)) * 0.8
            tbl.append(v)
        tables.append(tbl)

    timbre_by_name = {
        "Simple Piano": 0, "Grand Piano": 0, "Bass": 0, "Harp": 2,
        "Chirping Bells": 2, "Gentle Brass": 1, "Gritty Brass": 1,
        "Chip Synth": 3, "Sunny Synth": 3,
    }

    for li, layer in enumerate(obj["layers"]):
        inst = get_instrument_info(layer["patch_def_id"])
        is_perc = _is_percussion_inst(inst)
        kind = timbre_by_name.get(inst["name"], li % 4) if inst else (li % 4)
        tbl = tables[kind]
        for n in layer["notes"]:
            midi = min(127, max(0, int(n[0])))
            gain = max(0.0, float(n[1]))
            start = max(0, int(n[2]))
            dur = max(1, int(n[3]))
            s0 = int(round(start * step_s * sample_rate))
            if s0 >= n_total:
                continue
            if is_perc:
                kz = keyzone_for_note(inst, midi) if inst else None
                code = kz["clip_name"].rsplit("_", 1)[-1] if kz else "BD"
                hit = _render_drum_hit(code, sample_rate)
                amp = min(0.5, 0.28 * gain)
                for j, v in enumerate(hit):
                    pos = s0 + j
                    if pos >= n_total:
                        break
                    mix[pos] += v * amp
            else:
                freq = 440.0 * (2.0 ** ((midi - 69) / 12.0))
                dur_s = dur * step_s
                ns = max(32, int(round(dur_s * sample_rate)))
                ns = min(ns, n_total - s0)
                amp = min(0.25, 0.16 * gain)
                attack = min(int(0.008 * sample_rate), ns // 4)
                release = min(int(0.09 * sample_rate), ns // 2)
                ph_inc = freq * tsize / sample_rate
                ph = 0.0
                for j in range(ns):
                    env = 1.0
                    if attack > 0 and j < attack:
                        env = j / attack
                    if release > 0 and j > ns - release:
                        rel_env = max(0.0, (ns - j) / release)
                        env = env * rel_env
                    idx = int(ph) & (tsize - 1)
                    mix[s0 + j] += tbl[idx] * (amp * env)
                    ph += ph_inc

    peak = max((abs(x) for x in mix), default=0.0)
    scale = (32767.0 * 0.88 / peak) if peak > 0 else 1.0
    pcm = array.array("h", (int(max(-32768, min(32767, x * scale))) for x in mix))
    if sys.byteorder != "little":
        pcm.byteswap()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())
    return buf.getvalue()

_PIANO_COLORS = (
    (32, 132, 224), (232, 96, 56), (52, 172, 96), (188, 78, 204),
    (236, 176, 32), (32, 182, 182), (220, 70, 120), (120, 120, 200),
)


def render_track_pianoroll(obj, width=1100, height=380):
    # Piano-roll image: time (steps) on X, MIDI pitch on Y, bar lines every 16 steps.
    bg = (248, 249, 252, 255)
    canvas = bytearray(bg * (width * height))
    left, right, top, bottom = 46, width - 16, 16, height - 34
    notes = [n for l in obj["layers"] for n in l["notes"]]
    main_pitches = [min(127, max(0, int(n[0]))) for n in notes if int(n[0]) >= 24]
    low_pitches = [n for n in notes if int(n[0]) < 24]
    if main_pitches:
        lo, hi = min(main_pitches), max(main_pitches)
        pmin, pmax = max(0, lo - 2), min(127, hi + 2)
        if pmax - pmin < 20:
            mid = (lo + hi) // 2
            pmin, pmax = max(0, mid - 10), min(127, mid + 10)
    elif low_pitches:
        pmin, pmax = 0, 24
    else:
        pmin, pmax = 48, 72
    max_end = max((int(n[2]) + int(n[3]) for n in notes), default=0)
    total_steps = max(int(obj["song_length"]), max_end, 16)
    pw = right - left
    has_low_band = bool(low_pitches and main_pitches)
    bottom_main = bottom - 30 if has_low_band else bottom
    ph = bottom_main - top

    # bar and beat grid lines
    for s in range(0, total_steps + 1):
        x = left + int(s * pw / total_steps)
        if x >= right:
            break
        if s % 16 == 0:
            col = (170, 176, 190, 255)
        elif s % 4 == 0:
            col = (224, 227, 234, 255)
        else:
            continue
        for y in range(top, bottom):
            p = (y * width + x) * 4
            canvas[p:p + 4] = bytes(col)

    # octave lines (C notes) within main staff region
    for m in range(pmin, pmax + 1):
        if m % 12 == 0:
            y = bottom_main - int(((m - pmin + 0.5) / (pmax - pmin + 1)) * ph)
            for x in range(left, right):
                p = (y * width + x) * 4
                canvas[p:p + 4] = bytes((214, 218, 228, 255))

    def fill_rect(x0, y0, x1, y1, rgb):
        x0 = max(left, min(right - 1, x0)); x1 = max(left, min(right, x1))
        y0 = max(top, min(bottom - 1, y0)); y1 = max(top, min(bottom, y1))
        if x1 <= x0 or y1 <= y0:
            return
        row = bytes((rgb[0], rgb[1], rgb[2], 255)) * (x1 - x0)
        for y in range(y0, y1):
            s = (y * width + x0) * 4
            canvas[s:s + len(row)] = row

    if has_low_band:
        for x in range(left, right):
            p = (bottom_main * width + x) * 4
            canvas[p:p + 4] = bytes((150, 155, 170, 255))

    for li, layer in enumerate(obj["layers"]):
        col = _PIANO_COLORS[li % len(_PIANO_COLORS)]
        for n in layer["notes"]:
            raw_m = min(127, max(0, int(n[0])))
            st, du = max(0, int(n[2])), max(1, int(n[3]))
            x0 = left + int(st * pw / total_steps)
            x1 = left + int((st + du) * pw / total_steps)
            if has_low_band and raw_m < 24:
                y0 = bottom_main + 6 + (raw_m % 3) * 6
                fill_rect(x0, y0, max(x0 + 2, x1 - 1), y0 + 4, col)
                continue
            m = min(pmax, max(pmin, raw_m))
            y_top = bottom_main - int(((m - pmin + 1) / (pmax - pmin + 1)) * ph)
            y_bot = bottom_main - int(((m - pmin) / (pmax - pmin + 1)) * ph)
            fill_rect(x0, y_top, max(x0 + 2, x1 - 1), max(y_top + 4, y_bot), col)

    # legend color swatches along bottom margin (layer order)
    for li in range(min(len(obj["layers"]), 16)):
        col = _PIANO_COLORS[li % len(_PIANO_COLORS)]
        x0 = left + li * 26
        for y in range(height - 24, height - 12):
            s = (y * width + x0) * 4
            canvas[s:s + 72] = bytes((col[0], col[1], col[2], 255)) * 18

    return write_png_rgba(width, height, canvas)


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


def detect_all_source_ids(data_dir, source_strings):
    """All numeric AJ account IDs found in paintings and decrypted save lists.

    Returns [(account_id, [painting_count, save_list_count]), ...] sorted by
    activity (most paintings, then most save lists, first).
    """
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
        for suffix in ("MasterblockSaveList", "MusicSequencerSaveList"):
            if kn.endswith(suffix):
                sid = kn[:-len(suffix)]
                if sid.isdigit():
                    candidates.setdefault(sid, [0, 0])[1] += 1
    return sorted(candidates.items(), key=lambda kv: (kv[1][0], kv[1][1]), reverse=True)


def detect_source_id(data_dir, source_strings):
    candidates = detect_all_source_ids(data_dir, source_strings)
    if not candidates:
        raise RuntimeError("no local ArtStudio or MasterBlocks saves found to auto-detect source ID")
    return candidates[0][0]


_WINDOWS_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10)),
}


def default_local_config_path():
    """Per-clone settings file; gitignored, so each machine keeps its own."""
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), "local.yaml")


def load_local_config(path=None):
    """Parse the flat YAML subset used by local.yaml: 'key: value' pairs plus
    one level of nested maps via indentation. Comments (#) and blank lines are
    ignored. Returns a dict (empty if the file does not exist).
    """
    cfg = {}
    path = path or default_local_config_path()
    if not os.path.isfile(path):
        return cfg
    section = None
    with open(path, encoding="utf-8") as f:
        for ln, raw in enumerate(f, 1):
            line = raw.split("#", 1)[0].rstrip()
            if not line.strip():
                continue
            indent = len(line) - len(line.lstrip(" "))
            text = line.strip()
            if ":" not in text:
                raise ValueError(f"{path}:{ln}: expected 'key: value', got {text!r}")
            key, _, val = text.partition(":")
            key = key.strip()
            val = val.strip().strip("'\"")
            if indent == 0:
                if val:
                    cfg[key] = val
                    section = None
                else:
                    cfg[key] = {}
                    section = key
            else:
                if section is None:
                    raise ValueError(f"{path}:{ln}: nested value without a parent key")
                cfg[section][key] = val
    return cfg


def resolve_source_name(explicit=None, config_path=None):
    """Public archive name for this machine's exports.

    Resolution order: --source-name flag, then source_aliases[<macOS username>]
    in local.yaml. Fails loudly if neither exists, so a real username can
    never leak into published paths by accident.
    """
    if explicit:
        return sanitize_folder_name(explicit)
    import getpass
    user = getpass.getuser()
    path = config_path or default_local_config_path()
    aliases = load_local_config(path).get("source_aliases") or {}
    if user in aliases:
        return sanitize_folder_name(aliases[user])
    raise RuntimeError(
        f"no source alias configured for macOS user '{user}'. "
        f"Add `source_aliases:  {user}: <public name>` to {path} "
        f"(see local.yaml.example), or pass --source-name explicitly."
    )


def sanitize_folder_name(name, max_len=64):
    """Make a string safe as a folder name on both macOS and Windows.

    Strips <>:"/\\|?* and control characters, trailing dots/spaces (Windows),
    reserved DOS device names, and caps the length.
    """
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", str(name))
    s = s.strip(" .") or "user"
    if s.upper() in _WINDOWS_RESERVED_NAMES:
        s = "_" + s
    if len(s) > max_len:
        s = s[:max_len].rstrip(" .") or "user"
    return s


def export_watermarked_account(paintings, masterblocks, out_dir, watermark, block_web_access=False):
    """Write watermarked painting PNGs and MasterBlocks previews to out_dir.

    paintings/masterblocks: the collect_source_export()/read_bundle() structures.
    watermark: dict with image/logo (bytes), text, opacity, and optionally
    image_path/logo_path (recorded in the saved watermark assets).
    block_web_access: write an Apache .htaccess denying HTTP access to the
    saved watermark assets (intended for exports published on a web server).
    Identical rendered images within one account folder are written only once,
    and stale PNGs left over from earlier exports are removed so re-indexed
    save lists never leave duplicate previews behind. Returns unique
    (paintings_written, masterblocks_written).
    """
    pdir = os.path.join(out_dir, "paintings")
    mdir = os.path.join(out_dir, "masterblocks")
    os.makedirs(pdir, exist_ok=True)
    os.makedirs(mdir, exist_ok=True)
    seen_p_hashes = set()
    expected_p_names = set()
    for p in sorted(paintings, key=lambda x: int(x["slot"])):
        slot = int(p["slot"])
        with zipfile.ZipFile(io.BytesIO(p["data"])) as z:
            names = sorted(z.namelist(), reverse=True)
            flat = composite_layers([z.read(n) for n in names])
        flat = apply_watermark(
            flat, watermark["image"], watermark["logo"],
            watermark.get("text", "pecangoose.art"), watermark.get("opacity", 0.5))
        fh = hashlib.sha1(flat).hexdigest()
        if fh in seen_p_hashes:
            continue
        seen_p_hashes.add(fh)
        fname = f"slot-{slot:02d}.png"
        with open(os.path.join(pdir, fname), "wb") as f:
            f.write(flat)
        expected_p_names.add(fname)
    for fn in os.listdir(pdir):
        if fn.endswith(".png") and fn not in expected_p_names:
            os.unlink(os.path.join(pdir, fn))

    seen_mb_hashes = set()
    expected_mb_names = set()
    for i, mb in enumerate(masterblocks):
        obj = json.loads(mb["json_bytes"].decode("utf-8"))
        name = _safe_filename(mb["name"])
        png = render_masterblocks_preview(obj)
        png = apply_watermark(
            png, watermark["image"], watermark["logo"],
            watermark.get("text", "pecangoose.art"), watermark.get("opacity", 0.5))
        fh = hashlib.sha1(png).hexdigest()
        if fh in seen_mb_hashes:
            continue
        seen_mb_hashes.add(fh)
        fname = f"{i:03d}-{name}.png"
        with open(os.path.join(mdir, fname), "wb") as f:
            f.write(png)
        expected_mb_names.add(fname)
    for fn in os.listdir(mdir):
        if fn.endswith(".png") and fn not in expected_mb_names:
            os.unlink(os.path.join(mdir, fn))
    _write_watermark_assets(out_dir, watermark, block_web_access=block_web_access)
    return len(expected_p_names), len(expected_mb_names)


def mb_geometry_hash(p, c):
    raw = b"".join(int(v).to_bytes(4, "little", signed=True) for v in p) + bytes(c)
    return hashlib.sha1(raw).hexdigest()


def export_masterblocks_3d(masterblocks, out_dir, source_name, account_id, watermark):
    """Write saved-list (in_save_list) MasterBlocks 3D packages under models3d/<hash16>/.

    Each folder is content-addressed by voxel geometry, so re-running site-export
    is idempotent and models shared across accounts are deduplicated per account.
    Unlisted drafts are skipped (their 2D previews still go to masterblocks/).
    Unreferenced hash folders are kept on disk because existing 3d-data.js
    entries may still link to them; the site's gen_models.py deduplicates what
    actually enters 3d-data.js.
    """
    m3d_root = os.path.join(out_dir, "models3d")
    count = 0
    seen = set()
    for i, mb in enumerate(masterblocks):
        if not mb.get("in_save_list"):
            continue
        obj = json.loads(mb["json_bytes"].decode("utf-8"))
        pos = obj.get("positions") or []
        cols = obj.get("colors") or []
        p = [int(pt[k]) for pt in pos for k in ("x", "y", "z")]
        c = []
        for j in range(len(pos)):
            col = cols[j] if j < len(cols) else {"r": 200, "g": 200, "b": 200}
            c.extend(int(col[k]) for k in ("r", "g", "b"))
        gh = mb_geometry_hash(p, c)
        if gh in seen:
            continue
        seen.add(gh)
        code = gh[:16]
        ddir = os.path.join(m3d_root, code)
        os.makedirs(ddir, exist_ok=True)

        mesh = masterblocks_mesh(obj)
        with open(os.path.join(ddir, "model.glb"), "wb") as f:
            f.write(render_mb_glb(obj, mesh))
        obj_text, mtl_text = render_mb_obj(obj, "model", mesh)
        obj_text = re.sub(r"mtllib .*", "mtllib model.mtl", obj_text, count=1)
        with open(os.path.join(ddir, "model.obj"), "w", encoding="utf-8") as f:
            f.write(obj_text)
        with open(os.path.join(ddir, "model.mtl"), "w", encoding="utf-8") as f:
            f.write(mtl_text)
        with open(os.path.join(ddir, "model.stl"), "wb") as f:
            f.write(render_mb_stl(obj, mesh))
        with open(os.path.join(ddir, "model.3mf"), "wb") as f:
            f.write(render_mb_3mf(obj, mesh))
        with open(os.path.join(ddir, "model.usdz"), "wb") as f:
            f.write(render_mb_usdz(obj, mesh))

        preview = render_masterblocks_preview(obj)
        preview = apply_watermark(
            preview, watermark["image"], watermark["logo"],
            watermark.get("text", "pecangoose.art"), watermark.get("opacity", 0.5))
        with open(os.path.join(ddir, "preview.png"), "wb") as f:
            f.write(preview)

        meta = {
            "hash": gh,
            "name": mb["name"],
            "blockCount": len(pos),
            "source": source_name,
            "account": account_id,
            "p": p,
            "c": c,
        }
        with open(os.path.join(ddir, "model.json"), "w", encoding="utf-8") as f:
            json.dump(meta, f, separators=(",", ":"), ensure_ascii=False)
            f.write("\n")
        count += 1
    return count


def export_tracks_for_site(tracks, site_repo, watermark):
    """Write saved-list Music Sequencer tracks for the site remixer.

    Each track gets a content-addressed folder-free bundle under art/tracks/<id>.{json,mid,png}
    where id = tr-<sha1[:12]> of its musical content. JSON holds slim per-layer notes
    (step timing, MIDI pitch, gain, and resolved drum codes/GM notes for percussion),
    plus original MIDI and a watermarked piano-roll PNG. Deterministic and idempotent.
    """
    tdir = os.path.join(site_repo, "art", "tracks")
    written = set()
    count = 0
    for t in tracks or []:
        if not t.get("in_save_list", True):
            continue
        obj = t.get("json_obj")
        if obj is None:
            obj = json.loads(t["json_bytes"].decode("utf-8"))
        hobj = track_to_human_json(t["name"], True, obj)
        bpm = int(hobj["bpm"])
        layers = []
        for hl in hobj["layers"]:
            pid = int(hl["patch_def_id"])
            is_perc = _is_percussion_inst(get_instrument_info(pid))
            notes = []
            for n in hl["notes"]:
                item = {
                    "midi": int(n["midi_note"]),
                    "gain": round(float(n["gain"]), 3),
                    "start": int(n["start_step"]),
                    "dur": max(1, int(n["duration_steps"])),
                }
                if is_perc:
                    item["drum"] = (n.get("keyzone_clip") or "x_BD").rsplit("_", 1)[-1]
                    item["drumMidi"] = int(n.get("gm_drum_note", n["midi_note"]))
                notes.append(item)
            layers.append({
                "instrument": hl["instrument_name"],
                "gmProgram": hl.get("gm_program"),
                "percussion": bool(is_perc),
                "notes": notes,
            })
        max_step = max([int(hobj["song_length_steps"])] + [n["start"] + n["dur"] for l in layers for n in l["notes"]] + [16])
        length_steps = max(16, max_step)
        canon = {"bpm": bpm, "lengthSteps": length_steps, "layers": layers}
        gh = hashlib.sha1(json.dumps(canon, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")).hexdigest()[:12]
        tid = f"tr-{gh}"
        payload = {
            "id": tid,
            "title": hobj["display_title"] or t["name"],
            "date": t["name"],
            "bpm": bpm,
            "lengthSteps": length_steps,
            "layers": layers,
        }
        os.makedirs(tdir, exist_ok=True)
        with open(os.path.join(tdir, f"{tid}.json"), "w", encoding="utf-8") as jf:
            json.dump(payload, jf, indent=2, ensure_ascii=False)
            jf.write("\n")
        with open(os.path.join(tdir, f"{tid}.mid"), "wb") as mf:
            mf.write(write_track_midi(obj))
        png = render_track_pianoroll(obj)
        png = apply_watermark(
            png, watermark["image"], watermark["logo"],
            watermark.get("text", "pecangoose.art"), watermark.get("opacity", 0.5))
        with open(os.path.join(tdir, f"{tid}.png"), "wb") as pf:
            pf.write(png)
        written.add(tid)
        count += 1
    return len(written)


def cmd_site_export(site_repo, manifest, paintings, masterblocks, source_name, watermark, tracks=None):
    """Export watermarked art and saved 3D models into a pecangoose.art-style site clone.

    Writes <site_repo>/art/archive/<source_name>/<account_id>/{paintings,
    masterblocks,watermark,models3d}/ and regenerates the site's archive.html
    and 3d-data.js via gen_archive.py / gen_models.py when present. Each
    (source, account) folder is written independently, so exports from different
    machines never touch each other's files.
    """
    src = sanitize_folder_name(source_name)
    account = sanitize_folder_name(str(manifest["source_id"]))
    out_dir = os.path.join(site_repo, "art", "archive", src, account)
    n_p, n_mb = export_watermarked_account(
        paintings, masterblocks, out_dir, watermark, block_web_access=True)
    n_3d = export_masterblocks_3d(masterblocks, out_dir, src, account, watermark)
    n_tracks = export_tracks_for_site(tracks or [], site_repo, watermark)
    generated = {}
    for script in ("gen_archive.py", "gen_models.py", "gen_tracks.py", "gen_sculpture_groups.py", "publish_state.py"):
        gen = os.path.join(site_repo, script)
        if os.path.isfile(gen):
            import subprocess
            proc = subprocess.run([sys.executable, gen], cwd=site_repo, capture_output=True, text=True)
            generated[script] = proc.stdout.strip() or None
            if proc.returncode != 0:
                raise RuntimeError(f"{script} failed: {proc.stderr.strip()}")
    return {
        "site_repo": site_repo,
        "source": src,
        "account": account,
        "folder": os.path.relpath(out_dir, site_repo),
        "paintings": n_p,
        "masterblocks": n_mb,
        "models_3d": n_3d,
        "tracks": n_tracks,
        "generated": generated,
    }


def cmd_export_users(out_dir, include_tracks=True):
    """Export every macOS user's local AJ drafts into separate per-user folders.

    Scans ~/Library and /Users/*/Library for Animal Jam data. Each user with
    data gets <out_dir>/<sanitized macOS username>/<AJ account id>/ bundles.
    Users whose data is unreadable from this session are reported, not failed.
    """
    results = []
    used_names = set()

    homes = [os.path.expanduser("~")]
    if os.path.isdir("/Users"):
        for fn in sorted(os.listdir("/Users")):
            homes.append(os.path.join("/Users", fn))

    seen = set()
    for home in homes:
        real = os.path.realpath(home)
        if real in seen or not os.path.isdir(home):
            continue
        seen.add(real)
        if os.path.basename(real) in ("Shared", "Guest"):
            continue

        username = sanitize_folder_name(os.path.basename(real))
        data_dir = os.path.join(home, "Library", "Application Support", "com.WildWorks.AnimalJam")
        plist = os.path.join(home, "Library", "Preferences", "com.WildWorks.AnimalJam.plist")
        entry = {"user": username}
        if not os.path.isdir(data_dir) and not os.path.isfile(plist):
            entry["status"] = "no Animal Jam data"
            results.append(entry)
            continue
        if not (os.access(data_dir, os.R_OK) and os.access(plist, os.R_OK)):
            entry["status"] = "inaccessible (run export-users while logged in as this user)"
            results.append(entry)
            continue
        try:
            src_strings = read_mac_plist_strings(plist)
        except Exception as e:
            entry["status"] = f"unreadable plist: {e}"
            results.append(entry)
            continue

        ids = [sid for sid, counts in detect_all_source_ids(data_dir, src_strings) if counts[0] or counts[1]]
        if not ids:
            entry["status"] = "no local saves found"
            results.append(entry)
            continue

        folder = username
        n = 2
        while folder in used_names:
            folder = f"{username}-{n}"
            n += 1
        used_names.add(folder)

        accounts = []
        for sid in ids:
            try:
                manifest, paintings, masterblocks, tracks = collect_source_export(data_dir, src_strings, sid)
                if not include_tracks:
                    tracks = []
                    manifest["tracks"] = []
                write_bundle(os.path.join(out_dir, folder, sid), manifest, paintings, masterblocks, tracks)
                accounts.append({
                    "source_id": sid,
                    "paintings": len(paintings),
                    "masterblocks": len(masterblocks),
                    "tracks": len(tracks),
                })
            except Exception as e:
                accounts.append({"source_id": sid, "error": str(e)})
        entry.update(status="exported", folder=os.path.join(out_dir, folder), accounts=accounts)
        results.append(entry)

    return results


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

    t_listed_names = []
    tsl_kn = f"{source_id}MusicSequencerSaveList"
    tsl_rec = key_map.get(tsl_kn)
    if tsl_rec:
        tsl_text = dec_value(tsl_rec[1], tsl_kn, ck).decode("utf-8")
        t_listed_names = [n for n in tsl_text.split(",") if n]

    t_drafts = {}
    t_prefix = f"{source_id}MusicSequencer_"
    for kn, (pk, val) in key_map.items():
        if kn.startswith(t_prefix):
            name = kn[len(t_prefix):]
            if not name:
                continue
            pt = dec_value(val, kn, ck)
            csv_text = decode_track_payload(pt)
            obj = parse_track_csv(csv_text)
            if serialize_track_csv(obj) != csv_text or encode_track_payload(csv_text) != pt:
                raise RuntimeError(f"track round-trip mismatch for {name}")
            t_drafts[name] = obj

    t_ordered = [n for n in t_listed_names if n in t_drafts]
    for n in sorted(t_drafts):
        if n not in t_ordered:
            t_ordered.append(n)

    tracks = []
    for n in t_ordered:
        obj = t_drafts[n]
        obj_with_name = dict(obj, format="aj-music-track/1", name=n)
        jb = json.dumps(obj_with_name, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        tracks.append({
            "name": n,
            "in_save_list": n in t_listed_names,
            "bpm": obj["bpm"],
            "song_length": obj["song_length"],
            "num_tracks": obj["num_tracks"],
            "note_count": sum(len(l["notes"]) for l in obj["layers"]),
            "display_title": track_display_title(obj["name_def_ids"]),
            "instrument_names": track_instrument_names(obj),
            "json_obj": obj_with_name,
            "json_bytes": jb,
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
        "tracks": [
            {k: v for k, v in t.items() if k not in ("json_bytes", "json_obj")}
            for t in tracks
        ],
        "source_save_list_count": len(listed_names),
        "source_track_save_list_count": len(t_listed_names),
    }
    return manifest, paintings, masterblocks, tracks


def write_bundle(out_path, manifest, paintings, masterblocks, tracks=None):
    if tracks is None:
        tracks = []

    def write_to_root(root):
        if paintings:
            os.makedirs(os.path.join(root, "paintings"), exist_ok=True)
        if masterblocks:
            os.makedirs(os.path.join(root, "masterblocks"), exist_ok=True)
        if tracks:
            os.makedirs(os.path.join(root, "tracks"), exist_ok=True)
        with open(os.path.join(root, "manifest.json"), "w", encoding="utf-8") as f:
            json.dump(manifest, f, indent=2, ensure_ascii=False)
        write_instrument_catalog_file(os.path.join(root, "instruments.json"))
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
        for i, t in enumerate(tracks):
            fname = f"{i:03d}.json"
            with open(os.path.join(root, "tracks", fname), "wb") as f:
                f.write(t["json_bytes"])
            manifest["tracks"][i]["file"] = fname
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
        for pm in manifest.get("paintings", []):
            with open(os.path.join(root, "paintings", pm["filename"]), "rb") as f:
                data = f.read()
            thumb_data = None
            if pm.get("thumb_filename"):
                with open(os.path.join(root, "paintings", pm["thumb_filename"]), "rb") as f:
                    thumb_data = f.read()
            paintings.append({**pm, "data": data, "thumb_data": thumb_data})
        masterblocks = []
        for i, mm in enumerate(manifest.get("masterblocks", [])):
            fname = mm.get("file") or f"{i:03d}.json"
            with open(os.path.join(root, "masterblocks", fname), "rb") as f:
                jb = f.read()
            masterblocks.append({**mm, "json_bytes": jb})
        tracks = []
        for i, tm in enumerate(manifest.get("tracks", [])):
            fname = tm.get("file") or f"{i:03d}.json"
            with open(os.path.join(root, "tracks", fname), "rb") as f:
                jb = f.read()
            tracks.append({**tm, "json_bytes": jb, "json_obj": json.loads(jb.decode("utf-8"))})
        return manifest, paintings, masterblocks, tracks
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)


def plan_and_run_import(manifest, paintings, masterblocks, prefs, data_dir, target_id=None,
                        on_collision="rename", all_drafts=False, overwrite_paintings=False,
                        dry_run=False, create_crypto_key=False, backup_dir=None, crypto_key=None,
                        tracks=None, include_tracks=True):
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

    tracks = tracks if tracks is not None else []
    t_sl_kn = f"{target_id}MusicSequencerSaveList"
    t_sl_enc_name = enc_key(t_sl_kn, ck_b64)
    existing_tsl_val = prefs.get_str(t_sl_enc_name) if include_tracks else None
    t_target_list = []
    if include_tracks and existing_tsl_val is not None:
        t_sl_plain = dec_value(existing_tsl_val, t_sl_kn, ck_b64).decode("utf-8")
        t_target_list = [n for n in t_sl_plain.split(",") if n]

    existing_t_names = set(t_target_list)
    if include_tracks:
        t_prefix_target = f"{target_id}MusicSequencer_"
        for name in list(used_names):
            try:
                dk = dec_key(name, ck_b64)
            except Exception:
                continue
            if dk.startswith(t_prefix_target) and dk[len(t_prefix_target):]:
                existing_t_names.add(dk[len(t_prefix_target):])

    t_plan = []
    t_planned_names = set(existing_t_names)
    if include_tracks:
        for t in tracks:
            if not all_drafts and not t.get("in_save_list", True):
                continue
            orig_name = t["name"]
            t_obj = t["json_obj"]
            if orig_name in t_planned_names:
                if on_collision == "skip":
                    continue
                elif on_collision == "rename":
                    base_new = f"{orig_name} (Mac)"
                    cand = base_new
                    n = 2
                    while cand in t_planned_names:
                        cand = f"{base_new} {n}"
                        n += 1
                    new_name = cand
                elif on_collision == "overwrite":
                    new_name = orig_name
                else:
                    raise ValueError(f"unknown collision policy {on_collision}")
            else:
                new_name = orig_name
            csv_text = serialize_track_csv(t_obj)
            payload_b = encode_track_payload(csv_text)
            kn = f"{target_id}MusicSequencer_{new_name}"
            pv = enc_value(payload_b, kn, ck_b64)
            if dec_value(pv, kn, ck_b64) != payload_b or decode_track_payload(dec_value(pv, kn, ck_b64)) != csv_text:
                raise RuntimeError("internal round-trip verification failed for MusicSequencer track value")
            t_plan.append((orig_name, new_name, kn, pv))
            t_planned_names.add(new_name)

    t_merged_sl = list(t_target_list)
    for _, new_name, _, _ in t_plan:
        if new_name not in t_merged_sl:
            t_merged_sl.append(new_name)
    t_sl_bytes = ",".join(t_merged_sl).encode("utf-8")
    t_sl_pv = enc_value(t_sl_bytes, t_sl_kn, ck_b64) if include_tracks else None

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
    writes_reg_t = [(enc_key(kn, ck_b64), pv) for _, _, kn, pv in t_plan]
    non_list_reg = [(pk, pv) for pk, pv in writes_reg if not pk.startswith("__FILE__")] + writes_reg_mb + writes_reg_t
    sl_write = (sl_enc_name, sl_pv) if (sl_pv != existing_sl_val and mb_plan) else None
    t_sl_write = (t_sl_enc_name, t_sl_pv) if (include_tracks and t_sl_pv != existing_tsl_val) else None

    summary = {
        "target_id": target_id,
        "paintings_to_write": len(slot_plan),
        "masterblocks_to_write": len(mb_plan),
        "tracks_to_write": len(t_plan),
        "target_saves_list_length": len(merged_sl),
        "target_track_saves_list_length": len(t_merged_sl) if include_tracks else None,
        "paintings_mapping": [(int(p["slot"]), t_slot) for p, t_slot in slot_plan],
        "masterblocks_renamed": [(o, n) for o, n, _, _ in mb_plan if o != n],
        "tracks_renamed": [(o, n) for o, n, _, _ in t_plan if o != n],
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

    reg_items_all = non_list_reg + ([sl_write] if sl_write else []) + ([t_sl_write] if t_sl_write else [])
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
    if t_sl_write:
        prefs.set_str(t_sl_write[0], t_sl_write[1])
    if create_crypto_key and not prefs.get_str(CRYPTO_KEY_PREF_NAME) and not crypto_key:
        prefs.set_str(CRYPTO_KEY_PREF_NAME, ck_b64)
    prefs.flush()

    summary["backup_dir"] = backup_dir
    return summary


def _png_chunk(ctype, data):
    return (struct.pack(">I", len(data)) + ctype + data +
            struct.pack(">I", zlib.crc32(ctype + data) & MASK32))


_EVEN_MASK_CACHE = {}
import re as _re
_NONZERO_ALPHA_RE = _re.compile(rb"[\x01-\xff]")


def _even_mask(lanes):
    m = _EVEN_MASK_CACHE.get(lanes)
    if m is None:
        m = int.from_bytes(b"\xff\x00" * lanes, "little")
        _EVEN_MASK_CACHE[lanes] = m
    return m


def _prefix_sum_mod256(plane):
    n = len(plane)
    if n <= 1:
        return plane
    sp = bytearray(2 * n)
    sp[0::2] = plane
    x = int.from_bytes(sp, "little")
    mask = _even_mask(n)
    s = 16
    while s < 16 * n:
        x = (x + (x << s)) & mask
        s <<= 1
    return x.to_bytes(2 * n, "little")[0:2 * n:2]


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
    row_bytes = stride
    out = bytearray(w * h * 4)
    prev = bytearray(stride)
    idx = 0
    for y in range(h):
        ftype = raw[idx]
        idx += 1
        row = bytearray(raw[idx:idx + stride])
        idx += stride
        if ftype == 1:
            for c in range(bpp):
                row[c::bpp] = _prefix_sum_mod256(bytes(row[c::bpp]))
        elif ftype == 2:
            sp = bytearray(2 * row_bytes)
            sp[0::2] = row
            a = int.from_bytes(sp, "little")
            sp2 = bytearray(2 * row_bytes)
            sp2[0::2] = prev
            b = int.from_bytes(sp2, "little")
            s = ((a + b) & _even_mask(row_bytes)).to_bytes(2 * row_bytes, "little")
            row = bytearray(s[0:2 * row_bytes:2])
        elif ftype == 3:
            for i in range(bpp):
                plane = row[i::bpp]
                prev_plane = bytes(prev[i::bpp])
                n = len(plane)
                # average filter per plane: row[i] = (row[i] + ((left+prev)>>1)) & 255, sequential left
                r = row[i::bpp]
                out_p = bytearray(n)
                left = 0
                for k in range(n):
                    val = (r[k] + ((left + prev_plane[k]) >> 1)) & 255
                    out_p[k] = val
                    left = val
                row[i::bpp] = out_p
        elif ftype == 4:
            for i in range(stride):
                a = row[i - bpp] if i >= bpp else 0
                b = prev[i]
                c = prev[i - bpp] if i >= bpp else 0
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                row[i] = (row[i] + pr) & 255
        elif ftype != 0:
            raise ValueError(f"unsupported PNG filter {ftype}")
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
            alphas = px[rs + 3:rs + stride:4]
            if not any(alphas):
                continue
            for m in _NONZERO_ALPHA_RE.finditer(alphas):
                i = rs + m.start() * 4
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
    manifest, paintings, _, _ = read_bundle(bundle_path)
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


def _fill_quad(canvas, width, height, pts, rgb):
    ys = [p[1] for p in pts]
    ymin = max(0, int(min(ys)))
    ymax = min(height - 1, int(max(ys)) + 1)
    n = len(pts)
    for y in range(ymin, ymax + 1):
        yc = y + 0.5
        xs = []
        for i in range(n):
            x1, y1 = pts[i]
            x2, y2 = pts[(i + 1) % n]
            if (y1 <= yc < y2) or (y2 <= yc < y1):
                t = (yc - y1) / (y2 - y1)
                xs.append(x1 + t * (x2 - x1))
        if len(xs) < 2:
            continue
        xs.sort()
        for k in range(0, len(xs) - 1, 2):
            x0 = max(0, int(xs[k] + 0.5))
            x1 = min(width - 1, int(xs[k + 1] + 0.5))
            if x1 >= x0:
                s = (y * width + x0) * 4
                e = (y * width + x1 + 1) * 4
                canvas[s:e] = bytes((rgb[0], rgb[1], rgb[2], 255)) * (x1 - x0 + 1)


def render_masterblocks_preview(obj, width=960, height=760):
    positions = obj.get("positions") or []
    colors = obj.get("colors") or []
    bg = (240, 242, 246, 255)
    canvas = bytearray(bg * (width * height))

    import math
    cos30 = math.sqrt(3) / 2.0
    sin30 = 0.5

    def proj(x, y, z):
        # Front view: orthographic viewer toward (-x, +y, +z) in raw AJ
        # coordinates, with screen axes as a proper (non-mirrored) camera:
        # right = -(x+z), down = (-x-2y+z)/2, so right x down points away
        # from the viewer. This matches the game's facing of the model.
        return (-(x + z) * cos30, (-x + z) * sin30 - y)

    blocks = []
    cells = {}
    for i, pos in enumerate(positions):
        x, y, z = float(pos["x"]), float(pos["y"]), float(pos["z"])
        if i < len(colors):
            c = colors[i]
            rgb = (int(c.get("r", 200)), int(c.get("g", 200)), int(c.get("b", 200)))
            opaque = int(c.get("a", 255)) >= 255
        else:
            rgb = (200, 200, 200)
            opaque = True
        blocks.append((x, y, z, rgb))
        if opaque:
            cells[(x, y, z)] = True

    if not blocks:
        return write_png_rgba(width, height, canvas)

    min_sx = min(proj(x, y, z)[0] for x, y, z, _ in blocks)
    max_sx = max(proj(x + 1, y + 1, z + 1)[0] for x, y, z, _ in blocks)
    min_sy = min(proj(x, y + 1, z)[1] for x, y, z, _ in blocks)
    max_sy = max(proj(x, y, z + 1)[1] for x, y, z, _ in blocks)
    # include all 8 corners for exact bounds
    corners_sy = [proj(x + dx, y + dy, z + dz)[1] for x, y, z, _ in blocks for dx in (0, 1) for dy in (0, 1) for dz in (0, 1)]
    corners_sx = [proj(x + dx, y + dy, z + dz)[0] for x, y, z, _ in blocks for dx in (0, 1) for dy in (0, 1) for dz in (0, 1)]
    min_sx, max_sx = min(corners_sx), max(corners_sx)
    min_sy, max_sy = min(corners_sy), max(corners_sy)

    span_x = max(1e-6, max_sx - min_sx)
    span_y = max(1e-6, max_sy - min_sy)
    scale = min((width - 60) / span_x, (height - 60) / span_y)
    off_x = (width - span_x * scale) / 2.0 - min_sx * scale
    off_y = (height - span_y * scale) / 2.0 - min_sy * scale

    def p2d(x, y, z):
        sx, sy = proj(x, y, z)
        return (sx * scale + off_x, sy * scale + off_y)

    # Painter order far-to-near: orthographic view axis is (-1, +1, +1), so
    # depth toward the viewer is -x + y + z (ascending = far first).
    blocks.sort(key=lambda b: -(b[0] + 0.5) + (b[1] + 0.5) + (b[2] + 0.5))

    for x, y, z, (r, g, b) in blocks:
        # Only draw faces exposed to air, on the viewer side (-x, +y, +z).
        # Buried or back-facing faces would leak as triangles where neighbors overpaint.
        if (x - 1, y, z) not in cells:
            pts = [p2d(x, y, z), p2d(x, y + 1, z), p2d(x, y + 1, z + 1), p2d(x, y, z + 1)]
            _fill_quad(canvas, width, height, pts, (int(r * 0.78), int(g * 0.78), int(b * 0.78)))
        if (x, y, z + 1) not in cells:
            pts = [p2d(x, y, z + 1), p2d(x + 1, y, z + 1), p2d(x + 1, y + 1, z + 1), p2d(x, y + 1, z + 1)]
            _fill_quad(canvas, width, height, pts, (int(r * 0.60), int(g * 0.60), int(b * 0.60)))
        if (x, y + 1, z) not in cells:
            pts = [p2d(x, y + 1, z), p2d(x + 1, y + 1, z), p2d(x + 1, y + 1, z + 1), p2d(x, y + 1, z + 1)]
            _fill_quad(canvas, width, height, pts, (r, g, b))

    return write_png_rgba(width, height, canvas)




from xml.sax.saxutils import escape as xml_escape


DEFAULT_MB_FORMAT_CHOICES = ("html", "glb", "obj", "stl", "3mf", "usdz", "d3", "svg")


_MB_FACES = (
    ((1, 0, 0), (1, 0, 0), ((1, 0, 0), (1, 1, 0), (1, 1, 1), (1, 0, 1))),
    ((-1, 0, 0), (-1, 0, 0), ((0, 0, 1), (0, 1, 1), (0, 1, 0), (0, 0, 0))),
    ((0, 1, 0), (0, 1, 0), ((0, 1, 0), (1, 1, 0), (1, 1, 1), (0, 1, 1))),
    ((0, -1, 0), (0, -1, 0), ((0, 0, 0), (1, 0, 0), (1, 0, 1), (0, 0, 1))),
    ((0, 0, 1), (0, 0, 1), ((0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1))),
    ((0, 0, -1), (0, 0, -1), ((0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0))),
)


def _sub3(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _cross3(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _dot3(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _norm3(v):
    ln = math.sqrt(_dot3(v, v)) or 1.0
    return (v[0] / ln, v[1] / ln, v[2] / ln)


def srgb8_to_linear(c):
    c = max(0.0, min(1.0, float(c)))
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def rgba_hex(rgba, with_alpha=False):
    vals = tuple(int(v) & 0xFF for v in rgba)
    if with_alpha:
        return "#%02x%02x%02x%02x" % vals[:4]
    return "#%02x%02x%02x" % vals[:3]


def _fnum(v):
    # Compact exact decimal formatting for text formats (up to 6 decimals)
    s = f"{float(v):.6f}".rstrip("0").rstrip(".")
    return s if s and s != "-0" else "0"


def masterblocks_mesh(obj):
    """Exposed cube quads in centered, grounded right-handed Y-up coordinates.

    AJ (Unity left-handed Y-up) cube (x, y, z) spans [x,x+1]x[y,y+1]x[z,z+1].
    Mapping: X = x + ox, Y = y + oy, Z = -z + oz, with ox/oz centering X/Z and oy
    placing min Y on 0. Faces shared by two opaque blocks are culled.
    """
    positions = obj.get("positions") or []
    colors = obj.get("colors") or []
    cells = {}
    for i, p in enumerate(positions):
        x, y, z = int(p["x"]), int(p["y"]), int(p["z"])
        if i < len(colors) and isinstance(colors[i], dict):
            c = colors[i]
            rgba = (
                int(c.get("r", 200)), int(c.get("g", 200)),
                int(c.get("b", 200)), int(c.get("a", 255)),
            )
        else:
            rgba = (200, 200, 200, 255)
        cells[(x, y, z)] = rgba

    ox = oy = oz = 0.0
    if cells:
        xs = [x for (x, _, _) in cells] + [x + 1 for (x, _, _) in cells]
        ys = [y for (_, y, _) in cells] + [y + 1 for (_, y, _) in cells]
        zs = [-z for (_, _, z) in cells] + [-z - 1 for (_, _, z) in cells]
        ox = -(min(xs) + max(xs)) / 2.0
        oy = -float(min(ys))
        oz = -(min(zs) + max(zs)) / 2.0

    quads = []
    by_color = {}
    for (x, y, z), rgba in cells.items():
        for n_aj, (dx, dy, dz), corners in _MB_FACES:
            nb = (x + dx, y + dy, z + dz)
            if nb in cells and rgba[3] >= 255 and cells[nb][3] >= 255:
                continue
            pts = [
                (
                    round(x + cx + ox, 6),
                    round(y + cy + oy, 6),
                    round(-(z + cz) + oz, 6),
                )
                for cx, cy, cz in corners
            ]
            nw = (float(n_aj[0]), float(n_aj[1]), -float(n_aj[2]))
            gn = _cross3(_sub3(pts[1], pts[0]), _sub3(pts[2], pts[0]))
            if _dot3(gn, nw) < 0:
                pts = list(reversed(pts))
            quads.append((pts, nw, rgba))
            by_color.setdefault(rgba, []).append((pts, nw, rgba))

    all_pts = [pt for pts, _, _ in quads for pt in pts]
    bmin = [min(p[i] for p in all_pts) for i in range(3)] if all_pts else [0.0, 0.0, 0.0]
    bmax = [max(p[i] for p in all_pts) for i in range(3)] if all_pts else [0.0, 0.0, 0.0]
    return {
        "cells": cells,
        "quads": quads,
        "by_color": by_color,
        "offset": (ox, oy, oz),
        "bounds_min": bmin,
        "bounds_max": bmax,
        "block_count": len(cells),
        "face_count": len(quads),
        "color_count": len(by_color),
        "rotation": obj.get("rotation") or {"x": 0, "y": 0},
        "flags": obj.get("flags", 0),
    }


def render_mb_glb(obj, mesh=None):
    mesh = mesh or masterblocks_mesh(obj)
    pos_f, norm_f, col_f, idx_u = [], [], [], []
    vcount = 0
    for pts, nw, rgba in mesh["quads"]:
        r_l = srgb8_to_linear(rgba[0] / 255.0)
        g_l = srgb8_to_linear(rgba[1] / 255.0)
        b_l = srgb8_to_linear(rgba[2] / 255.0)
        a_f = rgba[3] / 255.0
        base = vcount
        for p in pts:
            pos_f.extend(p)
            norm_f.extend(nw)
            col_f.extend((r_l, g_l, b_l, a_f))
        idx_u.extend((base, base + 1, base + 2, base, base + 2, base + 3))
        vcount += 4

    def pad4(b, fill=b"\x00"):
        rem = len(b) % 4
        return b + (fill * (4 - rem) if rem else b"")

    raw_parts = [
        struct.pack(f"<{len(pos_f)}f", *pos_f) if pos_f else b"",
        struct.pack(f"<{len(norm_f)}f", *norm_f) if norm_f else b"",
        struct.pack(f"<{len(col_f)}f", *col_f) if col_f else b"",
        struct.pack(f"<{len(idx_u)}I", *idx_u) if idx_u else b"",
    ]
    bin_bytes = bytearray()
    views = []
    for i, part in enumerate(raw_parts):
        padded = pad4(part)
        offset = len(bin_bytes)
        bin_bytes.extend(padded)
        target = 34963 if i == 3 else 34962
        views.append({"buffer": 0, "byteOffset": offset, "byteLength": len(part), "target": target})
    bin_bytes = pad4(bytes(bin_bytes))

    has_alpha = any(rgba[3] < 255 for rgba in mesh["by_color"])
    mat = {
        "name": "MasterBlocksVertexColors",
        "pbrMetallicRoughness": {
            "baseColorFactor": [1.0, 1.0, 1.0, 1.0],
            "metallicFactor": 0.0,
            "roughnessFactor": 0.9,
        },
        "doubleSided": False,
    }
    if has_alpha:
        mat["alphaMode"] = "BLEND"

    accessors = [
        {"bufferView": 0, "componentType": 5126, "count": vcount, "type": "VEC3",
         "min": [round(v, 6) for v in mesh["bounds_min"]], "max": [round(v, 6) for v in mesh["bounds_max"]]},
        {"bufferView": 1, "componentType": 5126, "count": vcount, "type": "VEC3"},
        {"bufferView": 2, "componentType": 5126, "count": vcount, "type": "VEC4"},
    ]
    prim = {"attributes": {"POSITION": 0, "NORMAL": 1, "COLOR_0": 2}, "material": 0, "mode": 4}
    if idx_u:
        accessors.append({"bufferView": 3, "componentType": 5125, "count": len(idx_u), "type": "SCALAR",
                          "min": [min(idx_u)], "max": [max(idx_u)]})
        prim["indices"] = 3

    gltf = {
        "asset": {"version": "2.0", "generator": "aj-art-exim"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0, "name": str(obj.get("name") or "MasterBlocks")[:120]}],
        "materials": [mat],
        "meshes": [{"name": "MasterBlocks", "primitives": [prim]}],
        "buffers": [{"byteLength": len(bin_bytes)}],
        "bufferViews": views,
        "accessors": accessors,
    }
    json_bytes = pad4(json.dumps(gltf, separators=(",", ":")).encode("utf-8"), b" ")
    total_len = 12 + 8 + len(json_bytes) + 8 + len(bin_bytes)
    return (b"glTF" + struct.pack("<II", 2, total_len)
            + struct.pack("<I", len(json_bytes)) + b"JSON" + json_bytes
            + struct.pack("<I", len(bin_bytes)) + b"BIN\x00" + bin_bytes)


def render_mb_obj(obj, base_name, mesh=None):
    mesh = mesh or masterblocks_mesh(obj)
    mtl_filename = base_name + ".mtl"
    ordered_colors = sorted(mesh["by_color"].keys())
    mtl_lines = ["# MasterBlocks materials (Kd in linear RGB)", ""]
    mat_names = {}
    for rgba in ordered_colors:
        mname = "mb_%02x%02x%02x" % rgba[:3]
        if rgba[3] < 255:
            mname += "_a%02x" % rgba[3]
        mat_names[rgba] = mname
        r, g, b = (srgb8_to_linear(v / 255.0) for v in rgba[:3])
        mtl_lines += [
            f"newmtl {mname}",
            "Ka 0.05 0.05 0.05",
            f"Kd {_fnum(r)} {_fnum(g)} {_fnum(b)}",
            "Ks 0.02 0.02 0.02",
            "Ns 10",
            f"d {_fnum(rgba[3] / 255.0)}",
            "illum 2",
            "",
        ]

    obj_lines = [
        "# MasterBlocks 3D export from aj-art-exim",
        f"# Right-handed Y-up; X=x+ox, Y=y+oy, Z=-z+oz with offset {mesh['offset']} (1 unit = 1 AJ block)",
        f"mtllib {mtl_filename}",
        "o MasterBlocks",
    ]
    vert_base = 1
    for rgba in ordered_colors:
        qlist = mesh["by_color"][rgba]
        for pts, _, _ in qlist:
            for p in pts:
                obj_lines.append(f"v {_fnum(p[0])} {_fnum(p[1])} {_fnum(p[2])}")
        obj_lines.append(f"g {mat_names[rgba]}")
        obj_lines.append(f"usemtl {mat_names[rgba]}")
        for qi in range(len(qlist)):
            a = vert_base + qi * 4
            obj_lines.append(f"f {a} {a+1} {a+2} {a+3}")
        vert_base += 4 * len(qlist)
    obj_lines.append("")
    return "\n".join(obj_lines), "\n".join(mtl_lines)


def render_mb_stl(obj, mesh=None):
    mesh = mesh or masterblocks_mesh(obj)
    tris = []
    for pts, _, _ in mesh["quads"]:
        for a, b, c in ((pts[0], pts[1], pts[2]), (pts[0], pts[2], pts[3])):
            n = _norm3(_cross3(_sub3(b, a), _sub3(c, a)))
            tris.append((n, a, b, c))
    header = b"MasterBlocks STL from aj-art-exim (1 unit = 1 AJ block)".ljust(80, b" ")
    out = bytearray(header + struct.pack("<I", len(tris)))
    for n, a, b, c in tris:
        out.extend(struct.pack("<12fH", n[0], n[1], n[2], a[0], a[1], a[2], b[0], b[1], b[2], c[0], c[1], c[2], 0))
    return bytes(out)


def render_mb_3mf(obj, mesh=None):
    mesh = mesh or masterblocks_mesh(obj)
    ordered_colors = sorted(mesh["by_color"].keys())
    color_idx = {rgba: i for i, rgba in enumerate(ordered_colors)}

    vmap = {}
    verts = []
    tri_rows = []
    for rgba in ordered_colors:
        cidx = color_idx[rgba]
        for pts, _, _ in mesh["by_color"][rgba]:
            ids = []
            for p in pts:
                key = (round(p[0], 6), round(p[1], 6), round(p[2], 6))
                if key not in vmap:
                    vmap[key] = len(verts)
                    verts.append(key)
                ids.append(vmap[key])
            for a, b, c in ((ids[0], ids[1], ids[2]), (ids[0], ids[2], ids[3])):
                tri_rows.append(f'<triangle v1="{a}" v2="{b}" v3="{c}" pid="1" p1="{cidx}"/>')

    bases = []
    for rgba in ordered_colors:
        hexcol = "#%02X%02X%02X%02X" % rgba[:4]
        bases.append(f'<base name="c_{rgba[0]:02x}{rgba[1]:02x}{rgba[2]:02x}" displaycolor="{hexcol}"/>')
    title = xml_escape(str(obj.get("name") or "MasterBlocks"))
    model_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<model unit="millimeter" xml:lang="en-US" xmlns="http://schemas.microsoft.com/3dmanufacturing/core/2015/02">'
        f'<metadata name="Title">{title}</metadata>'
        '<metadata name="Application">aj-art-exim</metadata>'
        '<resources><basematerials id="1">' + "".join(bases) + '</basematerials>'
        '<object id="2" type="model" pid="1">'
        '<mesh><vertices>'
        + "".join(f'<vertex x="{_fnum(x)}" y="{_fnum(y)}" z="{_fnum(z)}"/>' for x, y, z in verts)
        + '</vertices><triangles>' + "".join(tri_rows) + '</triangles></mesh></object></resources>'
        '<build><item objectid="2"/></build></model>'
    )
    ct_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="model" ContentType="application/vnd.ms-package.3dmanufacturing-3dmodel+xml"/>'
        '</Types>'
    )
    rels_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Target="/3D/3dmodel.model" Id="rel0" Type="http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"/>'
        '</Relationships>'
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", ct_xml)
        z.writestr("_rels/.rels", rels_xml)
        z.writestr("3D/3dmodel.model", model_xml)
    return buf.getvalue()


def render_mb_usda(obj, mesh=None):
    mesh = mesh or masterblocks_mesh(obj)
    lines = [
        "#usda 1.0",
        "(",
        '    defaultPrim = "MasterBlocks"',
        '    metersPerUnit = 1',
        '    upAxis = "Y"',
        ")",
        "",
        'def Xform "MasterBlocks"',
        "{",
    ]
    for i, rgba in enumerate(sorted(mesh["by_color"].keys())):
        qlist = mesh["by_color"][rgba]
        pts_local = []
        idx_local = []
        counts_local = []
        for pts, _, _ in qlist:
            b = len(pts_local)
            pts_local.extend(pts)
            idx_local.extend((b, b + 1, b + 2, b + 3))
            counts_local.append(4)
        r_l, g_l, b_l = (srgb8_to_linear(v / 255.0) for v in rgba[:3])
        op = rgba[3] / 255.0
        mname = f"c_{i:03d}"
        lines += [
            f'    def Mesh "{mname}"',
            "    {",
            '        uniform token subdivisionScheme = "none"',
            f"        int[] faceVertexCounts = [{', '.join(str(c) for c in counts_local)}]",
            f"        int[] faceVertexIndices = [{', '.join(str(j) for j in idx_local)}]",
            "        point3f[] points = [" + ", ".join(f"({_fnum(x)}, {_fnum(y)}, {_fnum(z)})" for x, y, z in pts_local) + "]",
            f"        color3f[] primvars:displayColor = [({r_l:.6f}, {g_l:.6f}, {b_l:.6f})] (",
            '            interpolation = "uniform"',
            "        )",
            f"        float[] primvars:displayOpacity = [{op:.6f}] (",
            '            interpolation = "uniform"',
            "        )",
            f"        float3[] normals = [{', '.join('(%g, %g, %g)' % (nw[0], nw[1], nw[2]) for _, nw, _ in qlist)}] (",
            '            interpolation = "uniform"',
            "        )",
            "    }",
        ]
    lines += ["}", ""]
    return "\n".join(lines)


def _zip64_aligned_extra(filename_bytes, extra_len_total=0):
    # Local file header fixed size is 30 bytes; data must start on a 64-byte boundary.
    base = 30 + len(filename_bytes)
    need = (64 - (base % 64)) % 64
    if need == 0:
        return b""
    if need < 4:
        need += 64
    return struct.pack("<HH", 0x0000, need - 4) + b"\x00" * (need - 4)


def render_mb_usdz(obj, mesh=None):
    usda_bytes = render_mb_usda(obj, mesh).encode("utf-8")
    name = b"model.usda"
    extra = _zip64_aligned_extra(name)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_STORED) as z:
        zi = zipfile.ZipInfo("model.usda")
        zi.compress_type = zipfile.ZIP_STORED
        zi.extra = extra
        z.writestr(zi, usda_bytes)
    return buf.getvalue()


def render_mb_csv(obj):
    pos = obj.get("positions") or []
    cols = obj.get("colors") or []
    out = io.StringIO()
    out.write("index,x,y,z,r,g,b,a,color_hex\n")
    for i, p in enumerate(pos):
        c = cols[i] if i < len(cols) else {"r": 200, "g": 200, "b": 200, "a": 255}
        hx = "#%02x%02x%02x" % (int(c.get("r", 200)), int(c.get("g", 200)), int(c.get("b", 200)))
        out.write(f"{i},{int(p['x'])},{int(p['y'])},{int(p['z'])},{int(c.get('r',200))},{int(c.get('g',200))},{int(c.get('b',200))},{int(c.get('a',255))},{hx}\n")
    return out.getvalue()


def render_mb_web_json(obj, mesh=None):
    mesh = mesh or masterblocks_mesh(obj)
    cols = obj.get("colors") or []
    pos = obj.get("positions") or []
    blocks = []
    for i, p in enumerate(pos):
        c = cols[i] if i < len(cols) else {"r": 200, "g": 200, "b": 200, "a": 255}
        hx = "#%02x%02x%02x" % (int(c.get("r", 200)), int(c.get("g", 200)), int(c.get("b", 200)))
        blocks.append({
            "x": int(p["x"]), "y": int(p["y"]), "z": int(p["z"]),
            "color": hx, "rgba": [int(c.get("r", 200)), int(c.get("g", 200)), int(c.get("b", 200)), int(c.get("a", 255))],
        })
    return {
        "format": "aj-masterblocks-3d/1",
        "name": obj.get("name"),
        "grid_note": "Integer AJ grid cells; block (x,y,z) occupies [x,x+1]x[y,y+1]x[z,z+1] in Unity left-handed Y-up space. color is sRGB hex.",
        "axis_note": "For right-handed Y-up 3D tools, use X = x + ox, Y = y + oy, Z = -z + oz with offset below (centers X/Z, puts base at Y=0).",
        "origin_offset": list(mesh["offset"]),
        "bounds_aj": {"min": [int(min(p['x'] for p in pos)), int(min(p['y'] for p in pos)), int(min(p['z'] for p in pos))], "max": [int(max(p['x'] for p in pos))+1, int(max(p['y'] for p in pos))+1, int(max(p['z'] for p in pos))+1]} if pos else {"min": [0, 0, 0], "max": [1, 1, 1]},
        "rotation": mesh["rotation"],
        "flags": mesh["flags"],
        "block_count": mesh["block_count"],
        "exposed_face_count": mesh["face_count"],
        "blocks": blocks,
    }


def render_mb_three_view_svg(obj):
    pos = obj.get("positions") or []
    cols = obj.get("colors") or []
    cells = {}
    for i, p in enumerate(pos):
        c = cols[i] if i < len(cols) else {"r": 200, "g": 200, "b": 200, "a": 255}
        cells[(int(p["x"]), int(p["y"]), int(p["z"]))] = (
            int(c.get("r", 200)), int(c.get("g", 200)), int(c.get("b", 200)), int(c.get("a", 255))
        )
    if not cells:
        return '<svg xmlns="http://www.w3.org/2000/svg" width="300" height="200"></svg>\n'

    xs = [k[0] for k in cells]; ys = [k[1] for k in cells]; zs = [k[2] for k in cells]
    x0, x1 = min(xs), max(xs); y0, y1 = min(ys), max(ys); z0, z1 = min(zs), max(zs)
    w = x1 - x0 + 1; h = y1 - y0 + 1; d = z1 - z0 + 1
    cell_px = 10
    gap = 30

    # Orthographic 2D projection: for each (u, v) grid pixel on view plane, pick frontmost occupied cell.
    views = []
    # Top view: u = x, screen row = z (top of panel = min z); frontmost = max y (looking down -Y)
    top = {}
    for (x, y, z), col in cells.items():
        u, v = x, z
        if (u, v) not in top or y > top[(u, v)][0]:
            top[(u, v)] = (y, col, (x, y, z))
    # Front view: looking along +Z (from -Z side, i.e. viewer at negative z looking toward positive z):
    # frontmost = min z. u = x, v = -y (row 0 at top = max y)
    front = {}
    for (x, y, z), col in cells.items():
        u, v = x, -y
        if (u, v) not in front or z < front[(u, v)][0]:
            front[(u, v)] = (z, col, (x, y, z))
    # Side view: looking along -X (viewer at +X side looking toward -X): frontmost = max x. u = z, v = -y
    side = {}
    for (x, y, z), col in cells.items():
        u, v = z, -y
        if (u, v) not in side or x > side[(u, v)][0]:
            side[(u, v)] = (x, col, (x, y, z))

    panel_specs = [
        ("Top (looking down -Y, frontmost max Y)", top, x0, z0, w, d, 20),
        ("Front (looking toward +Z from -Z, frontmost min Z)", front, x0, -y1, w, h, 20),
        ("Right side (from +X looking -X, frontmost max X)", side, z0, -y1, d, h, panel_w + gap + 20 if False else (w + 3) * cell_px + 20),
    ]
    # Use clean explicit panel origins
    p1x = 20
    p2x = p1x + w * cell_px + gap
    p3x = p2x + w * cell_px + gap
    total_w = p3x + d * cell_px + 20
    max_rows = max(h, d)
    total_h = max_rows * cell_px + 70

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{total_w}" height="{total_h}" viewBox="0 0 {total_w} {total_h}">',
        '<rect width="100%" height="100%" fill="#f7f8fb"/>',
        f'<metadata>Three orthographic projections of AJ MasterBlocks draft {xml_escape(str(obj.get("name")))}. Each rect has data-x, data-y, data-z attributes in original AJ grid coordinates (usable with D3 d3.select).</metadata>',
    ]
    specs = [
        (f"Top view (max Y wins)", top, x0, z0, p1x, 44),
        (f"Front view (min Z wins)", front, x0, -y1, p2x, 44),
        (f"Side view (max X wins)", side, z0, -y1, p3x, 44),
    ]
    for title, grid, u0, v0, ox_px, oy_px in specs:
        parts.append(f'<text x="{ox_px}" y="{oy_px - 12}" font-family="sans-serif" font-size="13" fill="#222">{xml_escape(title)}</text>')
        # draw order back-to-front not needed since one rect per (u,v) pixel — non-overlapping!
        for (u, v) in sorted(grid.keys()):
            depth, col, (cx, cy, cz) = grid[(u, v)]
            hexcol = "#%02x%02x%02x" % col[:3]
            px = ox_px + (u - u0) * cell_px
            py = oy_px + (v - v0) * cell_px
            parts.append(
                f'<rect x="{px}" y="{py}" width="{cell_px}" height="{cell_px}" fill="{hexcol}" stroke="#33333322" stroke-width="0.5" '
                f'data-x="{cx}" data-y="{cy}" data-z="{cz}" data-rgb="{hexcol}"/>'
            )
    parts.append('</svg>\n')
    return "\n".join(parts)


def render_mb_viewer_html(items, back_link="../index.html"):
    """Self-contained offline WebGL 3D viewer for all MasterBlocks drafts.

    items: list of {name, in_save_list, p (flat [x,y,z,...]), c (flat [r,g,b,...]),
                    links: {label: relative_href}}.
    """
    data_json = json.dumps(items, separators=(",", ":"))
    back_href = html.escape(back_link, quote=True)
    # Pure JS functions delimited for Node unit tests; guarded init so Node can load script.
    js = r'''
const MB_DATA = __MB_DATA__;

// __PURE_JS_START__
const MB_FACES = [
  {n:[1,0,0], d:[1,0,0], c:[[1,0,0],[1,1,0],[1,1,1],[1,0,1]]},
  {n:[-1,0,0], d:[-1,0,0], c:[[0,0,1],[0,1,1],[0,1,0],[0,0,0]]},
  {n:[0,1,0], d:[0,1,0], c:[[0,1,0],[1,1,0],[1,1,1],[0,1,1]]},
  {n:[0,-1,0], d:[0,-1,0], c:[[0,0,0],[1,0,0],[1,0,1],[0,0,1]]},
  {n:[0,0,1], d:[0,0,1], c:[[0,0,1],[1,0,1],[1,1,1],[0,1,1]]},
  {n:[0,0,-1], d:[0,0,-1], c:[[0,0,0],[1,0,0],[1,1,0],[0,1,0]]}
];

function mbDraftOffset(draft) {
  const p = draft.p;
  if (!p || !p.length) return [0, 0, 0];
  let mnx=1e9, mxx=-1e9, mny=1e9, mxy=-1e9, mnz=1e9, mxz=-1e9;
  for (let i=0; i<p.length; i+=3) {
    const x=p[i], y=p[i+1], z=p[i+2];
    mnx=Math.min(mnx, x); mxx=Math.max(mxx, x+1);
    mny=Math.min(mny, y); mxy=Math.max(mxy, y+1);
    // RH uncentered Z = -z, cube spans [-z-1, -z]
    mnz=Math.min(mnz, -z-1); mxz=Math.max(mxz, -z);
  }
  return [-(mnx+mxx)/2, -mny, -(mnz+mxz)/2];
}

function buildDraftMesh(draft) {
  const p = draft.p, c = draft.c;
  const off = mbDraftOffset(draft);
  const ox=off[0], oy=off[1], oz=off[2];
  const map = new Map();
  for (let i=0, j=0; i<p.length; i+=3, j+=3) {
    const k = p[i]+','+p[i+1]+','+p[i+2];
    map.set(k, [c[j], c[j+1], c[j+2]]);
  }
  const verts = []; // 11 floats per vertex: pos3, norm3, col3, uv2
  const uvq = [[0,0],[1,0],[1,1],[0,1]];
  for (const [key, col] of map) {
    const xyz = key.split(',').map(Number);
    const x=xyz[0], y=xyz[1], z=xyz[2];
    for (const f of MB_FACES) {
      const nk = (x+f.d[0])+','+(y+f.d[1])+','+(z+f.d[2]);
      if (map.has(nk)) continue;
      const pts = f.c.map(co => [x+co[0]+ox, y+co[1]+oy, -(z+co[2])+oz]);
      const nw = [f.n[0], f.n[1], -f.n[2]];
      const u = [pts[1][0]-pts[0][0], pts[1][1]-pts[0][1], pts[1][2]-pts[0][2]];
      const v = [pts[2][0]-pts[0][0], pts[2][1]-pts[0][1], pts[2][2]-pts[0][2]];
      const cr = [u[1]*v[2]-u[2]*v[1], u[2]*v[0]-u[0]*v[2], u[0]*v[1]-u[1]*v[0]];
      const dot = cr[0]*nw[0] + cr[1]*nw[1] + cr[2]*nw[2];
      if (dot < 0) pts.reverse();
      const order = [0,1,2,0,2,3];
      for (const oi of order) {
        const pt = pts[oi];
        const uv = uvq[oi];
        verts.push(pt[0], pt[1], pt[2], nw[0], nw[1], nw[2], col[0]/255, col[1]/255, col[2]/255, uv[0], uv[1]);
      }
    }
  }
  const spanX = (function(){ let a=1e9,b=-1e9; for (let i=0;i<verts.length;i+=11){a=Math.min(a,verts[i]); b=Math.max(b,verts[i]);} return b-a; })();
  const spanY = (function(){ let a=1e9,b=-1e9; for (let i=0;i<verts.length;i+=11){a=Math.min(a,verts[i+1]); b=Math.max(b,verts[i+1]);} return b-a; })();
  const spanZ = (function(){ let a=1e9,b=-1e9; for (let i=0;i<verts.length;i+=11){a=Math.min(a,verts[i+2]); b=Math.max(b,verts[i+2]);} return b-a; })();
  return {data: new Float32Array(verts), vertexCount: verts.length/11, span: [spanX, spanY, spanZ], blockCount: map.size, colorCount: new Set(Array.from({length: draft.c.length/3}, (_,i)=> draft.c[i*3]+','+draft.c[i*3+1]+','+draft.c[i*3+2])).size};
}

function mat4Perspective(fovyRad, aspect, near, far) {
  const f = 1.0 / Math.tan(fovyRad / 2.0);
  const nf = 1.0 / (near - far);
  return new Float32Array([
    f/aspect, 0, 0, 0,
    0, f, 0, 0,
    0, 0, (far+near)*nf, -1,
    0, 0, 2*far*near*nf, 0
  ]);
}

function mat4LookAt(eye, target, up) {
  let zx=eye[0]-target[0], zy=eye[1]-target[1], zz=eye[2]-target[2];
  let zl=Math.hypot(zx,zy,zz)||1; zx/=zl; zy/=zl; zz/=zl;
  let xx=up[1]*zz-up[2]*zy, xy=up[2]*zx-up[0]*zz, xz=up[0]*zy-up[1]*zx;
  let xl=Math.hypot(xx,xy,xz)||1; xx/=xl; xy/=xl; xz/=xl;
  const yx=zy*xz-zz*xy, yy=zz*xx-zx*xz, yz=zx*xy-zy*xx;
  return new Float32Array([
    xx, yx, zx, 0,
    xy, yy, zy, 0,
    xz, yz, zz, 0,
    -(xx*eye[0]+xy*eye[1]+xz*eye[2]),
    -(yx*eye[0]+yy*eye[1]+yz*eye[2]),
    -(zx*eye[0]+zy*eye[1]+zz*eye[2]),
    1
  ]);
}

function mat4Mul(a, b) {
  const out = new Float32Array(16);
  for (let col=0; col<4; col++) {
    for (let row=0; row<4; row++) {
      out[col*4+row] = a[0*4+row]*b[col*4+0] + a[1*4+row]*b[col*4+1] + a[2*4+row]*b[col*4+2] + a[3*4+row]*b[col*4+3];
    }
  }
  return out;
}

function buildGridLines(spanX, spanY, spanZ) {
  const out = [];
  const hx = Math.ceil(Math.max(spanX, 8) / 2) + 2;
  const hz = Math.ceil(Math.max(spanZ, 8) / 2) + 2;
  const ext = Math.max(hx, hz);
  for (let i=-ext; i<=ext; i++) {
    out.push(i, 0, -ext, i, 0, ext);
    out.push(-ext, 0, i, ext, 0, i);
  }
  return new Float32Array(out);
}
// __PURE_JS_END__

(function initMbViewer() {
  if (typeof document === 'undefined') return;
  const canvas = document.getElementById('mb-canvas');
  if (!canvas) return;
  const gl = canvas.getContext('webgl', {antialias: true, preserveDrawingBuffer: true}) || canvas.getContext('experimental-webgl');
  const fallbackBox = document.getElementById('mb-fallback');
  const fallbackImg = document.getElementById('mb-fallback-img');
  if (!gl) {
    if (fallbackBox) fallbackBox.style.display = 'block';
    canvas.style.display = 'none';
  }

  const VERT = `
attribute vec3 aPos; attribute vec3 aNorm; attribute vec3 aColor; attribute vec2 aUV;
uniform mat4 uVP;
varying vec3 vColor; varying vec3 vNorm; varying vec2 vUV;
void main() { gl_Position = uVP * vec4(aPos, 1.0); vColor = aColor; vNorm = aNorm; vUV = aUV; }`;
  const FRAG = `
precision mediump float;
varying vec3 vColor; varying vec3 vNorm; varying vec2 vUV;
uniform float uEdge; uniform float uLit;
void main() {
  float e = min(min(vUV.x, 1.0 - vUV.x), min(vUV.y, 1.0 - vUV.y));
  float ef = (uEdge > 0.0 && e < uEdge) ? 0.68 : 1.0;
  float d = max(0.0, dot(normalize(vNorm), normalize(vec3(0.45, 0.85, 0.35))));
  float d2 = max(0.0, dot(normalize(vNorm), normalize(vec3(-0.6, 0.2, -0.4))));
  float shade = mix(1.0, 0.38 + 0.50*d + 0.16*d2, uLit);
  gl_FragColor = vec4(vColor * shade * ef, 1.0);
}`;
  const LVERT = `attribute vec3 aPos; uniform mat4 uVP; void main(){ gl_Position = uVP * vec4(aPos, 1.0); }`;
  const LFRAG = `precision mediump float; uniform vec3 uColor; void main(){ gl_FragColor = vec4(uColor, 1.0); }`;

  function compile(type, src) {
    const s = gl.createShader(type); gl.shaderSource(s, src); gl.compileShader(s);
    if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s));
    return s;
  }
  function makeProg(vs, fs) {
    const p = gl.createProgram();
    gl.attachShader(p, compile(gl.VERTEX_SHADER, vs)); gl.attachShader(p, compile(gl.FRAGMENT_SHADER, fs));
    gl.linkProgram(p);
    if (!gl.getProgramParameter(p, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(p));
    return p;
  }

  let prog = null, lprog = null, vbo = null, lbo = null, cur = null;
  const loc = {}, lloc = {};
  if (gl) {
    prog = makeProg(VERT, FRAG); lprog = makeProg(LVERT, LFRAG);
    vbo = gl.createBuffer(); lbo = gl.createBuffer();
    loc.aPos = gl.getAttribLocation(prog, 'aPos'); loc.aNorm = gl.getAttribLocation(prog, 'aNorm');
    loc.aColor = gl.getAttribLocation(prog, 'aColor'); loc.aUV = gl.getAttribLocation(prog, 'aUV');
    loc.uVP = gl.getUniformLocation(prog, 'uVP'); loc.uEdge = gl.getUniformLocation(prog, 'uEdge');
    loc.uLit = gl.getUniformLocation(prog, 'uLit');
    lloc.aPos = gl.getAttribLocation(lprog, 'aPos'); lloc.uVP = gl.getUniformLocation(lprog, 'uVP');
    lloc.uColor = gl.getUniformLocation(lprog, 'uColor');
  }

  const sel = document.getElementById('mb-select');
  const search = document.getElementById('mb-search');
  const listBox = document.getElementById('mb-draft-list');
  const info = document.getElementById('mb-info');
  const titleEl = document.getElementById('mb-cur-title');
  const edgeChk = document.getElementById('mb-edges');
  const litChk = document.getElementById('mb-lit');
  const rotChk = document.getElementById('mb-rotate');
  const gridChk = document.getElementById('mb-grid');
  const bgInput = document.getElementById('mb-bg');

  let curIdx = 0, yaw = Math.PI + 0.65, pitch = 0.48, dist = 40;
  let target = [0, 5, 0], drag = null;
  const defaultBg = '#f2f4f8';

  function hexToRgb(h) {
    const v = parseInt(h.slice(1), 16);
    return [(v>>16)&255, (v>>8)&255, v&255].map(x => x/255);
  }

  function resizeCanvas() {
    if (!gl) return;
    const dpr = window.devicePixelRatio || 1;
    const w = Math.floor(canvas.clientWidth * dpr), h = Math.floor(canvas.clientHeight * dpr);
    if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
  }

  function draw() {
    if (!gl || !cur) return;
    resizeCanvas();
    gl.viewport(0, 0, canvas.width, canvas.height);
    const bg = hexToRgb(bgInput.value || defaultBg);
    gl.clearColor(bg[0], bg[1], bg[2], 1.0);
    gl.enable(gl.DEPTH_TEST);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);

    const aspect = canvas.width / Math.max(1, canvas.height);
    const proj = mat4Perspective(38 * Math.PI/180, aspect, 0.1, Math.max(1000, dist*20));
    const cp = Math.cos(pitch), sp = Math.sin(pitch);
    const eye = [target[0] + dist*cp*Math.sin(yaw), target[1] + dist*sp, target[2] + dist*cp*Math.cos(yaw)];
    const view = mat4LookAt(eye, target, [0,1,0]);
    const vp = mat4Mul(proj, view);

    gl.useProgram(prog);
    gl.uniformMatrix4fv(loc.uVP, false, vp);
    gl.uniform1f(loc.uEdge, edgeChk.checked ? 0.035 : 0.0);
    gl.uniform1f(loc.uLit, litChk.checked ? 1.0 : 0.0);
    gl.bindBuffer(gl.ARRAY_BUFFER, vbo);
    const stride = 11*4;
    gl.enableVertexAttribArray(loc.aPos); gl.vertexAttribPointer(loc.aPos, 3, gl.FLOAT, false, stride, 0);
    gl.enableVertexAttribArray(loc.aNorm); gl.vertexAttribPointer(loc.aNorm, 3, gl.FLOAT, false, stride, 12);
    gl.enableVertexAttribArray(loc.aColor); gl.vertexAttribPointer(loc.aColor, 3, gl.FLOAT, false, stride, 24);
    gl.enableVertexAttribArray(loc.aUV); gl.vertexAttribPointer(loc.aUV, 2, gl.FLOAT, false, stride, 36);
    gl.drawArrays(gl.TRIANGLES, 0, cur.vertexCount);

    if (gridChk.checked) {
      gl.useProgram(lprog);
      gl.uniformMatrix4fv(lloc.uVP, false, vp);
      gl.bindBuffer(gl.ARRAY_BUFFER, lbo);
      gl.enableVertexAttribArray(lloc.aPos); gl.vertexAttribPointer(lloc.aPos, 3, gl.FLOAT, false, 0, 0);
      gl.uniform3f(lloc.uColor, 0.80, 0.82, 0.86);
      const gridVerts = buildGridLines(cur.span[0], cur.span[2], cur.span[2]);
      gl.bufferData(gl.ARRAY_BUFFER, gridVerts, gl.DYNAMIC_DRAW);
      gl.drawArrays(gl.LINES, 0, gridVerts.length/3);
      // axis cross at origin on floor: X red, Z blue, Y green stub
      const ax = new Float32Array([-6,0.02,0, 6,0.02,0]);
      gl.uniform3f(lloc.uColor, 0.85, 0.35, 0.30);
      gl.bufferData(gl.ARRAY_BUFFER, ax, gl.DYNAMIC_DRAW); gl.drawArrays(gl.LINES, 0, 2);
      const az = new Float32Array([0,0.02,-6, 0,0.02,6]);
      gl.uniform3f(lloc.uColor, 0.30, 0.50, 0.85);
      gl.bufferData(gl.ARRAY_BUFFER, az, gl.DYNAMIC_DRAW); gl.drawArrays(gl.LINES, 0, 2);
    }
  }

  function resetView() {
    yaw = Math.PI + 0.65; pitch = 0.48;
    const maxSpan = cur ? Math.max(cur.span[0], cur.span[1], cur.span[2], 6) : 20;
    target = [0, cur ? cur.span[1]*0.5 : 5, 0];
    dist = maxSpan * 2.1;
  }

  function renderList(filter) {
    const q = (filter || '').toLowerCase();
    listBox.innerHTML = '';
    MB_DATA.forEach((d, i) => {
      if (q && !(d.name.toLowerCase().includes(q) || String(i+1).includes(q))) return;
      const div = document.createElement('div');
      div.className = 'draft-item' + (i === curIdx ? ' active' : '');
      div.textContent = (i+1) + '. ' + d.name + ' (' + (d.p.length/3) + ')';
      div.title = d.name;
      div.onclick = () => selectDraft(i);
      listBox.appendChild(div);
    });
    if (sel) sel.value = String(curIdx);
  }

  function selectDraft(i) {
    if (!MB_DATA.length) return;
    curIdx = ((i % MB_DATA.length) + MB_DATA.length) % MB_DATA.length;
    const d = MB_DATA[curIdx];
    cur = buildDraftMesh(d);
    if (gl) {
      gl.bindBuffer(gl.ARRAY_BUFFER, vbo);
      gl.bufferData(gl.ARRAY_BUFFER, cur.data, gl.STATIC_DRAW);
    }
    resetView();
    if (titleEl) titleEl.textContent = d.name;
    if (info) info.textContent = `${cur.blockCount} blocks · ${cur.colorCount} colors · size ${cur.span[0]}×${cur.span[1]}×${cur.span[2]} (AJ: X, Y-up, Z)` + (d.in_save_list ? '' : ' · (unlisted draft)');
    const opts = document.querySelectorAll('[data-mb-dl]');
    opts.forEach(a => {
      const k = a.getAttribute('data-mb-dl');
      if (d.links && d.links[k]) { a.href = d.links[k]; a.style.display = 'inline-block'; }
      else a.style.display = 'none';
    });
    if (fallbackImg && d.links && d.links.preview) fallbackImg.src = d.links.preview;
    renderList(search ? search.value : '');
    draw();
  }

  if (sel) {
    MB_DATA.forEach((d, i) => {
      const o = document.createElement('option'); o.value = String(i); o.textContent = (i+1) + '. ' + d.name;
      sel.appendChild(o);
    });
    sel.onchange = () => selectDraft(parseInt(sel.value, 10) || 0);
  }
  if (search) search.oninput = () => renderList(search.value);
  document.getElementById('mb-prev').onclick = () => selectDraft(curIdx - 1);
  document.getElementById('mb-next').onclick = () => selectDraft(curIdx + 1);
  document.getElementById('mb-reset').onclick = () => { resetView(); draw(); };
  document.getElementById('mb-snap').onclick = () => {
    draw();
    const a = document.createElement('a');
    a.download = 'masterblocks_' + (curIdx+1) + '.png';
    a.href = canvas.toDataURL('image/png');
    a.click();
  };
  [edgeChk, litChk, gridChk, bgInput].forEach(el => el && (el.onchange = draw));
  if (bgInput) bgInput.oninput = draw;

  canvas.oncontextmenu = (e) => e.preventDefault();
  canvas.addEventListener('pointerdown', (e) => {
    canvas.setPointerCapture(e.pointerId);
    drag = {x: e.clientX, y: e.clientY, btn: e.button, shift: e.shiftKey};
  });
  canvas.addEventListener('pointermove', (e) => {
    if (!drag) return;
    const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
    drag.x = e.clientX; drag.y = e.clientY;
    if (drag.btn === 0 && !drag.shift) {
      yaw -= dx * 0.008; pitch = Math.max(-1.5, Math.min(1.5, pitch + dy * 0.008));
    } else {
      const k = dist * 0.0015;
      const rx = Math.cos(yaw), rz = -Math.sin(yaw);
      target[0] -= dx*rx*k; target[2] -= dx*rz*k; target[1] += dy*k;
    }
    draw();
  });
  canvas.addEventListener('pointerup', () => { drag = null; });
  canvas.addEventListener('wheel', (e) => {
    e.preventDefault();
    dist = Math.max(3, Math.min(600, dist * Math.exp(e.deltaY * 0.001)));
    draw();
  }, {passive: false});
  canvas.addEventListener('dblclick', () => { resetView(); draw(); });
  window.addEventListener('keydown', (e) => {
    if (e.target && (e.target.tagName === 'INPUT' || e.target.tagName === 'SELECT')) return;
    if (e.key === 'ArrowRight') selectDraft(curIdx + 1);
    else if (e.key === 'ArrowLeft') selectDraft(curIdx - 1);
  });
  window.addEventListener('resize', draw);

  function loop() {
    if (rotChk && rotChk.checked) { yaw += 0.006; draw(); }
    requestAnimationFrame(loop);
  }

  const params = new URLSearchParams(window.location.search);
  const dparam = params.get('d');
  const initial = dparam !== null ? (parseInt(dparam, 10) || 0) : 0;
  selectDraft(Math.max(0, initial));
  requestAnimationFrame(loop);
})();
'''
    script = js.replace("__MB_DATA__", data_json)
    css = r'''
* { box-sizing: border-box; }
body { margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Arial, sans-serif; background: #f4f6fa; color: #1f2329; height: 100vh; overflow: hidden; display: flex; flex-direction: column; }
header { padding: 10px 18px; background: #fff; border-bottom: 1px solid #dfe3ec; display: flex; align-items: baseline; gap: 16px; flex-wrap: wrap; }
header h1 { font-size: 19px; margin: 0; }
header a { color: #1565c0; text-decoration: none; font-size: 13px; }
header p { margin: 0; font-size: 12px; color: #556; }
.layout { flex: 1; display: flex; min-height: 0; }
aside { width: 265px; background: #fff; border-right: 1px solid #dfe3ec; display: flex; flex-direction: column; min-height: 0; }
aside .bar { padding: 8px; border-bottom: 1px solid #eee; }
aside select, aside input { width: 100%; padding: 6px 8px; font-size: 13px; margin-bottom: 6px; }
#mb-draft-list { flex: 1; overflow-y: auto; }
.draft-item { padding: 7px 10px; font-size: 12.5px; cursor: pointer; border-bottom: 1px solid #f0f1f5; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.draft-item:hover { background: #eef4ff; }
.draft-item.active { background: #dbe8ff; font-weight: 600; }
main { flex: 1; display: flex; flex-direction: column; min-width: 0; min-height: 0; }
#toolbar { padding: 7px 12px; background: #fff; border-bottom: 1px solid #e3e6ee; display: flex; gap: 12px; align-items: center; flex-wrap: wrap; font-size: 12.5px; }
#toolbar label { user-select: none; cursor: pointer; display: inline-flex; align-items: center; gap: 4px; }
button { padding: 5px 10px; border: 1px solid #c8cfde; background: #fff; border-radius: 5px; cursor: pointer; font-size: 12.5px; }
button:hover { background: #eef4ff; }
#stage { flex: 1; position: relative; min-height: 0; }
#mb-canvas { width: 100%; height: 100%; display: block; touch-action: none; cursor: grab; }
#mb-canvas:active { cursor: grabbing; }
#mb-info { position: absolute; left: 12px; bottom: 10px; background: rgba(255,255,255,.85); padding: 5px 10px; border-radius: 6px; font-size: 12px; color: #333; pointer-events: none; }
#mb-fallback { display: none; position: absolute; inset: 0; text-align: center; padding: 20px; background: #f7f8fb; overflow: auto; }
#mb-fallback img { max-width: 100%; max-height: 70%; }
#linksbar { padding: 7px 12px; background: #fff; border-top: 1px solid #e3e6ee; font-size: 12.5px; display: flex; gap: 12px; align-items: center; flex-wrap: wrap; }
#linksbar a { color: #1565c0; text-decoration: none; }
.hint { color: #667; font-size: 11.5px; }
@media (max-width: 820px) { aside { width: 180px; } }
'''
    return f'''<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>MasterBlocks 3D Viewer — Animal Jam Archive</title>
<style>{css}</style></head>
<body>
<header>
  <h1>MasterBlocks 3D Viewer</h1>
  <a href="{back_href}">← Back to full archive gallery</a>
  <p>Self-contained offline WebGL viewer — drag to orbit, Shift+drag/right-drag to pan, scroll to zoom, ←/→ keys or buttons to switch drafts.</p>
</header>
<div class="layout">
  <aside>
    <div class="bar">
      <select id="mb-select" title="Select a MasterBlocks draft"></select>
      <input id="mb-search" type="search" placeholder="Filter drafts (name or number)…">
    </div>
    <div id="mb-draft-list"></div>
  </aside>
  <main>
    <div id="toolbar">
      <button id="mb-prev" type="button">← Prev</button>
      <button id="mb-next" type="button">Next →</button>
      <button id="mb-reset" type="button">Reset view</button>
      <strong id="mb-cur-title"></strong>
      <label><input id="mb-edges" type="checkbox" checked> Block edges</label>
      <label><input id="mb-lit" type="checkbox" checked> Shading</label>
      <label><input id="mb-grid" type="checkbox" checked> Ground grid</label>
      <label><input id="mb-rotate" type="checkbox"> Auto-rotate</label>
      <label>Background <input id="mb-bg" type="color" value="#f2f4f8"></label>
      <button id="mb-snap" type="button">Save screenshot PNG</button>
    </div>
    <div id="stage">
      <canvas id="mb-canvas"></canvas>
      <div id="mb-fallback"><p>WebGL is unavailable in this browser — showing static isometric preview. Download the .glb or .obj model to view in Blender or another 3D viewer.</p><img id="mb-fallback-img" alt="isometric preview"></div>
      <div id="mb-info"></div>
    </div>
    <div id="linksbar">
      <span>Download this model:</span>
      <a data-mb-dl="glb" href="#">glTF binary (.glb) — Blender</a>
      <a data-mb-dl="obj" href="#">Wavefront (.obj + .mtl)</a>
      <a data-mb-dl="usdz" href="#">USDZ (.usdz) — Quick Look / USD</a>
      <a data-mb-dl="stl" href="#">STL (.stl) — 3D print</a>
      <a data-mb-dl="3mf" href="#">3MF (.3mf) — colored print</a>
      <a data-mb-dl="csv" href="#">Blocks CSV (D3)</a>
      <a data-mb-dl="svg" href="#">3-view SVG</a>
      <span class="hint">No network, libraries, or Animal Jam install required.</span>
    </div>
  </main>
</div>
<script>{script}</script>
</body></html>
'''


# ---- Watermark support -------------------------------------------------

# 5x7 pixel font (bit 4 = leftmost column); covers "pecangoose.art".
_WM_FONT = {
    "p": (0x00, 0x00, 0x1E, 0x11, 0x11, 0x1E, 0x10),
    "e": (0x00, 0x00, 0x0E, 0x11, 0x1F, 0x10, 0x0E),
    "c": (0x00, 0x00, 0x0E, 0x11, 0x10, 0x11, 0x0E),
    "a": (0x00, 0x00, 0x0E, 0x01, 0x0F, 0x11, 0x0F),
    "n": (0x00, 0x00, 0x16, 0x19, 0x11, 0x11, 0x11),
    "g": (0x00, 0x0E, 0x11, 0x11, 0x0F, 0x01, 0x0E),
    "o": (0x00, 0x00, 0x0E, 0x11, 0x11, 0x11, 0x0E),
    "s": (0x00, 0x00, 0x0F, 0x10, 0x0E, 0x01, 0x1E),
    "r": (0x00, 0x00, 0x16, 0x19, 0x10, 0x10, 0x10),
    "t": (0x00, 0x04, 0x1F, 0x04, 0x04, 0x05, 0x02),
    ".": (0x00, 0x00, 0x00, 0x00, 0x00, 0x0C, 0x0C),
}


def _scale_rgba(rgba, w, h, nw, nh):
    """Nearest-neighbor resize of a raw RGBA buffer (bytes-like)."""
    out = bytearray(nw * nh * 4)
    for y in range(nh):
        sy = min(h - 1, y * h // nh)
        srow = sy * w * 4
        drow = y * nw * 4
        for x in range(nw):
            sx = min(w - 1, x * w // nw)
            out[drow + x * 4:drow + x * 4 + 4] = rgba[srow + sx * 4:srow + sx * 4 + 4]
    return out


def _blend_rgba(dst, dw, dh, src, sw, sh, ox, oy, opacity):
    """Alpha-blend src over dst (both raw RGBA buffers), scaled by opacity 0..1."""
    if opacity <= 0:
        return
    for y in range(sh):
        dy = oy + y
        if dy < 0 or dy >= dh:
            continue
        srow = y * sw * 4
        drow = dy * dw * 4
        for x in range(sw):
            dx = ox + x
            if dx < 0 or dx >= dw:
                continue
            si = srow + x * 4
            di = drow + dx * 4
            a = int(src[si + 3] * opacity)
            if not a:
                continue
            inv = 255 - a
            dst[di] = (src[si] * a + dst[di] * inv + 127) // 255
            dst[di + 1] = (src[si + 1] * a + dst[di + 1] * inv + 127) // 255
            dst[di + 2] = (src[si + 2] * a + dst[di + 2] * inv + 127) // 255
            dst[di + 3] = min(255, a + (dst[di + 3] * inv + 127) // 255)


def _render_wm_text(text, scale, opacity):
    """Render text with the built-in 5x7 font into a transparent RGBA buffer.

    White fill with a dark outline for legibility on any background.
    Returns (width, height, rgba_bytearray).
    """
    w = (len(text) * 6 - 1) * scale
    h = 7 * scale
    buf = bytearray(w * h * 4)
    a = int(255 * opacity)
    o = max(1, scale // 4)

    def fill_rect(px, py, size, rgba):
        for yy in range(max(0, py), min(h, py + size)):
            row = yy * w * 4
            for xx in range(max(0, px), min(w, px + size)):
                i = row + xx * 4
                buf[i:i + 4] = bytes(rgba)

    x = 0
    for ch in text:
        glyph = _WM_FONT.get(ch, (0,) * 7)
        for r, bits in enumerate(glyph):
            for c in range(5):
                if bits & (0x10 >> c):
                    px, py = x + c * scale, r * scale
                    fill_rect(px - o, py - o, scale + 2 * o, (26, 26, 30, a))
                    fill_rect(px, py, scale, (255, 255, 255, a))
        x += 6 * scale
    return w, h, buf


def _write_watermark_assets(out_dir, watermark, block_web_access=False):
    """Store the watermark assets and a descriptor inside an export.

    Copies the exact image/logo bytes used (under their original file names)
    plus watermark.json (text, opacity, source paths, sha256, timestamp), so a
    later change to the watermark files on disk can't retroactively alter what
    was applied to this export. With block_web_access, also writes an Apache
    .htaccess denying HTTP access to the directory (site-export only).
    """
    wm_dir = os.path.join(out_dir, "watermark")
    os.makedirs(wm_dir, exist_ok=True)
    img_name = os.path.basename(watermark.get("image_path") or "watermark.png")
    logo_name = os.path.basename(watermark.get("logo_path") or "logo.png")
    with open(os.path.join(wm_dir, img_name), "wb") as f:
        f.write(watermark["image"])
    with open(os.path.join(wm_dir, logo_name), "wb") as f:
        f.write(watermark["logo"])
    descriptor = {
        "format": "aj-watermark/1",
        "text": watermark.get("text", "pecangoose.art"),
        "opacity": watermark.get("opacity", 0.5),
        "applied_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "files": {
            "image": {
                "file": img_name,
                "source_path": watermark.get("image_path"),
                "sha256": hashlib.sha256(watermark["image"]).hexdigest(),
            },
            "logo": {
                "file": logo_name,
                "source_path": watermark.get("logo_path"),
                "sha256": hashlib.sha256(watermark["logo"]).hexdigest(),
            },
        },
    }
    with open(os.path.join(wm_dir, "watermark.json"), "w", encoding="utf-8") as f:
        json.dump(descriptor, f, indent=2, ensure_ascii=False)
    if block_web_access:
        with open(os.path.join(wm_dir, ".htaccess"), "w", encoding="utf-8") as f:
            f.write("# Deny all direct web access to the watermark assets.\n"
                    "<IfModule mod_authz_core.c>\n"
                    "  Require all denied\n"
                    "</IfModule>\n"
                    "<IfModule !mod_authz_core.c>\n"
                    "  Order allow,deny\n"
                    "  Deny from all\n"
                    "</IfModule>\n")
    return f"watermark/{img_name}", f"watermark/{logo_name}"


def apply_watermark(png_bytes, wm_png_bytes, logo_png_bytes, text="pecangoose.art", opacity=0.5):
    """Overlay the watermark block on a PNG image, centered.

    Block layout: the wm image (e.g. watermark.png) on top, and below it the
    logo on the left of the site-name text. Everything is composited at the
    given opacity (0..1), multiplying each layer's own alpha.
    """
    W, H, base0 = read_png_rgba(png_bytes)
    base = bytearray(base0)
    wm_w, wm_h, wm = read_png_rgba(wm_png_bytes)
    lg_w, lg_h, logo = read_png_rgba(logo_png_bytes)

    # Top image: at most half the canvas width and 45% of its height.
    s = min(W * 0.5 / wm_w, H * 0.45 / wm_h)
    wm_nw = max(1, int(wm_w * s))
    wm_nh = max(1, int(wm_h * s))
    wm_small = _scale_rgba(wm, wm_w, wm_h, wm_nw, wm_nh)

    # Site-name row: text ~75% of the top image width; logo height = text height.
    # Shrink the text if logo + gap + text would exceed the top image width.
    units = len(text) * 6 - 1
    tscale = max(1, int(wm_nw * 0.75 / units))
    lg_ratio = lg_w / lg_h
    row_w = 0
    for _ in range(4):
        t_w, t_h, t_buf = _render_wm_text(text, tscale, opacity)
        lg_nh = t_h
        lg_nw = max(1, int(lg_nh * lg_ratio))
        row_w = lg_nw + tscale * 2 + t_w
        if row_w <= wm_nw or tscale == 1:
            break
        tscale = max(1, int(tscale * wm_nw / row_w))
    logo_small = _scale_rgba(logo, lg_w, lg_h, lg_nw, lg_nh)

    gap = tscale * 2
    row_h = max(t_h, lg_nh)
    block_w = max(wm_nw, row_w)
    block_h = wm_nh + gap + row_h

    bx = (W - block_w) // 2
    by = (H - block_h) // 2
    _blend_rgba(base, W, H, wm_small, wm_nw, wm_nh, bx + (block_w - wm_nw) // 2, by, opacity)
    row_x = bx + (block_w - row_w) // 2
    row_y = by + wm_nh + gap
    _blend_rgba(base, W, H, logo_small, lg_nw, lg_nh, row_x, row_y + (row_h - lg_nh) // 2, opacity)
    _blend_rgba(base, W, H, t_buf, t_w, t_h, row_x + lg_nw + gap, row_y + (row_h - t_h) // 2, opacity)
    return write_png_rgba(W, H, bytes(base))


def _safe_filename(s):
    cleaned = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "-", str(s)).strip().rstrip(".")
    return cleaned[:120] or "draft"


def write_human_export(out_dir, manifest, paintings, masterblocks, tracks=None, include_audio=True, mb_formats=None,
                       watermark=None):
    """watermark: None or dict with keys image/logo (PNG bytes), text, opacity."""
    tracks = tracks if tracks is not None else []
    os.makedirs(out_dir, exist_ok=True)
    paintings_root = os.path.join(out_dir, "paintings")
    layers_root = os.path.join(paintings_root, "layers")
    thumbs_root = os.path.join(paintings_root, "thumbnails")
    mb_root = os.path.join(out_dir, "masterblocks")
    tr_root = os.path.join(out_dir, "tracks")
    for d in (paintings_root, layers_root, thumbs_root, mb_root, tr_root):
        os.makedirs(d, exist_ok=True)
    mb_fmt_set = set(DEFAULT_MB_FORMAT_CHOICES if mb_formats is None else mb_formats)
    unknown_mb = mb_fmt_set - set(DEFAULT_MB_FORMAT_CHOICES)
    if unknown_mb:
        raise ValueError(f"unknown MasterBlocks format(s): {sorted(unknown_mb)}")
    mb_3d_root = os.path.join(mb_root, "3d")
    mb_d3_root = os.path.join(mb_root, "d3")
    if mb_fmt_set & {"glb", "obj", "stl", "3mf", "usdz"}:
        os.makedirs(mb_3d_root, exist_ok=True)
    if mb_fmt_set & {"d3", "svg"}:
        os.makedirs(mb_d3_root, exist_ok=True)

    rel_paintings = []
    for p in sorted(paintings, key=lambda x: int(x["slot"])):
        slot = int(p["slot"])
        flat_name = f"slot-{slot:02d}.png"
        with zipfile.ZipFile(io.BytesIO(p["data"])) as z:
            bottom_to_top = sorted(z.namelist(), reverse=True)
            flat_png = composite_layers([z.read(n) for n in bottom_to_top])
            if watermark:
                flat_png = apply_watermark(
                    flat_png, watermark["image"], watermark["logo"],
                    watermark.get("text", "pecangoose.art"), watermark.get("opacity", 0.5))
            ldir_rel = f"paintings/layers/slot-{slot:02d}"
            ldir_abs = os.path.join(out_dir, ldir_rel)
            os.makedirs(ldir_abs, exist_ok=True)
            layer_files = []
            for n in sorted(z.namelist()):
                lname = n if n.endswith(".png") else f"{n}.png"
                with open(os.path.join(ldir_abs, lname), "wb") as lf:
                    lf.write(z.read(n))
                layer_files.append(f"{ldir_rel}/{lname}")
        with open(os.path.join(paintings_root, flat_name), "wb") as f:
            f.write(flat_png)

        thumb_rel = None
        if p.get("thumb_data") is not None:
            tname = f"thumb-{slot:02d}.png"
            with open(os.path.join(thumbs_root, tname), "wb") as tf:
                tf.write(p["thumb_data"])
            thumb_rel = f"paintings/thumbnails/{tname}"

        rel_paintings.append({
            "slot": slot,
            "original_filename": p["filename"],
            "md5": p["md5"],
            "layers_count": p["layers"],
            "flattened_png": f"paintings/{flat_name}",
            "thumbnail_png": thumb_rel,
            "original_layer_pngs_top_to_bottom": layer_files,
        })

    rel_mb = []
    viewer_items = []
    for idx, mb in enumerate(masterblocks):
        obj = json.loads(mb["json_bytes"].decode("utf-8"))
        safe = _safe_filename(mb["name"])
        base_name = f"{idx:03d}_{safe}"
        json_rel = f"masterblocks/{base_name}.json"
        png_rel = f"masterblocks/{base_name}.png"
        pretty = json.dumps(obj, indent=2, ensure_ascii=False) + "\n"
        with open(os.path.join(out_dir, json_rel), "w", encoding="utf-8") as jf:
            jf.write(pretty)
        preview = render_masterblocks_preview(obj)
        if watermark:
            preview = apply_watermark(
                preview, watermark["image"], watermark["logo"],
                watermark.get("text", "pecangoose.art"), watermark.get("opacity", 0.5))
        with open(os.path.join(out_dir, png_rel), "wb") as pf:
            pf.write(preview)

        need_mesh = bool(mb_fmt_set & {"glb", "obj", "stl", "3mf", "usdz"})
        mesh = masterblocks_mesh(obj) if need_mesh else None
        glb_rel = obj_rel = stl_rel = tmf_rel = usdz_rel = csv_rel = webjson_rel = svg_rel = None
        vlinks = {"preview": f"{base_name}.png"}

        if "glb" in mb_fmt_set:
            rel = f"masterblocks/3d/{base_name}.glb"
            with open(os.path.join(out_dir, rel), "wb") as f:
                f.write(render_mb_glb(obj, mesh))
            glb_rel = rel
            vlinks["glb"] = f"3d/{base_name}.glb"
        if "obj" in mb_fmt_set:
            obj_text, mtl_text = render_mb_obj(obj, base_name, mesh)
            obj_rel = f"masterblocks/3d/{base_name}.obj"
            mtl_rel = f"masterblocks/3d/{base_name}.mtl"
            with open(os.path.join(out_dir, obj_rel), "w", encoding="utf-8") as f:
                f.write(obj_text)
            with open(os.path.join(out_dir, mtl_rel), "w", encoding="utf-8") as f:
                f.write(mtl_text)
            vlinks["obj"] = f"3d/{base_name}.obj"
        if "stl" in mb_fmt_set:
            stl_rel = f"masterblocks/3d/{base_name}.stl"
            with open(os.path.join(out_dir, stl_rel), "wb") as f:
                f.write(render_mb_stl(obj, mesh))
            vlinks["stl"] = f"3d/{base_name}.stl"
        if "3mf" in mb_fmt_set:
            tmf_rel = f"masterblocks/3d/{base_name}.3mf"
            with open(os.path.join(out_dir, tmf_rel), "wb") as f:
                f.write(render_mb_3mf(obj, mesh))
            vlinks["3mf"] = f"3d/{base_name}.3mf"
        if "usdz" in mb_fmt_set:
            usdz_rel = f"masterblocks/3d/{base_name}.usdz"
            with open(os.path.join(out_dir, usdz_rel), "wb") as f:
                f.write(render_mb_usdz(obj, mesh))
            vlinks["usdz"] = f"3d/{base_name}.usdz"
        if "d3" in mb_fmt_set:
            csv_rel = f"masterblocks/d3/{base_name}.csv"
            webjson_rel = f"masterblocks/d3/{base_name}.json"
            with open(os.path.join(out_dir, csv_rel), "w", encoding="utf-8", newline="") as f:
                f.write(render_mb_csv(obj))
            with open(os.path.join(out_dir, webjson_rel), "w", encoding="utf-8") as f:
                json.dump(render_mb_web_json(obj, mesh), f, indent=2, ensure_ascii=False)
                f.write("\n")
            vlinks["csv"] = f"d3/{base_name}.csv"
        if "svg" in mb_fmt_set:
            svg_rel = f"masterblocks/d3/{base_name}_views.svg"
            with open(os.path.join(out_dir, svg_rel), "w", encoding="utf-8") as f:
                f.write(render_mb_three_view_svg(obj))
            vlinks["svg"] = f"d3/{base_name}_views.svg"

        viewer_rel = f"masterblocks/viewer.html?d={idx}" if "html" in mb_fmt_set else None
        rel_mb.append({
            "name": mb["name"],
            "in_game_save_list": bool(mb.get("in_save_list")),
            "block_count": mb.get("block_count", len(obj.get("positions", []))),
            "json_file": json_rel,
            "preview_png": png_rel,
            "glb_file": glb_rel,
            "obj_file": obj_rel,
            "stl_file": stl_rel,
            "threemf_file": tmf_rel,
            "usdz_file": usdz_rel,
            "d3_csv": csv_rel,
            "d3_json": webjson_rel,
            "three_view_svg": svg_rel,
            "viewer_url": viewer_rel,
        })
        viewer_items.append({
            "name": mb["name"],
            "in_save_list": bool(mb.get("in_save_list")),
            "p": [int(p[k]) for p in obj.get("positions", []) for k in ("x", "y", "z")],
            "c": [int(c[k]) for c in obj.get("colors", []) for k in ("r", "g", "b")],
            "links": vlinks,
        })

    viewer_html_rel = None
    if "html" in mb_fmt_set and viewer_items:
        viewer_html_rel = "masterblocks/viewer.html"
        viewer_path = os.path.join(out_dir, viewer_html_rel)
        with open(viewer_path, "w", encoding="utf-8") as vf:
            vf.write(render_mb_viewer_html(viewer_items, back_link="../index.html"))

    rel_tracks = []
    for idx, t in enumerate(tracks):
        obj = t["json_obj"]
        name = t["name"]
        safe = _safe_filename(name)
        base_name = f"{idx:03d}_{safe}"
        json_rel = f"tracks/{base_name}.json"
        mid_rel = f"tracks/{base_name}.mid"
        wav_rel = f"tracks/{base_name}.wav" if include_audio else None
        png_rel = f"tracks/{base_name}.png"

        hobj = track_to_human_json(name, bool(t.get("in_save_list", True)), obj)
        with open(os.path.join(out_dir, json_rel), "w", encoding="utf-8") as jf:
            jf.write(json.dumps(hobj, indent=2, ensure_ascii=False) + "\n")
        with open(os.path.join(out_dir, mid_rel), "wb") as mf:
            mf.write(write_track_midi(obj))
        with open(os.path.join(out_dir, png_rel), "wb") as pf:
            pf.write(render_track_pianoroll(obj))
        if include_audio:
            with open(os.path.join(out_dir, wav_rel), "wb") as wf:
                wf.write(render_track_wav(obj))

        rel_tracks.append({
            "name": name,
            "display_title": hobj["display_title"],
            "instrument_names": hobj["instruments_used"],
            "in_game_save_list": bool(t.get("in_save_list", True)),
            "bpm": obj["bpm"],
            "duration_seconds": hobj["duration_seconds"],
            "song_length_steps": hobj["song_length_steps"],
            "layer_count": hobj["layer_count"],
            "total_notes": hobj["total_notes"],
            "layers": [{"layer_index": l["layer_index"], "patch_def_id": l["patch_def_id"], "instrument_name": l["instrument_name"], "instrument_engine": l["instrument_engine"], "note_count": l["note_count"]} for l in hobj["layers"]],
            "json_file": json_rel,
            "midi_file": mid_rel,
            "wav_file": wav_rel,
            "piano_roll_png": png_rel,
        })

    catalog = {
        "format": "aj-art-exim-human-readable/1",
        "created_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "source_id": str(manifest["source_id"]),
        "notes": [
            "Paintings: flattened full-resolution PNGs in paintings/, game thumbnails in paintings/thumbnails/, and original lossless layer PNGs in paintings/layers/.",
            "Layer PNGs are listed top-to-bottom (Layer001.png is the topmost layer). Stack them from bottom to top for full compositing.",
            "MasterBlocks: each JSON has 'positions' (integer grid x,y,z cell coordinates) and 'colors' (parallel RGBA colors r,g,b,a 0-255) plus 'rotation' and 'flags'. The .png next to it is an isometric preview.",
            "MasterBlocks 3D models (masterblocks/3d/): .glb (glTF 2.0 binary with vertex colors, for Blender/Three.js), .obj+.mtl (universal text with per-color materials), .usdz (Apple USD/RealityKit, passes usdchecker --arkit), binary .stl (no color, for 3D printing), .3mf (colored mesh, 1 block = 1 mm for slicers). Interior shared faces between opaque blocks are culled. Coordinates are centered horizontally with base on Y=0 in right-handed Y-up space: X = x_aj + ox, Y = y_aj + oy, Z = -z_aj + oz (exact offset in web JSON).",
            "MasterBlocks 3D viewer and D3 files: masterblocks/viewer.html is a self-contained offline WebGL 3D viewer for all drafts (no CDN/network needed). masterblocks/d3/ contains per-block CSV (d3.csv) and web JSON (d3.json, format aj-masterblocks-3d/1) with exact AJ grid coordinates and hex colors, plus *_views.svg three-view orthographic charts whose <rect> elements carry data-x/data-y/data-z attributes for D3 selection.",
            "Tracks (Music Sequencer): each .json has BPM, song_length_steps (sixteenth-note steps; seconds = steps / BPM * 0.25 * 60), display_title (resolved from name_def_ids via AJ's 3 title-barrel word lists), instrument_name / instrument_prefab / instrument_engine / unlock metadata per layer, per-layer notes (midi_note, note_name, gain, start_step, duration_steps, and seconds equivalents), and raw_csv (the exact uncompressed AJ track string).",
            "Instrument resolution: track layer patch_def_id is a BundleIDChart DefID (prefab asset Audio/Sequencers/Seq_*), which differs from the prefab's display-name LocalizationChart DefID. Full verified mapping, unlock potion/userVar bits (account-bound userVar 70542), keyzones, and auto-title words are in instruments.json and the Instruments Reference section of index.html.",
            "Track .mid files are standard multi-track MIDI files playable in any DAW/media player (tempo from BPM, 96 PPQ = 24 ticks per game step, velocity = clamp(round(gain*110),1,127)). Each melodic layer uses a General MIDI program matched to its instrument on a non-percussion channel. Drum Kit layers are written to GM channel 10 with keyzone clips mapped to standard GM percussion notes; the original AJ pitches remain unchanged in the JSON notes (midi_note) and raw_csv and are used verbatim on re-import.",
            "Track .wav files are instrument-informed synthesized previews (matched oscillator timbres for melodic/synth patches and percussive one-shots for Drum Kit) — they are NOT Animal Jam's exact AudioHelm instrument sounds or samples. The .png files are piano-roll charts. Re-import into Play Wild uses the machine-compatible export bundle (import reads the bundle JSON for exact re-creation).",
            "No Animal Jam installation or proprietary tools are required to view, play, or read these files.",
        ],
        "instrument_catalog_file": "instruments.json",
        "masterblocks_viewer_html": viewer_html_rel,
        "paintings": rel_paintings,
        "masterblocks": rel_mb,
        "tracks": rel_tracks,
    }
    write_instrument_catalog_file(os.path.join(out_dir, "instruments.json"))
    with open(os.path.join(out_dir, "index.json"), "w", encoding="utf-8") as f:
        json.dump(catalog, f, indent=2, ensure_ascii=False)

    def q(rel):
        return urllib.parse.quote(rel, safe="/")

    def esc(s):
        return html.escape(str(s), quote=True)

    parts = [
        "<!doctype html>",
        '<html lang="en"><head><meta charset="utf-8">',
        "<title>Animal Jam Art and Music Archive</title>",
        "<style>",
        "body{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Arial,sans-serif;margin:24px;background:#f7f8fa;color:#222}",
        "h1,h2{margin-bottom:6px}p.sub{color:#555;margin-top:0}",
        ".grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:18px}",
        ".tgrid{display:grid;grid-template-columns:repeat(auto-fill,minmax(340px,1fr));gap:18px}",
        ".card{background:#fff;border:1px solid #ddd;border-radius:8px;padding:12px;box-shadow:0 1px 3px rgba(0,0,0,.06)}",
        ".card img{width:100%;height:auto;display:block;background:#eee;border:1px solid #eee}",
        ".card audio{width:100%;margin:8px 0 4px}",
        ".meta{font-size:13px;color:#444;margin-top:8px;line-height:1.5}",
        "a{color:#1565c0;text-decoration:none}a:hover{text-decoration:underline}",
        "</style></head><body>",
        "<h1>Animal Jam Art and Music Archive</h1>",
        f'<p class="sub">Exported from local Animal Jam (Play Wild) saves on {esc(catalog["created_at"])} — '
        f'{len(rel_paintings)} paintings, {len(rel_mb)} MasterBlocks drafts, and {len(rel_tracks)} music tracks. '
        f'Open any image, audio, MIDI, or JSON file directly.</p>',
    ]
    if rel_paintings:
        parts.append("<h2>Paintings (2D)</h2><div class=\"grid\">")
    if rel_paintings:
        for p in rel_paintings:
            parts.append("<div class=\"card\">")
            parts.append(f'<a href="{q(p["flattened_png"])}"><img loading="lazy" src="{q(p["flattened_png"])}" alt="slot {p["slot"]}"></a>')
            parts.append(f'<div class="meta"><strong>Slot {p["slot"]}</strong> — {p["layers_count"]} layers<br>')
            parts.append(f'<a href="{q(p["flattened_png"])}">Full-resolution PNG</a>')
            if p.get("thumbnail_png"):
                parts.append(f' | <a href="{q(p["thumbnail_png"])}">Thumbnail</a>')
            parts.append("<br>Original layers (top to bottom): ")
            parts.append(", ".join(f'<a href="{q(lp)}">L{i+1:03d}</a>' for i, lp in enumerate(p["original_layer_pngs_top_to_bottom"])))
            parts.append("</div></div>")
        parts.append("</div>")

    if rel_mb:
        parts.append("<h2>MasterBlocks (3D)</h2>")
        if viewer_html_rel:
            parts.append(f'<p><a href="{q(viewer_html_rel)}" style="font-size:15px;font-weight:600">Open interactive 3D MasterBlocks viewer (all drafts, orbit/zoom, WebGL)</a> — '
                         'works offline; use the download links inside it or on each card for Blender (.glb/.obj), Quick Look (.usdz), or 3D printing.</p>')
        parts.append("<div class=\"grid\">")
        for i, m in enumerate(rel_mb):
            parts.append("<div class=\"card\">")
            parts.append(f'<a href="{q(m["preview_png"])}"><img loading="lazy" src="{q(m["preview_png"])}" alt="{esc(m["name"])}"></a>')
            parts.append(f'<div class="meta"><strong>{esc(m["name"])}</strong><br>')
            parts.append(f'{m["block_count"]} blocks — <a href="{q(m["json_file"])}">AJ JSON</a>')
            parts.append(f' — <a href="{q(m["preview_png"])}">Preview PNG</a>')
            extra_links = []
            if m.get("viewer_url"):
                extra_links.append(f'<a href="{q(viewer_html_rel)}?d={i}">3D Viewer</a>')
            for key, label in (("glb_file", ".glb"), ("obj_file", ".obj"), ("usdz_file", ".usdz"), ("threemf_file", ".3mf"), ("stl_file", ".stl"), ("d3_csv", "CSV"), ("three_view_svg", "3-view SVG")):
                if m.get(key):
                    extra_links.append(f'<a href="{q(m[key])}">{label}</a>')
            if extra_links:
                parts.append('<br>3D / D3: ' + " | ".join(extra_links))
            if not m["in_game_save_list"]:
                parts.append('<br><span style="color:#888">(not in original in-game save list)</span>')
            parts.append("</div></div>")
        parts.append("</div>")

    if rel_tracks:
        parts.append("<h2>Music Sequencer Tracks</h2>")
        parts.append('<p class="sub">WAV files are instrument-informed synthesized previews (not AJ\'s exact AudioHelm sounds). '
                     'Use .mid in a DAW for instrument/GM-drum playback, .json for exact note and instrument data, or re-import the machine bundle in Play Wild.</p>')
        parts.append('<div class="tgrid">')
        for t in rel_tracks:
            parts.append("<div class=\"card\">")
            parts.append(f'<a href="{q(t["piano_roll_png"])}"><img loading="lazy" src="{q(t["piano_roll_png"])}" alt="{esc(t["name"])}"></a>')
            parts.append(f'<div class="meta"><strong>{esc(t["name"])}</strong>')
            if t.get("display_title"):
                parts.append(f' — <em>{esc(t["display_title"])}</em>')
            parts.append('<br>')
            parts.append(f'{t["bpm"]} BPM, {t["duration_seconds"]:.2f}s, {t["layer_count"]} layers, {t["total_notes"]} notes<br>')
            parts.append(f'<a href="{q(t["json_file"])}">Notes (.json)</a> | <a href="{q(t["midi_file"])}">MIDI (.mid)</a>')
            if t.get("wav_file"):
                parts.append(f' | <a href="{q(t["wav_file"])}">Audio (.wav)</a>')
                parts.append(f'<audio controls preload="none" src="{q(t["wav_file"])}"></audio>')
            parts.append(f'Piano-roll: <a href="{q(t["piano_roll_png"])}">PNG</a>')
            if t.get("layers"):
                lay_desc = ", ".join(f'L{l["layer_index"]+1} {esc(l.get("instrument_name") or "Unknown")} [patch {esc(l["patch_def_id"])}, {l["note_count"]} notes]' for l in t["layers"])
                parts.append(f'<br>Layers: {lay_desc}')
            if not t["in_game_save_list"]:
                parts.append('<br><span style="color:#888">(not in original in-game save list)</span>')
            parts.append("</div></div>")
        parts.append("</div>")
    parts.append("<h2>Instruments Reference</h2>")
    parts.append('<p class="sub">Track layer <code>patch_def_id</code> is a BundleIDChart DefID. Unlock bits belong to account-level userVar 70542 (server-synced); Simple Piano is unlocked by default. Full details are in <a href="instruments.json">instruments.json</a>.</p>')
    parts.append('<table style="border-collapse:collapse;background:#fff;font-size:13px">')
    parts.append('<tr><th style="border:1px solid #ccc;padding:6px;text-align:left">Patch DefID</th><th style="border:1px solid #ccc;padding:6px;text-align:left">Instrument</th><th style="border:1px solid #ccc;padding:6px;text-align:left">Prefab Asset</th><th style="border:1px solid #ccc;padding:6px;text-align:left">Engine</th><th style="border:1px solid #ccc;padding:6px;text-align:left">Unlock (userVar 70542 bit / potion)</th></tr>')
    for pid in sorted(INSTRUMENT_CATALOG, key=lambda x: int(x) if x.isdigit() else 0):
        inst = INSTRUMENT_CATALOG[pid]
        u = inst.get("unlock")
        u_txt = "default (always unlocked)" if inst.get("default_unlocked") else (f"bit {u['uservar_bit']} / potion {u['potion_def_id']}" if u else ("test entry" if inst.get("is_test") else "unknown"))
        parts.append(f'<tr><td style="border:1px solid #ccc;padding:6px">{esc(pid)}</td><td style="border:1px solid #ccc;padding:6px">{esc(inst["name"])}</td><td style="border:1px solid #ccc;padding:6px">{esc(inst.get("prefab_asset") or "-")}</td><td style="border:1px solid #ccc;padding:6px">{esc(inst.get("engine") or "-")}</td><td style="border:1px solid #ccc;padding:6px">{esc(u_txt)}</td></tr>')
    parts.append("</table>")
    parts.append("</body></html>\n")

    with open(os.path.join(out_dir, "index.html"), "w", encoding="utf-8") as f:
        f.write("\n".join(parts))

    return {
        "out": out_dir,
        "paintings_png": len(rel_paintings),
        "masterblocks_json": len(rel_mb),
        "masterblocks_viewer_html": os.path.join(out_dir, viewer_html_rel) if viewer_html_rel else None,
        "tracks_exported": len(rel_tracks),
        "index_html": os.path.join(out_dir, "index.html"),
        "watermarked_pngs": (len(rel_paintings) + len(rel_mb)) if watermark else 0,
        "watermark_files": _write_watermark_assets(out_dir, watermark) if watermark else None,
    }


def _build_watermark_cfg(args, ap):
    if not args.watermark:
        return None
    if not 0 < args.watermark_opacity <= 1:
        ap.error("--watermark-opacity must be in (0, 1]")
    if not args.watermark_image:
        ap.error("--watermark requires --watermark-image <png path>")
    if not args.watermark_logo:
        ap.error("--watermark requires --watermark-logo <png path>")
    if not os.path.isfile(args.watermark_image):
        ap.error(f"watermark image not found: {args.watermark_image}")
    if not os.path.isfile(args.watermark_logo):
        ap.error(f"watermark logo not found: {args.watermark_logo}")
    with open(args.watermark_image, "rb") as f:
        wm_img_bytes = f.read()
    with open(args.watermark_logo, "rb") as f:
        wm_logo_bytes = f.read()
    return {
        "image": wm_img_bytes,
        "logo": wm_logo_bytes,
        "text": args.watermark_text,
        "opacity": args.watermark_opacity,
        "image_path": os.path.abspath(args.watermark_image),
        "logo_path": os.path.abspath(args.watermark_logo),
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    ep = sub.add_parser("export", help="export local drafts on macOS to a portable bundle (dir or .zip)")
    ep.add_argument("--out", required=True)
    ep.add_argument("--data-dir", default=default_data_dir())
    ep.add_argument("--plist", default=default_mac_plist(), help="macOS PlayerPrefs plist path (read-only)")
    ep.add_argument("--source-id", default=None)
    ep.add_argument("--all-drafts", action="store_true", default=True)
    ep.add_argument("--no-tracks", action="store_true", help="exclude Music Sequencer tracks from the bundle")
    ep.add_argument("--tracks-only", action="store_true", help="export only Music Sequencer tracks (skip paintings and MasterBlocks)")

    vp = sub.add_parser("verify", help="verify an export bundle's CRCs, MD5s, track payloads, and JSON")
    vp.add_argument("bundle")

    fp = sub.add_parser("flatten", help="render paintings to flattened PNG images outside the game")
    fp.add_argument("bundle")
    fp.add_argument("--out-dir", required=True)

    hp = sub.add_parser("human-export",
                        help="export everything in open, human-friendly formats (.png, .json, .mid, .wav, index.html)")
    hp.add_argument("--out", required=True, help="output directory")
    hp.add_argument("--bundle", default=None,
                    help="optional existing export bundle (.zip or folder) to convert instead of reading Mac saves")
    hp.add_argument("--data-dir", default=default_data_dir())
    hp.add_argument("--plist", default=default_mac_plist())
    hp.add_argument("--source-id", default=None)
    hp.add_argument("--no-tracks", action="store_true", help="exclude Music Sequencer tracks")
    hp.add_argument("--tracks-only", action="store_true", help="export only Music Sequencer tracks")
    hp.add_argument("--no-audio", action="store_true", help="skip synthesized .wav previews (still writes .mid, .json, .png)")
    hp.add_argument("--mb-formats", default=None,
                    help="comma-separated MasterBlocks 3D/D3 outputs (default: all of " +
                         ", ".join(DEFAULT_MB_FORMAT_CHOICES) + "; pass 'none' for original JSON+PNG only)")
    hp.add_argument("--watermark", action="store_true",
                    help="overlay the pecangoose.art watermark on flattened painting PNGs and MasterBlocks preview PNGs")
    hp.add_argument("--watermark-image", default=None,
                    help="required with --watermark: top watermark image (PNG with alpha), above the logo/text row")
    hp.add_argument("--watermark-logo", default=None,
                    help="required with --watermark: logo image (PNG with alpha) left of the site-name text")
    hp.add_argument("--watermark-text", default="pecangoose.art")
    hp.add_argument("--watermark-opacity", type=float, default=0.5,
                    help="opacity for the whole watermark block, 0..1 (default: 0.5)")

    up = sub.add_parser("export-users", help="export every macOS user's local drafts into separate per-user folders")
    up.add_argument("--out", required=True, help="output directory; one sanitized subfolder per macOS user")
    up.add_argument("--no-tracks", action="store_true", help="exclude Music Sequencer tracks from the bundles")

    sp = sub.add_parser("site-export",
                        help="export watermarked PNGs and saved-list 3D models into a pecangoose.art site clone")
    sp.add_argument("--site-repo", required=True, help="path to the site repository clone")
    sp.add_argument("--bundle", default=None, help="existing export bundle (.zip or folder); omit to read local macOS saves")
    sp.add_argument("--data-dir", default=default_data_dir())
    sp.add_argument("--plist", default=default_mac_plist())
    sp.add_argument("--source-id", default=None)
    sp.add_argument("--source-name", default=None,
                    help="public archive label (default: source_aliases[<macOS username>] from local.yaml; required)")
    sp.add_argument("--watermark", action="store_true", help="watermark the PNGs (requires --watermark-image/--watermark-logo)")
    sp.add_argument("--watermark-image", default=None,
                    help="required with --watermark: top watermark image (PNG with alpha)")
    sp.add_argument("--watermark-logo", default=None,
                    help="required with --watermark: logo image (PNG with alpha) left of the site-name text")
    sp.add_argument("--watermark-text", default="pecangoose.art")
    sp.add_argument("--watermark-opacity", type=float, default=0.5,
                    help="opacity for the whole watermark block, 0..1 (default: 0.5)")

    ip = sub.add_parser("import", help="import an export bundle into Windows Play Wild")
    ip.add_argument("bundle")
    ip.add_argument("--target-id", default=None)
    ip.add_argument("--data-dir", default=default_data_dir())
    ip.add_argument("--registry-json", default=None,
                    help="use a JSON registry file instead of winreg (for testing/non-Windows use)")
    ip.add_argument("--on-collision", choices=["rename", "overwrite", "skip"], default="rename")
    ip.add_argument("--all-drafts", action="store_true",
                    help="also import drafts not in the source save lists (MasterBlocks and Music Sequencer)")
    ip.add_argument("--no-tracks", action="store_true", help="do not import Music Sequencer tracks even if present in the bundle")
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
        manifest, paintings, masterblocks, tracks = collect_source_export(
            args.data_dir, src_strings, sid, all_drafts=args.all_drafts
        )
        if args.tracks_only:
            paintings, masterblocks = [], []
            manifest["paintings"] = []
            manifest["masterblocks"] = []
        if args.no_tracks:
            tracks = []
            manifest["tracks"] = []
        write_bundle(args.out, manifest, paintings, masterblocks, tracks)
        n_p = len(manifest["paintings"])
        n_mb_listed = sum(1 for m in manifest["masterblocks"] if m["in_save_list"])
        n_mb_extra = len(manifest["masterblocks"]) - n_mb_listed
        n_t_listed = sum(1 for t in manifest["tracks"] if t["in_save_list"])
        n_t_extra = len(manifest["tracks"]) - n_t_listed
        print(json.dumps({
            "out": args.out, "source_id": sid, "paintings": n_p,
            "masterblocks_in_save_list": n_mb_listed,
            "masterblocks_unlisted_also_exported": n_mb_extra,
            "tracks_in_save_list": n_t_listed,
            "tracks_unlisted_also_exported": n_t_extra,
        }, indent=2))

    elif args.cmd == "export-users":
        results = cmd_export_users(args.out, include_tracks=not args.no_tracks)
        print(json.dumps({"out": args.out, "users": results}, indent=2))

    elif args.cmd == "verify":
        manifest, paintings, masterblocks, tracks = read_bundle(args.bundle)
        for p in paintings:
            assert hashlib.md5(p["data"]).hexdigest() == p["md5"]
            with zipfile.ZipFile(io.BytesIO(p["data"])) as z:
                assert z.testzip() is None
        for mb in masterblocks:
            obj = json.loads(mb["json_bytes"].decode("utf-8"))
            assert isinstance(obj, dict)
        for t in tracks:
            obj = t["json_obj"]
            assert int(obj["bpm"]) > 0
            assert len(obj["layers"]) == int(obj["num_tracks"])
            for layer in obj["layers"]:
                for n in layer["notes"]:
                    assert len(n) == 4 and 0 <= int(n[0]) <= 127
            csv_text = serialize_track_csv(obj)
            reloaded = parse_track_csv(csv_text)
            assert serialize_track_csv(reloaded) == csv_text
            payload = encode_track_payload(csv_text)
            assert decode_track_payload(payload) == csv_text
        print(json.dumps({
            "ok": True,
            "paintings": len(paintings),
            "masterblocks": len(masterblocks),
            "tracks": len(tracks),
            "source_id": manifest["source_id"],
        }))

    elif args.cmd == "flatten":
        files = flatten_bundle(args.bundle, args.out_dir)
        print(f"wrote {len(files)} PNG files to {args.out_dir}")

    elif args.cmd == "human-export":
        if args.bundle:
            manifest, paintings, masterblocks, tracks = read_bundle(args.bundle)
        else:
            src_strings = read_mac_plist_strings(args.plist)
            sid = args.source_id or detect_source_id(args.data_dir, src_strings)
            manifest, paintings, masterblocks, tracks = collect_source_export(
                args.data_dir, src_strings, sid
            )
        if args.tracks_only:
            paintings, masterblocks = [], []
        if args.no_tracks:
            tracks = []
        mb_formats_arg = None
        if args.mb_formats is not None:
            raw = args.mb_formats.strip().lower()
            if raw in ("", "none"):
                mb_formats_arg = []
            else:
                mb_formats_arg = [s.strip().lower() for s in raw.split(",") if s.strip()]
                bad = set(mb_formats_arg) - set(DEFAULT_MB_FORMAT_CHOICES)
                if bad:
                    ap.error(f"unknown --mb-formats values: {sorted(bad)}; choices are {list(DEFAULT_MB_FORMAT_CHOICES)} or 'none'")
        watermark_cfg = _build_watermark_cfg(args, ap)
        summary = write_human_export(args.out, manifest, paintings, masterblocks, tracks,
                                     include_audio=not args.no_audio, mb_formats=mb_formats_arg,
                                     watermark=watermark_cfg)
        print(json.dumps(summary, indent=2))

    elif args.cmd == "site-export":
        if not os.path.isdir(args.site_repo):
            ap.error(f"site repo not found: {args.site_repo}")
        if args.bundle:
            manifest, paintings, masterblocks, tracks = read_bundle(args.bundle)
        else:
            src_strings = read_mac_plist_strings(args.plist)
            sid = args.source_id or detect_source_id(args.data_dir, src_strings)
            manifest, paintings, masterblocks, tracks = collect_source_export(args.data_dir, src_strings, sid)
        source_name = resolve_source_name(args.source_name)
        watermark = _build_watermark_cfg(args, ap)
        if watermark is None:
            ap.error("site-export requires --watermark (with --watermark-image and --watermark-logo)")
        print(json.dumps(cmd_site_export(
            args.site_repo, manifest, paintings, masterblocks, source_name, watermark, tracks=tracks,
        ), indent=2))

    elif args.cmd == "import":
        manifest, paintings, masterblocks, tracks = read_bundle(args.bundle)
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
                tracks=tracks, include_tracks=not args.no_tracks,
            )
            print(json.dumps(summary, indent=2, default=str))
        finally:
            if hasattr(prefs, "close"):
                prefs.close()


if __name__ == "__main__":
    main()
