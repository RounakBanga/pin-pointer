"""
Stage 2 — LightGBM LambdaRank reranker.

Takes Stage 1 shortlist candidates and reranks using features:
- Target pin features
- Stage 1 statistics
- Local context (adjacent pins, net content)
- Global context (board-level parts)
- Name hints (embedding similarities)
- Constraint flags
"""
from __future__ import annotations

import logging
import pickle
from pathlib import Path
from typing import Optional

import numpy as np

logger = logging.getLogger(__name__)


class Stage2Reranker:
    """LightGBM LambdaRank reranker for pin suggestions."""
    
    FEATURE_NAMES = [
        # Stage 1 stats
        'p_seen', 'log_n_support', 'backoff_level', 'rank_in_shortlist',
        # Target pin features
        'is_gpio', 'is_adc', 'is_dac', 'is_i2s', 'is_spi', 'is_uart', 'is_i2c',
        'is_input_only', 'is_strapping', 'is_flash_reserved', 'is_power',
        'is_reset', 'is_boot', 'is_clock',
        # Candidate features
        'cand_is_resistor', 'cand_is_capacitor', 'cand_is_inductor',
        'cand_is_diode', 'cand_is_ic', 'cand_is_connector', 'cand_is_crystal',
        'cand_is_switch', 'cand_is_led',
        'cand_role_pullup', 'cand_role_pulldown', 'cand_role_series',
        'cand_role_bypass', 'cand_role_peripheral', 'cand_role_clock',
        # Local context
        'n_other_attachments', 'has_pullup_on_net', 'has_cap_on_net',
        'adjacent_i2s_signal', 'adjacent_spi_signal', 'adjacent_uart_signal',
        # Global context
        'board_has_usb', 'board_has_sd', 'board_has_audio', 'board_has_display',
        'board_has_wifi_bt', 'board_n_parts', 'board_n_ics',
        # Name hints
        'hint_sim_desc', 'hint_sim_profile',
        'filename_is_generic',
        # Constraint
        'constraint_ok',
    ]
    
    def __init__(self):
        self.model = None
        self.feature_names = self.FEATURE_NAMES
    
    def train(
        self,
        X_train: np.ndarray,
        y_train: np.ndarray,
        groups_train: list[int],
        X_val: np.ndarray,
        y_val: np.ndarray,
        groups_val: list[int],
        config: dict | None = None,
    ) -> dict:
        """
        Train the LambdaRank model.
        
        Returns dict with training metrics.
        """
        import lightgbm as lgb
        
        cfg = config or {}
        
        params = {
            'objective': 'lambdarank',
            'metric': 'ndcg',
            'eval_at': cfg.get('eval_at', [3, 5]),
            'n_estimators': cfg.get('n_estimators', 300),
            'max_depth': cfg.get('max_depth', 6),
            'learning_rate': cfg.get('learning_rate', 0.05),
            'num_leaves': cfg.get('num_leaves', 31),
            'min_child_samples': cfg.get('min_child_samples', 20),
            'subsample': cfg.get('subsample', 0.8),
            'colsample_bytree': cfg.get('colsample_bytree', 0.8),
            'reg_alpha': cfg.get('reg_alpha', 0.1),
            'reg_lambda': cfg.get('reg_lambda', 1.0),
            'seed': cfg.get('seed', 42),
            'verbose': cfg.get('verbose', -1),
        }
        
        early_stopping = cfg.get('early_stopping_rounds', 50)
        
        train_data = lgb.Dataset(
            X_train, label=y_train, group=groups_train,
            feature_name=self.feature_names[:X_train.shape[1]],
        )
        val_data = lgb.Dataset(
            X_val, label=y_val, group=groups_val,
            feature_name=self.feature_names[:X_val.shape[1]],
            reference=train_data,
        )
        
        callbacks = [
            lgb.early_stopping(early_stopping),
            lgb.log_evaluation(50),
        ]
        
        n_estimators = params.pop('n_estimators')
        
        self.model = lgb.train(
            params,
            train_data,
            num_boost_round=n_estimators,
            valid_sets=[val_data],
            valid_names=['val'],
            callbacks=callbacks,
        )
        
        # Get best metrics
        best_iter = self.model.best_iteration
        metrics = {
            'best_iteration': best_iter,
            'n_features': X_train.shape[1],
            'n_train_events': len(groups_train),
            'n_val_events': len(groups_val),
        }
        
        logger.info(f"Stage 2 trained: best_iter={best_iter}")
        return metrics
    
    def predict(self, X: np.ndarray) -> np.ndarray:
        """Predict relevance scores for candidates."""
        if self.model is None:
            raise ValueError("Model not trained")
        return self.model.predict(X)
    
    def rerank(self, candidates: list[dict], X: np.ndarray) -> list[dict]:
        """Rerank candidates by predicted relevance."""
        if self.model is None:
            # Fall back to Stage 1 ordering
            return candidates
        
        scores = self.predict(X)
        
        for i, cand in enumerate(candidates):
            cand['rerank_score'] = float(scores[i])
        
        # Sort by rerank score (higher = more relevant)
        reranked = sorted(candidates, key=lambda c: -c['rerank_score'])
        
        # Update ranks
        for i, c in enumerate(reranked):
            c['rank'] = i + 1
        
        return reranked
    
    def save(self, path: Path):
        """Save model."""
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, 'wb') as f:
            pickle.dump(self, f)
    
    @classmethod
    def load(cls, path: Path) -> 'Stage2Reranker':
        """Load model."""
        with open(path, 'rb') as f:
            return pickle.load(f)
