"""
Stage 1 — Statistical shortlist using co-occurrence counts with backoff.

Counts at design level (one design counts once per (chip, pin, label)).

Backoff chain:
  (chip_key, pin_key) → (chip_key, pin_function_class) → 
  (chip_family, pin_function_class) → (pin_function_class)
"""
from __future__ import annotations

import logging
import pickle
from collections import Counter, defaultdict
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)


class Stage1Model:
    """Statistical shortlist model using co-occurrence counts."""
    
    def __init__(self, shortlist_size: int = 20, n_min: int = 20, n_abstain: int = 30):
        self.shortlist_size = shortlist_size
        self.n_min = n_min
        self.n_abstain = n_abstain
        
        # Count tables: key -> Counter of labels
        # Level 0: (chip_key, pin_key) -> Counter
        self.counts_chip_pin: dict[tuple[str, str], Counter] = defaultdict(Counter)
        # Level 1: (chip_key, pin_function) -> Counter
        self.counts_chip_func: dict[tuple[str, str], Counter] = defaultdict(Counter)
        # Level 2: (chip_family, pin_function) -> Counter
        self.counts_family_func: dict[tuple[str, str], Counter] = defaultdict(Counter)
        # Level 3: (pin_function,) -> Counter
        self.counts_func: dict[str, Counter] = defaultdict(Counter)
        
        # Denominator tables: how many designs have this chip+pin connected
        self.denom_chip_pin: dict[tuple[str, str], int] = defaultdict(int)
        self.denom_chip_func: dict[tuple[str, str], int] = defaultdict(int)
        self.denom_family_func: dict[tuple[str, str], int] = defaultdict(int)
        self.denom_func: dict[str, int] = defaultdict(int)
        
        # Total designs per chip (for omission stats)
        self.designs_per_chip: dict[str, int] = defaultdict(int)
    
    def add_observation(
        self,
        design_uid: str,
        chip_key: str,
        chip_family: str,
        pin_key: str,
        pin_functions: list[str],
        label: str,
        seen_designs: set | None = None,
    ):
        """
        Add a single observation (one label for one pin in one design).
        
        Call once per unique (design, chip, pin, label) — dedup at design level.
        """
        # Level 0: chip + pin
        key0 = (chip_key, pin_key)
        self.counts_chip_pin[key0][label] += 1
        
        # Level 1: chip + function
        for func in pin_functions:
            key1 = (chip_key, func)
            self.counts_chip_func[key1][label] += 1
            
            # Level 2: family + function
            key2 = (chip_family, func)
            self.counts_family_func[key2][label] += 1
            
            # Level 3: function only
            self.counts_func[func][label] += 1
    
    def add_denominator(
        self,
        chip_key: str,
        chip_family: str,
        pin_key: str,
        pin_functions: list[str],
    ):
        """Record that a design has this chip+pin connected."""
        self.denom_chip_pin[(chip_key, pin_key)] += 1
        for func in pin_functions:
            self.denom_chip_func[(chip_key, func)] += 1
            self.denom_family_func[(chip_family, func)] += 1
            self.denom_func[func] += 1
    
    def predict(
        self,
        chip_key: str,
        chip_family: str,
        pin_key: str,
        pin_functions: list[str],
        exclude_labels: set[str] | None = None,
    ) -> list[dict]:
        """
        Generate shortlist of candidate labels for a (chip, pin).
        
        Returns list of dicts with:
          label, p_seen, n_support, backoff_level, rank
        """
        exclude = exclude_labels or set()
        
        # Try each backoff level
        backoff_levels = [
            (0, "chip+pin", self.counts_chip_pin.get((chip_key, pin_key), Counter()),
             self.denom_chip_pin.get((chip_key, pin_key), 0)),
        ]
        
        # For function-based levels, aggregate across all functions
        for func in pin_functions:
            backoff_levels.append(
                (1, f"chip+func({func})", self.counts_chip_func.get((chip_key, func), Counter()),
                 self.denom_chip_func.get((chip_key, func), 0))
            )
            backoff_levels.append(
                (2, f"family+func({func})", self.counts_family_func.get((chip_family, func), Counter()),
                 self.denom_family_func.get((chip_family, func), 0))
            )
            backoff_levels.append(
                (3, f"func({func})", self.counts_func.get(func, Counter()),
                 self.denom_func.get(func, 0))
            )
        
        # Find the most specific level with enough support
        candidates = {}
        best_level = -1
        
        for level, level_name, counts, denom in backoff_levels:
            if denom < self.n_min:
                continue
            
            for label, count in counts.most_common():
                if label in exclude:
                    continue
                if label not in candidates or level < candidates[label]['backoff_level']:
                    p_seen = count / denom if denom > 0 else 0
                    candidates[label] = {
                        'label': label,
                        'p_seen': p_seen,
                        'n_support': count,
                        'n_denominator': denom,
                        'backoff_level': level,
                        'backoff_name': level_name,
                    }
        
        # Sort by p_seen (highest first), then by support
        sorted_candidates = sorted(
            candidates.values(),
            key=lambda x: (-x['p_seen'], -x['n_support']),
        )
        
        # Add rank
        for i, c in enumerate(sorted_candidates[:self.shortlist_size]):
            c['rank'] = i + 1
        
        result = sorted_candidates[:self.shortlist_size]
        
        # Check abstention
        if not result or all(c['n_support'] < self.n_abstain for c in result):
            return []  # Abstain
        
        return result
    
    def get_omission_stats(
        self,
        chip_key: str,
        pin_key: str,
        pin_functions: list[str],
    ) -> list[dict]:
        """Get prevalence stats for omission detection."""
        key = (chip_key, pin_key)
        counts = self.counts_chip_pin.get(key, Counter())
        denom = self.denom_chip_pin.get(key, 0)
        
        if denom == 0:
            return []
        
        result = []
        for label, count in counts.most_common():
            p = count / denom
            result.append({
                'label': label,
                'prevalence': p,
                'n': count,
                'denominator': denom,
            })
        
        return result
    
    def save(self, path: Path):
        """Save model to disk."""
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, 'wb') as f:
            pickle.dump(self, f)
    
    @classmethod
    def load(cls, path: Path) -> 'Stage1Model':
        """Load model from disk."""
        with open(path, 'rb') as f:
            return pickle.load(f)
