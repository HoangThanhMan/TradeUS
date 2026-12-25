"""
The direction model: its network, its file format and its use on live candles.

``training/walk_forward.py`` trains the network defined here and writes the file with
``save_checkpoint``; ``eval/report.md`` says how good it is.
"""

import logging
import os
from pathlib import Path
from typing import Any

import numpy as np
import torch
import torch.nn as nn

from app.config import settings
from app.ml.candle_buffer import CandleBuffer, candle_buffer
from app.ml.indicators import FEATURES, WINDOW, features

logger = logging.getLogger(__name__)


class CryptoPredictor(nn.Module):
    """An LSTM over a window of candles with a single output."""

    def __init__(
        self,
        input_dim: int,
        hidden_dim: int = 64,
        num_layers: int = 2,
        dropout: float = 0.2,
    ):
        super().__init__()
        self.config = {
            "input_dim": input_dim,
            "hidden_dim": hidden_dim,
            "num_layers": num_layers,
            "dropout": dropout,
        }
        self.lstm = nn.LSTM(
            input_size=input_dim,
            hidden_size=hidden_dim,
            num_layers=num_layers,
            batch_first=True,
            dropout=dropout if num_layers > 1 else 0,
        )
        self.fc = nn.Linear(hidden_dim, 1)

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        """Turn (batch, candles, features) into one number per window."""
        out, _ = self.lstm(x)
        return self.fc(out[:, -1, :]).squeeze(-1)


def save_checkpoint(
    path: str | Path,
    model: CryptoPredictor,
    *,
    center: np.ndarray,
    scale: np.ndarray,
    calibration: float,
    trained_until: str,
    evaluation: dict[str, Any],
    feature_cols: list[str] = FEATURES,
) -> None:
    """Write everything the service needs, as plain numbers and tensors."""
    torch.save(
        {
            "model_config": model.config,
            "model_state_dict": model.state_dict(),
            "feature_cols": list(feature_cols),
            "center": [float(value) for value in center],
            "scale": [float(value) for value in scale],
            "calibration": float(calibration),
            "trained_until": trained_until,
            "evaluation": evaluation,
        },
        path,
    )


class ModelManager:
    """Loads the model and applies it to the closed candles of the buffer."""

    def __init__(self, buffer: CandleBuffer = candle_buffer):
        self.buffer = buffer
        self.device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        self.model: CryptoPredictor | None = None
        self.is_loaded = False
        self.center = np.zeros(len(FEATURES))
        self.scale = np.ones(len(FEATURES))
        self.calibration = 1.0
        self.trained_until: str | None = None
        # Measured on hours after the training data; shown next to every prediction
        self.evaluation: dict[str, Any] = {}

    def load_model(self, model_path: str | None = None) -> bool:
        """Load a file written by ``save_checkpoint``. Returns False if that fails."""
        path = model_path or settings.model_path
        if not os.path.isabs(path):
            path = str(Path(__file__).parents[2] / path)

        try:
            checkpoint = torch.load(path, map_location=self.device, weights_only=True)
            if checkpoint["feature_cols"] != FEATURES:
                raise ValueError(f"trained on {checkpoint['feature_cols']}, not {FEATURES}")
            model = CryptoPredictor(**checkpoint["model_config"])
            model.load_state_dict(checkpoint["model_state_dict"])
            self.center = np.array(checkpoint["center"])
            self.scale = np.array(checkpoint["scale"])
            self.calibration = checkpoint["calibration"]
            self.trained_until = checkpoint["trained_until"]
            self.evaluation = checkpoint["evaluation"]
        except Exception as e:
            logger.error(f"Failed to load model {path}: {e}")
            return False

        self.model = model.to(self.device).eval()
        self.is_loaded = True
        logger.info(f"Model loaded: {path}, trained until {self.trained_until}")
        return True

    def can_predict(self, symbol: str, interval: str) -> bool:
        """Whether the model is loaded and the buffer holds enough history."""
        return self.is_loaded and self.buffer.is_ready(symbol, interval)

    def predict(self, symbol: str, interval: str) -> dict[str, Any]:
        """
        How likely the next candle closes higher than the last one.

        Call it only when ``can_predict`` is true.
        """
        candles = self.buffer.candles(symbol, interval)
        closes = np.array([c["close"] for c in candles])
        volumes = np.array([c["volume"] for c in candles])
        window = (features(closes, volumes)[-WINDOW:] - self.center) / self.scale

        with torch.no_grad():
            x = torch.tensor(window, dtype=torch.float32, device=self.device)
            score = self.model(x.unsqueeze(0)).item()
        probability = 1 / (1 + np.exp(-self.calibration * score))

        return {
            "symbol": symbol,
            "interval": interval,
            "as_of": self.buffer.as_of(symbol, interval),
            "last_close": closes[-1].item(),
            "probability_up": round(float(probability), 4),
        }

    def get_buffer_status(self) -> dict:
        """Get status of all price buffers."""
        return self.buffer.status()


# Singleton instance
model_manager = ModelManager()
