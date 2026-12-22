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
        for suffix in ("MasterblockSaveList", "MusicSequencerSaveList"):
            if kn.endswith(suffix):
                sid = kn[:-len(suffix)]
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
        return ((x - z) * cos30, (x + z) * sin30 - y)

    blocks = []
    for i, pos in enumerate(positions):
        x, y, z = float(pos["x"]), float(pos["y"]), float(pos["z"])
        if i < len(colors):
            c = colors[i]
            rgb = (int(c.get("r", 200)), int(c.get("g", 200)), int(c.get("b", 200)))
        else:
            rgb = (200, 200, 200)
        blocks.append((x, y, z, rgb))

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

    blocks.sort(key=lambda b: (0.866 * (b[0] + 0.5) + 1.0 * (b[1] + 0.5) + 0.866 * (b[2] + 0.5)))

    for x, y, z, (r, g, b) in blocks:
        # +x side face
        pts = [p2d(x + 1, y, z), p2d(x + 1, y + 1, z), p2d(x + 1, y + 1, z + 1), p2d(x + 1, y, z + 1)]
        _fill_quad(canvas, width, height, pts, (int(r * 0.78), int(g * 0.78), int(b * 0.78)))
        # +z side face
        pts = [p2d(x, y, z + 1), p2d(x + 1, y, z + 1), p2d(x + 1, y + 1, z + 1), p2d(x, y + 1, z + 1)]
        _fill_quad(canvas, width, height, pts, (int(r * 0.60), int(g * 0.60), int(b * 0.60)))
        # top face (y + 1)
        pts = [p2d(x, y + 1, z), p2d(x + 1, y + 1, z), p2d(x + 1, y + 1, z + 1), p2d(x, y + 1, z + 1)]
        _fill_quad(canvas, width, height, pts, (r, g, b))

    return write_png_rgba(width, height, canvas)


def _safe_filename(s):
    cleaned = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "-", str(s)).strip().rstrip(".")
    return cleaned[:120] or "draft"


def write_human_export(out_dir, manifest, paintings, masterblocks, tracks=None, include_audio=True):
    tracks = tracks if tracks is not None else []
    os.makedirs(out_dir, exist_ok=True)
    paintings_root = os.path.join(out_dir, "paintings")
    layers_root = os.path.join(paintings_root, "layers")
    thumbs_root = os.path.join(paintings_root, "thumbnails")
    mb_root = os.path.join(out_dir, "masterblocks")
    tr_root = os.path.join(out_dir, "tracks")
    for d in (paintings_root, layers_root, thumbs_root, mb_root, tr_root):
        os.makedirs(d, exist_ok=True)

    rel_paintings = []
    for p in sorted(paintings, key=lambda x: int(x["slot"])):
        slot = int(p["slot"])
        flat_name = f"slot-{slot:02d}.png"
        with zipfile.ZipFile(io.BytesIO(p["data"])) as z:
            bottom_to_top = sorted(z.namelist(), reverse=True)
            flat_png = composite_layers([z.read(n) for n in bottom_to_top])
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
        with open(os.path.join(out_dir, png_rel), "wb") as pf:
            pf.write(preview)
        rel_mb.append({
            "name": mb["name"],
            "in_game_save_list": bool(mb.get("in_save_list")),
            "block_count": mb.get("block_count", len(obj.get("positions", []))),
            "json_file": json_rel,
            "preview_png": png_rel,
        })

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
            "MasterBlocks: each JSON has 'positions' (grid x,y,z coordinates) and 'colors' (parallel RGBA colors r,g,b,a 0-255) plus 'rotation' and 'flags'. The .png next to it is an approximate 3D preview.",
            "Tracks (Music Sequencer): each .json has BPM, song_length_steps (sixteenth-note steps; seconds = steps / BPM * 0.25 * 60), display_title (resolved from name_def_ids via AJ's 3 title-barrel word lists), instrument_name / instrument_prefab / instrument_engine / unlock metadata per layer, per-layer notes (midi_note, note_name, gain, start_step, duration_steps, and seconds equivalents), and raw_csv (the exact uncompressed AJ track string).",
            "Instrument resolution: track layer patch_def_id is a BundleIDChart DefID (prefab asset Audio/Sequencers/Seq_*), which differs from the prefab's display-name LocalizationChart DefID. Full verified mapping, unlock potion/userVar bits (account-bound userVar 70542), keyzones, and auto-title words are in instruments.json and the Instruments Reference section of index.html.",
            "Track .mid files are standard multi-track MIDI files playable in any DAW/media player (tempo from BPM, 96 PPQ = 24 ticks per game step, velocity = clamp(round(gain*110),1,127)). Each melodic layer uses a General MIDI program matched to its instrument on a non-percussion channel. Drum Kit layers are written to GM channel 10 with keyzone clips mapped to standard GM percussion notes; the original AJ pitches remain unchanged in the JSON notes (midi_note) and raw_csv and are used verbatim on re-import.",
            "Track .wav files are instrument-informed synthesized previews (matched oscillator timbres for melodic/synth patches and percussive one-shots for Drum Kit) — they are NOT Animal Jam's exact AudioHelm instrument sounds or samples. The .png files are piano-roll charts. Re-import into Play Wild uses the machine-compatible export bundle (import reads the bundle JSON for exact re-creation).",
            "No Animal Jam installation or proprietary tools are required to view, play, or read these files.",
        ],
        "instrument_catalog_file": "instruments.json",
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
        parts.append("<h2>MasterBlocks (3D)</h2><div class=\"grid\">")
        for m in rel_mb:
            parts.append("<div class=\"card\">")
            parts.append(f'<a href="{q(m["preview_png"])}"><img loading="lazy" src="{q(m["preview_png"])}" alt="{esc(m["name"])}"></a>')
            parts.append(f'<div class="meta"><strong>{esc(m["name"])}</strong><br>')
            parts.append(f'{m["block_count"]} blocks — <a href="{q(m["json_file"])}">Block data (.json)</a>')
            parts.append(f' — <a href="{q(m["preview_png"])}">Preview PNG</a>')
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
        "tracks_exported": len(rel_tracks),
        "index_html": os.path.join(out_dir, "index.html"),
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
        summary = write_human_export(args.out, manifest, paintings, masterblocks, tracks,
                                     include_audio=not args.no_audio)
        print(json.dumps(summary, indent=2))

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
