"""
Feature builder — constructs features for Stage 2 from parsed designs.
"""
from __future__ import annotations

import math
import re
from typing import Optional

import numpy as np

from ..stage2.reranker import Stage2Reranker


def build_pin_function_flags(pin_functions: list[str]) -> dict[str, float]:
    """Build binary feature flags from pin function classes."""
    flags = {
        'is_gpio': 0.0, 'is_adc': 0.0, 'is_dac': 0.0,
        'is_i2s': 0.0, 'is_spi': 0.0, 'is_uart': 0.0, 'is_i2c': 0.0,
        'is_input_only': 0.0, 'is_strapping': 0.0, 'is_flash_reserved': 0.0,
        'is_power': 0.0, 'is_reset': 0.0, 'is_boot': 0.0, 'is_clock': 0.0,
    }
    
    func_to_flag = {
        'gpio': 'is_gpio', 'adc': 'is_adc', 'dac': 'is_dac',
        'i2s_routable': 'is_i2s', 'spi_routable': 'is_spi', 'spi_sck': 'is_spi',
        'spi_mosi': 'is_spi', 'spi_miso': 'is_spi', 'spi_ss': 'is_spi',
        'uart_routable': 'is_uart', 'uart_tx': 'is_uart', 'uart_rx': 'is_uart',
        'i2c_routable': 'is_i2c', 'i2c_sda': 'is_i2c', 'i2c_scl': 'is_i2c',
        'input_only': 'is_input_only', 'strapping': 'is_strapping',
        'flash_reserved': 'is_flash_reserved',
        'power_in': 'is_power', 'power_out': 'is_power', 'ground': 'is_power',
        'reset_enable': 'is_reset', 'boot_select': 'is_boot',
        'clock_in': 'is_clock', 'clock_out': 'is_clock',
    }
    
    for func in pin_functions:
        flag = func_to_flag.get(func)
        if flag:
            flags[flag] = 1.0
    
    return flags


def build_candidate_features(label: str, role: str) -> dict[str, float]:
    """Build features for a candidate label."""
    family = label.split(':')[0] if ':' in label else label
    
    feats = {
        'cand_is_resistor': float(family == 'resistor'),
        'cand_is_capacitor': float(family == 'capacitor'),
        'cand_is_inductor': float(family in ('inductor', 'ferrite')),
        'cand_is_diode': float(family in ('diode', 'tvs_esd')),
        'cand_is_ic': float(family in ('ic', 'sensor', 'module')),
        'cand_is_connector': float(family == 'connector'),
        'cand_is_crystal': float(family == 'crystal'),
        'cand_is_switch': float(family == 'switch'),
        'cand_is_led': float(family == 'led'),
        'cand_role_pullup': float(role == 'pullup'),
        'cand_role_pulldown': float(role == 'pulldown'),
        'cand_role_series': float(role == 'series'),
        'cand_role_bypass': float(role in ('bypass_to_gnd', 'bypass')),
        'cand_role_peripheral': float(role.startswith('peripheral')),
        'cand_role_clock': float(role == 'clock_source'),
    }
    return feats


def build_context_features(
    net_attachments: list[dict],
    board_parts: list[dict],
    hints: list[dict],
) -> dict[str, float]:
    """Build local and global context features."""
    
    # Local context
    n_attachments = len(net_attachments)
    has_pullup = any(a.get('role') == 'pullup' for a in net_attachments)
    has_cap = any(a.get('family') == 'capacitor' for a in net_attachments)
    
    # Check adjacent signals (simplified)
    adj_i2s = any('i2s' in str(a.get('label', '')).lower() for a in net_attachments)
    adj_spi = any('spi' in str(a.get('label', '')).lower() for a in net_attachments)
    adj_uart = any('uart' in str(a.get('label', '')).lower() for a in net_attachments)
    
    # Global context
    board_families = [p.get('family', '') for p in board_parts]
    board_values = [p.get('value', '').lower() for p in board_parts]
    board_libs = [p.get('lib_id', '').lower() for p in board_parts]
    all_text = ' '.join(board_values + board_libs)
    
    feats = {
        'n_other_attachments': float(n_attachments),
        'has_pullup_on_net': float(has_pullup),
        'has_cap_on_net': float(has_cap),
        'adjacent_i2s_signal': float(adj_i2s),
        'adjacent_spi_signal': float(adj_spi),
        'adjacent_uart_signal': float(adj_uart),
        'board_has_usb': float('usb' in all_text or 'ch340' in all_text or 'cp210' in all_text),
        'board_has_sd': float('sd' in all_text or 'microsd' in all_text),
        'board_has_audio': float('audio' in all_text or 'i2s' in all_text or 'codec' in all_text
                                or 'inmp441' in all_text or 'max98357' in all_text),
        'board_has_display': float('oled' in all_text or 'lcd' in all_text or 'display' in all_text
                                   or 'ssd1306' in all_text or 'st7789' in all_text),
        'board_has_wifi_bt': float('esp32' in all_text or 'wifi' in all_text or 'bluetooth' in all_text),
        'board_n_parts': float(len(board_parts)),
        'board_n_ics': float(sum(1 for f in board_families if f == 'ic')),
    }
    
    return feats


def build_hint_features(
    hints: list[dict],
    candidate_desc: str = "",
    hint_embedding: Optional[np.ndarray] = None,
    candidate_embedding: Optional[np.ndarray] = None,
    profile_embedding: Optional[np.ndarray] = None,
) -> dict[str, float]:
    """Build name hint features."""
    
    # Cosine similarity between hint text embedding and candidate description
    hint_sim_desc = 0.0
    if hint_embedding is not None and candidate_embedding is not None:
        norm_h = np.linalg.norm(hint_embedding)
        norm_c = np.linalg.norm(candidate_embedding)
        if norm_h > 0 and norm_c > 0:
            hint_sim_desc = float(np.dot(hint_embedding, candidate_embedding) / (norm_h * norm_c))
    
    # Cosine similarity with candidate profile
    hint_sim_profile = 0.0
    if hint_embedding is not None and profile_embedding is not None:
        norm_h = np.linalg.norm(hint_embedding)
        norm_p = np.linalg.norm(profile_embedding)
        if norm_h > 0 and norm_p > 0:
            hint_sim_profile = float(np.dot(hint_embedding, profile_embedding) / (norm_h * norm_p))
    
    # Check if filename is generic
    filename_hints = [h['text'] for h in hints if h.get('kind') == 'filename']
    generic_names = {'main', 'board', 'untitled', 'schematic', 'sheet', 'test', 'new'}
    filename_is_generic = 1.0
    if filename_hints:
        name = filename_hints[0].lower().replace('.kicad_sch', '').replace('.sch', '')
        filename_is_generic = float(name in generic_names or not name)
    
    return {
        'hint_sim_desc': hint_sim_desc,
        'hint_sim_profile': hint_sim_profile,
        'filename_is_generic': filename_is_generic,
    }


def build_feature_vector(
    stage1_candidate: dict,
    pin_functions: list[str],
    net_attachments: list[dict],
    board_parts: list[dict],
    hints: list[dict],
    constraint_ok: bool = True,
    hint_embedding: Optional[np.ndarray] = None,
    candidate_embedding: Optional[np.ndarray] = None,
    profile_embedding: Optional[np.ndarray] = None,
) -> np.ndarray:
    """Build a complete feature vector for one (query, candidate) pair."""
    
    feats = {}
    
    # Stage 1 stats
    feats['p_seen'] = stage1_candidate.get('p_seen', 0.0)
    feats['log_n_support'] = math.log1p(stage1_candidate.get('n_support', 0))
    feats['backoff_level'] = float(stage1_candidate.get('backoff_level', 3))
    feats['rank_in_shortlist'] = float(stage1_candidate.get('rank', 20))
    
    # Pin function flags
    feats.update(build_pin_function_flags(pin_functions))
    
    # Candidate features
    label = stage1_candidate.get('label', '')
    role = label.split(':')[1] if ':' in label and len(label.split(':')) > 1 else ''
    feats.update(build_candidate_features(label, role))
    
    # Context
    feats.update(build_context_features(net_attachments, board_parts, hints))
    
    # Hints
    feats.update(build_hint_features(
        hints, candidate_desc="",
        hint_embedding=hint_embedding,
        candidate_embedding=candidate_embedding,
        profile_embedding=profile_embedding,
    ))
    
    # Constraint
    feats['constraint_ok'] = float(constraint_ok)
    
    # Build vector in feature order
    vec = np.array([feats.get(name, 0.0) for name in Stage2Reranker.FEATURE_NAMES], dtype=np.float32)
    return vec
