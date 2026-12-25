"""
Train the direction model, and test it on eight half-years in a row.

    pip install -r training/requirements.txt
    python -m training.walk_forward     # about half an hour on ten CPU cores
    python -m eval.report

Each half-year is predicted by models that saw only the time before it. What they said
goes to eval/predictions.npz. The LSTM of the last half-year becomes the model in use,
so its result on hours after its training data is part of the report.
"""

import copy
import logging
import math
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from functools import lru_cache
from itertools import product
from multiprocessing import get_context
from pathlib import Path

import numpy as np
import torch
from torch import nn

from app.ml.model_manager import CryptoPredictor, save_checkpoint
from eval import report
from training.data import (
    HOUR_MS,
    PERIODS,
    UNTIL,
    Samples,
    Split,
    build_samples,
    load_candles,
    split,
    to_ms,
)

logger = logging.getLogger(__name__)

MODEL = Path(__file__).parents[1] / "models" / "crypto_predictor_btcusdt.pt"
WORKERS, THREADS = 5, 2

# What the network learns: whether the next candle closes higher, or how far the price
# moves, as the first model did. A positive output means "up" for both.
GOALS = ("direction", "size")

# goal, whether the input misses the newest candle (as in the first model), seeds
LSTMS = {
    "lstm": ("direction", False, 3),
    "lstm_old_window": ("direction", True, 3),
    "lstm_size": ("size", False, 3),
    "lstm_size_old_window": ("size", True, 3),
    "lstm_shuffled": ("direction", False, 1),  # nothing to learn: must score like chance
}
SIMPLE = ("logistic", "boosting")


def fit_lstm(
    train: tuple[np.ndarray, np.ndarray],
    validation: tuple[np.ndarray, np.ndarray],
    goal: str,
    seed: int,
    max_epochs: int = 25,
) -> CryptoPredictor:
    """Train on (inputs, returns) until the validation loss stops falling for four epochs."""
    torch.manual_seed(seed)
    spread = np.subtract(*np.percentile(train[1], [75, 25]))
    loss = nn.BCEWithLogitsLoss() if goal == "direction" else nn.MSELoss()

    def tensors(part: tuple[np.ndarray, np.ndarray]) -> tuple[torch.Tensor, torch.Tensor]:
        target = part[1] > 0 if goal == "direction" else part[1] / spread
        return torch.from_numpy(part[0]), torch.tensor(target, dtype=torch.float32)

    x, target = tensors(train)
    x_validation, target_validation = tensors(validation)
    model = CryptoPredictor(input_dim=x.shape[2])
    optimizer = torch.optim.Adam(model.parameters(), lr=1e-3)
    best, best_state, waited = math.inf, model.state_dict(), 0
    for _ in range(max_epochs):
        model.train()
        for rows in torch.randperm(len(x)).split(64):
            optimizer.zero_grad()
            loss(model(x[rows]), target[rows]).backward()
            nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            optimizer.step()

        current = loss(_outputs(model, x_validation), target_validation).item()
        if current < best - 1e-5:
            best, best_state, waited = current, copy.deepcopy(model.state_dict()), 0
        else:
            waited += 1
            if waited == 4:
                break
    model.load_state_dict(best_state)
    return model


@torch.no_grad()
def _outputs(model: CryptoPredictor, x: torch.Tensor) -> torch.Tensor:
    model.eval()
    return torch.cat([model(part) for part in x.split(4096)])


def outputs(model: CryptoPredictor, x: np.ndarray) -> np.ndarray:
    """The raw outputs of the network; positive means "up"."""
    return _outputs(model, torch.from_numpy(x)).numpy()


@lru_cache
def _samples() -> Samples:
    return build_samples(*load_candles(UNTIL))


def _split(period: int) -> Split:
    ends = [*PERIODS[1:], UNTIL]
    return split(_samples(), to_ms(PERIODS[period]), to_ms(ends[period]))


def train_lstm(system: str, period: int, seed: int) -> tuple[CryptoPredictor, np.ndarray]:
    """The model for one half-year, and what it said about each hour."""
    torch.set_num_threads(THREADS)
    goal, skip_newest, _ = LSTMS[system]
    samples, parts = _samples(), _split(period)
    x = ((samples.inputs(skip_newest) - parts.center) / parts.scale).astype(np.float32)
    returns = samples.next_return
    if system == "lstm_shuffled":
        returns = np.random.default_rng(seed).permutation(returns)

    model = fit_lstm(
        (x[parts.train], returns[parts.train]),
        (x[parts.validation], returns[parts.validation]),
        goal,
        seed,
    )
    return model, outputs(model, x[parts.test])


def _simple(system: str, period: int) -> np.ndarray:
    """A classic model on the same 24 candles, side by side in one row."""
    from sklearn.ensemble import HistGradientBoostingClassifier
    from sklearn.linear_model import LogisticRegression

    samples, parts = _samples(), _split(period)
    x = ((samples.inputs() - parts.center) / parts.scale).clip(-10, 10)
    x = x.reshape(len(x), -1)
    if system == "logistic":
        model = LogisticRegression(C=0.01, max_iter=500)
    else:
        model = HistGradientBoostingClassifier(
            max_depth=4,
            learning_rate=0.03,
            max_iter=200,
            early_stopping=True,
            validation_fraction=0.15,
            random_state=0,
        )
    past = np.concatenate([parts.train, parts.validation])
    model.fit(x[past], samples.next_return[past] > 0)
    return model.predict_proba(x[parts.test])[:, 1] - 0.5


def _run(system: str, period: int, seed: int) -> np.ndarray:
    if system in SIMPLE:
        return _simple(system, period)
    return train_lstm(system, period, seed)[1]


def main() -> None:
    """Run everything, then save the predictions and the model in use."""
    samples = _samples()  # downloads the candles before the workers need them
    tested = samples.hour >= to_ms(PERIODS[0])
    runs = [(name, seed) for name, (*_, seeds) in LSTMS.items() for seed in range(seeds)]
    runs += [(name, 0) for name in SIMPLE]
    started, said = time.time(), {}
    with ProcessPoolExecutor(WORKERS, mp_context=get_context("spawn")) as pool:
        jobs = {
            pool.submit(_run, system, period, seed): (system, period, seed)
            for (system, seed), period in product(runs, reversed(range(len(PERIODS))))
        }
        for job in as_completed(jobs):
            said[jobs[job]] = job.result()
            minutes = (time.time() - started) / 60
            logger.info("%d/%d after %.0f min: %s", len(said), len(jobs), minutes, jobs[job])

    def column(system: str, seed: int) -> np.ndarray:
        return np.concatenate([said[system, period, seed] for period in range(len(PERIODS))])

    last_return = samples.rows[tested, -1, 0]
    saved = {
        "hour": (samples.hour[tested] // HOUR_MS).astype(np.int32),
        "next_return": samples.next_return[tested].astype(np.float32),
        "reversal": last_return < 0,
        "lstm": np.column_stack([column("lstm", seed) for seed in range(3)]).astype(np.float16),
    }
    for system in (*LSTMS, *SIMPLE):
        if system != "lstm":
            seeds = [seed for name, seed in runs if name == system]
            saved[system] = np.column_stack([column(system, seed) > 0 for seed in seeds])
    np.savez_compressed(report.PREDICTIONS, **saved)

    last = len(PERIODS) - 1
    model, again = train_lstm("lstm", last, 0)
    np.testing.assert_allclose(again, said["lstm", last, 0], atol=1e-5)
    parts = _split(last)
    save_checkpoint(
        MODEL,
        model,
        center=parts.center,
        scale=parts.scale,
        calibration=report.calibration_factors(saved)[last, 0],
        trained_until=PERIODS[last],
        evaluation=report.summary(saved),
    )


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    main()
