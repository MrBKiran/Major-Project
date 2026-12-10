"""
The deep-learning expected-reading model for M4 (needs PyTorch).

An LSTM reads the operating-context sequence (load, throttle, air flow, …) and
predicts, tick by tick, what each health sensor should read on a healthy
vehicle. It is the recurrent counterpart of the linear model in anomaly.py and
plugs into the same residual scoring there; train_m4_anomaly.py trains both and
reports which one detects wear better.

Imported only when a bundle actually holds an LSTM, so the backend runs without
PyTorch when the linear model is the one being served.
"""

from __future__ import annotations

import numpy as np
import torch
from torch import nn


class ExpectedReadingLSTM(nn.Module):
    def __init__(self, n_context: int, n_targets: int, hidden: int = 32):
        super().__init__()
        self.lstm = nn.LSTM(n_context, hidden, batch_first=True, bidirectional=True)
        self.head = nn.Linear(2 * hidden, n_targets)

    def forward(self, x: torch.Tensor) -> torch.Tensor:   # (batch, time, context)
        out, _ = self.lstm(x)
        return self.head(out)                              # (batch, time, targets)


def build(predictor: dict) -> ExpectedReadingLSTM:
    net = ExpectedReadingLSTM(predictor["n_context"], predictor["n_targets"], predictor["hidden"])
    net.load_state_dict({k: torch.from_numpy(np.asarray(v)) for k, v in predictor["state"].items()})
    net.eval()
    return net


_cache: dict[int, ExpectedReadingLSTM] = {}


def lstm_expected(predictor: dict, ctx: np.ndarray) -> np.ndarray:
    """Expected target readings for one window of running ticks."""
    net = _cache.get(id(predictor))
    if net is None:
        net = _cache[id(predictor)] = build(predictor)
    x = (ctx - predictor["ctx_mu"]) / predictor["ctx_sd"]
    with torch.no_grad():
        y = net(torch.from_numpy(x.astype(np.float32))[None])[0].numpy()
    return y * predictor["tgt_sd"] + predictor["tgt_mu"]
